class Conversation {
    messages Message[]
}

class Message {
    role "user" | "assistant"
    content string
}

function GenerateResponseMessage(conversation: Conversation, menu: Menu) -> Message {
    client GEMINI_FLASH_LITE_2_5
    prompt #"
        Generate a response message for the conversation.
        The conversation is:
        {{ conversation }}
        The menu is:
        {{ menu }}
    "#
}