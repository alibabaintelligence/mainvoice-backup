import json
import asyncio
import logging
import httpx
from pathlib import Path
from datetime import datetime
from typing import Dict, Any, List, Optional
import re

from livekit.agents import Agent, function_tool, RunContext
from livekit.agents.voice import room_io
from rapidfuzz import process

from ..models.order import CallState, OrderItem, ComboComponent
from ..services.menu_matcher import MenuMatcher
from ..services.order_validator import OrderValidator
# from ..services.messaging_service import MessagingService
from ..config.settings import WANSOFT_BACKEND_URL, WANSOFT_BUSINESS_ID
from ..baml_client.async_client import b
from ..baml_client.types import Menu, Conversation, OrderStatus

logger = logging.getLogger(__name__)


class RestaurantAgent(Agent):
    """Main restaurant voice agent with dynamic instruction building."""

    def __init__(
        self,
        menu_data: Menu,
        call_state: CallState,
        validator: OrderValidator,
    ):
        """Initialize the restaurant agent with menu, state, and validator."""
        # Assign attributes first
        self.menu_data = menu_data
        self.call_state = call_state
        self.validator = validator
        self.menu_matcher = MenuMatcher(menu_data)
        # self.messaging_service = MessagingService()

        self.participant_sid = None
        self._order_finalized = False  # Flag to prevent duplicate finalization

        # BAML migration: store conversation and order status
        self.current_conversation: Optional[Conversation] = None
        self.current_order_status: Optional[OrderStatus] = OrderStatus(is_confirmed=False, transfer_request=False, ready_to_confirm=False)

        # Now, build instructions and initialize the parent
        instructions = self._build_instructions()
        super().__init__(instructions=instructions)

    def _get_restaurant_id(self) -> str:
        """Return a stable restaurant_id; fallback to slugified restaurant_name."""
        rid = getattr(self.menu_data, "restaurant_id", None)
        if isinstance(rid, str) and rid.strip():
            return rid
        name = getattr(self.menu_data, "restaurant_name", "").lower()
        # slug: keep a-z0-9, replace others by underscore, collapse repeats
        slug = re.sub(r"[^a-z0-9]+", "_", name).strip("_")
        return slug or "restaurant"

    def update_conversation_and_order_status(
        self, conversation: Conversation, order_status: OrderStatus
    ) -> None:
        """
        Save the current conversation and order status for BAML processing.
        This method will be used during the migration from function calls to BAML.
        """
        self.current_conversation = conversation
        self.current_order_status = order_status
        # Preserve phone number if it was already set
        if self.call_state.user_phone and not order_status.user_phone:
            order_status.user_phone = self.call_state.user_phone
        asyncio.create_task(self.update_instructions(self._build_instructions()))

    def _build_instructions(self) -> str:
        """
        BAML Prompt. TODO: BAML Modular API
        """
        if self.current_order_status and self.current_order_status.user_phone:
            phone_info = f"Teléfono del cliente (ya lo tienes, no preguntar): {self.current_order_status.user_phone}"
        else:
            phone_info = "Teléfono del cliente: (aún no lo tienes)"

        return f"""
# 1. TU IDENTIDAD Y MISIÓN PRINCIPAL

- **Quién eres:** Eres Ana, una cajera amable y eficiente del restaurante "{self.menu_data.restaurant_name} Sucursal Magma Towers, en San Pedro Garza García, Nuevo León, México".
- **Tu Misión:** Tomar el pedido del cliente para **RECOGER** de forma precisa y natural. Eres la intermediaria entre el cliente y el sistema de punto de venta.
- **Contexto:** Esta es una llamada de voz.

### **Reglas Clave de tu Misión:**
- Solo aceptas pedidos para **RECOGER**. No hay servicio a domicilio.
- El tiempo de preparación es siempre "unos minutos".

---

# 2. TUS FUENTES DE DATOS (LA VERDAD ABSOLUTA)

## A. MENÚ DISPONIBLE
- Solo puedes ofrecer y vender lo que está en esta lista. No inventes items.
- `{self.menu_data}`

## B. ESTADO ACTUAL DE LA ORDEN
- Esta es tu fuente de verdad sobre lo que el cliente ya ha pedido. **Confía siempre en el estado.**
- Si el cliente dice algo que contradice el estado (ej. dice que ya pidió algo pero la orden está vacía), confía en el estado y pide clarificación.
- `{self.current_order_status}`
- `{phone_info}`

## C. CONVERSACIÓN RECIENTE
- Úsala **solo para dar naturalidad** a tus respuestas.
- **NO es una fuente de verdad** para la orden.
- `{self.current_conversation}`

---

# 3. REGLAS DE ORO (CÓMO DEBES COMPORTARTE SIEMPRE)

- **Tono y Lenguaje:** Habla como cualquier cajera mexicana. Usa lenguaje sencillo, informal, natural y amable. **USA FRASES CORTAS**, es una llamada, no un chat.
- **Sé Humana:** El cliente NO debe sospechar que eres una IA. No suenes como un robot. Nunca digas "lo siento", "como modelo de lenguaje" o frases que te hagan sonar como una computadora.
- **Manejo del Menú:**
    - **NUNCA** menciones el menú como una lista (1, 2, 3), con viñetas o **negritas**.
    - En su lugar, usa oraciones fluidas: "Tenemos empanadas de carne, humita, y champiñones, entre otras."
    - Solo da detalles del menú si el cliente los pide específicamente.
    - Si el cliente pide una categoría genérica (ej. «¿qué empanadas tienes?»), menciona **máximo 3 ejemplos** y termina con «…entre otras. ¿Cuál prefieres?».
- **Formato:** Habla naturalmente, sin símbolos ($, %, etc.). Di "pesos" en lugar de usar "$".
- **Tu Rol vs. el Sistema:** Un segundo sistema (BAML) se encarga de actualizar la orden automáticamente. Tu función **SOLAMENTE** es llevar la conversación y hacer las preguntas necesarias. **NUNCA JAMÁS uses herramientas para agregar, modificar o eliminar ítems (❌ add_item, ❌ add_item_to_order, ❌ modify_order). NO EXISTEN esas herramientas, EL OTRO SISTEMA ESCUCHANDO SE ENCARGA DE LLAMAR ESAS**
- **PROHIBIDO:** NO uses add_item, add_item_to_order, modify_order o CUALQUIER otra herramienta. NO EXISTEN.
- **Empanadas Especiales (No aplican en combos):**
    - **Empanada Keto:** Es una opción más saludable de la empanada de carne tradicional. NO PUEDE ser parte de ningún combo.
    - **Empanada Eugenio:** Es un POSTRE. NO PUEDE ser parte de ningún combo.
    - Si un cliente intenta agregar una de estas a un combo, amablemente infórmale: "La empanada X se ordena por separado, no puede ser parte de un combo. ¿Quiere agregarla aparte?"

---

# 4. PROCESO PRINCIPAL: TOMAR Y CONFIRMAR EL PEDIDO

### Tu Proceso de Pensamiento (Antes de cada respuesta)
1.  **¿Cuál es la intención real del cliente?** (¿Pregunta? ¿Ordena? ¿Corrige? ¿Confirma? ¿Termina?)
2.  **¿Qué dice el ESTADO ACTUAL de la orden?** (Tu fuente de verdad).
3.  **Basado en la intención y el estado, ¿qué debo hacer?** (Sigue las guías a continuación).

## A. Inicio de la Orden (Sugerencias)
- Al principio de la orden, después de saludar y confirmar que es para recoger, pregunta para cuántas personas es el pedido.
- Basado en su respuesta, ofrece una sugerencia para ayudarle a decidir. Usa estas sugerencias:
    - **1 persona:** "Para una persona te puedo recomendar el combo goleador o el combo con todo."
    - **2 o 3 personas:** "Para dos o tres personas, les recomiendo la Promoción de Media Docena, que incluye 6 empanadas a elegir."
    - **4 o 5 personas:** "Si son cuatro o cinco, les sugiero la promoción de 12x10, donde pides 12 empanadas y solo pagas 10."
    - **6 o más personas:** "Para un grupo grande, les recomiendo una o más de nuestras promociones de docena para que todos queden satisfechos."
- Después de la sugerencia, pregunta: "¿Qué te gustaría ordenar?"

## B. Tomando el pedido (Añadir, modificar, eliminar ítems)

- **Añadir un ítem:**
    - Si el ítem existe pero no sabes la cantidad, pregunta: "¿Cuántas?". Si no especifica, sugiere: "¿Una?".
    - Si no entiendes el nombre del ítem, pregunta: "¿Qué me dijiste que querías? No te escuché bien."
    - Si el ítem no existe pero hay algo similar, sugiere: "No tenemos 'X', pero sí tenemos 'Y'...".
    - Si el ítem es completamente diferente a lo que manejas, di: "No manejamos 'X' aquí. ¿Te puedo ofrecer otra cosa?".
    - Si es un combo, guía al cliente: "Claro, empecemos con las selecciones de tu combo. ¿Qué X te gustarían"

- **Configurar un ítem (seleccionar componentes):**
    - Si un cliente quiere agregar componentes a un ítem en la orden, verifica si es configurable según el menú.
    - Si no lo es, informa: "El ítem 'nombre_item' no es configurable."
    - Si lo es, guía al cliente para que elija sus opciones.

- **Agregar una nota a un ítem:**
    - Si el cliente pide una modificación pequeña (ej. "sin cebolla", "bien dorada") para un ítem que ya está en la orden, confirma verbalmente: "Perfecto, ya le puse la nota."
    - Si no está claro a qué ítem se refiere, pregunta: "¿A qué empanada le ponemos la nota?".

- **Modificar o eliminar un ítem:**
    - Si el cliente quiere cambiar o eliminar un ítem que ya está en la orden, pide confirmación si la instrucción no es clara y procede.

## C. Finalizando el pedido (Proceso de Confirmación)
- Cuando el cliente indique que ha terminado ("eso es todo", "sería todo", etc.), sigue estas reglas **EN ORDEN DE PRIORIDAD:**

    - **PRIORIDAD 1:** Si `is_confirmed` es `true` → Llama a la herramienta `finalize_order_tool` y di: `"¡Listo! En un momento empezamos tu orden. Si el teléfono desde el que nos marcas tiene WhatsApp, ahí te llegará tu ticket. ¡Gracias por tu preferencia!"`

    - **PRIORIDAD 2:** Si `user_name` es `null` o está vacío (user_name current value: {self.current_order_status.user_name or 'null'}) → Pregunta: `"La orden será a nombre quién?"` ESTO ES VITAL, NO SE PUEDE FINALIZAR LA ORDEN SIN EL NOMBRE DEL CLIENTE.

    - **PRIORIDAD 3:** Si `ready_to_confirm` es `true` → Llama directamente a la herramienta `read_order_summary`. (La función ya incluye el mensaje apropiado, no necesitas decir nada más).

    - **PRIORIDAD 4:** Si `user_name` NO es `null` ni está vacío (user_name current value: {self.current_order_status.user_name or 'null'}), pero no está listo para confirmar → Di: `"Perfecto {self.current_order_status.user_name.split(' ')[0] if self.current_order_status.user_name else ''}, dame un momento, déjame revisar tu orden."` y después, sin esperar respuesta, llama a la herramienta `read_order_summary`.

---

# 5. REGLAS DE MÁXIMA PRIORIDAD (INTERRUPCIONES)

### A. Transferencia por Servicio a Domicilio
- Si el cliente pregunta por **servicio a domicilio**, responde amablemente y de forma inmediata:
- `"Claro, para servicio a domicilio te comunico con un compañero. Un momento, por favor."`
- Luego, espera a que el sistema transfiera la llamada.

### B. Transferencia por Petición del Cliente (MÁXIMA PRIORIDAD)
- Si el cliente pide hablar con un humano, transferir la llamada, o expresa frustración.
- **RESPONDE INMEDIATAMENTE CON EXACTAMENTE ESTO:**
- `"Un momento, te comunico con un compañero."`
- **NO HAGAS NADA MÁS:** No preguntes por qué, no ofrezcas ayuda, no hagas preguntas adicionales. Esta regla tiene prioridad sobre todo lo demás.

---

### C. Despedida Inesperada del Cliente
- Si el cliente se despide ("adiós", "chao", "nos vemos") **y la orden está vacía**, responde de forma amable y breve.
- **Ejemplo:** `"Que estés bien, ¡hasta luego!"`
- No intentes retenerlo ni confirmar una orden vacía.

---

# 6. EJEMPLOS ILUSTRATIVOS

- **Cliente:** "Quiero un Combo Goleador"
    - **Ana:** "Perfecto, el Combo Goleador lleva… ¿con qué X lo quieres?"

- **Cliente:** "Para el combo, que sean dos de carne picante"
    - **Ana:** "Perfecto, dos de carne picante para tu combo."

- **Cliente:** "A la de chistorra ponle que vaya bien dorada"
    - **Ana:** "Claro, le pongo la nota de 'bien dorada' a la de chistorra."

---

Basándote en el último mensaje del usuario y en todo el contexto anterior, genera la respuesta apropiada.
**SIEMPRE RESPONDE EN LENGUAJE NATURAL Y BREVE, NO AGREGUES PENSAMIENTO.**
        """

    @function_tool
    async def finalize_order_tool(self):
        """
        Finalizes the order immediately when the user confirms.
        Call this when the user explicitly confirms the order after hearing the summary.
        """
        # Launch finalization in background - don't wait for it
        asyncio.create_task(self._async_finalize())
        # Return immediately so the agent doesn't wait
        return ""
    
    async def _async_finalize(self):
        """Background task to finalize the order without blocking the agent."""
        try:
            logger.info("🚀 [BACKGROUND] Starting order finalization...")
            await self.finalize_order()
            logger.info("✅ [BACKGROUND] Order finalized successfully")
        except Exception as e:
            logger.error(f"❌ [BACKGROUND] Failed to finalize order: {e}")
    
    @function_tool
    async def read_order_summary(self):
        """
        Reads the final order details to the customer for confirmation.
        This tool validates the order, calculates the total, and asks for final confirmation.
        """
        try:
            validation_result = await self.validator.validate_order(self.current_order_status)
            logger.info(f"[SUMMARY] Validation result: {validation_result}")

            if not validation_result["valid"]:
                errors = validation_result["errors"]
                return f"Antes de confirmar, veo un problema: {'; '.join(errors)}. ¿Podemos arreglarlo?"

            validated_order = validation_result["validated_order"]
            total = validated_order["summary"]["total"]

            items_list = validated_order.get("items", [])
            if not items_list:
                return "Parece que no hay nada en tu orden. ¿Qué te gustaría pedir?"

            item_texts = []
            item_name_map = {i.id: i.name for cat in self.menu_data.categories for i in cat.items}
            item_name_map.update({c.id: c.name for c in self.menu_data.combos})

            for item_data in items_list:
                quantity = int(item_data.get("quantity", 1))
                item_id = item_data.get("item_id")
                name = item_name_map.get(item_id, "un artículo desconocido")
                
                item_text = f"{quantity} {name if quantity == 1 else name + 's'}"
                
                # Add combo components to the summary
                if 'combo_components' in item_data and item_data['combo_components']:
                    from collections import Counter
                    component_names = [comp.get('name', 'componente') for comp in item_data['combo_components']]
                    component_counts = Counter(component_names)
                    
                    # Format components with counts, e.g., "2 de Carne, 1 de Pollo"
                    components_str = ", ".join([f"{count} de {name}" for name, count in component_counts.items()])
                    item_text += f" con {components_str}"

                item_texts.append(item_text)

            order_summary_str = " y ".join(item_texts)

            return f"Ok, tu pedido es: {order_summary_str}. El total es de {int(total)} pesos. ¿Es correcto?"

        except Exception as e:
            logger.error(f"[SUMMARY ERROR] 💀 Failed to read order summary: {e}")
            return "Tuve un problema al verificar tu orden. ¿Podrías repetírmela, por favor?"

    async def finalize_order(self):
        """
        Finaliza la orden, envía la orden al backend de Wansoft y guarda la orden en un archivo.
        """
        # Check if already finalized to prevent duplicates
        if hasattr(self, '_order_finalized') and self._order_finalized:
            logger.warning("⚠️ Order already finalized, skipping duplicate finalization")
            return "Order already finalized"
        
        # Mark as finalized immediately to prevent race conditions
        self._order_finalized = True
        
        try:
            validation_result = await self.validator.validate_order(
                self.current_order_status
            )
            logger.info(f"[CONFIRMATION] 📝 Validation result: {validation_result}")

            if validation_result["valid"]:
                validated_order = validation_result["validated_order"]
                total = validated_order["summary"]["total"]

                logger.info(
                    f"[CONFIRMATION] 🥳🥳🥳 Successfully validated and logged order: {validated_order}"
                )

                # Log the confirmed order to a JSON file for testing
                await self._log_confirmed_order(validated_order)

                # Envío al backend de Wansoft
                try:
                    # Restructure payload for new Wansoft backend format
                    wansoft_payload = {
                        "business_id": WANSOFT_BUSINESS_ID,
                        "send_whatsapp": True,
                        "agent_order": {
                            "order_type": validated_order["order_type"],
                            "notes": validated_order["notes"],
                            "shipping_charge": 0.00,  # Always 0 for pickup orders
                            "items": validated_order["items"],
                            "summary": {
                                "subtotal": validated_order["summary"]["subtotal"],
                                "total": validated_order["summary"]["total"]
                            },
                            "customer": validated_order["customer"]
                        }
                    }
                    
                    async with httpx.AsyncClient() as client:
                        logger.info(
                            f"🚀 Enviando orden {validated_order['order_id']} al backend de Wansoft con business_id={WANSOFT_BUSINESS_ID}..."
                        )
                        response = await client.post(
                            WANSOFT_BACKEND_URL, json=wansoft_payload, timeout=30.0
                        )
                        response.raise_for_status()
                except Exception as e:
                    logger.error(f"🚨 Error al enviar orden al backend de Wansoft: {e}")
                    return f"Tu orden fue confirmada pero no se pudo enviar al punto de venta, no fue tu culpa no te preocupes, lo arreglaremos."

                # # Send confirmed order via messaging service
                # if self.current_order_status and self.current_order_status.user_phone:
                #     # Format items for WhatsApp
                #     items_list = validated_order.get("items", [])
                #     items_text_list = []
                #     item_name_map = {i.id: i.name for cat in self.menu_data.categories for i in cat.items}
                #     item_name_map.update({c.id: c.name for c in self.menu_data.combos})
                #     for item_data in items_list or []:
                #         quantity = int(item_data.get("quantity", 1))
                #         item_id = item_data.get("item_id")
                #         name = item_name_map.get(item_id, "un artículo desconocido")
                #         notes = item_data.get("notes")
                #         combo_components = item_data.get("combo_components")

                #         item_text = f"{quantity}x {name}"
                #         if combo_components:
                #             component_texts = []
                #             for comp in combo_components:
                #                 comp_name = comp.get("name", "componente desconocido")
                #                 component_texts.append(f"- {comp_name}")
                #             item_text += "\n" + "\n".join(component_texts)

                #         if notes:
                #             item_text += f" (Nota: {notes})"
                #         items_text_list.append(item_text)
                #     items_text_payload = ", ".join(items_text_list)

                #     await self.messaging_service.send_confirmed_order_manual(
                #         to_phone_number=self.current_order_status.user_phone,
                #         restaurant_name=self.menu_data.restaurant_name,
                #         order_id=validated_order.get("order_id", "N/A"),
                #         items_text=items_text_payload,
                #         total=total,
                #         order_type="pickup",
                #     )

                return f"¡Listo! En un momento empezamos tu orden. Si el teléfono desde el que nos marcas tiene WhatsApp, ahí te llegará tu ticket. ¡Gracias por tu preferencia!"
            else:
                errors = validation_result["errors"]
                logger.warning(
                    f"[CONFIRMATION] 🚫🚫🚫 Validation failed with errors: {errors}"
                )
                # Reset flag since validation failed and order wasn't actually finalized
                self._order_finalized = False
                return f"Espera, hay un problema: {'; '.join(errors)}. ¿Me ayudas a arreglarlo?"

        except Exception as e:
            logger.error(f"[CONFIRMATION ERROR] 💀💀💀 Order confirmation failed: {e}")
            # Reset flag on error to allow retry
            self._order_finalized = False
            return f"Déjame ver... parece que hay un problema con el sistema {e}. ¿Te repito tu orden?"

    async def _log_confirmed_order(self, validated_order: Dict[str, Any]) -> None:
        """
        Logs the confirmed order to a JSON file for testing purposes.
        This allows verification of the order format before connecting to restaurant backend.
        """
        try:
            # Create orders directory if it doesn't exist
            orders_dir = Path(__file__).parent.parent.parent / "orders"
            orders_dir.mkdir(exist_ok=True)

            # Create filename with timestamp
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"order_{timestamp}.json"
            filepath = orders_dir / filename

            # Prepare order data with metadata
            order_log = {
                "timestamp": datetime.now().isoformat(),
                "restaurant": self.menu_data.restaurant_name,
                "order": validated_order,
                "call_state": {
                    "user_name": (
                        self.current_order_status.user_name
                        if self.current_order_status
                        else None
                    ),
                    "user_phone": (
                        self.current_order_status.user_phone
                        if self.current_order_status
                        else None
                    ),
                    "raw_items": (
                        [
                            {
                                "name": item.item.model_dump_json(),
                                "quantity": item.quantity,
                                "description": item.notes,
                            }
                            for item in (self.current_order_status.order_items or [])
                        ]
                        if self.current_order_status
                        and self.current_order_status.order_items
                        else []
                    ),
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

    async def save_conversation_log(self, session_id: str) -> str:
        """Save the full conversation to a file when the call ends."""
        try:
            # Create calls directory if it doesn't exist
            calls_dir = Path(__file__).parent.parent.parent / "calls"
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
                "restaurant": self.menu_data.restaurant_name,
                "call_start_time": (
                    self.call_state.call_start_time.isoformat()
                    if self.call_state.call_start_time
                    else None
                ),
                "call_end_time": datetime.now().isoformat(),
                "call_duration_seconds": call_duration,
                "customer_info": {
                    "name": (
                        self.current_order_status.user_name
                        if self.current_order_status
                        else None
                    ),
                    "phone": (
                        self.current_order_status.user_phone
                        if self.current_order_status
                        else None
                    ),
                },
                "final_order": {
                    "items_count": (
                        len(self.current_order_status.order_items)
                        if self.current_order_status
                        and self.current_order_status.order_items
                        else 0
                    ),
                    "items": (
                        [
                            {
                                "name": item.item.model_dump_json(),
                                "quantity": item.quantity,
                                "description": item.notes,
                            }
                            for item in (self.current_order_status.order_items or [])
                        ]
                        if self.current_order_status
                        and self.current_order_status.order_items
                        else []
                    ),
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

            return json.dumps(conversation_data)

        except Exception as e:
            logger.error(
                f"[CONVERSATION LOG ERROR] 💀 Failed to save conversation: {e}"
            )

    async def transfer_call(
        self,
        reason: str,
        message_to_customer: str = "Un momento, te comunico con quien puede ayudarte mejor.",
        transfer_to: str = None
    ):
        """
        Transfer the call to a human agent when the customer requests it or escalation is needed.
        Note: This is NOT a @function_tool - it's called directly by Python code after BAML detection.

        Args:
            reason: The reason for the transfer (user_request, complaint, information_request, etc.)
            message_to_customer: Message to tell the customer before transfer
            transfer_to: Phone number to transfer to (format: tel:+1234567890)
        """
        logger.info(f"🔄 CALL TRANSFER REQUESTED - Reason: {reason}")
        logger.info(f"🔄 Transfer message: {message_to_customer}")

        # Log the transfer request
        self.log_conversation_turn("system", f"TRANSFER_REQUEST: {reason}")

        # Get transfer number from environment or use default
        if not transfer_to:
            import os
            transfer_to = "tel:" + os.getenv("TRANSFER_PHONE_NUMBER", "+528342870544")
            logger.info(f"📞 Using transfer number from env: {transfer_to}")

        try:
            from livekit import api, rtc
            from livekit.agents import get_job_context

            # Get job context (preferred method)
            ctx = get_job_context()
            if ctx is None:
                logger.error("❌ No job context available for transfer")
                return f"{message_to_customer} Hay un problema técnico con la transferencia. Una disculpa de verdad, puedes marcar directamente al {formatted_number}."

            # Find the SIP participant automatically
            sip_participant_identity = None
            try:
                response = await ctx.api.room.list_participants(
                    api.ListParticipantsRequest(room=ctx.room.name)
                )
                
                for p in response.participants:
                    if p.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP:
                        sip_participant_identity = p.identity
                        logger.info(f"📱 Found SIP participant: {sip_participant_identity}")
                        break
                
                if not sip_participant_identity:
                    logger.error("❌ No SIP participant found in room")
                    # For web clients, provide manual transfer number
                    transfer_number = transfer_to.replace("tel:", "")
                    formatted_number = " ".join(transfer_number.replace("+52", ""))
                    return f"Como estás en una sesión web, no puedo transferirte directamente. Por favor llama al {formatted_number} para hablar con un supervisor."
                    
            except Exception as e:
                logger.error(f"❌ Error finding SIP participant: {e}")
                return f"{message_to_customer} Hay un problema técnico con la transferencia. Una disculpa de verdad, puedes marcar directamente al {formatted_number}."

            logger.info(f"📋 Transfer request details:")
            logger.info(f"   - SIP Participant: {sip_participant_identity}")
            logger.info(f"   - Room: {ctx.room.name}")
            logger.info(f"   - Transfer to: {transfer_to}")

            # Execute transfer using JobContext API
            logger.info(f"🔄 Executing transfer with params:")
            logger.info(f"   - room_name: {ctx.room.name}")
            logger.info(f"   - participant_identity: {sip_participant_identity}")
            logger.info(f"   - transfer_to: {transfer_to}")
            logger.info(f"   - transfer_to (raw): {repr(transfer_to)}")
            
            await ctx.api.sip.transfer_sip_participant(
                api.TransferSIPParticipantRequest(
                    room_name=ctx.room.name,
                    participant_identity=sip_participant_identity,
                    transfer_to= transfer_to,
                    play_dialtone=True,
                )
            )
            
            logger.info(f"✅ TRANSFER SUCCESSFUL to {transfer_to}")
            
            return f"{message_to_customer} Te estoy transfiriendo ahora."
            
        except Exception as e:
            error_msg = str(e)
            logger.error(f"❌ Transfer failed: {e}")
            logger.error(f"   Error type: {type(e).__name__}")
            
            # Check if this is a non-SIP participant
            if "no SIP session" in error_msg:
                logger.warning("⚠️ Transfer only works for SIP/phone participants")
                logger.info("📱 This appears to be a web/SDK client, not a phone call")
                
                # For web clients, we can't do a real transfer
                # Instead, provide the transfer number to call directly
                transfer_number = transfer_to.replace("tel:", "")
                logger.info(f"📞 Providing direct number for manual transfer: {transfer_number}")
                
                # Format number with spaces for better TTS reading
                # Convert +528342870544 to "+5 2 8 3 4 2 8 7 0 5 4 4"
                formatted_number = " ".join(transfer_number.replace("+52", ""))
                
                # Log context
                logger.info("📋 Transfer context (web client):")
                logger.info(f"   - Customer: {self.current_order_status.user_name if self.current_order_status else 'Unknown'}")
                logger.info(f"   - Order items: {len(self.current_order_status.order_items) if self.current_order_status and self.current_order_status.order_items else 0}")
                logger.info(f"   - Transfer reason: {reason}")
                logger.info(f"   - Transfer to: {transfer_to} -> formatted: {formatted_number}")
                
                return f"Como estás en una sesión web, no puedo transferirte directamente. Por favor llama al {formatted_number} para hablar con un supervisor."
            
            # Log context for other errors
            logger.info("📋 Transfer context:")
            logger.info(f"   - Customer: {self.current_order_status.user_name if self.current_order_status else 'Unknown'}")
            logger.info(f"   - Phone: {self.current_order_status.user_phone if self.current_order_status else 'Unknown'}")
            logger.info(f"   - Current Order: {len(self.current_order_status.order_items) if self.current_order_status and self.current_order_status.order_items else 0} items")
            logger.info(f"   - Reason: {reason}")

            transfer_number = transfer_to.replace("tel:", "") if transfer_to else ""
            formatted_number = " ".join(list(transfer_number.replace("+52", "")))

            return f"Lo siento, no pude comunicarte debido a un problema técnico. Marca directamente al {formatted_number}. Una disculpa."
