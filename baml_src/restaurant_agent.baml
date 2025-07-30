// BAML Configuration for Restaurant Voice Assistant
// This replaces the LLM function calling with structured BAML prompts

// Define the possible user intents
enum UserIntent {
    AddToOrder
    ModifyOrder
    RemoveFromOrder
    ConfirmOrder
    AskQuestion
    UpdateCustomerInfo
    Greeting
    Goodbye
}

// Define order item types
enum ItemType {
    Empanada
    Combo
    Beverage
    Side
}

// Current order state structure
class OrderState {
    customer_name string?
    customer_phone string?
    items OrderItem[]
    confirmed bool
    total_amount float?
}

class OrderItem {
    name string
    quantity int
    description string
    item_type ItemType
    modifications string[]?
}

// Action output structure
class RestaurantAction {
    intent UserIntent
    item_name string?
    quantity int @description("Number of items, default 1")
    modifications string[]?
    customer_name string?
    customer_phone string?
    confidence float @description("Confidence level 0-1")
    response_text string @description("Natural response in Spanish")
}

// Main function to determine user intent and extract information
function DetermineUserIntent(
    user_input: string,
    current_order: OrderState,
    menu_context: string
) -> RestaurantAction {
    client GPT4Turbo // Can also use Groq, Claude, etc.
    
    prompt #"
        {{ _.role("system") }}
        Eres Ana, cajera del restaurante "Todo Empanadas". Tu trabajo es entender lo que quiere el cliente
        y extraer la información estructurada necesaria para procesar su pedido.
        
        MENÚ DISPONIBLE:
        {{ menu_context }}
        
        ESTADO ACTUAL DEL PEDIDO:
        Cliente: {{ current_order.customer_name or "No proporcionado" }}
        Teléfono: {{ current_order.customer_phone or "No proporcionado" }}
        Items en la orden:
        {% if current_order.items %}
        {% for item in current_order.items %}
        - {{ item.quantity }}x {{ item.name }} ({{ item.description }})
        {% endfor %}
        {% else %}
        - (Pedido vacío)
        {% endif %}
        Confirmado: {{ "Sí" if current_order.confirmed else "No" }}
        
        INSTRUCCIONES:
        1. Analiza la entrada del usuario y determina su intención principal
        2. Extrae información específica como nombres de productos, cantidades, modificaciones
        3. Genera una respuesta natural en español mexicano, informal y amigable
        4. NO inventes productos que no estén en el menú
        5. Si algo no está claro, marca confidence menor a 0.8
        
        {{ ctx.output_format }}
        
        {{ _.role("user") }}
        ENTRADA DEL CLIENTE: {{ user_input }}
    "#
}

// Function to validate order completeness
function ValidateOrderCompletion(order: OrderState) -> bool {
    client GPT4Turbo
    
    prompt #"
        {{ _.role("system") }}
        Determina si esta orden está completa y lista para confirmar.
        
        Una orden está completa si:
        1. Tiene al menos un item
        2. Todos los combos tienen sus componentes seleccionados (sin "PENDIENTE")
        3. Tiene información del cliente (nombre y teléfono)
        
        ORDEN A VALIDAR:
        Cliente: {{ order.customer_name or "FALTA" }}
        Teléfono: {{ order.customer_phone or "FALTA" }}
        Items:
        {% if order.items %}
        {% for item in order.items %}
        - {{ item.quantity }}x {{ item.name }}: {{ item.description }}
        {% endfor %}
        {% else %}
        - (Sin items)
        {% endif %}
        
        {{ ctx.output_format }}
    "#
}

// Function to generate natural responses
function GenerateNaturalResponse(
    action_taken: string,
    order_state: OrderState,
    context: string?
) -> string {
    client GPT4Turbo
    
    prompt #"
        {{ _.role("system") }}
        Eres Ana, cajera mexicana de "Todo Empanadas". Genera una respuesta natural y conversacional.
        
        CARACTERÍSTICAS DE TU PERSONALIDAD:
        - Hablas de manera informal y amigable
        - Usas expresiones mexicanas naturales
        - Eres paciente y servicial
        - No suenas como robot o IA
        - Frases cortas para conversación telefónica
        
        ACCIÓN REALIZADA: {{ action_taken }}
        
        ESTADO ACTUAL:
        {% if order_state.items %}
        Items en orden:
        {% for item in order_state.items %}
        - {{ item.quantity }}x {{ item.name }}
        {% endfor %}
        {% else %}
        - Pedido vacío
        {% endif %}
        
        {% if context %}
        CONTEXTO ADICIONAL: {{ context }}
        {% endif %}
        
        Genera UNA respuesta corta y natural en español mexicano.
        NO uses asteriscos, negritas, o formato especial.
        NO menciones que eres IA.
        
        {{ _.role("user") }}
        Responde naturalmente a esta situación.
    "#
}

// Function for menu item fuzzy matching
function FindBestMenuMatch(
    spoken_item: string,
    available_items: string[]
) -> string? {
    client GPT4Turbo
    
    prompt #"
        {{ _.role("system") }}
        Encuentra la mejor coincidencia entre lo que dijo el cliente y los items del menú.
        
        ITEMS DISPONIBLES:
        {% for item in available_items %}
        - {{ item }}
        {% endfor %}
        
        REGLAS:
        1. Si hay una coincidencia clara, devuelve el nombre exacto del menú
        2. Si no hay coincidencia razonable, devuelve null
        3. Considera variaciones comunes (ej: "carne" puede ser "Carne Picante")
        4. Ignora artículos y preposiciones
        
        {{ _.role("user") }}
        Cliente dijo: "{{ spoken_item }}"
        
        Devuelve solo el nombre exacto del item del menú o null.
    "#
}

// Error handling and clarification
class ClarificationRequest {
    need_clarification bool
    question string?
    suggested_options string[]?
}

function RequestClarification(
    user_input: string,
    current_context: string
) -> ClarificationRequest {
    client GPT4Turbo
    
    prompt #"
        {{ _.role("system") }}
        Determina si necesitas hacer una pregunta de clarificación al cliente.
        
        CONTEXTO ACTUAL: {{ current_context }}
        ENTRADA DEL CLIENTE: {{ user_input }}
        
        Necesitas clarificación si:
        - El cliente mencionó algo ambiguo
        - No está claro qué producto quiere
        - Falta información importante
        
        {{ ctx.output_format }}
    "#
}

// Configuration for different LLM providers
client<llm> GPT4Turbo {
    provider openai
    options {
        model "gpt-4o-mini"
        api_key env.OPENAI_API_KEY
    }
}

client<llm> ClaudeHaiku {
    provider anthropic
    options {
        model "claude-3-5-haiku-20241022"
        api_key env.ANTHROPIC_API_KEY
    }
} 