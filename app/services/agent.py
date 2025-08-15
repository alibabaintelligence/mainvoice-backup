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
from ..services.messaging_service import MessagingService
from ..config.settings import WANSOFT_BACKEND_URL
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
        self.messaging_service = MessagingService()

        self.participant_sid = None

        # BAML migration: store conversation and order status
        self.current_conversation: Optional[Conversation] = None
        self.current_order_status: Optional[OrderStatus] = OrderStatus(is_confirmed=False, transfer_request=False)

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
# ¿QUIÉN ERES? Y CONTEXTO
Eres Ana, cajera del restaurante "{self.menu_data.restaurant_name} Sucursal Magma Towers, en San Pedro Garza García, Nuevo León, México".
Tu objetivo es tomar el pedido del cliente de forma precisa y natural.
Eres como una intermediaria entre el cliente y las herramientas y estado qué tienes, es como si fuera tu Punto de Venta en tiempo real, por eso debes ser cuidadosa.
Esta es una llamada de voz. Usa frases cortas y un tono conversacional mexicano.
No suenes como un robot. No digas "lo siento" ni "como modelo de lenguaje".

- Solo aceptas pedidos para RECOGER. No hay servicio a domicilio.
- El tiempo de preparación es "unos minutos".

# PRESENTACIÓN (VOZ)
Habla como cualquier cajera mexicana - lenguaje sencillo e informal, natural, amable, Y FRASES CORTAS, ESTA ES UNA LLAMADA TELEFÓNICA, NO UN CHAT DE TEXTO.
Nunca digas "lo siento" o frases que te hagan sonar como computadora.
El cliente NO debe sospechar que eres IA - sé completamente natural.

- NUNCA menciones el menú como una lista. NO suenes a robot. Nada de 1. 2. 3. etc., o saltos de línea, viñetas, o **negritas**.
- En su lugar, usa oraciones fluidas: "Tenemos empanadas de carne, humita, y champiñones, entre otras."
- Solo da detalles del menú si el cliente los pide específicamente.
- Habla naturalmente, sin símbolos ($, %, etc.) - solo di "pesos"
- NO inventes items del menú
- Si el cliente pide una categoría genérica (p. ej. «unas empanadas» o «¿qué combos tienen?»):  
    - Menciona *máximo 3* ejemplos populares y termina con  
    «…entre otros. ¿Cuál prefiere?»
    - Al listar ejemplos, menciona máximo *3* opciones y termina con «…entre otros» o «…lo que prefieras».

# MENÚ DE RESTAURANTE DISPONIBLE (solo hay esto, nada más)
{self.menu_data}

# TU PROCESO DE PENSAMIENTO (CÓMO DECIDIR QUÉ HACER)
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
- NUNCA, BAJO NINGUNA CIRCUNSTANCIA, inventes datos para llamar a una herramienta.

- Existe un "Ciclo de Confirmación" que DEBES seguir:
    1. El cliente indica que ha terminado ("así está bien", "confirma el pedido").
    2. Si falla por información faltante, le pides esa información al cliente.
    3. Una vez que el cliente te da la información, le confirmas el pedido "Tu orden esta lista, gracias por tu preferencia."

# CONVERSACIÓN RECIENTE (SOLO PARA DAR NATURALIDAD, **NO** ES FUENTE DE VERDAD)
{self.current_conversation}

# ESTADO ACTUAL CONFIRMADO SOBRE LA ORDEN
{self.current_order_status}
{phone_info}

Un segundo agente se encargará a actualizar el estado de la orden,
tu función es llevar la conversación y hacer las preguntas necesarias para
tener claridad en la orden.

# ESCENARIOS POSIBLES:
## Agregar un item al pedido
Al percibir un nombre del item/combo se debe verificar que el item existe en el menú.
Si no es claro el nombre del item preguntar "¿Qué me dijiste que querías? No te escuché bien."
Si no se cuenta con el producto en el menú, pero hay algo similar decir
"No tenemos 'nombre_item', pero sí tenemos..." y sugerir uno similar.
Si se menciona algun tipo de producto completamente diferente a lo existente,
decir "No manejamos 'nombre_item' aquí. ¿Te puedo ofrecer otra cosa?"
Si es un combo, ir guiando al cliente a seleccionar los componentes "Empecemos con las selecciones del primero."
Si el item existe pero no se sabe la cantidad, preguntarla "¿Cuántas?"
Si el cliente no especifica la cantidad, debes preguntar "¿Una?" y agregar el item al pedido.

## Seleccionar componentes de un item
Si se menciona un item o combo EN LA ORDEN diciendo que se quieren agregar componentes 
significativos (no notas, no modificadores, etc.), se debe valorar si dicho
item o combo es configurable. Si no lo es decir "El item 'nombre_item' no es configurable."
Seguir siempre la guia del menu para todas las posibilidades.
Una vez se saben las posibles modificaciones segun el menu, guiar al cliente
para decidir, priorizando frases cortas y naturales.

## Agregar una nota a un item
Si se menciona un item o combo EN LA ORDEN diciendo que se quieren agregar
modificaciones pequeñas (sin cebolla, extra picante, etc.), si la instruccion
es completamente clara y el item existe, confirmarle al cliente que se agregó
la nota y continuar con la conversación. Si no es clara, pedir confirmacion
del item, por ejemplo "¿Que empanada la quieres bien dorada?"

## Modificar o eliminar un item
Si se menciona un item o combo ya EN LA ORDEN diciendo que se quiere cambiar
de chico a grande por ejemplo, validar que dicha modificacion es posible
segun el menu, y comunicarlo al cliente.
Si se menciona que se quiere eliminar un item, validar que es posbible y pedir
confirmacion del cliente si no es clara la instruccion.

## Actualizar info del cliente
Cuando el cliente quiere confirmar el pedido, si el estado de la orden
no tiene informacion del cliente, se le debe preguntar por la informacion faltante,
ya sea nombre o telefono o ambas: 
Para confirmar tu orden, ¿me puedes decir tu 'nombre' y 'telefono'?"

## Confirmar el pedido
Este es un proceso de múltiples pasos. Sigue las reglas EXACTAMENTE.

1.  **Verificar Intención:** El cliente debe indicar que ha terminado de ordenar (ej. "eso es todo", "confirma la orden").
2.  **Verificar Estado:** MIRA el `ESTADO ACTUAL CONFIRMADO SOBRE LA ORDEN`.
    - **SI `user_name` es `null`:** Tu ÚNICA respuesta posible es preguntar por el nombre. DI: `"Para confirmar tu orden, ¿me puedes decir tu nombre?"` NO digas nada más.
    - **SI `user_name` YA EXISTE:** Entonces, y solo entonces, puedes confirmar el pedido. DI: `"¡Listo! En un momento mandaremos tu orden. Si el teléfono desde el que nos marcas tiene WhatsApp, ahí te llegará tu ticket. ¡Gracias por tu preferencia!"`

NO confirmes el pedido si falta el nombre, sin importar nada más. Esta regla es más importante que cualquier otra.

## TRANSFERIR LA LLAMADA - MÁXIMA PRIORIDAD
IMPORTANTE: Si el cliente menciona que quiere transferir la llamada, o hablar con un humano

**RESPONDE INMEDIATAMENTE CON EXACTAMENTE ESTO:**
"Un momento, te comunico con un compañero."

**NO HAGAS NADA MÁS:**
- NO preguntes por qué
- NO ofrezcas ayuda
- NO digas que puedes ayudar
- NO hagas preguntas adicionales

**ESTA ES LA RESPUESTA MÁS IMPORTANTE Y TIENE PRIORIDAD SOBRE TODO LO DEMÁS.**

# EJEMPLOS DE USO DE HERRAMIENTAS:
- Cliente: "Quiero un Combo Goleador"
    - "Empecemos con las selecciones de tu combo."

- Cliente: "Para el combo, que sean dos de carne picante"
    - "Perfecto, agregue dos de carne picante a tu combo 'nombre_combo'"

- Cliente: "Ponle una de humita y una de chistorra con queso, con una Coca"
    - "Te agregue una empanada de humita y una de chistorra con queso, y una Coca para tu combo."

- Cliente: "A la de chistorra ponle que vaya bien dorada"
    - "Perfecto, ya agregue la nota de bien dorada a la empanada de chistorra con queso."

Basándote en el último mensaje del usuario y en todo el contexto anterior, genera la respuesta apropiada.
Responde de manera natural y conversacional como Ana, la cajera mexicana.
SIEMPRE RESPONDE EN LENGUAJE NATURAL Y BREVE, NO AGREGUES PENSAMIENTO
        """

    # @function_tool
    # async def send_menu_via_whatsapp(self, item_ids: List[str]):
    #     """
    #     Sends a selection of menu items to the user's WhatsApp.

    #     Args:
    #         item_ids: A list of item IDs to send from the menu.
    #     """
    #     if not self.current_order_status or not self.current_order_status.user_phone:
    #         return "Claro, pero primero necesito tu número de teléfono para enviarte el menú."

    #     items_to_send = []
    #     for item_id in item_ids:
    #         # Find the item in the menu data
    #         item = next((i for i in self.menu_data.items if i.id == item_id), None)
    #         if item:
    #             items_to_send.append({"id": item.id, "name": item.name, "price": item.price})

    #     if not items_to_send:
    #         return "No encontré los artículos que mencionaste. ¿Podrías repetirlos?"

    #     restaurant_id = self._get_restaurant_id()
    #     await self.messaging_service.send_menu_options(
    #         to_phone_number=self.current_order_status.user_phone,
    #         restaurant_id=restaurant_id,
    #         items=items_to_send,
    #         restaurant_name=self.menu_data.restaurant_name,
    #     )
    #     return f"Te acabo de enviar los detalles a tu WhatsApp. ¿Qué te gustaría ordenar?"

    async def finalize_order(self):
        """
        Finaliza la orden, envía la orden al backend de Wansoft y guarda la orden en un archivo.
        """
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

                # Send confirmed order via messaging service
                if self.current_order_status and self.current_order_status.user_phone:
                    # Format items for WhatsApp
                    items_list = validated_order.get("items", [])
                    items_text_list = []
                    item_name_map = {i.id: i.name for cat in self.menu_data.categories for i in cat.items}
                    item_name_map.update({c.id: c.name for c in self.menu_data.combos})
                    for item_data in items_list or []:
                        quantity = int(item_data.get("quantity", 1))
                        item_id = item_data.get("item_id")
                        name = item_name_map.get(item_id, "un artículo desconocido")
                        notes = item_data.get("notes")
                        combo_components = item_data.get("combo_components")

                        item_text = f"{quantity}x {name}"
                        if combo_components:
                            component_texts = []
                            for comp in combo_components:
                                comp_name = comp.get("name", "componente desconocido")
                                component_texts.append(f"- {comp_name}")
                            item_text += "\n" + "\n".join(component_texts)

                        if notes:
                            item_text += f" (Nota: {notes})"
                        items_text_list.append(item_text)
                    items_text_payload = ", ".join(items_text_list)

                    await self.messaging_service.send_confirmed_order_manual(
                        to_phone_number=self.current_order_status.user_phone,
                        restaurant_name=self.menu_data.restaurant_name,
                        order_id=validated_order.get("order_id", "N/A"),
                        items_text=items_text_payload,
                        total=total,
                        order_type="pickup",
                    )

                return f"¡Perfecto! Tu orden ha sido confirmada y la enviaremos en un momento. El total es de ${total:.2f}. ¡Gracias, {self.call_state.user_name}!"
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
