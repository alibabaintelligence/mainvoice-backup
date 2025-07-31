import json
import asyncio
import logging
import httpx
from pathlib import Path
from datetime import datetime
from typing import Dict, Any, List, Optional

from livekit.agents import Agent, function_tool, RunContext
from rapidfuzz import process

from ..models.order import CallState, OrderItem, ComboComponent
from ..services.menu_matcher import MenuMatcher
from ..services.order_validator import OrderValidator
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
        
        # BAML migration: store conversation and order status
        self.current_conversation: Optional[Conversation] = None
        self.current_order_status: Optional[OrderStatus] = None

        # Now, build instructions and initialize the parent
        instructions = self._build_instructions()
        super().__init__(instructions=instructions)

    def update_conversation_and_order_status(
        self,
        conversation: Conversation,
        order_status: OrderStatus
    ) -> None:
        """
        Save the current conversation and order status for BAML processing.
        This method will be used during the migration from function calls to BAML.
        """
        self.current_conversation = conversation
        self.current_order_status = order_status

    def _build_instructions(self) -> str:
        """
        BAML Prompt. TODO: BAML Modular API
        """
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
- En su lugar, usa oraciones fluidas: "Tenemos empanadas de carne, atún, y queso, entre otras."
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

# CONVERSACIÓN RECIENTE (SOLO PARA DAR NATURALIDAD, **NO** ES FUENTE DE VERDAD)
{self.current_conversation}

# ESTADO ACTUAL CONFIRMADO SOBRE LA ORDEN
{self.current_order_status}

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
Cuando el cliente quiere confirmar el pedido, si ya cuenta con:
- Al MENOS 1 item en el estado de la orden
- La informacion del cliente
Ya le puede dar un mensaje de confirmacion "Tu orden esta lista, gracias por tu preferencia."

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
        """

    def _build_instructions_legacy(self) -> str:
        """
        Builds a "voice-first" system prompt, optimized for a live conversation.
        """
        restaurant_name = self.menu_data.restaurant_name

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
        for category in self.menu_data.categories:
            instructions += f"\n# {category.name}\n"
            for item in category.items:
                instructions += f"- {item.name}\n"

        instructions += "\n\n COMBOS DISPONIBLES"
        if self.menu_data.combos:
            for combo in self.menu_data.combos:
                instructions += f"\n# {combo.name}\n"
                instructions += f"- {combo.description}\n"
                instructions += f"- {combo.price}\n"
                instructions += f"- {combo.available_modifiers}\n"
                instructions += f"- {combo.required_components}\n"

        instructions += "\n\n# MODIFICADORES DISPONIBLES (Para combos)\n"
        if self.menu_data.modifiers:
            soda_options = self.menu_data.modifiers[0].options
            soda_list = ", ".join([option.name for option in soda_options])
        else:
            soda_list = "No hay refrescos disponibles"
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
        instructions += f"  - TELÉFONO: {self.call_state.user_phone or '[[PENDIENTE]]'}\n"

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

        if cantidad <= 0:
            cantidad = 1

        async with self.call_state._lock:
            match = self.menu_matcher.fuzzy_match_menu_item(nombre_item)

            if not match:
                logger.warning(
                    f"⚠️  No se encontró match para '{nombre_item}' en el menú."
                )

                suggestions = self.menu_matcher.suggest_similar_items(nombre_item)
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
                    desc_parts: List[str] = []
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
            target_item = self.menu_matcher.find_best_match(item_a_modificar, self.call_state.items)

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
                for c in self.menu_data.categories
                if c.name == "Empanadas individuales"
                for item in c.items
            ]
            soda_options = self.menu_data.modifiers[0].options if self.menu_data.modifiers else []

            all_component_names = [emp.name for emp in empanada_list] + list(
                [option.name for option in soda_options]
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
                    if matched_name in [emp.name for emp in empanada_list]:
                        tipos_a_modificar.add("empanada")
                    elif matched_name in [option.name for option in soda_options]:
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
                if matched_name in [emp.name for emp in empanada_list]:
                    emp_obj = next(
                        emp for emp in empanada_list if emp.name == matched_name
                    )
                    for _ in range(cantidad):
                        target_item.combo_components.append(
                            ComboComponent(
                                name=emp_obj.name,
                                item_id=emp_obj.id,
                                type="empanada",
                            )
                        )
                    logger.info(
                        f"[seleccionar_componentes] ✅ Componente de empanada agregado: {cantidad}x {matched_name}"
                    )

                elif matched_name in [option.name for option in soda_options]:
                    soda_id = next(
                        option.id
                        for option in soda_options
                        if option.name == matched_name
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
                missing_parts: List[str] = []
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
            target_item = self.menu_matcher.find_best_match(item_a_modificar, self.call_state.items)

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
            target_item = self.menu_matcher.find_best_match(descripcion_item, self.call_state.items)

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

            info_parts: List[str] = []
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
        missing_info: List[str] = []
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

    async def finalize_order(self):
        """
        Finaliza la orden, envía la orden al backend de Wansoft y guarda la orden en un archivo.
        """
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