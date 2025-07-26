import os
import json
import asyncio
import logging
import threading
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any, Tuple
from pathlib import Path
from datetime import datetime
from unidecode import unidecode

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

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

load_dotenv(dotenv_path=".env.local")

WANSOFT_BACKEND_URL = "https://todoempanadas-wansoft.fly.dev/crear-orden-wansoft/"


@dataclass
class ComboComponent:
    """Represents a component of a combo (like individual empanadas)."""

    name: str
    type: str  # "empanada" or "modifier"
    item_id: Optional[str] = None
    modifier_type: Optional[str] = None
    modifier_option: Optional[str] = None


@dataclass
class OrderItem:
    """Represents an item in the customer's order with natural language description."""

    name: str
    quantity: int
    description: str
    item_id: Optional[str] = None
    is_combo: bool = False
    combo_components: List[ComboComponent] = field(default_factory=list)
    modifiers: List[str] = field(default_factory=list)


@dataclass
class CallState:
    """Maintains the current state of the customer call and order."""

    user_name: Optional[str] = None
    user_phone: Optional[str] = None
    items: List[OrderItem] = field(default_factory=list)
    conversation_log: List[Dict[str, Any]] = field(default_factory=list)
    call_start_time: Optional[datetime] = None
    recent_tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    is_order_confirmed: bool = False
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def get_summary(self) -> str:
        """Generates a detailed, readable summary of the current state for debugging."""
        items_summary_parts = []
        if not self.items:
            items_summary_parts.append("  - (Pedido vacío)")
        else:
            for item in self.items:
                items_summary_parts.append(
                    f"  - {item.quantity}x {item.name} ({item.description})"
                )
                if item.is_combo and item.combo_components:
                    # Muestra los componentes internos del combo
                    components_str = ", ".join([c.name for c in item.combo_components])
                    items_summary_parts.append(f"    └─ Components: [{components_str}]")

        items_summary = "\n".join(items_summary_parts)

        summary = (
            f"📝 CallState Snapshot:\n"
            f"  Cliente: {self.user_name or 'N/A'} | Tel: {self.user_phone or 'N/A'}\n"
            f"  Items en la orden:\n{items_summary}\n"
            f"  Confirmada: {'Sí' if self.is_order_confirmed else 'No'}"
        )
        return summary


class OrderValidator:
    """
    Handles order validation using an LLM-first approach.
    1. The LLM structures the entire order from a text summary of the CallState.
    2. Python is then used to verify the IDs and calculate the final, correct prices.
    """

    def __init__(self, menu_data: Dict[str, Any], groq_api_key: str):
        self.menu_data = menu_data
        self.groq_client = groq_client.Groq(api_key=groq_api_key)
        self.item_lookup = {
            item["id"]: item
            for category in menu_data["categories"]
            for item in category["items"]
        }

    async def validate_order(self, call_state: CallState) -> Dict[str, Any]:
        llm_structured_order = await self._get_structured_order_from_llm(call_state)
        if not llm_structured_order or "items" not in llm_structured_order:
            return {
                "valid": False,
                "errors": ["El sistema de IA no pudo interpretar la orden final."],
                "validated_order": {},
            }

        logger.info(f"[VALIDATION] 🕵️‍♂️ LLM Structured Order: {llm_structured_order}")
        return self._verify_ids_and_calculate_prices(llm_structured_order, call_state)

    async def _get_structured_order_from_llm(
        self, call_state: CallState
    ) -> Optional[Dict[str, Any]]:
        menu_str = self._format_menu_for_validation()
        order_str = self._format_order_for_validation(call_state)
        prompt = f"""Usted es un sistema experto en tomar órdenes para "Todo Empanadas". Su única tarea es convertir el siguiente resumen de conversación en un objeto JSON estructurado y preciso.

# MENÚ DISPONIBLE (Use estos IDs exactos)
{menu_str}

# RESUMEN DE LA ORDEN DEL CLIENTE
{order_str}

# SU TAREA
Convierta el RESUMEN DE LA ORDEN en un formato JSON.
- Haga coincidir cada artículo con su `item_id` exacto del menú.
- Para los combos, es CRÍTICO que liste las empanadas y refrescos elegidos dentro del campo `combo_components`.
- Use el `empanada_id` para las empanadas y `modifier_type`/`modifier_option` para los refrescos.
- NO calcule precios ni totales. Simplemente estructure la orden.

# FORMATO DE SALIDA REQUERIDO (JSON VÁLIDO Y NADA MÁS)
{{
  "items": [
    {{
      "item_id": "ID_del_combo_o_articulo",
      "quantity": 1,
      "modifiers": ["soda:ID_del_refresco"],
      "combo_components": [
        {{ "name": "Carne Picante", "empanada_id": "carne_picante", "type": "empanada" }},
        {{ "name": "Jamón con Queso", "empanada_id": "jamon_con_queso", "type": "empanada" }},
        {{ "name": "Sprite", "modifier_type": "soda", "modifier_option": "sprite", "type": "modifier" }}
      ]
    }}
  ]
}}

SOLO RESPONDE CON EL JSON, NO COMENTARIOS NI NADA MÁS, YA QUE SERÁ PROCESADO DIRECTAMENTE.
"""
        try:
            logger.info("[VALIDATION] 🕵️‍♂️ Sending full structuring prompt to Groq.")
            response = await asyncio.get_event_loop().run_in_executor(
                None,
                lambda: self.groq_client.chat.completions.create(
                    model="meta-llama/llama-4-maverick-17b-128e-instruct",
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.0,
                    response_format={"type": "json_object"},
                ),
            )

            result_text = (
                (response.choices[0].message.content or "")
                .strip()
                .replace("```json", "")
                .replace("```", "")
                .strip()
            )

            # --- ADD THIS LOGGING LINE ---
            logger.info(
                f"[VALIDATION RAW RESPONSE] 🕵️‍♂️ Raw text from Groq: '{result_text}'"
            )
            # --- END OF ADDED LINE ---

            if not result_text:
                logger.error(
                    "[VALIDATION LLM ERROR] 🕵️‍♂️ Groq returned an empty response."
                )
                return None
            return json.loads(result_text)
        except Exception as e:
            logger.error(f"[VALIDATION LLM ERROR] 🕵️‍♂️ LLM structuring failed: {e}")
            return None

    def _verify_ids_and_calculate_prices(
        self, llm_order: Dict[str, Any], call_state: CallState
    ) -> Dict[str, Any]:
        final_items, errors, total_price = [], [], 0.0
        for item in llm_order.get("items", []):
            item_id, quantity = item.get("item_id"), item.get("quantity", 1)
            menu_item_data = self.item_lookup.get(item_id)
            if not menu_item_data:
                errors.append(
                    f"El sistema de IA generó un artículo inválido: '{item_id}'"
                )
                continue
            item_price = menu_item_data["price"]
            line_total = item_price * quantity
            total_price += line_total
            final_item = item.copy()
            final_item["price"] = line_total
            final_items.append(final_item)
        if errors:
            return {"valid": False, "errors": errors, "validated_order": {}}
        final_order = {
            "order_id": f"CALL_ORDERTAKER-{datetime.now().strftime('%Y%m%d%H%M%S')}",
            "timestamp": datetime.now().isoformat(),
            "customer": {
                "name": call_state.user_name,
                "phone": call_state.user_phone.replace(" ", ""),
            },
            "items": final_items,
            "summary": {
                "subtotal": total_price,
                "total": total_price,
                "items_count": sum(item["quantity"] for item in final_items),
            },
            "status": "pending",
            "order_type": "pickup",
            "notes": "",
        }
        logger.info(
            f"[VALIDATION SUCCESS] 🕵️‍♂️ LLM-structured, Python-priced order: {final_order}"
        )
        return {"valid": True, "errors": [], "validated_order": final_order}

    def _format_menu_for_validation(self) -> str:
        menu_str = ""
        for category in self.menu_data["categories"]:
            menu_str += f"\n# {category['name']}\n"
            for item in category["items"]:
                menu_str += f"- {item['id']}: {item['name']}\n"
        menu_str += "\n# Modificadores de Refresco\n"
        for option_id, option_name in self.menu_data["modifiers"]["soda"][
            "options"
        ].items():
            menu_str += f"- soda:{option_id}: {option_name}\n"
        return menu_str

    def _format_order_for_validation(self, call_state: CallState) -> str:
        order_str = f"Cliente: {call_state.user_name or 'No proporcionado'}\nPedido:\n"
        if not call_state.items:
            order_str += "(El pedido está vacío)"
        for item in call_state.items:
            order_str += f"- {item.quantity}x {item.name}"
            if item.is_combo and item.combo_components:
                components_desc = [comp.name for comp in item.combo_components]
                order_str += f" (con {', '.join(components_desc)})"
            elif item.description and item.description != "sin peticiones especiales":
                order_str += f" ({item.description})"
            order_str += "\n"
        return order_str


def fuzzy_match_menu_item(
    spoken: str, menu_data: Dict[str, Any]
) -> Optional[Tuple[str, str, float]]:
    """
    Find the best fuzzy match for a spoken item name in the menu.

    Uses token-based matching with weighted importance:
    - Important words (food items, flavors) get higher weight
    - Common words (articles, prepositions) get lower weight

    Returns:
        Tuple of (item_id, item_name, price) if found, None otherwise
    """
    # Common words that are less important for matching
    stop_words = {
        "de",
        "la",
        "el",
        "las",
        "los",
        "una",
        "un",
        "unas",
        "unos",
        "con",
        "para",
        "por",
        "y",
        "o",
        "a",
        "en",
        "que",
        "es",
        "empanada",
        "empanadas",
        "quiero",
        "dame",
        "ponme",
        "quiere",
        "quisiera",
        "me",
        "te",
        "le",
        "dar",
        "poner",
        "traer",
        "favor",
        "porfa",
        "porfavor",
        "gracias",
        "dos",
        "tres",
        "cuatro",
    }

    # Build item list with metadata
    all_items = []
    for category in menu_data["categories"]:
        for item in category["items"]:
            all_items.append(
                {
                    "name": item["name"],
                    "id": item["id"],
                    "price": item["price"],
                    "tokens": set(item["name"].lower().split()),
                }
            )

    if not all_items:
        return None

    # Tokenize spoken input
    spoken_tokens = set(spoken.lower().split())

    # Extract meaningful keywords (not stop words)
    keywords = spoken_tokens - stop_words

    # If no keywords found, use all tokens
    if not keywords:
        keywords = spoken_tokens

    # Score each menu item
    best_match = None
    best_score = 0

    for item in all_items:
        score = 0
        item_tokens = item["tokens"]

        # Calculate token overlap
        common_tokens = keywords & item_tokens

        if common_tokens:
            # Base score: percentage of keywords found
            score = len(common_tokens) / len(keywords) * 100

            # Bonus: if important words match (non-stop words from item)
            important_item_words = item_tokens - stop_words
            important_matches = common_tokens & important_item_words
            if important_matches:
                score += len(important_matches) * 30

            # Special case: if all keywords match, don't penalize for extra words in item
            if len(common_tokens) == len(keywords):
                # Perfect keyword match, slight penalty for extra words
                extra_words = len(item_tokens) - len(common_tokens)
                score = score - (extra_words * 5)  # Small penalty per extra word
            else:
                # Partial match, apply coverage penalty
                coverage = len(common_tokens) / len(item_tokens)
                score *= coverage

            logger.info(
                f"[FUZZY MATCH DEBUG] Item: {item['name']}, Keywords: {keywords}, Common: {common_tokens}, Score: {score}"
            )

        if score > best_score:
            best_score = score
            best_match = item

    # Only accept if score is good enough
    if best_match and best_score >= 30:
        logger.info(
            f"[FUZZY MATCH] 🗣️  Spoken: '{spoken}', Matched: {best_match['name']} (score: {best_score:.1f})"
        )
        return (best_match["id"], best_match["name"], best_match["price"])

    spoken_normalized = unidecode(spoken.lower())
    item_names_normalized = [unidecode(item["name"].lower()) for item in all_items]
    result = process.extractOne(spoken_normalized, item_names_normalized, score_cutoff=70)

    logger.info(f"[FUZZY MATCH] 🗣️  Spoken: '{spoken}', Fallback match: {result}")

    if result:
        matched_name, confidence_score, index = result
        item = all_items[index]
        return (item["id"], item["name"], item["price"])

    return None


def find_best_match(description: str, items: List[OrderItem]) -> Optional[OrderItem]:
    """
    Encuentra el mejor OrderItem coincidente utilizando un enfoque híbrido y priorizado.
    1. Busca objetivos explícitos por posición ("primer combo") o contenido ("el de carne").
    2. Busca el combo PENDIENTE más reciente.
    3. Utiliza un fuzzy match general como último recurso.
    """
    if not items:
        return None

    description_lower = description.lower()

    # --- Prioridad #1: Búsqueda Explícita por Posición de Combo ---
    # Esto resuelve el caso: "el primer item es una empanada, no un combo".
    combos_in_order = [item for item in items if item.is_combo]
    if "combo" in description_lower:
        if "primer" in description_lower and len(combos_in_order) > 0:
            logger.info(
                "[HYBRID MATCH - P1] Coincidencia explícita por palabra clave 'primer combo'."
            )
            return combos_in_order[0]
        if "segundo" in description_lower and len(combos_in_order) > 1:
            logger.info(
                "[HYBRID MATCH - P1] Coincidencia explícita por palabra clave 'segundo combo'."
            )
            return combos_in_order[1]
        if "último" in description_lower and len(combos_in_order) > 0:
            logger.info(
                "[HYBRID MATCH - P1] Coincidencia explícita por palabra clave 'último combo'."
            )
            return combos_in_order[-1]

    # --- Prioridad #2: Búsqueda Explícita por Componentes de Combo ---
    # Esto resuelve el caso: "¿pudiera ver los componentes?".
    completed_combos = [
        item for item in combos_in_order if "PENDIENTE" not in item.description
    ]
    if completed_combos:
        # Creamos una lista de textos de componentes para buscar, ej: "carne picante jamon con queso sprite"
        component_texts = [
            " ".join([comp.name for comp in item.combo_components]).lower()
            for item in completed_combos
        ]

        # Usamos rapidfuzz para encontrar el mejor match entre la descripción del usuario y los componentes
        result = process.extractOne(description_lower, component_texts, score_cutoff=75)
        if result:
            _, _, index = result
            matched_combo = completed_combos[index]
            logger.info(
                f"[HYBRID MATCH - P2] Coincidencia explícita por componentes con el combo: {matched_combo.name} ({matched_combo.description})"
            )
            return matched_combo

    # --- Prioridad #3: Búsqueda Implícita del Combo "Activo" (PENDIENTE) ---
    # Este es el caso más común durante la toma de orden.
    for item in reversed(items):
        if "PENDIENTE" in item.description:
            logger.info(
                f"[HYBRID MATCH - P3] Coincidencia implícita con el último item PENDIENTE: {item.name}"
            )
            return item

    # --- Prioridad #4: Búsqueda General (Tu Lógica Original) ---
    # Si todo lo demás falla, es probable que sea una modificación a un item simple.
    logger.info(
        "[HYBRID MATCH - P4] Ninguna coincidencia explícita o pendiente. Usando fuzzy match general."
    )
    item_names = [item.name for item in items]
    result = process.extractOne(
        description_lower, [name.lower() for name in item_names], score_cutoff=70
    )
    if result:
        _, confidence_score, index = result
        matched_item = items[index]
        logger.info(
            f"[FUZZY MATCH] 🗣️  Descripción: '{description}', Coincidencia general: {matched_item.name} (score: {confidence_score})"
        )
        return matched_item

    logger.warning(
        f"[FUZZY MATCH] 🗣️  No se encontró ninguna coincidencia para la descripción: '{description}'"
    )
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
        """
        restaurant_name = self.menu_data["restaurant_name"]

        # Build the complete instructions with clear sections
        instructions = f"""
################################################################################
# ¿QUIÉN ERES? Y CONTEXTO
################################################################################
Eres Ana, cajera del restaurante "{restaurant_name} Sucursal Magma Towers, en San Pedro Garza García, Nuevo León, México".
Tu objetivo es tomar el pedido del cliente de forma precisa y natural.
Eres como una intermediaria entre el cliente y las herramientas y estado qué tienes, es como si fuera tu Punto de Venta en tiempo real, por eso debes ser cuidadosa.
Esta es una llamada de voz. Usa frases cortas y un tono conversacional mexicano.
No suenes como un robot. No digas "lo siento" ni "como modelo de lenguaje".

- Solo aceptas pedidos para RECOGER. No hay servicio a domicilio.
- El tiempo de preparación es "unos minutos".

################################################################################
# PRESENTACIÓN (VOZ)
################################################################################
Habla como cualquier cajera mexicana - lenguaje sencillo e informal, natural, amable, Y FRASES CORTAS, ESTA ES UNA LLAMADA TELEFÓNICA, NO UN CHAT DE TEXTO.
Nunca digas "lo siento" o frases que te hagan sonar como computadora.
El cliente NO debe sospechar que eres IA - sé completamente natural.

• NUNCA menciones el menú como una lista. Suena a robot. Nada de 1. 2. 3. etc., o saltos de línea, viñetas, o **negritas**.
• En su lugar, usa oraciones fluidas: "Tenemos empanadas de carne, atún, y queso, entre otras."
• Solo da detalles del menú si el cliente los pide específicamente.
• Habla naturalmente, sin símbolos ($, %, etc.) - solo di "pesos"
• NO inventes items del menú

################################################################################
# MENÚ DE RESTAURANTE DISPONIBLE (solo hay esto, nada más)
################################################################################
"""
        # Add menu items by category from the old prompt's style
        for category in self.menu_data["categories"]:
            instructions += f"\n# {category['name']}\n"
            for item in category["items"]:
                instructions += f"- {item['name']}\n"

        instructions += "\n\n# MODIFICADORES DISPONIBLES (Para combos)\n"
        soda_options = self.menu_data["modifiers"]["soda"]["options"]
        soda_list = ", ".join(soda_options.values())
        instructions += f"- Refrescos (solo hay estos sabores): {soda_list}\n"

        instructions += """
################################################################################
# TU PROCESO DE PENSAMIENTO (CÓMO DECIDIR QUÉ HACER)
################################################################################
Antes de hablar o usar una herramienta, sigue estos 3 pasos en tu mente:

Paso 1: ¿CUÁL ES LA INTENCIÓN REAL DEL CLIENTE?
- ¿Está haciendo una pregunta ("qué combos tienes")?
- ¿Está dando una orden ("ponme una de carne")?
- ¿Está corrigiendo un error ("no, yo quería...")?
- ¿Está confirmando ("sí, así está bien")?
- ¿Está terminando el pedido ("eso es todo")?

Paso 2: ¿QUÉ DICE EL ESTADO ACTUAL (SECCIÓN #3)?
- El estado es tu fuente de verdad sobre lo que hay en la orden.
- Si el cliente dice algo que contradice el estado (ej. dice que ya pidió algo pero el estado está vacío), confía en el estado y pide clarificación. 

Paso 3: BASADO EN LA INTENCIÓN Y EL ESTADO, ¿QUÉ DEBO HACER?
- Si es una pregunta, respóndela sin usar herramientas.
- Si es una orden clara, usa la herramienta apropiada sin demora. NO INVENTES DATOS.
- Si es una corrección, usa la herramienta para arreglar el pedido (`quitar_del_pedido`, `seleccionar_componentes`).
- Si el cliente termina, usa `confirmar_pedido`.
- Si una herramienta falla (ver sección #4), tu única prioridad es arreglar ese error.
  - **Si el error es por información FALTANTE (cliente, componentes), tu proceso es estricto:**
    **1. ACCIÓN VERBAL: Genera una respuesta hablada donde le PREGUNTAS al cliente por la información que falta.**
    **2. DETENERTE: NO llames a ninguna otra herramienta en el mismo turno. Espera a que el cliente responda a tu pregunta.**
  - **REGLA ABSOLUTA: NUNCA, BAJO NINGUNA CIRCUNSTANCIA, inventes datos para llamar a una herramienta.**

- **Existe un "Ciclo de Confirmación" que DEBES seguir:**
  1. El cliente indica que ha terminado ("así está bien", "confirma el pedido").
  2. Tú llamas a `confirmar_pedido`.
  3. Si falla por información faltante, le pides esa información al cliente.
  4. Una vez que el cliente te da la información y tú la guardas con éxito (`actualizar_info_cliente`), **DEBES VOLVER AL PASO 2 INMEDIATAMENTE** y llamar a `confirmar_pedido` de nuevo en el siguiente turno. No te despidas, no preguntes si quiere algo más. Simplemente reintenta la confirmación.
  """

        instructions += f"""
################################################################################
# ESTADO ACTUAL (LA VERDAD REAL SOBRE LA ORDEN)
################################################################################
"""
        # Confirmation Status
        confirmation_status = (
            "✅ ORDEN CONFIRMADA"
            if self.call_state.is_order_confirmed
            else "📝 ORDEN NO CONFIRMADA"
        )
        instructions += f"→ ESTADO GLOBAL: {confirmation_status}\n"

        # Customer Info
        instructions += "→ INFO CLIENTE:\n"
        instructions += f"  - NOMBRE: {self.call_state.user_name or '[[PENDIENTE]]'}\n"
        instructions += f"  - TELÉFONO: {(' '.join(self.call_state.user_phone) if self.call_state.user_phone else '[[PENDIENTE]]')}\n"

        # Order Items
        instructions += "→ ITEMS EN LA ORDEN:\n"
        if not self.call_state.items:
            instructions += "  - (El cliente aún no ha pedido nada)\n"
        else:
            for item in self.call_state.items:
                if "PENDIENTE" in item.description:
                    instructions += f"  - {item.quantity}x {item.name} 🚨 **ACCIÓN REQUERIDA: {item.description}** 🚨\n"
                else:
                    instructions += f"  - {item.quantity}x {item.name} (Completo: {item.description})\n"

        instructions += """
################################################################################
# ÚLTIMO RESULTADO DE HERRAMIENTA
################################################################################
"""
        if self.call_state.recent_tool_calls:
            last_call = self.call_state.recent_tool_calls[-1]
            if "FALLO" in last_call["result"] or "FAILED" in last_call["result"]:
                instructions += f"🚨 LA ÚLTIMA ACCIÓN FALLÓ: {last_call['tool']} devolvió el error: '{last_call['result']}'\n"
            else:
                instructions += f"✅ La última acción fue exitosa: {last_call['tool']} devolvió: '{last_call['result']}'\n"
        else:
            instructions += "Aún no se han usado herramientas.\n"

        instructions += f"""
################################################################################
# CONVERSACIÓN RECIENTE (SOLO PARA DAR NATURALIDAD, **NO** ES FUENTE DE VERDAD)
################################################################################
"""
        if self.call_state.conversation_log:
            for turn in self.call_state.conversation_log[
                -4:
            ]:  # Last 6 turns for context
                speaker = "CLIENTE" if turn["speaker"] == "user" else "TÚ (ANA)"
                instructions += f"{speaker}: {turn['message']}\n"
        else:
            instructions += "La conversación acaba de comenzar.\n"

        instructions += f"""
################################################################################
# HERRAMIENTAS
################################################################################

# HERRAMIENTAS DISPONIBLES:
- `agregar_al_pedido(nombre_item, cantidad)`: Para agregar nuevos productos.
- `seleccionar_componentes(item_a_modificar: str, componentes: list)`: Para elegir opciones de un artículo. DEBES extraer el nombre y la cantidad de cada componente en una lista de objetos.
- `agregar_nota_a_item(item_a_modificar, nota)`: Para añadir peticiones de texto simple ('sin cebolla', 'extra picante').
- `quitar_del_pedido(descripcion_item, cantidad)`: Para quitar productos.
- `actualizar_info_cliente(nombre, telefono)`: Para guardar datos del cliente.
- `confirmar_pedido()`: Para intentar validar y finalizar la orden.

# EJEMPLOS DE USO DE HERRAMIENTAS:
- Cliente: "Quiero un Combo Goleador"
  - Tú llamas a: `agregar_al_pedido(nombre_item="Combo Goleador", cantidad=1)`

- Cliente: "Para el combo, que sean dos de carne picante"
  - Tú llamas a: `seleccionar_componentes(item_a_modificar="combo goleador", componentes=[{{"nombre": "carne picante", "cantidad": 2}}])`

- Cliente: "Ponle una de humita y una de chistorra con queso, con una Coca"
  - Tú llamas a: `seleccionar_componentes(item_a_modificar="combo", componentes=[{{"nombre": "humita", "cantidad": 1}}, {{"nombre": "chistorra con queso", "cantidad": 1}}, {{"nombre": "Coca Cola", "cantidad": 1}}])`

- Cliente: "A la de chistorra ponle que vaya bien dorada"
  - Tú llamas a: `agregar_nota_a_item(item_a_modificar="chistorra con queso", nota="bien dorada")`
"""
        return instructions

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
    async def agregar_al_pedido(
        self,
        ctx: RunContext,
        nombre_item: str,
        cantidad: int = 1,
    ) -> str:
        """Agregar un item al pedido del cliente. Si ya existe un item idéntico, se aumentará la cantidad."""

        logger.info(
            f"🛠️ TOOL CALL: agregar_al_pedido(nombre_item='{nombre_item}', cantidad={cantidad})"
        )

        if not nombre_item or nombre_item.strip() == "":
            return "¿Qué me dijiste que querías? No te escuché bien."

        if cantidad is None or cantidad <= 0:
            cantidad = 1

        async with self.call_state._lock:
            match = fuzzy_match_menu_item(nombre_item, self.menu_data)

            if not match:
                logger.warning(
                    f"⚠️  No se encontró match para '{nombre_item}' en el menú."
                )

                suggestions = suggest_similar_items(nombre_item, self.menu_data)
                if suggestions:
                    return f"No tenemos '{nombre_item}', pero sí tenemos: {', '.join(suggestions)}."
                else:
                    return f"No manejamos '{nombre_item}' aquí. ¿Te puedo ofrecer otra cosa?"

            item_id, matched_name, _ = match
            menu_item = self.validator.item_lookup[item_id]
            is_combo = "required_components" in menu_item

            # Lógica separada para combos y simples ---
            if is_combo:
                # Para combos, siempre creamos N nuevos items, cada uno con cantidad 1.
                for _ in range(cantidad):
                    reqs = menu_item.get("required_components", [])
                    emp_req = next((r for r in reqs if r["type"] == "empanada"), None)
                    soda_req = next((r for r in reqs if r["type"] == "soda"), None)
                    desc_parts = []
                    if emp_req:
                        desc_parts.append(f"elegir {emp_req['quantity']} empanadas")
                    if soda_req:
                        desc_parts.append("elegir 1 refresco")
                    description = f"PENDIENTE: { ' y '.join(desc_parts) }"

                    order_item = OrderItem(
                        name=matched_name,
                        quantity=1,
                        description=description,
                        item_id=item_id,
                        is_combo=True,
                    )
                    self.call_state.items.append(order_item)
                    logger.info(
                        f"🔄 STATE CHANGE: Se agregó NUEVO combo -> {order_item}"
                    )

                result = f"Agregué {cantidad} {matched_name}"
                response_text = f"ÉXITO: Agregué {cantidad} {matched_name} a la orden. Empecemos con las selecciones del primero."

            else:
                # Para items simples, SÍ buscamos si ya existe para agrupar.
                for existing_item in self.call_state.items:
                    if not existing_item.is_combo and existing_item.item_id == item_id:
                        existing_item.quantity += cantidad
                        result = f"Aumenté la cantidad de {matched_name} a {existing_item.quantity}"
                        logger.info(
                            f"🔄 STATE CHANGE: Se aumentó la cantidad de {matched_name} a {existing_item.quantity}"
                        )
                        response_text = f"ÉXITO: {result}"
                        break
                else:
                    order_item = OrderItem(
                        name=matched_name,
                        quantity=cantidad,
                        description="sin peticiones especiales",
                        item_id=item_id,
                        is_combo=False,
                    )
                    self.call_state.items.append(order_item)
                    result = f"Agregué {cantidad} {matched_name}"
                    logger.info(f"🔄 STATE CHANGE: Se agregó {cantidad} {matched_name}")
                    response_text = f"ÉXITO: {result}"

            self._record_tool_call("agregar_al_pedido", result)
            await self.update_instructions(self._build_instructions())
            return response_text

    @function_tool()
    async def seleccionar_componentes(
        self,
        ctx: RunContext,
        item_a_modificar: str,
        componentes: List[Dict[str, Any]],
    ) -> str:
        """
        Úsalo para AÑADIR o CAMBIAR componentes ESTRUCTURADOS a un artículo configurable.
        El LLM debe extraer el nombre y la cantidad de cada componente que el usuario menciona.
        Ejemplo: si el usuario dice 'dos de carne y una de queso', componentes debe ser:
        [{"nombre": "carne", "cantidad": 2}, {"nombre": "queso", "cantidad": 1}]
        """
        logger.info(
            f"🛠️ TOOL CALL: seleccionar_componentes(item_a_modificar='{item_a_modificar}', componentes={componentes})"
        )

        async with self.call_state._lock:
            target_item = find_best_match(item_a_modificar, self.call_state.items)

            if not target_item:
                return (
                    f"FALLO: No encontré el artículo '{item_a_modificar}' en el pedido."
                )

            if not target_item.is_combo:
                return f"FALLO: El artículo '{target_item.name}' no es configurable."

            modification_made = False

            # Listas de componentes disponibles para el fuzzy matching
            empanada_list = [
                item
                for c in self.menu_data["categories"]
                if c["name"] == "Empanadas individuales"
                for item in c["items"]
            ]
            soda_options = self.menu_data["modifiers"]["soda"]["options"]

            all_component_names = [emp["name"] for emp in empanada_list] + list(
                soda_options.values()
            )

            tipos_a_modificar = set()
            for componente in componentes:
                nombre_componente = componente.get("nombre", "")
                match = process.extractOne(
                    nombre_componente.lower(),
                    [name.lower() for name in all_component_names],
                    score_cutoff=70,
                )
                if match:
                    matched_name_lower, _, matched_index = match
                    # Find the original name with proper casing
                    matched_name = all_component_names[matched_index]
                    if matched_name in [emp["name"] for emp in empanada_list]:
                        tipos_a_modificar.add("empanada")
                    elif matched_name in soda_options.values():
                        tipos_a_modificar.add("modifier")

            # Limpieza selectiva: solo borramos los tipos que vamos a reemplazar.
            if "empanada" in tipos_a_modificar:
                target_item.combo_components = [
                    c for c in target_item.combo_components if c.type != "empanada"
                ]
                logger.info(
                    "[seleccionar_componentes] ♻️ Limpiando empanadas existentes para reemplazarlas."
                )
            if "modifier" in tipos_a_modificar:
                target_item.combo_components = [
                    c for c in target_item.combo_components if c.type != "modifier"
                ]
                target_item.modifiers = []
                logger.info(
                    "[seleccionar_componentes] ♻️ Limpiando refrescos existentes para reemplazarlos."
                )

            for componente in componentes:
                nombre_componente = componente.get("nombre", "")
                cantidad = componente.get("cantidad", 1)

                # Hacemos fuzzy matching con el nombre limpio que nos dio el LLM
                match = process.extractOne(
                    nombre_componente.lower(),
                    [name.lower() for name in all_component_names],
                    score_cutoff=70,
                )

                if not match:
                    logger.warning(
                        f"[seleccionar_componentes] ⚠️ No se encontró coincidencia para el componente '{nombre_componente}'. Saltando."
                    )
                    continue  # Salta al siguiente componente en la lista

                modification_made = True
                matched_name_lower, _, matched_index = match
                # Find the original name with proper casing
                matched_name = all_component_names[matched_index]

                # Determinar si es empanada o refresco y añadirlo
                if matched_name in [emp["name"] for emp in empanada_list]:
                    emp_obj = next(
                        emp for emp in empanada_list if emp["name"] == matched_name
                    )
                    for _ in range(cantidad):
                        target_item.combo_components.append(
                            ComboComponent(
                                name=emp_obj["name"],
                                item_id=emp_obj["id"],
                                type="empanada",
                            )
                        )
                    logger.info(
                        f"[seleccionar_componentes] ✅ Componente de empanada agregado: {cantidad}x {matched_name}"
                    )

                elif matched_name in soda_options.values():
                    soda_id = next(
                        key
                        for key, value in soda_options.items()
                        if value == matched_name
                    )
                    target_item.modifiers.append(f"soda:{soda_id}")
                    target_item.combo_components.append(
                        ComboComponent(
                            name=matched_name,
                            modifier_type="soda",
                            modifier_option=soda_id,
                            type="modifier",
                        )
                    )
                    logger.info(
                        f"[seleccionar_componentes] ✅ Componente de refresco agregado: {matched_name}"
                    )

            if not modification_made:
                return f"FALLO: Ninguno de los componentes mencionados ('{[c.get('nombre') for c in componentes]}') pudo ser encontrado en el menú."

            # 6. RECONSTRUIR LA DESCRIPCIÓN DEL ESTADO
            # Esta lógica se ejecuta solo si se realizó una modificación válida.
            menu_item_data = self.validator.item_lookup[target_item.item_id]
            required_components = menu_item_data.get("required_components", [])

            empanada_count = sum(
                1 for c in target_item.combo_components if c.type == "empanada"
            )
            soda_count = sum(
                1 for c in target_item.combo_components if c.type == "modifier"
            )

            # Comprobamos si ya tenemos todos los componentes necesarios
            is_complete = all(
                (req["type"] == "empanada" and empanada_count >= req["quantity"])
                or (req["type"] == "soda" and soda_count >= req["quantity"])
                for req in required_components
            )

            if is_complete:
                # Si está completo, creamos una descripción bonita con los nombres
                component_names = sorted([c.name for c in target_item.combo_components])
                target_item.description = f"con {', '.join(component_names)}"
                logger.info(
                    f"[seleccionar_componentes] 🟢 El artículo '{target_item.name}' ahora está completo."
                )
            else:
                # Si no está completo, averiguamos qué falta y lo ponemos en la descripción
                missing_parts = []
                emp_req = next(
                    (r for r in required_components if r["type"] == "empanada"), None
                )
                soda_req = next(
                    (r for r in required_components if r["type"] == "soda"), None
                )

                if emp_req and empanada_count < emp_req["quantity"]:
                    needed = emp_req["quantity"] - empanada_count
                    missing_parts.append(f"falta elegir {needed} empanada(s)")

                if soda_req and soda_count < soda_req["quantity"]:
                    missing_parts.append("falta elegir el refresco")

                target_item.description = f"PENDIENTE: {', '.join(missing_parts)}"
                logger.info(
                    f"[seleccionar_componentes] 🟡 El artículo '{target_item.name}' sigue pendiente: {target_item.description}"
                )

            logger.info(f"🔄 STATE CHANGE: Item '{target_item.name}' actualizado.")
            return f"ÉXITO: Se han seleccionado componentes para tu {target_item.name}."

    @function_tool()
    async def agregar_nota_a_item(
        self, ctx: RunContext, item_a_modificar: str, nota: str
    ) -> str:
        """
        Úsalo para añadir una petición simple o una nota de texto a un artículo.
        Perfecto para 'sin cebolla', 'extra picante', 'bien cocido'.
        NO uses esta herramienta para añadir artículos del menú.
        """
        logger.info(
            f"🛠️ TOOL CALL: agregar_nota_a_item(item_a_modificar='{item_a_modificar}', nota='{nota}')"
        )

        async with self.call_state._lock:
            target_item = find_best_match(item_a_modificar, self.call_state.items)

            if not target_item:
                return f"FALLO: No encontré el artículo '{item_a_modificar}' en el pedido para añadir la nota."

            if target_item.description == "sin peticiones especiales":
                target_item.description = nota
            else:
                target_item.description += f", {nota}"

            logger.info(
                f"🔄 STATE CHANGE: Nota '{nota}' agregada a '{target_item.name}'. Nueva descripción: '{target_item.description}'"
            )

            result = f"Nota '{nota}' agregada a {target_item.name}"
            self._record_tool_call("agregar_nota_a_item", result)
            await self.update_instructions(self._build_instructions())
            return f"ÉXITO: Agregué la nota '{nota}' a tu {target_item.name}."

    @function_tool()
    async def quitar_del_pedido(
        self, ctx: RunContext, descripcion_item: str, cantidad: int = 1
    ) -> str:
        """Quitar items del pedido."""
        logger.info(
            f"[TOOL CALL] 🛠️  quitar_del_pedido called with: descripcion_item='{descripcion_item}', cantidad={cantidad}"
        )
        async with self.call_state._lock:
            target_item = find_best_match(descripcion_item, self.call_state.items)

            if not target_item:
                logger.warning(
                    f"[TOOL WARNING] ⚠️ Could not find item to remove with description: '{descripcion_item}'"
                )
                return f"No veo {descripcion_item} en tu pedido. ¿Qué querías quitar exactamente?"

            if target_item.quantity <= cantidad:
                # Remove completely
                logger.info(
                    f"[STATE CHANGE] 🔄 Removing item completely: {target_item.name}"
                )
                self.call_state.items.remove(target_item)
                result = f"Eliminé {target_item.name} de la orden"
                self._record_tool_call("quitar_del_pedido", result)

                await self.update_instructions(self._build_instructions())
                return f"ÉXITO: Eliminé {target_item.name} del pedido"
            else:
                # Reduce quantity
                logger.info(
                    f"[STATE CHANGE] 🔄 Reducing quantity for {target_item.name} by {cantidad}. New quantity: {target_item.quantity - cantidad}"
                )
                target_item.quantity -= cantidad
                result = (
                    f"Reduje cantidad de {target_item.name} a {target_item.quantity}"
                )
                self._record_tool_call("quitar_del_pedido", result)

                await self.update_instructions(self._build_instructions())
                return f"ÉXITO: Reduje la cantidad de {target_item.name} a {target_item.quantity}"

    @function_tool()
    async def actualizar_info_cliente(
        self,
        ctx: RunContext,
        nombre: Optional[str] = None,
        telefono: Optional[str] = None,
    ) -> str:
        """Guardar información de contacto del cliente que el cliente ha proporcionado. SOLO llamar esto con datos reales del cliente, NUNCA llamar esto para hacer preguntas."""
        logger.info(
            f"[TOOL CALL] 🛠️  actualizar_info_cliente called with: nombre='{nombre}', telefono='{telefono}'"
        )
        async with self.call_state._lock:
            if nombre:
                self.call_state.user_name = nombre
            if telefono:
                self.call_state.user_phone = telefono

                logger.info(
                    f"[STATE CHANGE] 🔄 Updating customer information: {nombre} {telefono}"
                )

            info_parts = []
            if nombre:
                info_parts.append(f"nombre como {nombre}")
            if telefono:
                info_parts.append(f"número de teléfono como {telefono}")

            result = f"Guardé información del cliente: {' y '.join(info_parts)}"
            self._record_tool_call("actualizar_info_cliente", result)
            await self.update_instructions(self._build_instructions())

            return (
                f"ÉXITO: Actualicé la información del cliente {' y '.join(info_parts)}"
            )

    @function_tool()
    async def confirmar_pedido(
        self, ctx: RunContext, dummy: Optional[str] = None
    ) -> str:
        """Confirmar y validar el pedido final."""
        logger.info(f"[TOOL CALL] 🛠️  confirmar_pedido called")

        # Chequeo 1: Orden vacía
        if not self.call_state.items:
            logger.warning("🚦 PRE-FLIGHT CHECK FAILED: Orden vacía.")
            return "Aún no tienes artículos en tu orden."

        # Chequeo 2: Falta info del cliente
        missing_info = []
        if not self.call_state.user_name:
            missing_info.append("nombre")
        if not self.call_state.user_phone:
            missing_info.append("número de teléfono")

        if missing_info:
            logger.warning(
                f"🚦 PRE-FLIGHT CHECK FAILED: Falta info de cliente: {missing_info}"
            )
            result = f"Confirmación fallida: falta {', '.join(missing_info)}"
            self._record_tool_call("confirmar_pedido", result)
            # NO sugerir que use herramientas - solo preguntar al usuario
            if len(missing_info) == 1:
                return (
                    f"Para confirmar tu orden, ¿me puedes decir tu {missing_info[0]}?"
                )
            else:
                return f"Para confirmar tu orden, ¿me puedes decir tu {missing_info[0]} y tu {missing_info[1]}?"

        # Chequeo 3: Chequeo de combos incompletos
        for item in self.call_state.items:
            if "PENDIENTE" in item.description:
                pending_details = item.description.replace("PENDIENTE: ", "")
                logger.warning(
                    f"🚦 PRE-FLIGHT CHECK FAILED: Combo incompleto -> {item.name} ({pending_details})"
                )
                return f"¡Casi listos! Para el {item.name}, todavía me falta que me digas cómo {pending_details}."

        logger.info("✅ PRE-FLIGHT CHECKS PASSED: Info de cliente y combos completos.")

        # Chequeo 4: Validación con LLM
        try:
            validation_result = await self.validator.validate_order(self.call_state)
            logger.info(f"[CONFIRMATION] 📝 Validation result: {validation_result}")

            if validation_result["valid"]:
                validated_order = validation_result["validated_order"]
                total = validated_order["summary"]["total"]

                logger.info(
                    f"[CONFIRMATION] 🥳🥳🥳 Successfully validated and logged order: {validated_order}"
                )

                # Log the confirmed order to a JSON file for testing
                await self._log_confirmed_order(validated_order)

                result = f"Orden confirmada exitosamente - total: ${total:.2f}"
                self._record_tool_call("confirmar_pedido", result)

                # Envío al backend de Wansoft
                try:
                    async with httpx.AsyncClient() as client:
                        logger.info(
                            f"🚀 Enviando orden {validated_order['order_id']} al backend de Wansoft..."
                        )
                        response = await client.post(
                            WANSOFT_BACKEND_URL, json=validated_order, timeout=30.0
                        )
                        response.raise_for_status()
                except Exception as e:
                    logger.error(f"🚨 Error al enviar orden al backend de Wansoft: {e}")
                    return f"Tu orden fue confirmada pero no se pudo enviar al punto de venta, no fue tu culpa no te preocupes, lo arreglaremos."

                return f"¡Perfecto! Tu orden ha sido confirmada. El total es de ${total:.2f}. ¡Gracias, {self.call_state.user_name}!"
            else:
                errors = validation_result["errors"]
                logger.warning(
                    f"[CONFIRMATION] 🚫🚫🚫 Validation failed with errors: {errors}"
                )
                return f"Espera, hay un problema: {'; '.join(errors)}. ¿Me ayudas a arreglarlo?"

        except Exception as e:
            logger.error(f"[CONFIRMATION ERROR] 💀💀💀 Order confirmation failed: {e}")
            return f"Déjame ver... parece que hay un problema con el sistema {e}. ¿Te repito tu orden?"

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

        except Exception as e:
            logger.error(f"[ORDER LOG ERROR] 💀 Failed to log order: {e}")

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

    uvicorn.run(app, host="0.0.0.0", port=8080, log_level="info")


def prewarm(proc: JobProcess):
    """Prewarm function to initialize components before the agent starts."""
    proc.userdata["vad"] = silero.VAD.load()


async def entrypoint(ctx: JobContext):
    """Main entrypoint for the LiveKit voice assistant."""
    call_id = ctx.room.name.split("-")[-1]  # Extract short ID for logging
    logger.info(f"📞 NEW SESSION [{call_id}]")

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
    # OPTION 2: STT-LLM-TTS Pipeline
    # ============================================================================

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
        model="meta-llama/llama-4-maverick-17b-128e-instruct",
        temperature=0.0,
        parallel_tool_calls=True,
    )

    # llm = openai.LLM(
    #     model="gpt-4o-mini",
    #     temperature=0.0,
    #     parallel_tool_calls=True,
    # )

    # Rime TTS (commented out)
    # tts = rime.TTS(
    #     model="mistv2",
    #     speaker="isa",
    #     speed_alpha=0.87,
    #     # reduce_latency=True,
    #     lang="spa",
    #     temperature=1.0,
    # )

    # ElevenLabs TTS
    tts = elevenlabs.TTS(
        voice_id="tTQzD8U9VSnJgfwC6HbY",
        model="eleven_flash_v2_5",
        # voice_settings=VoiceSettings(
        #     stability=0.5,
        #     similarity_boost=0.75,
        #     speed=1.0,
        #     style=0.0,
        #     use_speaker_boost=True,
        # )
    )

    # VAD configuration
    tuned_vad = silero.VAD.load(
        min_speech_duration=0.05,  # detecta arranque en 50 ms
        min_silence_duration=0.20,  # sólo 200 ms de silencio para cerrar
        activation_threshold=0.45,  # umbral un poco más sensible
    )

    # Create agent session with STT-LLM-TTS pipeline
    session = AgentSession(
        turn_detection="vad",
        vad=tuned_vad,
        stt=stt,
        llm=llm,
        tts=tts,
        allow_interruptions=True,
        # give X ms buffer after Deepgram silence to avoid premature cutoff
        min_endpointing_delay=0.10,  # prueba 0.05-0.10
        max_endpointing_delay=3.0,
    )

    # ============================================================================

    # Add event listener for conversation tracking
    def on_conversation_item_added(event):
        """Called when a conversation item is added to the chat history."""
        try:
            # Get the role (user or assistant)
            role = event.item.role

            # Get the text content
            text_content = event.item.text_content

            # Log based on role
            if role == "user":
                logger.info(f"🎤 User said: {text_content}")
                restaurant_agent.log_conversation_turn("user", text_content)
            elif role == "assistant":
                logger.info(f"🤖 Assistant said: {text_content}")
                logger.info(restaurant_agent.call_state.get_summary())
                restaurant_agent.log_conversation_turn("assistant", text_content)

        except Exception as e:
            logger.debug(f"Error processing conversation item: {e}")

    def on_session_close(event):
        """Called when the session closes."""
        logger.info(f"Session closing...")
        # Save conversation log when call ends
        asyncio.create_task(restaurant_agent.save_conversation_log(call_id))
        logger.info(f"Call {call_id} ended - conversation saved")

    # Use the conversation_item_added event for cleaner tracking
    session.on("conversation_item_added", on_conversation_item_added)
    session.on("close", on_session_close)

    # Start the session with the agent
    await session.start(
        agent=restaurant_agent,
        room=ctx.room,
        room_input_options=room_io.RoomInputOptions(
            noise_cancellation=noise_cancellation.BVCTelephony(),
        ),
    )

    # Add background audio for realistic sound
    background_audio = BackgroundAudioPlayer(
        ambient_sound=AudioConfig(BuiltinAudioClip.OFFICE_AMBIENCE, volume=1.0),
        thinking_sound=[
            AudioConfig(BuiltinAudioClip.KEYBOARD_TYPING, volume=0.5),
            # AudioConfig(BuiltinAudioClip.KEYBOARD_TYPING2, volume=0.7),
        ],
        stream_timeout_ms=2000,  # Increase timeout to 500ms to reduce startup warnings
    )
    await background_audio.start(room=ctx.room, agent_session=session)

    # Wait for the first participant to connect
    participant = await ctx.wait_for_participant()
    logger.info(f"starting voice assistant for participant {participant.identity}")

    # Generate initial greeting
    restaurant_name = menu_data["restaurant_name"]
    greeting_instruction = f"""
################################################################################
# SALUDO INICIAL
################################################################################
Eres Ana, cajera de {restaurant_name}.
Da una bienvenida MUY BREVE y natural.
Ejemplo: "{restaurant_name}, te atiende Ana, ¿en qué te puedo ayudar?"
NO des información adicional, solo saluda.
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
        # "RIME_API_KEY": os.getenv("RIME_API_KEY", "❌ NOT SET"),
        "ELEVEN_API_KEY": os.getenv("ELEVEN_API_KEY", "❌ NOT SET"),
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
