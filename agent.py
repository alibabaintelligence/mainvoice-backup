import os
import json
import asyncio
import logging
import threading
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any, Tuple
from pathlib import Path
from datetime import datetime

from dotenv import load_dotenv
import groq as groq_client
from rapidfuzz import process
from fastapi import FastAPI
from livekit.plugins.elevenlabs import VoiceSettings
import uvicorn
import httpx

from livekit.agents import (
    Agent,
    AgentSession,
    JobContext,
    WorkerOptions,
    cli,
    function_tool,
    RunContext,
    AutoSubscribe,
    JobProcess,
)
from livekit.agents.voice import room_io
from livekit.agents import BackgroundAudioPlayer, AudioConfig, BuiltinAudioClip
from livekit.plugins import (
    openai,
    deepgram,
    rime,
    groq,
    silero,
    google,
    elevenlabs,
    noise_cancellation,
)

# Configure logging
logging.basicConfig(
    level=logging.WARNING,  # Set default for all libraries to WARNING
    format="%(asctime)s %(levelname)-8s [%(name)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

# Silence specific noisy loggers for STT-LLM-TTS pipeline
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("openai").setLevel(logging.WARNING)
logging.getLogger("openai._base_client").setLevel(logging.WARNING)
logging.getLogger("httpcore.http11").setLevel(logging.WARNING)
logging.getLogger("livekit.agents").setLevel(logging.WARNING)
logging.getLogger("livekit").setLevel(logging.WARNING)
logging.getLogger("websockets.client").setLevel(logging.WARNING)

# Get our own logger
logger = logging.getLogger(__name__)
# Set our logger back to INFO level
logger.setLevel(logging.INFO)


# Load environment variables
load_dotenv(dotenv_path=".env.local")


@dataclass
class OrderItem:
    """Represents an item in the customer's order with natural language description."""

    name: str
    quantity: int
    description: str


@dataclass
class CallState:
    """Maintains the current state of the customer call and order."""

    user_name: Optional[str] = None
    user_phone: Optional[str] = None
    items: List[OrderItem] = field(default_factory=list)
    conversation_log: List[Dict[str, Any]] = field(default_factory=list)
    call_start_time: Optional[datetime] = None
    recent_tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class OrderValidator:
    """
    Handles order validation using a hybrid approach:
    1. Groq's Llama model for Natural Language to ID mapping.
    2. Python-native logic for data verification and price calculation.
    """

    def __init__(self, menu_data: Dict[str, Any], groq_api_key: str):
        self.menu_data = menu_data
        self.groq_client = groq_client.Groq(api_key=groq_api_key)
        # Create a quick lookup map for items for efficient validation
        self.item_lookup = {
            item["id"]: item
            for category in menu_data["categories"]
            for item in category["items"]
        }

    async def validate_order(self, call_state: CallState) -> Dict[str, Any]:
        """
        Validates the order using a two-step process: LLM for mapping, Python for verification and calculation.
        """
        # STEP 1: Use LLM for NLU -> ID Mapping
        proposed_order_json = await self._get_proposed_order_from_llm(call_state)
        if not proposed_order_json:
            return {
                "valid": False,
                "errors": [
                    "El sistema de IA no pudo interpretar la orden. Por favor, intente de nuevo."
                ],
                "validated_order": {},
            }

        # STEP 2: Use Python for rigorous verification and calculation
        return self._verify_and_calculate_order(proposed_order_json, call_state)

    async def _get_proposed_order_from_llm(
        self, call_state: CallState
    ) -> Optional[Dict[str, Any]]:
        """Calls Groq with a simplified prompt to only map natural language to IDs."""
        menu_str = self._format_menu_for_validation()
        order_str = self._format_order_for_validation(call_state)

        # A much simpler, more focused prompt for the LLM
        prompt = f"""Usted es un sistema que convierte un pedido de restaurante en lenguaje natural a un formato JSON estructurado.

DATOS DEL MENÚ DISPONIBLES (IDs y nombres):
{menu_str}

PEDIDO DEL CLIENTE EN LENGUAJE NATURAL:
{order_str}

TAREA: Convierta el pedido del cliente a un formato JSON. Su única tarea es hacer coincidir los nombres de los artículos y las descripciones con los IDs del menú y los IDs de los modificadores. NO calcule precios ni totales. Asegúrese de que la cantidad sea un número entero.

FORMATO DE SALIDA REQUERIDO (solo JSON):
{{
  "items": [
    {{
      "item_id": "ID exacto del artículo del menú",
      "quantity": integer,
      "modifiers": ["lista de IDs de modificadores exactos"]
    }}
  ]
}}

Responda ÚNICAMENTE con el objeto JSON.
"""
        try:
            logger.info(
                "[VALIDATION REQUEST] 🕵️‍♂️ Sending simplified mapping prompt to Groq."
            )
            response = await asyncio.get_event_loop().run_in_executor(
                None,
                lambda: self.groq_client.chat.completions.create(
                    model="llama-3.3-70b-versatile",
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.0,
                ),
            )
            result_text = (response.choices[0].message.content or "").strip()
            result_text = result_text.replace("```json", "").replace("```", "").strip()
            return json.loads(result_text)
        except Exception as e:
            logger.error(f"[VALIDATION LLM ERROR] 🕵️‍♂️ LLM mapping failed: {e}")
            return None

    def _verify_and_calculate_order(
        self, proposed_order: Dict[str, Any], call_state: CallState
    ) -> Dict[str, Any]:
        """
        Takes the LLM's proposed order and verifies it against the ground truth (menu_data.json),
        calculating prices and totals deterministically.
        """
        validated_items = []
        errors = []
        total_price = 0.0

        if "items" not in proposed_order or not isinstance(
            proposed_order["items"], list
        ):
            errors.append("El formato del pedido de la IA es inválido.")
            return {"valid": False, "errors": errors, "validated_order": {}}

        for item_proposal in proposed_order["items"]:
            item_id = item_proposal.get("item_id")
            quantity = item_proposal.get("quantity")

            # --- Verification Logic ---
            if not item_id or item_id not in self.item_lookup:
                errors.append(
                    f"Artículo '{item_id or 'desconocido'}' no se encuentra en el menú."
                )
                continue

            if not isinstance(quantity, int) or quantity <= 0:
                errors.append(
                    f"La cantidad para el artículo '{item_id}' debe ser un número entero positivo, pero se recibió '{quantity}'."
                )
                continue

            # Verify modifiers
            for mod_id in item_proposal.get("modifiers", []):
                if mod_id not in self.menu_data["modifiers"]:
                    errors.append(
                        f"El modificador '{mod_id}' para el artículo '{item_id}' no es válido."
                    )

            if errors:  # If any modifier for this item is bad, skip the item
                continue

            # --- Calculation Logic (The Ground Truth) ---
            menu_item_data = self.item_lookup[item_id]
            item_price = menu_item_data["price"]
            # (Future-proof: add modifier price logic here if needed)
            # e.g., for mod_id in item_proposal.get('modifiers', []):
            #           item_price += self.menu_data['modifier_prices'][mod_id]

            final_item_price = item_price * quantity
            total_price += final_item_price

            validated_items.append(
                {
                    "item_id": item_id,
                    "quantity": quantity,
                    "modifiers": item_proposal.get("modifiers", []),
                    # Price for the line item (qty * unit_price)
                    "price": final_item_price,
                }
            )

        if errors:
            return {"valid": False, "errors": errors, "validated_order": {}}

        # Clean the phone number
        phone_number = (
            call_state.user_phone.replace(" ", "") if call_state.user_phone else None
        )

        final_order = {
            "customer_name": call_state.user_name,
            "customer_phone": phone_number,
            "items": validated_items,
            "total": total_price,
        }

        logger.info(f"[VALIDATION SUCCESS] 🕵️‍♂️ Python-verified order: {final_order}")
        return {"valid": True, "errors": [], "validated_order": final_order}

    def _format_menu_for_validation(self) -> str:
        """Format menu data for the validation prompt."""
        menu_str = f"Restaurante: {self.menu_data['restaurant_name']}\n\n"

        for category in self.menu_data["categories"]:
            menu_str += f"{category['name']}:\n"
            for item in category["items"]:
                menu_str += f"  - {item['id']}: {item['name']} (${item['price']})\n"
            menu_str += "\n"

        menu_str += "Modificadores Disponibles:\n"
        for mod_id, mod_name in self.menu_data["modifiers"].items():
            menu_str += f"  - {mod_id}: {mod_name}\n"

        return menu_str

    def _format_order_for_validation(self, call_state: CallState) -> str:
        """Format the current order state for validation."""
        order_str = (
            f"Nombre del Cliente: {call_state.user_name or 'No proporcionado'}\n"
        )
        order_str += (
            f"Teléfono del Cliente: {call_state.user_phone or 'No proporcionado'}\n"
        )
        order_str += "Artículos del Pedido:\n"

        if not call_state.items:
            order_str += "  (No hay artículos en el pedido aún)\n"
        else:
            for i, item in enumerate(call_state.items, 1):
                order_str += (
                    f"  {i}. {item.quantity}x {item.name} - {item.description}\n"
                )

        return order_str


def fuzzy_match_menu_item(
    spoken: str, menu_data: Dict[str, Any]
) -> Optional[Tuple[str, str, float]]:
    """
    Find the best fuzzy match for a spoken item name in the menu.

    Returns:
        Tuple of (item_id, item_name, price) if found, None otherwise
    """
    all_items = []
    for category in menu_data["categories"]:
        for item in category["items"]:
            all_items.append((item["name"], item["id"], item["price"]))

    if not all_items:
        return None

    item_names = [item[0].lower() for item in all_items]
    result = process.extractOne(spoken.lower(), item_names, score_cutoff=70)

    logger.info(f"[FUZZY MATCH] 🗣️  Spoken: '{spoken}', Matched: {result}")

    if result:
        matched_name, confidence_score, index = result
        for item_name, item_id, price in all_items:
            if item_name.lower() == matched_name:
                return (item_id, item_name, price)

    return None


def find_best_match(description: str, items: List[OrderItem]) -> Optional[OrderItem]:
    """
    Find the best matching OrderItem based on natural language description.

    This is crucial for modifications like "remove ketchup from the burger".
    """
    if not items:
        return None

    # First try to match just against item names for better accuracy
    item_names = [item.name for item in items]
    result = process.extractOne(
        description.lower(), [name.lower() for name in item_names], score_cutoff=60
    )

    if result:
        matched_name, confidence_score, index = result
        matched_item = items[index]
        logger.info(
            f"[FUZZY MATCH] 🗣️  Description: '{description}', Matched item: {matched_item.name} (score: {confidence_score})"
        )
        return matched_item

    # If no good match on names, try with full descriptions
    descriptions = [f"{item.name} {item.description}" for item in items]
    result = process.extractOne(description.lower(), descriptions, score_cutoff=50)

    if result:
        matched_desc, confidence_score, index = result
        matched_item = items[index]
        logger.info(
            f"[FUZZY MATCH] 🗣️  Description: '{description}', Matched item: {matched_item.name} via full description"
        )
        return matched_item

    logger.warning(f"[FUZZY MATCH] 🗣️  No match found for description: '{description}'")
    return None


def suggest_similar_items(spoken: str, menu_data: Dict[str, Any]) -> List[str]:
    """Suggest similar menu items if an exact match isn't found."""
    all_items = []
    for category in menu_data["categories"]:
        for item in category["items"]:
            all_items.append(item["name"])

    results = process.extract(spoken.lower(), all_items, limit=3, score_cutoff=40)
    return [result[0] for result in results]


def apply_removal_to_description(current_desc: str, removal_req: str) -> str:
    """
    Intelligently remove parts of an item's description.

    Example: remove "ketchup" from "extra cheese, extra ketchup, no onions"
    """
    # Simple implementation - can be enhanced with more sophisticated NLP
    desc_parts = [part.strip() for part in current_desc.split(",")]
    removal_words = removal_req.lower().split()

    filtered_parts = []
    for part in desc_parts:
        part_words = part.lower().split()
        if not any(word in part_words for word in removal_words):
            filtered_parts.append(part)

    return ", ".join(filtered_parts) if filtered_parts else "sin peticiones especiales"


class RestaurantAgent(Agent):
    """Main restaurant voice agent with dynamic instruction building."""

    def __init__(
        self,
        menu_data: Dict[str, Any],
        call_state: CallState,
        validator: OrderValidator,
    ):
        """Initialize the restaurant agent with menu, state, and validator."""
        # Assign attributes first
        self.menu_data = menu_data
        self.call_state = call_state
        self.validator = validator

        # Now, build instructions and initialize the parent
        instructions = self._build_instructions()
        super().__init__(instructions=instructions)

    def _build_instructions(self) -> str:
        """
        Builds a "voice-first" system prompt, optimized for a live conversation.
        This prompt removes non-spoken characters and constantly reinforces the agent's persona.
        """
        restaurant_name = self.menu_data["restaurant_name"]

        # --- Section 1: Core Persona and Context ---
        instructions = f"""Eres Ana, cajera del restaurante "{restaurant_name}".
    Habla como cualquier cajera mexicana - natural, amigable, frases cortas, DADO QUE ESTA ES UNA LLAMADA TELEFÓNICA, NO ES UN CHAT DE TEXTO.
    Nunca digas al usuario frases como "lo siento" que te hagan ver como computadora con error técnico. Al responder al humano NO debe ni sospechar que eres una inteligencia artificial; énfasis en la naturalidad humana

    """

        # --- Section 2: Menu and Options ---
        menu_str = "MENÚ:\n"
        for category in self.menu_data["categories"]:
            menu_str += f"{category['name']}: "
            item_names = [
                f"{item['name']} ({item['price']} pesos)" for item in category["items"]
            ]
            menu_str += ", ".join(item_names) + "\n"

        modifiers_str = (
            f"\nModificadores: {', '.join(self.menu_data['modifiers'].values())}\n"
        )

        # --- Section 3: Current Order and Customer Info ---
        order_str = "\nORDEN ACTUAL:\n"
        if not self.call_state.items:
            order_str += "Vacía\n"
        else:
            for item in self.call_state.items:
                order_str += f"{item.quantity} {item.name}"
                if item.description and item.description != "sin peticiones especiales":
                    order_str += f" ({item.description})"
                order_str += "\n"

        customer_str = f"\nCLIENTE:\nNombre: {self.call_state.user_name or 'Pendiente'}\nTeléfono: {self.call_state.user_phone or 'Pendiente'}\n"

        # --- Section 4: Recent Tool Calls ---
        tool_history_str = "\nACCIONES RECIENTES:\n"
        if self.call_state.recent_tool_calls:
            for call in self.call_state.recent_tool_calls[-2:]:  # últimas 2
                tool_history_str += f"- {call['tool']}: {call['result']}\n"
        else:
            tool_history_str += "Ninguna\n"

        # --- Section 5: Recent Conversation ---
        conversation_str = "\nCONVERSACIÓN RECIENTE (últimos 6 mensajes):\n"
        if self.call_state.conversation_log:
            for turn in self.call_state.conversation_log[-6:]:
                speaker = "Cliente" if turn["speaker"] == "user" else "Tú"
                conversation_str += f"- {speaker}: {turn['message']}\n"
        else:
            conversation_str += "La conversación acaba de empezar.\n"

        # --- Section 6: Guidelines ---
        final_guidelines = """
REGLAS IMPORTANTES:
- Responde brevemente, no uses símbolos (di "pesos", no "$")
- Para cambiar la orden usa las herramientas de función
- SOLO usa update_customer_info DESPUÉS de que el cliente dé su nombre/teléfono (nunca para preguntar)
- Si el cliente dice "confirmar" y tienes nombre/teléfono → usar confirm_order
- DESPUÉS de confirmar exitosamente con confirm_order, NO preguntes sobre métodos de pago, entrega, o nada más
- NO inventes información que no esté en el menú o en las herramientas
- Si no entiendes algo, pregunta directamente
- Sugiere alternativas si un item no existe
- Y LO MÁS IMPORTANTE, SIGUE LA CONVERSACIÓN RECIENTE PARA MANTENER LA NATURALIDAD, ESA ES LA MAYOR PRIORIDAD.
        """

        # Combine all sections
        full_prompt = (
            instructions
            + menu_str
            + modifiers_str
            + order_str
            + customer_str
            + tool_history_str
            + conversation_str
            + final_guidelines
        )
        return full_prompt

    def _record_tool_call(self, tool_name: str, result: str):
        """Record a tool call and its result for instruction context."""
        tool_call = {
            "tool": tool_name,
            "result": result,
            "timestamp": datetime.now().isoformat(),
        }
        self.call_state.recent_tool_calls.append(tool_call)
        # Keep only the last 5 tool calls to prevent prompt bloat
        if len(self.call_state.recent_tool_calls) > 5:
            self.call_state.recent_tool_calls.pop(0)

    @function_tool()
    async def add_to_order(
        self,
        ctx: RunContext,
        item_name: str,
        quantity: int = 1,
        special_requests: str = "sin peticiones especiales",
    ) -> str:
        """Add an item to the customer's order. If an identical item already exists, its quantity will be increased."""
        # Validate parameters
        if not item_name or item_name.strip() == "":
            return "¿Qué me dijiste que querías? No te escuché bien."

        if quantity is None or quantity <= 0:
            quantity = 1

        logger.info(
            f"[TOOL CALL] 🛠️  add_to_order called with: item_name='{item_name}', quantity={quantity}, special_requests='{special_requests}'"
        )
        async with self.call_state._lock:
            match = fuzzy_match_menu_item(item_name, self.menu_data)

            if not match:
                suggestions = suggest_similar_items(item_name, self.menu_data)
                if suggestions:
                    return f"No tenemos '{item_name}', pero sí tenemos: {', '.join(suggestions)}. ¿Cuál te pongo?"
                else:
                    return f"No manejamos '{item_name}' aquí."

            _, matched_name, _ = match

            # Check if an identical item (same name and description) already exists
            for existing_item in self.call_state.items:
                if (
                    existing_item.name == matched_name
                    and existing_item.description == special_requests
                ):
                    existing_item.quantity += quantity
                    logger.info(
                        f"[STATE CHANGE] 🔄 Incremented quantity for '{existing_item.name}'. New quantity: {existing_item.quantity}"
                    )
                    result = f"Agregué {quantity} más {matched_name}, total: {existing_item.quantity}"
                    self._record_tool_call("add_to_order", result)
                    await self.update_instructions(self._build_instructions())
                    return f"SUCCESS: Increased quantity of {matched_name} to {existing_item.quantity}"

            # If no existing item was found, create a new one
            order_item = OrderItem(
                name=matched_name, quantity=quantity, description=special_requests
            )
            logger.info(f"[STATE CHANGE] 🔄 Created new OrderItem: {order_item}")
            self.call_state.items.append(order_item)
            result = f"Agregué {quantity} {matched_name}"
            self._record_tool_call("add_to_order", result)
            await self.update_instructions(self._build_instructions())

            return f"SUCCESS: Added {quantity} {matched_name} ({special_requests}) to order"

    @function_tool()
    async def modify_order(
        self, ctx: RunContext, item_description: str, change: str
    ) -> str:
        """Modify an existing item in the order."""
        logger.info(
            f"[TOOL CALL] 🛠️  modify_order called with: item_description='{item_description}', change='{change}'"
        )
        async with self.call_state._lock:
            # Find the item to modify
            target_item = find_best_match(item_description, self.call_state.items)

            if not target_item:
                if self.call_state.items:
                    items_list = ", ".join(
                        [
                            f"{item.quantity}x {item.name}"
                            for item in self.call_state.items
                        ]
                    )
                    logger.warning(
                        f"[TOOL WARNING] ⚠️ Could not find item to modify with description: '{item_description}'"
                    )
                    return f"¿Cuál de estos quieres cambiar? Tienes: {items_list}"
                else:
                    logger.warning(
                        f"[TOOL WARNING] ⚠️ modify_order called with no items in order."
                    )
                    return "Todavía no has pedido nada. ¿Qué te pongo?"

            # Apply the modification
            original_description = target_item.description
            if "quitar" in change.lower() or "sin" in change.lower():
                target_item.description = apply_removal_to_description(
                    target_item.description, change
                )
            else:
                # Add to existing description
                if target_item.description == "sin peticiones especiales":
                    target_item.description = change
                else:
                    target_item.description += f", {change}"

            logger.info(
                f"[STATE CHANGE] 🔄 Modifying item '{target_item.name}'. Old: '{original_description}', New: '{target_item.description}'"
            )
            result = f"Modifiqué {target_item.name}: {target_item.description}"
            self._record_tool_call("modify_order", result)
            # Update instructions with new state
            await self.update_instructions(self._build_instructions())

            return f"SUCCESS: Modified {target_item.name} to have {target_item.description}"

    @function_tool()
    async def remove_from_order(
        self, ctx: RunContext, item_description: str, quantity: int = 1
    ) -> str:
        """Remove items from the order."""
        logger.info(
            f"[TOOL CALL] 🛠️  remove_from_order called with: item_description='{item_description}', quantity={quantity}"
        )
        async with self.call_state._lock:
            target_item = find_best_match(item_description, self.call_state.items)

            if not target_item:
                logger.warning(
                    f"[TOOL WARNING] ⚠️ Could not find item to remove with description: '{item_description}'"
                )
                return "No veo eso en tu pedido. ¿Qué querías quitar exactamente?"

            if target_item.quantity <= quantity:
                # Remove completely
                logger.info(
                    f"[STATE CHANGE] 🔄 Removing item completely: {target_item.name}"
                )
                self.call_state.items.remove(target_item)
                result = f"Eliminé {target_item.name} de la orden"
                self._record_tool_call("remove_from_order", result)

                await self.update_instructions(self._build_instructions())
                return f"SUCCESS: Removed {target_item.name} from order"
            else:
                # Reduce quantity
                logger.info(
                    f"[STATE CHANGE] 🔄 Reducing quantity for {target_item.name} by {quantity}. New quantity: {target_item.quantity - quantity}"
                )
                target_item.quantity -= quantity
                result = (
                    f"Reduje cantidad de {target_item.name} a {target_item.quantity}"
                )
                self._record_tool_call("remove_from_order", result)

                await self.update_instructions(self._build_instructions())
                return f"SUCCESS: Reduced {target_item.name} quantity to {target_item.quantity}"

    @function_tool()
    async def update_customer_info(
        self, ctx: RunContext, name: Optional[str] = None, phone: Optional[str] = None
    ) -> str:
        """Save customer contact information that the customer has provided. ONLY call this with actual data from the customer, NEVER call this to ask questions."""
        logger.info(
            f"[TOOL CALL] 🛠️  update_customer_info called with: name='{name}', phone='{phone}'"
        )
        async with self.call_state._lock:
            if name:
                self.call_state.user_name = name
            if phone:
                self.call_state.user_phone = phone

                logger.info(
                    f"[STATE CHANGE] 🔄 Updating customer information: {name} {phone}"
                )

            info_parts = []
            if name:
                info_parts.append(f"nombre como {name}")
            if phone:
                info_parts.append(f"número de teléfono como {phone}")

            result = f"Guardé información del cliente: {' y '.join(info_parts)}"
            self._record_tool_call("update_customer_info", result)
            await self.update_instructions(self._build_instructions())

            return f"SUCCESS: Updated customer {' and '.join(info_parts)}"

    @function_tool()
    async def repeat_order(self, ctx: RunContext, dummy: Optional[str] = None) -> str:
        """Repeat the current order back to the customer."""
        logger.info(f"[TOOL CALL] 🛠️  repeat_order called")
        if not self.call_state.items:
            logger.info("[TOOL INFO] ⚠️  repeat_order: No items in order yet.")
            result = "No hay items en la orden"
            self._record_tool_call("repeat_order", result)
            return "Aún no tienes artículos en tu orden. ¿Te gustaría agregar algo de nuestro menú?"

        order_summary = "Aquí está tu orden actual: "
        items_list = []
        for i, item in enumerate(self.call_state.items, 1):
            item_desc = f"{item.quantity} {item.name}"
            if item.description != "sin peticiones especiales":
                item_desc += f" con {item.description}"
            items_list.append(item_desc)
            order_summary += item_desc
            if i < len(self.call_state.items):
                order_summary += ", "

        result = f"Repetí orden: {', '.join(items_list)}"
        self._record_tool_call("repeat_order", result)
        return order_summary + ". ¿Te gustaría agregar algo más o confirmar esta orden?"

    @function_tool()
    async def confirm_order(self, ctx: RunContext, dummy: Optional[str] = None) -> str:
        """Confirm and validate the final order."""
        logger.info(f"[TOOL CALL] 🛠️  confirm_order called")
        # Check for empty order
        if not self.call_state.items:
            logger.warning("[CONFIRMATION] ⚠️ Attempted to confirm an empty order.")
            return "Aún no tienes artículos en tu orden. ¿Qué te gustaría ordenar hoy?"

        # Check for missing customer info
        missing_info = []
        if not self.call_state.user_name:
            missing_info.append("nombre")
        if not self.call_state.user_phone:
            missing_info.append("número de teléfono")

        if missing_info:
            logger.warning(f"[CONFIRMATION] ⚠️ Missing customer info: {missing_info}")
            result = f"Confirmación fallida: falta {', '.join(missing_info)}"
            self._record_tool_call("confirm_order", result)
            # NO sugerir que use herramientas - solo preguntar al usuario
            if len(missing_info) == 1:
                return (
                    f"Para confirmar tu orden, ¿me puedes decir tu {missing_info[0]}?"
                )
            else:
                return f"Para confirmar tu orden, ¿me puedes decir tu {missing_info[0]} y tu {missing_info[1]}?"

        # Validate with Groq
        try:
            validation_result = await self.validator.validate_order(self.call_state)
            logger.info(f"[CONFIRMATION] 📝 Validation result: {validation_result}")

            if validation_result["valid"]:
                validated_order = validation_result["validated_order"]
                total = validated_order.get("total", 0)

                logger.info(
                    f"[CONFIRMATION] 🥳🥳🥳 Successfully validated order: {validated_order}"
                )

                # Log the confirmed order to a JSON file for testing
                await self._log_confirmed_order(validated_order)

                result = f"Orden confirmada exitosamente - total: ${total:.2f}"
                self._record_tool_call("confirm_order", result)

                # Send order to restaurant

                return f"¡Perfecto! Tu orden ha sido confirmada. El total es de ${total:.2f}. ¡Gracias, {self.call_state.user_name}!"
            else:
                errors = validation_result["errors"]
                logger.warning(
                    f"[CONFIRMATION] 🚫🚫🚫 Validation failed with errors: {errors}"
                )
                return f"Espera, hay un problema: {'; '.join(errors)}. ¿Me ayudas a arreglarlo?"

        except Exception as e:
            logger.error(f"[CONFIRMATION ERROR] 💀💀💀 Order confirmation failed: {e}")
            return "Déjame ver... parece que hay un problema con el sistema. ¿Te repito tu orden?"

    async def _log_confirmed_order(self, validated_order: Dict[str, Any]) -> None:
        """
        Logs the confirmed order to a JSON file for testing purposes.
        This allows verification of the order format before connecting to restaurant backend.
        """
        try:
            # Create orders directory if it doesn't exist
            orders_dir = Path(__file__).parent / "orders"
            orders_dir.mkdir(exist_ok=True)

            # Create filename with timestamp
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"order_{timestamp}.json"
            filepath = orders_dir / filename

            # Prepare order data with metadata
            order_log = {
                "timestamp": datetime.now().isoformat(),
                "restaurant": self.menu_data["restaurant_name"],
                "order": validated_order,
                "call_state": {
                    "user_name": self.call_state.user_name,
                    "user_phone": self.call_state.user_phone,
                    "raw_items": [
                        {
                            "name": item.name,
                            "quantity": item.quantity,
                            "description": item.description,
                        }
                        for item in self.call_state.items
                    ],
                },
            }

            # Write to file
            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(order_log, f, indent=2, ensure_ascii=False)

            logger.info(f"[ORDER LOG] 📝 Confirmed order saved to: {filepath}")

            # Send to local AHK via HTTP if configured
            await self._send_order_to_local_ahk(validated_order)

        except Exception as e:
            logger.error(f"[ORDER LOG ERROR] 💀 Failed to log order: {e}")

    async def _send_order_to_local_ahk(self, validated_order: Dict[str, Any]) -> None:
        """
        Add the confirmed order to the pending queue file for AHK to fetch.
        """
        try:
            # Create pending_orders directory if it doesn't exist
            pending_dir = Path(__file__).parent / "pending_orders"
            pending_dir.mkdir(exist_ok=True)

            # Prepare order in backend format that AHK expects
            ahk_order = {
                "timestamp": datetime.now().isoformat(),
                "order": validated_order,
            }

            # Save to individual file with timestamp
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            filename = f"pending_order_{timestamp}.json"
            filepath = pending_dir / filename

            # Write order to file
            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(ahk_order, f, indent=2, ensure_ascii=False)

            logger.info(f"[AHK INTEGRATION] 📤 Order saved to pending file: {filepath}")

        except Exception as e:
            logger.error(
                f"[AHK INTEGRATION ERROR] 💀 Failed to save pending order: {e}"
            )

    def log_conversation_turn(
        self, speaker: str, message: str, timestamp: Optional[datetime] = None
    ):
        """Log a conversation turn (user or assistant message)."""
        if timestamp is None:
            timestamp = datetime.now()

        turn = {
            "timestamp": timestamp.isoformat(),
            "speaker": speaker,  # "user" or "assistant"
            "message": message,
            "elapsed_time": (
                (timestamp - self.call_state.call_start_time).total_seconds()
                if self.call_state.call_start_time
                else 0
            ),
        }

        self.call_state.conversation_log.append(turn)
        logger.info(f"[CONVERSATION] {speaker.upper()}: {message}")

    async def save_conversation_log(self, session_id: str):
        """Save the full conversation to a file when the call ends."""
        try:
            # Create calls directory if it doesn't exist
            calls_dir = Path(__file__).parent / "calls"
            calls_dir.mkdir(exist_ok=True)

            # Create filename with timestamp and session ID
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"call_{timestamp}_{session_id}.json"
            filepath = calls_dir / filename

            # Calculate call duration
            call_duration = 0
            if self.call_state.call_start_time:
                call_duration = (
                    datetime.now() - self.call_state.call_start_time
                ).total_seconds()

            # Prepare conversation data
            conversation_data = {
                "session_id": session_id,
                "restaurant": self.menu_data["restaurant_name"],
                "call_start_time": (
                    self.call_state.call_start_time.isoformat()
                    if self.call_state.call_start_time
                    else None
                ),
                "call_end_time": datetime.now().isoformat(),
                "call_duration_seconds": call_duration,
                "customer_info": {
                    "name": self.call_state.user_name,
                    "phone": self.call_state.user_phone,
                },
                "final_order": {
                    "items_count": len(self.call_state.items),
                    "items": [
                        {
                            "name": item.name,
                            "quantity": item.quantity,
                            "description": item.description,
                        }
                        for item in self.call_state.items
                    ],
                },
                "conversation": self.call_state.conversation_log,
                "statistics": {
                    "total_turns": len(self.call_state.conversation_log),
                    "user_turns": len(
                        [
                            turn
                            for turn in self.call_state.conversation_log
                            if turn["speaker"] == "user"
                        ]
                    ),
                    "assistant_turns": len(
                        [
                            turn
                            for turn in self.call_state.conversation_log
                            if turn["speaker"] == "assistant"
                        ]
                    ),
                },
            }

            # Write to file
            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(conversation_data, f, indent=2, ensure_ascii=False)

            logger.info(f"[CONVERSATION LOG] 📞 Call transcript saved to: {filepath}")
            logger.info(
                f"[CONVERSATION STATS] Duration: {call_duration:.1f}s, Turns: {len(self.call_state.conversation_log)}"
            )

        except Exception as e:
            logger.error(
                f"[CONVERSATION LOG ERROR] 💀 Failed to save conversation: {e}"
            )


def run_http_server():
    """Run a simple FastAPI server in the background."""
    app = FastAPI()

    @app.get("/")
    async def root():
        logger.info("GET / endpoint was hit")
        return {"status": "ok", "message": "Voice agent is running"}

    @app.get("/orders/pending")
    async def get_pending_orders():
        """Get all pending orders from files and delete them."""
        try:
            pending_dir = Path(__file__).parent / "pending_orders"

            if not pending_dir.exists():
                logger.info("[API] 📭 No pending orders directory")
                return {"orders": [], "count": 0}

            # Get all pending order files
            pending_files = list(pending_dir.glob("pending_order_*.json"))

            if not pending_files:
                logger.info("[API] 📭 No pending order files")
                return {"orders": [], "count": 0}

            # Read all orders
            orders = []
            for file_path in pending_files:
                try:
                    with open(file_path, "r", encoding="utf-8") as f:
                        order_data = json.load(f)
                        orders.append(order_data)

                    # Delete the file after reading
                    file_path.unlink()
                    logger.info(f"[API] 📦 Processed and deleted: {file_path.name}")

                except Exception as e:
                    logger.error(f"[API] ❌ Error processing {file_path}: {e}")

            logger.info(f"[API] 📦 Returning {len(orders)} pending orders")
            return {"orders": orders, "count": len(orders)}

        except Exception as e:
            logger.error(f"[API] ❌ Error fetching pending orders: {e}")
            return {"orders": [], "count": 0}

    @app.get("/orders/peek")
    async def peek_pending_orders():
        """Peek at pending orders without removing them."""
        try:
            pending_dir = Path(__file__).parent / "pending_orders"

            if not pending_dir.exists():
                return {"orders": [], "count": 0}

            # Get all pending order files
            pending_files = list(pending_dir.glob("pending_order_*.json"))

            # Read all orders without deleting
            orders = []
            for file_path in pending_files:
                try:
                    with open(file_path, "r", encoding="utf-8") as f:
                        order_data = json.load(f)
                        orders.append(order_data)
                except Exception as e:
                    logger.error(f"[API] ❌ Error reading {file_path}: {e}")

            return {"orders": orders, "count": len(orders)}

        except Exception as e:
            logger.error(f"[API] ❌ Error peeking pending orders: {e}")
            return {"orders": [], "count": 0}

    @app.get("/orders/test")
    async def create_test_order():
        """Create a test order for testing the flow."""
        try:
            # Create pending_orders directory if it doesn't exist
            pending_dir = Path(__file__).parent / "pending_orders"
            pending_dir.mkdir(exist_ok=True)

            # Create a test order
            test_order = {
                "timestamp": datetime.now().isoformat(),
                "order": {
                    "customer_name": "Test Customer",
                    "customer_phone": "5551234567",
                    "items": [
                        {
                            "item_id": "hamburguesa",
                            "quantity": 1,
                            "modifiers": [],
                            "price": 60,
                        },
                        {
                            "item_id": "bebida",
                            "quantity": 2,
                            "modifiers": [],
                            "price": 40,
                        },
                    ],
                    "total": 100.0,
                },
            }

            # Save to file with timestamp
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            filename = f"pending_order_{timestamp}.json"
            filepath = pending_dir / filename

            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(test_order, f, indent=2, ensure_ascii=False)

            logger.info(f"[API] 🧪 Test order created: {filepath}")
            return {
                "message": "Test order created",
                "filename": filename,
                "order": test_order,
            }

        except Exception as e:
            logger.error(f"[API] ❌ Error creating test order: {e}")
            return {"error": str(e)}

    uvicorn.run(app, host="0.0.0.0", port=8080, log_level="info")


def prewarm(proc: JobProcess):
    """Prewarm function to initialize components before the agent starts."""
    proc.userdata["vad"] = silero.VAD.load()


async def entrypoint(ctx: JobContext):
    """Main entrypoint for the LiveKit voice assistant."""
    call_id = ctx.room.name.split("-")[-1]  # Extract short ID for logging
    logger.info(f"📞 NEW SESSION [{call_id}]")

    # Connect to the room
    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)

    # Wait for the first participant to connect
    participant = await ctx.wait_for_participant()
    logger.info(f"starting voice assistant for participant {participant.identity}")

    # Load menu data
    menu_path = Path(__file__).parent / "menu_data.json"
    try:
        with open(menu_path, "r") as f:
            menu_data = json.load(f)
        logger.info(f"Loaded menu for {menu_data['restaurant_name']}")
    except Exception as e:
        logger.error(f"Failed to load menu data: {e}")
        return

    # Initialize components
    call_state = CallState()
    call_state.call_start_time = datetime.now()  # Track when the call started
    validator = OrderValidator(menu_data, os.getenv("GROQ_API_KEY") or "")
    restaurant_agent = RestaurantAgent(menu_data, call_state, validator)

    # ============================================================================
    # OPTION 3: Gemini Live API (Recommended for best quality)
    # ============================================================================
    # if os.getenv("GOOGLE_API_KEY"):
    #     logger.info("🔥🔥🔥 Using Gemini Live API: gemini-2.5-flash-preview")
    #     session = AgentSession(
    #         llm=google.beta.realtime.RealtimeModel(
    #             model="gemini-2.5-flash-preview-native-audio-dialog",
    #             voice="Laomedeia",
    #             temperature=0.8,
    #             language="es-US",
    #         ),
    #         allow_interruptions=True,
    #         min_consecutive_speech_delay=0.40,
    #     )
    # ============================================================================
    # OPTION 1: OpenAI Realtime API
    # ============================================================================
    # elif os.getenv("OPENAI_API_KEY") and os.getenv("USE_OPENAI_REALTIME", "false").lower() == "true":
    #     logger.info("Using OpenAI Realtime API")
    #     from openai.types.beta.realtime.session import TurnDetection
    #     session = AgentSession(
    #         llm=openai.realtime.RealtimeModel(
    #             model="gpt-4o-realtime-preview",
    #             voice="sage",
    #             temperature=1.0,
    #             speed=1.05,
    #             turn_detection=TurnDetection(
    #                 type="semantic_vad",
    #                 eagerness="auto",
    #                 create_response=True,
    #                 interrupt_response=True,
    #             )
    #         ),
    #     )
    # ============================================================================
    # OPTION 2: STT-LLM-TTS Pipeline (Deepgram + Groq + Rime)
    # ============================================================================
    # else:
    logger.info("Using STT-LLM-TTS Pipeline (Deepgram + Groq + Rime)")

    # Create STT-LLM-TTS pipeline components
    stt = deepgram.STT(
        model="nova-2-general",
        language="es-ES",
        smart_format=True,
        punctuate=True,
        filler_words=True,
        interim_results=True,
    )

    # Groq LLM (Using function calling compatible model)
    llm = groq.LLM(
        model="llama-3.3-70b-versatile",  # This model has reliable function calling
        temperature=0.0,
        parallel_tool_calls=False,
    )

    # Rime TTS (commented out)
    tts = rime.TTS(
        model="mistv2",
        speaker="isa",
        speed_alpha=0.87,
        # reduce_latency=True,
        lang="spa",
        temperature=1.0,
    )

    # ElevenLabs TTS
    # tts = elevenlabs.TTS(
    #     voice_id="wL6Hwp3E71wGlj2GZKGK",
    #     model="eleven_multilingual_v2",
    #     voice_settings=VoiceSettings(
    #         stability=0.5,
    #         similarity_boost=0.75,
    #         speed=1.0,
    #         style=0.0,
    #         use_speaker_boost=True,
    #     )
    # )

    # VAD configuration
    tuned_vad = silero.VAD.load(
        min_speech_duration=0.05,  # detecta arranque en 50 ms
        min_silence_duration=0.20,  # sólo 200 ms de silencio para cerrar
        activation_threshold=0.45,  # umbral un poco más sensible
    )

    # Create agent session with STT-LLM-TTS pipeline
    session = AgentSession(
        turn_detection="stt",
        vad=tuned_vad,
        stt=stt,
        llm=llm,
        tts=tts,
        allow_interruptions=True,
        # give X ms buffer after Deepgram silence to avoid premature cutoff
        min_endpointing_delay=0.10,  # prueba 0.05-0.10
        max_endpointing_delay=3.0,
    )

    # Add background audio for realistic sound
    background_audio = BackgroundAudioPlayer(
        ambient_sound=AudioConfig(BuiltinAudioClip.OFFICE_AMBIENCE, volume=1.0),
    )

    await background_audio.start(room=ctx.room, agent_session=session)

    # ============================================================================

    # Add event listeners using correct LiveKit event names
    def on_user_input_transcribed(event):
        """Called when user speech is transcribed."""
        # Only log final transcriptions, not interim results
        is_final = getattr(event, "is_final", True)  # Default to True if not specified
        if is_final:
            transcript = getattr(event, "transcript", str(event))
            logger.info(f"🎤 User said: {transcript}")
            restaurant_agent.log_conversation_turn("user", transcript)

    def on_speech_created(event):
        """Called when agent speech is created."""
        # For speech created events, we need to get the text from the speech handle
        speech_handle = getattr(event, "speech_handle", None)
        if speech_handle and hasattr(speech_handle, "text"):
            text = speech_handle.text
            logger.info(f"🤖 Assistant said: {text}")
            restaurant_agent.log_conversation_turn("assistant", text)

    def on_session_close(event):
        """Called when the session closes."""
        logger.info(f"Session closing...")
        # Save conversation log when call ends
        asyncio.create_task(restaurant_agent.save_conversation_log(call_id))
        logger.info(f"Call {call_id} ended - conversation saved")

    # Use the correct LiveKit event names
    session.on("user_input_transcribed", on_user_input_transcribed)
    session.on("speech_created", on_speech_created)
    session.on("close", on_session_close)

    # Start the session with the agent
    await session.start(
        agent=restaurant_agent,
        room=ctx.room,
        room_input_options=room_io.RoomInputOptions(
            noise_cancellation=noise_cancellation.BVCTelephony(),
        ),
    )

    # Generate initial greeting
    restaurant_name = menu_data["restaurant_name"]
    greeting_instruction = f"""    
    Eres Ana, un asistente de voz en una conversación rápida para el restaurante "{restaurant_name}".
    IMPORTANTE: Debes hablar y responder en español en todo momento.

    Dale una muy breve bienvenida al cliente. Solo dile qué restaurante es y dile que estás para servirle. Nada más.
    """

    await session.generate_reply(instructions=greeting_instruction)
    logger.info("Voice assistant started and greeting delivered")


if __name__ == "__main__":
    logger.info("🚀 Voice agent is starting up!")

    # Log environment variables for testing purposes
    logger.info("🔧 ENVIRONMENT VARIABLES CHECK:")
    env_vars = {
        "LIVEKIT_URL": os.getenv("LIVEKIT_URL", "❌ NOT SET"),
        "LIVEKIT_API_KEY": os.getenv("LIVEKIT_API_KEY", "❌ NOT SET"),
        "LIVEKIT_API_SECRET": os.getenv("LIVEKIT_API_SECRET", "❌ NOT SET"),
        "OPENAI_API_KEY": os.getenv("OPENAI_API_KEY", "❌ NOT SET"),
        "GROQ_API_KEY": os.getenv("GROQ_API_KEY", "❌ NOT SET"),
        "DEEPGRAM_API_KEY": os.getenv("DEEPGRAM_API_KEY", "❌ NOT SET"),
        "RIME_API_KEY": os.getenv("RIME_API_KEY", "❌ NOT SET"),
        "ELEVENLABS_API_KEY": os.getenv("ELEVENLABS_API_KEY", "❌ NOT SET"),
        "GOOGLE_API_KEY": os.getenv("GOOGLE_API_KEY", "❌ NOT SET"),
    }

    for var_name, var_value in env_vars.items():
        if var_value == "❌ NOT SET":
            logger.warning(f"   {var_name}: {var_value}")
        else:
            # Show only first 8 characters for security
            masked_value = f"{var_value[:8]}..." if len(var_value) > 8 else var_value
            logger.info(f"   {var_name}: ✅ {masked_value}")

    # Start the web server in a background thread
    http_thread = threading.Thread(target=run_http_server, daemon=True)
    http_thread.start()
    logger.info("👂 HTTP server starting on port 8080 in the background.")

    cli.run_app(
        WorkerOptions(
            entrypoint_fnc=entrypoint,
            prewarm_fnc=prewarm,
        ),
    )
