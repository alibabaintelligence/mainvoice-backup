# Restaurant Agent LLM Tester

A completely independent testing framework for the restaurant agent that allows you to test LLM reasoning without STT/TTS, simulating voice calls through text input.

## Features

- **Text-only testing**: No audio processing, fast and efficient
- **Multiple LLM providers**: Support for OpenAI, Google (Gemini), and Groq
- **Interactive CLI**: Simulate voice calls through text conversation
- **Automated testing**: Run test suites with assertions
- **LiveKit testing framework**: Based on official LiveKit testing documentation

## Installation

1. Navigate to the test_llm directory:
```bash
cd test_llm
```

2. Install dependencies:
```bash
pip install -r requirements.txt
```

3. Set up your environment:
```bash
python -m test_llm.cli setup
```

## Configuration

Set your API keys as environment variables:

```bash
# For OpenAI
export OPENAI_API_KEY="your_openai_api_key"

# For Google (Gemini)
export GOOGLE_API_KEY="your_google_api_key"

# For Groq
export GROQ_API_KEY="your_groq_api_key"
```

## Usage

### Interactive Testing

Start an interactive session to simulate a voice call:

```bash
# Using Google Gemini (default)
python -m test_llm.cli interactive

# Using OpenAI
python -m test_llm.cli interactive --provider openai

# Using Groq
python -m test_llm.cli interactive --provider groq
```

During the interactive session, you can:
- Type messages as if you're talking to the agent
- Type `state` to see the current agent state
- Type `history` to see conversation history
- Type `clear` to clear conversation history
- Type `exit` to end the session

### Automated Testing

Run automated test cases:

```bash
# Using Google Gemini (default)
python -m test_llm.cli test

# Using OpenAI
python -m test_llm.cli test --provider openai

# Using Groq
python -m test_llm.cli test --provider groq
```

### Custom Menu and Test Files

```bash
# Use custom menu file
python -m test_llm.cli interactive --menu-path /path/to/menu.json

# Use custom test cases
python -m test_llm.cli test --test-file /path/to/test_cases.json
```

## File Structure

```
test_llm/
├── __init__.py
├── __main__.py
├── agent.py              # Simplified restaurant agent for testing
├── test_framework.py     # LiveKit testing framework implementation
├── cli.py               # CLI interface
├── requirements.txt     # Dependencies
└── README.md           # This file
```

## Test Cases Format

The test cases are defined in JSON format:

```json
[
  {
    "name": "greeting_test",
    "input": "Hola",
    "expected_intent": "greeting",
    "expected_behavior": "Should respond with a friendly greeting and ask about pickup or delivery"
  },
  {
    "name": "pickup_confirmation",
    "input": "Es para recoger",
    "expected_intent": "pickup_confirmation",
    "expected_behavior": "Should confirm pickup and ask for party size"
  }
]
```

## Menu Format

The menu data should be in JSON format:

```json
{
  "restaurant_name": "Todo Empanadas",
  "restaurant_id": "test_restaurant",
  "items": [
    {
      "id": "carne_tradicional",
      "name": "Carne Tradicional",
      "price": 25,
      "category": "empanadas"
    }
  ],
  "combos": [
    {
      "id": "combo_goleador",
      "name": "Combo Goleador",
      "price": 60,
      "description": "2 empanadas + bebida"
    }
  ]
}
```

## Example Session

```
🤖 Restaurant Agent Tester - GOOGLE
==================================================
Type 'exit' to end the conversation.
Type 'state' to see current agent state.
Type 'history' to see conversation history.
Type 'clear' to clear conversation history.
==================================================

🤖 Agent: ¡Hola! Bienvenido a Todo Empanadas, te atiende Ana. ¿Tu pedido es para recoger o a domicilio?

👤 You: Es para recoger

🤖 Agent: Perfecto, es para recoger. ¿Para cuántas personas es el pedido?

👤 You: Para 2 personas

🤖 Agent: Para dos o tres personas, les recomiendo la Promoción de Media Docena, que incluye 6 empanadas a elegir. ¿Qué te gustaría ordenar?

👤 You: ¿Qué empanadas tienen?

🤖 Agent: Tenemos empanadas de carne tradicional, humita, y champiñones, entre otras. ¿Cuál prefieres?

👤 You: state

📊 Current Agent State:
📊 CallState Snapshot:
  Cliente: N/A | Tel: N/A
  Items en la orden:
  - (Pedido vacío)
  Confirmada: No
```

## Development

This testing framework is based on the [LiveKit Agents Testing Documentation](https://docs.livekit.io/agents/build/testing/) and provides:

- **AgentSession**: For managing agent lifecycle
- **RunResult**: For analyzing conversation turns
- **Assertions**: For validating agent behavior
- **Mocking**: For testing edge cases

The framework allows you to test agent reasoning, tool usage, error handling, and conversation flow without the complexity of audio processing.

## Troubleshooting

### API Key Issues
Make sure your API keys are set correctly:
```bash
echo $OPENAI_API_KEY
echo $GOOGLE_API_KEY
echo $GROQ_API_KEY
```

### Menu File Issues
Ensure your menu.json file is valid JSON and contains the required fields.

### Test File Issues
Make sure your test_cases.json file follows the correct format with name, input, and expected_behavior fields.

## License

This testing framework is part of the restaurant agent project and follows the same license terms.

