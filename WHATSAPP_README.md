# LiveKit → WhatsApp Messaging API

Public base URL: [https://livekit-whatsapp-backend.fly.dev/](https://livekit-whatsapp-backend.fly.dev/)

- Health: `GET /health` → `{ "status": "ok", "whatsapp_send_enabled": bool }`
- Send order confirmation: `POST /send-confirmed-order`
- Generic sender: `POST /send-message` (text/template/image/document/interactive)

Note: Phone numbers must be E.164 (e.g. `+15551234567`). Outside the 24‑hour session window, use a pre‑approved template instead of free‑form text.

---

## Send Confirmed Order
Endpoint: `POST /send-confirmed-order`

Sends a formatted WhatsApp text message with emojis and bold styling. If the backend has valid WhatsApp Cloud API credentials, it sends a real message and returns a `wamid`. Otherwise, it simulates.

Request body (minimal):
```json
{
  "to_phone_number": "+15551234567",
  "restaurant_id": "todo_empanadas",
  "restaurant_name": "Todo Empanadas",
  "order_details": {
    "order_id": "TEST-ORD-1",
    "items": [
      { "item_id": "emp_carne_picante", "quantity": 2, "price": 35.0 }
    ],
    "summary": { "total": 70.0 },
    "order_type": "pickup"
  }
}
```

Curl example (production):
```bash
curl -X POST https://livekit-whatsapp-backend.fly.dev/send-confirmed-order \
  -H "Content-Type: application/json" \
  -d '{
    "to_phone_number": "+15551234567",
    "restaurant_id": "todo_empanadas",
    "restaurant_name": "Todo Empanadas",
    "order_details": {
      "order_id": "TEST-ORD-1",
      "items": [
        { "item_id": "emp_carne_picante", "quantity": 2, "price": 35.0 }
      ],
      "summary": { "total": 70.0 },
      "order_type": "pickup"
    }
  }'
```

Response (success):
```json
{ "message_id": "wamid.HBgL...", "status": "queued" }
```

Template vs free‑form
- If the backend has `WHATSAPP_ORDER_TEMPLATE_NAME` configured, it will send a WhatsApp template message (recommended for new users/outside 24h).
- If not configured, it sends a free‑form text (works only within 24h of user’s last message).

What the recipient sees
- A concise message including: restaurant name, confirmation number, list of items (with quantities/modifiers), and total.

---

## Create the Order Confirmation Template (Meta)
Use WhatsApp Manager in your Meta Business account:

1) Go to WhatsApp Manager → Account → Message templates → Create template
2) Choose Category: Utility (or Transactional), Language: `es`, Name: `order_confirmation_v1`
3) Recommended components
   - Header: None (leave empty)
   - Body (with 5 placeholders in this order — the backend fills them). Include more static text and emojis to reduce the variables/text ratio and make it friendlier:
```
📞🧾 Confirmación de pedido

✅ Gracias por comprar en *{{1}}*!
Hemos recibido tu solicitud y estamos preparando todo para ti.
🆔 *#{{2}}* .

🔎 Detalles de orden a continuación:

Tipo de pedido es ({{3}})

🍽️ Productos:
{{4}}

💵 Importe total:
*{{5}}*

🤖 Este es un mensaje automático; 🔐 por favor, no compartas datos sensibles.
```

Sample placeholder values for template submission:
- {{1}}: Todo Empanadas
- {{2}}: ORD-2025-000123
- {{3}}: Para recoger  (alternativa: Entrega)
- {{4}}: 2× Carne Picante\n1× Combo Goleador
- {{5}}: $190.00
   - Footer (optional): `🙌 Gracias por tu preferencia`
4) Submit for approval and wait for status “Approved”.

Configure the backend to use the template:
```
WHATSAPP_ORDER_TEMPLATE_NAME=order_confirmation_v1
WHATSAPP_TEMPLATE_LANGUAGE=es
```

References: WhatsApp template guidelines and 24‑hour window policy
- Message templates (Meta): https://developers.facebook.com/docs/whatsapp/message-templates/
- 24‑hour rule explainers: https://www.enchant.com/whatsapp-business-platform-24-hour-rule and https://support.infobip.com/docs/whatsapp/message-types-and-templates/message-types

---

## Generic Sender (Optional)
Endpoint: `POST /send-message`

Schema (subset):
```json
{
  "to_phone_number": "+15551234567",
  "message_type": "text|template|image|document|interactive",
  "content": "Hola!",                     
  "template_name": "order_confirmation_v1", 
  "language": "es",                        
  "components": {...},                      
  "media_url": "https://...",              
  "caption": "opc",                         
  "header": "opc",                          
  "buttons": [...],                          
  "sections": [...]                          
}
```

Examples
- Text
```bash
curl -X POST https://livekit-whatsapp-backend.fly.dev/send-message \
  -H "Content-Type: application/json" \
  -d '{"to_phone_number":"+15551234567","message_type":"text","content":"Hola!"}'
```

- Template (for conversations outside 24h window)
```bash
curl -X POST https://livekit-whatsapp-backend.fly.dev/send-message \
  -H "Content-Type: application/json" \
  -d '{
    "to_phone_number":"+15551234567",
    "message_type":"template",
    "template_name":"order_confirmation_v1",
    "language":"es",
    "components": {
      "body": {
        "parameters": [
          {"type":"text","text":"Todo Empanadas"},
          {"type":"text","text":"TEST-ORD-1"},
          {"type":"text","text":"$70.00"}
        ]
      }
    }
  }'
```

---

## Logging and Errors
- Success: `{ "message_id": "wamid...", "status": "queued" }`
- Errors return HTTP `4xx/5xx` with a JSON body detailing the provider error.

---

## Other Docs
- Local development/testing: `docs/LOCAL_DEV.md`
- Deployment (Fly.io): `docs/DEPLOY.md`

## Notes
- Container listens on port 8080 for Fly.io.
- Uses Gunicorn with Uvicorn workers in production.
