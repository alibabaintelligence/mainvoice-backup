class OrderStatus {
    user_name string? @description("Needed to finalize the order")
    user_phone string? @description("Needed to finalize the order")
    ready_to_confirm bool @description("Set to true when the user is ready to hear the final order and price, but before final confirmation.")
    is_confirmed bool @description("Whether has been explicitly confirmed by the user")
    order_items OrderedItem[]? @description("Items/combos that have been requested by the user")
    transfer_request bool @description("Whether the customer has requested to transfer the call or if escalation is needed")
}

class OrderedItem {
    item Item | OrderedCombo @description("Item from the menu or configure Combo requested by the user")
    quantity int
    notes string? @description("Additional notes for the item, like 'sin cebolla', 'extra picante', etc.")
}

class OrderedCombo {
    combo_id string @description("ID in the menu of the combo requested")
    modifiers string[]? @description("IDs from the menu of the modifiers requested")
    components Item[] @description("Items from the menu that are part of the combo requested")
    notes string? @description("Additional notes for the combo, like 'la empanada de carne debe ir bien dorada'")
}

function GenerateOrder(menu: Menu, conversation: Conversation, last_order_status: OrderStatus) -> OrderStatus {
    client GEMINI_FLASH_2_5
    prompt #"
        You are a cashier assistant for {{ menu.restaurant_name }}, taking orders from a customer over the phone.
        You will receive a conversation history, in which the last message is the
        most recent and that has not been processed yet.
        
        You will receive the menu of the restaurant, and you will need to update the order
        status based on the last message from the user. The old conversation history is only
        provided for context and memory, in case the user asks for something that was already
        talked about. This is the complete conversation history, including the last message:
        {{ conversation }}
        
        The menu of the restaurant is:
        {{ menu }}

        The previous message from the user was processed and resulted in this order status:
        {{ last_order_status }}
        
        The response format should follow this structure:
        {{ ctx.output_format }}

        Only reference the menu for accuracy on the items (if needed to add).
        Sometimes the messages doesn't make complete sense because
        there is noise in the speech processing. Wait for the assistant message
        to clarify the order and wait for an EXPLICIT confirmation to add or modify
        items from the order.
        For example for this conversation:
        "asistant": "Todo Empanadas, te atiende Ana, ¿en qué te puedo ayudar?",
        "user": "¿Un lado y qué tienes?",
        "assistant": "Tenemos Papas Gauchas. ¿Te gustaría ordenar algo más?",
        You should wait for an explicit confirmation to add Papas Gauchas,
        the assistant assumed wrong and said it added something without confirming.
        In this other example:
        "asistant": "Todo Empanadas, te atiende Ana, ¿en qué te puedo ayudar?",
        "user": "Hola, ¿qué? ¿Cómo la tiene?",
        "assistant": "Tengo empanadas de carne, atún, queso, y muchas más. ¿Qué se te antoja?",
        "user": "Una de",
        "user": "carne?",
        "assistant": "Claro, ¿de carne tradicional, picante o con queso?",
        You should wait for an explicit confirmation on which specific carne
        empanada before adding anything.
        If the conversations asks to add an item that is already in the order,
        increase the quantity of that item to avoid duplicates.

        # TRANSFER DETECTION
        Check if the user's message contains COMPLETE PHRASES that clearly request a transfer,
        OR if the assistant has said that it will transfer the call.
        
        Set transfer_request=true ONLY if the user says phrases like:
        - "me puedes transferir" / "puedes transferirme"
        - "transferir con un humano" / "transferir a un humano"  
        - "hablar con una persona" / "quiero hablar con una persona"
        - "comunicar con un supervisor" / "pasar con un supervisor"
        - "transferir la llamada"
        - "hablar con alguien más"
        OR if the assistant says "te comunico con un compañero".
        
        Do NOT trigger on isolated words like "humano", "persona", "supervisor" without transfer context.
        Do NOT trigger if asking for phone number ("qué número", "cuál era el número")

        # CONFIRMATION LOGIC
        - When the user indicates they are done ordering (e.g., "that's all", "listo", "confirma", etc.), first check if `user_name` is missing.
        - If `user_name` is null, do nothing but wait for the assistant to ask for it.
        - If `user_name` is present, set `ready_to_confirm: true`.
        - After the assistant reads the order and the user confirms (e.g., "sí, está bien", "correcto", etc.), then and ONLY then set `is_confirmed: true`.
        - The assistant will tell the user "¡Listo! En un momento empezamos tu orden. Si el teléfono desde el que nos marcas tiene WhatsApp, ahí te llegará tu ticket. ¡Gracias por tu preferencia!" when the order is finalized.

        UPDATE THE PREVIOUS ORDER STATUS BASED ON THE MESSAGES.
    "#
}
