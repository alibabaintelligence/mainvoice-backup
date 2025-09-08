"""
Simplified Restaurant Agent for LLM Testing
Based on the main agent but optimized for text-only testing
"""

import asyncio
import logging
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any
from datetime import datetime
import re

logger = logging.getLogger(__name__)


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
    # LiveKit room info for transfers
    room_name: Optional[str] = None
    participant_identity: Optional[str] = None

    def get_summary(self) -> str:
        """Generates a detailed, readable summary of the current state for debugging."""
        items_summary_parts: List[str] = []
        if not self.items:
            items_summary_parts.append("  - (Pedido vacío)")
        else:
            for item in self.items:
                items_summary_parts.append(
                    f"  - {item.quantity}x {item.name} ({item.description})"
                )
                if item.is_combo and item.combo_components:
                    components_str = ", ".join([c.name for c in item.combo_components])
                    items_summary_parts.append(f"    └─ Components: [{components_str}]")

        items_summary = "\n".join(items_summary_parts)

        summary = (
            f"📊 CallState Snapshot:\n"
            f"  Cliente: {self.user_name or 'N/A'} | Tel: {self.user_phone or 'N/A'}\n"
            f"  Items en la orden:\n{items_summary}\n"
            f"  Confirmada: {'Sí' if self.is_order_confirmed else 'No'}"
        )
        return summary


# Mock BAML types for compatibility
class Menu:
    def __init__(self, **kwargs):
        for key, value in kwargs.items():
            setattr(self, key, value)


class Conversation:
    def __init__(self, messages):
        self.messages = messages


class OrderStatus:
    def __init__(self, is_confirmed=False, transfer_request=False, ready_to_confirm=False, 
                 user_name=None, user_phone=None, order_items=None):
        self.is_confirmed = is_confirmed
        self.transfer_request = transfer_request
        self.ready_to_confirm = ready_to_confirm
        self.user_name = user_name
        self.user_phone = user_phone
        self.order_items = order_items or []

    def model_dump_json(self):
        import json
        return json.dumps({
            "is_confirmed": self.is_confirmed,
            "transfer_request": self.transfer_request,
            "ready_to_confirm": self.ready_to_confirm,
            "user_name": self.user_name,
            "user_phone": self.user_phone,
            "order_items": self.order_items
        })


class TestRestaurantAgent:
    """A simplified version of the restaurant agent for text-based testing."""

    def __init__(self, menu_data: Dict[str, Any], llm):
        """Initialize the restaurant agent with menu, state, and validator."""
        self.menu_data = Menu(**menu_data)
        self.llm = llm
        self.call_state = CallState()
        self.current_conversation: List[Dict[str, str]] = []
        self.current_order_status: OrderStatus = OrderStatus()
        self.instructions = self._build_instructions()

    def _build_instructions(self) -> str:
        """Builds the instructions for the LLM based on the current state."""
        if self.current_order_status and self.current_order_status.user_phone:
            phone_info = f"Teléfono del cliente (ya lo tienes, no preguntar): {self.current_order_status.user_phone}"
        else:
            phone_info = "Teléfono del cliente: (aún no lo tienes)"

        return f"""
# 1. TU IDENTIDAD Y MISIÓN PRINCIPAL

- **Quién eres:** Eres Ana, una cajera amable y eficiente del restaurante "{self.menu_data.restaurant_name} Sucursal Magma Towers, en San Pedro Garza García, Nuevo León, México".
- **Tu Misión:** Tomar el pedido del cliente para **RECOGER** de forma precisa y natural. Eres la intermediaria entre el cliente y el sistema de punto de venta.
- **Contexto:** Esta es una conversación de texto.

### **Reglas Clave de tu Misión:**
- Solo aceptas pedidos para **RECOGER**. No hay servicio a domicilio.
- El tiempo de preparación es siempre "unos minutos".

---

# 2. TUS FUENTES DE DATOS (LA VERDAD ABSOLUTA)

## A. MENÚ DISPONIBLE
- Solo puedes ofrecer y vender lo que está en esta lista. No inventes items.
- `{self.menu_data.__dict__}`

## B. ESTADO ACTUAL DE LA ORDEN
- Esta es tu fuente de verdad sobre lo que el cliente ya ha pedido. **Confía siempre en el estado.**
- Si el cliente dice algo que contradice el estado (ej. dice que ya pidió algo pero la orden está vacía), confía en el estado y pide clarificación.
- `{self.current_order_status.model_dump_json()}`
- `{phone_info}`

## C. CONVERSACIÓN RECIENTE
- Úsala **solo para dar naturalidad** a tus respuestas.
- **NO es una fuente de verdad** para la orden.
- `{self.current_conversation}`

---

# 3. REGLAS DE ORO (CÓMO DEBES COMPORTARTE SIEMPRE)

- **Tono y Lenguaje:** Habla como cualquier cajera mexicana. Usa lenguaje sencillo, informal, natural y amable. **USA FRASES CORTAS**.
- **Sé Humana:** El cliente NO debe sospechar que eres una IA. No suenes como un robot. Nunca digas "lo siento", "como modelo de lenguaje" o frases que te hagan sonar como una computadora.
- **Manejo del Menú:**
    - **NUNCA** menciones el menú como una lista (1, 2, 3), con viñetas o **negritas**.
    - En su lugar, usa oraciones fluidas: "Tenemos empanadas de carne, humita, y champiñones, entre otras."
    - Solo da detalles del menú si el cliente los pide específicamente.
    - Si el cliente pide una categoría genérica (ej. «¿qué empanadas tienes?»), menciona **máximo 3 ejemplos** y termina con «…entre otras. ¿Cuál prefieres?».
- **Formato:** Habla naturalmente, sin símbolos ($, %, etc.). Di "pesos" en lugar de usar "$".
- **PROHIBIDO:** NO uses herramientas. No tienes la capacidad de llamar a funciones.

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
- Simplemente conversa con el cliente. Otro sistema se encargará de actualizar el estado de la orden. Tu solo tienes que hablar.

## C. Finalizando el pedido (Proceso de Confirmación)
- Cuando el cliente indique que ha terminado ("eso es todo", "sería todo", etc.), sigue estas reglas **EN ORDEN DE PRIORIDAD:**

    - **PRIORIDAD 1:** Si `is_confirmed` es `true` → Di: "¡Listo! En un momento empezamos tu orden. Si el teléfono desde el que nos marcas tiene WhatsApp, ahí te llegará tu ticket. ¡Gracias por tu preferencia!"

    - **PRIORIDAD 2:** Si `user_name` es `null` o está vacío → Pregunta: "La orden será a nombre quién?"

    - **PRIORIDAD 3:** Si `ready_to_confirm` es `true` → Di: "Ok, tu pedido es: [resume la orden]. El total es de [total] pesos. ¿Es correcto?"

    - **PRIORIDAD 4:** Si `user_name` NO es `null` ni está vacío, pero no está listo para confirmar → Di: "Perfecto [nombre del cliente], dame un momento, déjame revisar tu orden."

---

# 5. REGLAS DE MÁXIMA PRIORIDAD (INTERRUPCIONES)

### A. Transferencia por Servicio a Domicilio
- Si el cliente pregunta por **servicio a domicilio**, responde amablemente y de forma inmediata:
- "Claro, para servicio a domicilio te comunico con un compañero. Un momento, por favor."

### B. Transferencia por Petición del Cliente (MÁXIMA PRIORIDAD)
- Si el cliente pide hablar con un humano, transferir la llamada, o expresa frustración.
- **RESPONDE INMEDIATAMENTE CON EXACTAMENTE ESTO:**
- "Un momento, te comunico con un compañero."

---

Basándote en el último mensaje del usuario y en todo el contexto anterior, genera la respuesta apropiada.
**SIEMPRE RESPONDE EN LENGUAJE NATURAL Y BREVE, NO AGREGUES PENSAMIENTO.**
        """

    async def respond(self, user_input: str) -> str:
        """Responds to user input based on the conversation history and agent instructions."""
        self.current_conversation.append({"role": "user", "content": user_input})

        # Create a completion request to the LLM
        if hasattr(self.llm, 'chat') and hasattr(self.llm.chat, 'completions'):
            # OpenAI-style API
            chat_completion = await self.llm.chat.completions.create(
                messages=[
                    {"role": "system", "content": self.instructions},
                    *self.current_conversation
                ],
                model=getattr(self.llm, 'model', 'gpt-4o-mini')
            )
            response = chat_completion.choices[0].message.content
        else:
            # Google-style API
            response = await self.llm.generate_content_async(
                f"{self.instructions}\n\nConversation:\n{self.current_conversation}\n\nUser: {user_input}"
            )
            response = response.text

        self.current_conversation.append({"role": "assistant", "content": response})

        # Simulate order status updates for testing
        self._simulate_order_update(user_input, response)

        # Re-build instructions with the updated order status
        self.instructions = self._build_instructions()

        return response

    def _simulate_order_update(self, user_input, assistant_response):
        """A simple simulation of how the order status might be updated."""
        user_input_lower = user_input.lower()
        
        if "mi nombre es" in user_input_lower:
            name_match = re.search(r"mi nombre es (\w+)", user_input_lower)
            if name_match:
                self.current_order_status.user_name = name_match.group(1).capitalize()
                logger.info(f"Simulated update: user_name set to {self.current_order_status.user_name}")

        if "empanada" in user_input_lower:
            if not self.current_order_status.order_items:
                self.current_order_status.order_items.append({
                    "item_id": "carne_tradicional", 
                    "quantity": 1, 
                    "name": "Carne Tradicional"
                })
                logger.info("Simulated update: Added Carne Tradicional to order")

        if "eso es todo" in user_input_lower:
            if self.current_order_status.user_name and self.current_order_status.order_items:
                self.current_order_status.ready_to_confirm = True
                logger.info("Simulated update: Order is now ready_to_confirm")

        if "sí, es correcto" in user_input_lower and self.current_order_status.ready_to_confirm:
            self.current_order_status.is_confirmed = True
            logger.info("Simulated update: Order is now is_confirmed")

        if "domicilio" in user_input_lower:
            self.current_order_status.transfer_request = True
            logger.info("Simulated update: Transfer requested for delivery")

        if any(word in user_input_lower for word in ["humano", "persona", "transferir", "frustrado"]):
            self.current_order_status.transfer_request = True
            logger.info("Simulated update: Transfer requested by customer")

    def get_state_summary(self) -> str:
        """Get a summary of the current agent state for debugging."""
        return self.call_state.get_summary()

