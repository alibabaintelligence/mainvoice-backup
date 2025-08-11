import asyncio
import logging
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any
from datetime import datetime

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