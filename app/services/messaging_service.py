import logging
from typing import Dict, Any, List, Optional
import httpx
import re
import copy

from ..config.settings import WHATSAPP_BACKEND_URL

logger = logging.getLogger(__name__)

class MessagingService:
    _E164_RE = re.compile(r"^\+[1-9]\d{7,14}$")

    def _normalize_e164(self, phone_number: str, default_country_code: str = "52") -> str:
        """
        Best-effort normalization to E.164.
        - Strips spaces, dashes, parentheses
        - Accepts numbers already in +E.164
        - Converts leading '00' to '+'
        - If no '+' prefix and 10 digits, assumes MX (+52)
        - If starts with country code digits, prefixes '+'
        """
        if not phone_number:
            return phone_number
        digits = re.sub(r"[^0-9+]", "", phone_number)
        if digits.startswith("+"):
            return digits if self._E164_RE.match(digits) else digits
        if digits.startswith("00"):
            candidate = "+" + digits[2:]
            return candidate
        just_digits = re.sub(r"\D", "", digits)
        if len(just_digits) == 10:
            return "+" + default_country_code + just_digits
        if just_digits.startswith(default_country_code):
            return "+" + just_digits
        # Fallback: prefix '+'
        return "+" + just_digits

    async def _simulate_post_request(self, endpoint: str, data: Dict[str, Any]):
        """Deprecated: Keep for backward compatibility if needed."""
        logger.info(f"[DEPRECATED] Simulating POST request to {endpoint} body_keys={list(data.keys())}")
        return {"message_id": "wa_simulated", "status": "queued"}

    async def send_confirmed_order_manual(
        self,
        to_phone_number: str,
        restaurant_name: str,
        order_id: str,
        items_text: str,
        total: float,
        order_type: str,
    ) -> Dict[str, Any]:
        """
        Sends a manually formatted order confirmation to a specified phone number.
        """
        base = WHATSAPP_BACKEND_URL.rstrip("/")
        url = f"{base}/send-confirmed-order-manual"
        payload: Dict[str, Any] = {
            "to_phone_number": self._normalize_e164(to_phone_number),
            "restaurant_name": restaurant_name,
            "order_id": order_id,
            "items_text": items_text,
            "total": f"${total:.2f}",
            "order_type": order_type,
        }

        logger.info(
            f"POST {url} to={to_phone_number} order_id={order_id}"
        )
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(url, json=payload)
            try:
                resp.raise_for_status()
            except Exception:
                logger.error(
                    f"Failed to send manual confirmed order: status={resp.status_code} body={resp.text[:500]}"
                )
                raise
            data = resp.json()
            logger.info(f"Manual confirmed order queued message_id={data.get('message_id')}")
            return data