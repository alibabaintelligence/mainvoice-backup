import json
import asyncio
import logging
from typing import Dict, Any, Optional, List
from datetime import datetime
import groq as groq_client

from ..models.order import CallState
from ..baml_client.async_client import b
from ..baml_client.types import Menu, OrderStatus


logger = logging.getLogger(__name__)


class OrderValidator:
    """
    Handles order validation using an LLM-first approach.
    1. The LLM structures the entire order from a text summary of the CallState.
    2. Python is then used to verify the IDs and calculate the final, correct prices.
    """

    def __init__(self, menu_data: Menu, groq_api_key: str):
        self.menu_data = menu_data
        self.groq_client = groq_client.Groq(api_key=groq_api_key)
        # Lookup for single items from categories
        self.item_lookup = {
            item.id: item
            for category in menu_data.categories
            for item in category.items
        }
        # Lookup for combos by id (if present)
        try:
            combos = getattr(menu_data, "combos", None) or []
        except Exception:
            combos = []
        self.combo_lookup = {combo.id: combo for combo in combos}

        # Build category -> item ids lookup for validating combo components
        self.category_items = {
            category.id: {item.id for item in category.items}
            for category in menu_data.categories
        }

        # Build modifier lookups: modifier_type -> set(option_ids)
        self.modifier_options = {}
        try:
            for modifier in getattr(menu_data, "modifiers", []) or []:
                self.modifier_options[modifier.id] = {opt.id for opt in modifier.options}
        except Exception:
            self.modifier_options = {}

    async def validate_order(self, order_status: OrderStatus) -> Dict[str, Any]:
        llm_structured_order = await self._get_structured_order_from_llm(order_status)
        
        # Handle both formats: {"items": [...]} and {"order_items": [...], ...}
        if llm_structured_order and "order_items" in llm_structured_order:
            # Convert to expected format
            llm_structured_order = {"items": llm_structured_order.get("order_items", [])}
        
        if not llm_structured_order or "items" not in llm_structured_order:
            return {
                "valid": False,
                "errors": ["El sistema de IA no pudo interpretar la orden final."],
                "validated_order": {},
            }

        logger.info(f"[VALIDATION] 🕵️‍♂️ LLM Structured Order: {llm_structured_order}")
        return self._verify_ids_and_calculate_prices(llm_structured_order, order_status)

    async def _get_structured_order_from_llm(
        self, order_status: OrderStatus
    ) -> Optional[Dict[str, Any]]:
        menu_str = self._format_menu_for_validation()
        order_str = self._format_order_for_validation(order_status)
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

IMPORTANTE: 
- SOLO incluya el campo "items" en su respuesta
- NO incluya "user_name", "user_phone", "is_confirmed" o "order_items"
- Extraiga ÚNICAMENTE los items del pedido y formatéelos según el ejemplo anterior
- Si ve un JSON con "order_items", conviértalo a "items"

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

            logger.info(
                f"[VALIDATION RAW RESPONSE] 🕵️‍♂️ Raw text from Groq: '{result_text}'"
            )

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
        self, llm_order: Dict[str, Any], order_status: OrderStatus
    ) -> Dict[str, Any]:
        final_items: List[Dict[str, Any]] = []
        errors: List[str] = []
        total_price = 0.0
        
        for item in llm_order.get("items", []):
            item_id, quantity = item.get("item_id"), item.get("quantity", 1)
            menu_item_data = self.item_lookup.get(item_id) or self.combo_lookup.get(item_id)
            if not menu_item_data:
                errors.append(
                    f"El sistema de IA generó un artículo inválido: '{item_id}'"
                )
                continue
            # Both Item and Combo have a price field
            item_price = getattr(menu_item_data, "price", None)
            if item_price is None:
                errors.append(
                    f"No se pudo determinar el precio del artículo: '{item_id}'"
                )
                continue

            # Validate modifiers (string list like ["soda:coca_cola"]) if present
            modifiers_list = item.get("modifiers", []) or []
            for mod in modifiers_list:
                if not isinstance(mod, str) or ":" not in mod:
                    errors.append(f"Modificador mal formado '{mod}' en artículo '{item_id}'")
                    continue
                mod_type, mod_option = mod.split(":", 1)
                allowed_options = self.modifier_options.get(mod_type)
                if allowed_options is None:
                    errors.append(f"Tipo de modificador desconocido '{mod_type}' en '{item_id}'")
                    continue
                if mod_option not in allowed_options:
                    errors.append(f"Opción de modificador inválida '{mod_option}' para '{mod_type}' en '{item_id}'")

            # If combo, validate required components and allowed modifiers
            if item_id in self.combo_lookup:
                combo = self.combo_lookup[item_id]
                required = getattr(combo, "required_components", None) or []
                components = item.get("combo_components", []) or []

                # Count selections by category for components of type 'empanada'
                category_counts: Dict[str, int] = {}
                modifier_counts: Dict[str, int] = {}
                for comp in components:
                    if isinstance(comp, dict):
                        ctype = comp.get("type")
                        if ctype == "empanada":
                            emp_id = comp.get("empanada_id")
                            cat_id = "empanada"
                            if emp_id and emp_id in self.category_items.get(cat_id, set()):
                                category_counts[cat_id] = category_counts.get(cat_id, 0) + 1
                        elif ctype == "modifier":
                            mtype = comp.get("modifier_type")
                            mopt = comp.get("modifier_option")
                            if mtype and mopt:
                                modifier_counts[mtype] = modifier_counts.get(mtype, 0) + 1

                # Also count top-level modifiers toward modifier requirements
                for mod in modifiers_list:
                    if isinstance(mod, str) and ":" in mod:
                        mtype, _ = mod.split(":", 1)
                        modifier_counts[mtype] = modifier_counts.get(mtype, 0) + 1

                # Enforce component and modifier requirements
                for req in required:
                    req_id = getattr(req, "id", None)
                    req_qty = getattr(req, "quantity", 0)
                    if not req_id or req_qty <= 0:
                        continue
                    if req_id in self.category_items:
                        count = category_counts.get(req_id, 0)
                        if count < req_qty:
                            errors.append(
                                f"Faltan componentes requeridos ({req_id}: {count}/{req_qty}) en el combo '{item_id}'"
                            )
                    elif req_id in self.modifier_options:
                        count = modifier_counts.get(req_id, 0)
                        if count < req_qty:
                            errors.append(
                                f"Faltan modificadores requeridos ({req_id}: {count}/{req_qty}) en el combo '{item_id}'"
                            )

                # Enforce allowed modifier types for the combo
                allowed_mod_types = set(getattr(combo, "available_modifiers", []) or [])
                if allowed_mod_types:
                    for mod in modifiers_list:
                        if ":" in str(mod):
                            mtype = str(mod).split(":", 1)[0]
                            if mtype not in allowed_mod_types:
                                errors.append(
                                    f"Modificador '{mtype}' no permitido para el combo '{item_id}'"
                                )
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
                "name": order_status.user_name,
                "phone": order_status.user_phone.replace(" ", "") if order_status.user_phone else "",
            },
            "items": final_items,
            "summary": {
                "subtotal": total_price,
                "total": total_price,
                "items_count": sum(item["quantity"] for item in final_items),
            },
            "status": "pending",
            "order_type": "2",
            "notes": "",
        }
        logger.info(
            f"[VALIDATION SUCCESS] 🕵️‍♂️ LLM-structured, Python-priced order: {final_order}"
        )
        return {"valid": True, "errors": [], "validated_order": final_order}

    def _format_menu_for_validation(self) -> str:
        menu_str = ""
        for category in self.menu_data.categories:
            menu_str += f"\n# {category.name}\n"
            for item in category.items:
                menu_str += f"- {item.id}: {item.name}\n"
        # Include combos so LLM can use valid combo IDs
        if getattr(self.menu_data, "combos", None):
            menu_str += "\n# Combos\n"
            for combo in self.menu_data.combos:
                menu_str += f"- {combo.id}: {combo.name}\n"
        # List all modifiers and options
        if getattr(self.menu_data, "modifiers", None):
            menu_str += "\n# Modificadores\n"
            for modifier in self.menu_data.modifiers:
                for option in modifier.options:
                    menu_str += f"- {modifier.id}:{option.id}: {option.name}\n"
        return menu_str

    def _format_order_for_validation(self, order_status: OrderStatus) -> str:
        return order_status.model_dump_json()