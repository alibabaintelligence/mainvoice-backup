class Conversation {
    messages Message[]
}

class Message {
    role "user" | "assistant"
    content string
}