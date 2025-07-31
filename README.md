# Advanced Restaurant Voice Agent

This project implements a sophisticated, voice-first AI agent named "Ana," designed to take food orders over the phone for a restaurant. It's built using the LiveKit Agents framework, Python, and Groq for fast LLM responses.

The primary goal of this agent is to provide a seamless and natural conversational experience, making the user feel as though they are talking to a friendly and competent human cashier.

## The Core Design

This agent is not a simple chatbot. It is a stateful, tool-driven application that maintains a precise understanding of the conversation and the order at all times.

### The Instruction Cycle: The Agent's "Thought Process"

For every single turn of the conversation, the agent goes through a rapid instruction cycle to decide what to do next. This is the key to its natural and dynamic behavior.

1.  **Listen & Transcribe**: The agent actively listens using Voice Activity Detection (VAD) and transcribes the user's speech to text in real-time using a Speech-to-Text (STT) service.
2.  **Build Context**: This is the most critical step. The agent constructs a detailed "prompt package" to send to the Large Language Model (LLM). This package contains:
    *   **System Instructions**: A master prompt that defines the agent's persona ("Ana, a friendly Mexican cashier"), the complete restaurant menu, and strict rules for behavior.
    *   **Current State**: An up-to-the-second snapshot of the customer's order, their name, and their phone number.
    *   **Recent Actions**: A short history of the last few tools the agent has used (e.g., "Added 1 hamburger to the order").
    *   **Recent Conversation**: The last 6 turns of the conversation (3 from the user, 3 from the agent) to give the LLM immediate conversational context.
    *   **Available Tools**: A list of all the actions the agent can perform (like `add_to_order`), formatted so the LLM knows what its capabilities are.
    *   **User's Message**: The final piece is the user's most recent transcribed sentence.
3.  **LLM Decision**: This entire package is sent to the LLM (Groq), which makes a single, small decision:
    *   Should I say something back to the user?
    *   Or, should I use one of my tools to change the order?
4.  **Execute Action**:
    *   If the LLM provides a text response, the agent speaks it to the user using a Text-to-Speech (TTS) service.
    *   If the LLM chooses a tool, the agent executes the corresponding Python function. This function modifies the agent's internal state, and the entire cycle immediately runs again to generate a new, state-aware response (e.g., "Okay, I've added that to your order. Anything else?").

### The Agent's Memory: State Management (`CallState`)

The agent's coherence comes from its state, which is managed in a Python dataclass called `CallState`. This is its "short-term memory" for the duration of the call. It reliably stores:
*   The customer's name and phone number.
*   A precise list of all items in the order, including quantities and special requests.
*   A complete log of the conversation.

### The Agent's Abilities: Tools

The agent's actions are defined as Python functions marked with a `@function_tool()` decorator. These are not just canned responses; they are robust functions that manipulate the agent's state. Key tools include:
*   `add_to_order`: Adds a new item to the `CallState`.
*   `modify_order`: Changes an existing item in the `CallState`.
*   `remove_from_order`: Removes an item or reduces its quantity in the `CallState`.
*   `update_customer_info`: Saves the user's contact details to the `CallState`.
*   `confirm_order`: The final, critical step. This tool performs a rigorous validation of the entire order, calculates the final price, and saves the order to a JSON file for the restaurant's Point-of-Sale (POS) system.

## Agent Priorities & The Ideal Experience

The agent is optimized for a **voice-first experience**. The priorities are:
1.  **Naturality**: The agent should speak in short, natural phrases. The user should be able to interrupt at any time, and the agent should handle it gracefully.
2.  **Accuracy**: The state management and tool-based logic ensure that the final order is exactly what the user requested, even if they changed their mind multiple times.
3.  **Efficiency**: The conversation should be quick and to the point, guiding the user to a confirmed order without unnecessary dialogue.

The most worthwhile experience is one where the user forgets they are talking to an AI. They can speak naturally, use colloquialisms, and trust that the agent understands and correctly records their order.

## Key Advantages Over a Simple Agent

This agent's architecture offers significant advantages over a simpler approach where the entire conversation is sent to an LLM to get a single structured JSON output at the end.

| Feature                  | This Advanced Agent                                                                                             | Simple "Summarizer" Agent                                                                                             |
| ------------------------ | --------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| **Conversational Flow**  | **Fluid & Dynamic.** Can handle interruptions and complex, multi-step requests ("add a burger, no wait, make it two, and remove the onions from the first one"). | **Brittle & Scripted.** Fails if the user deviates from a simple, linear path. Cannot handle interruptions gracefully. |
| **Efficiency & Speed**   | **Highly Efficient.** The LLM makes small, fast decisions on each turn. The core logic lives in fast Python code. | **Inefficient.** Sending the entire, ever-growing conversation history on every turn is slow and expensive (high token usage). |
| **Accuracy & Reliability** | **Extremely Reliable.** The order state is managed deterministically in Python. There is no chance of the agent "forgetting" an item. | **Error-Prone.** Relies on the LLM's ability to perfectly parse a long, complex conversation at the end. Can easily miss details or "hallucinate" items. |
| **Complex Logic**        | **Robust.** Critical logic, like order validation and price calculation, is handled by dedicated, predictable Python code (`OrderValidator`). | **Unreliable.** All logic is handled by the LLM, which is non-deterministic and can make mistakes in calculations or validation. |
| **User Experience**      | **Natural and forgiving.** Feels like talking to a competent human.                                              | **Robotic and frustrating.** The user must be careful what they say and cannot easily correct mistakes.                |

## How to Run

### Prerequisites
*   Python 3.11+
*   Git

### 1. Setup the Project
Clone the repository to your local machine.

### 2. Install Dependencies
It is highly recommended to use a Python virtual environment.

```bash
# Create a virtual environment
python -m venv venv

# Activate the environment
# On Windows:
venv\Scripts\activate
# On macOS/Linux:
# source venv/bin/activate

# Install the required packages
pip install -r requirements.txt
```

### 3. Configure Environment Variables
The agent requires API keys for various services.
1.  Make a copy of the `.env.example` file and rename it to `.env.local`.
2.  Open `.env.local` and fill in your secret keys. This file is git-ignored, so your keys will remain private.
    *   `LIVEKIT_URL`
    *   `LIVEKIT_API_KEY`
    *   `LIVEKIT_API_SECRET`
    *   `GROQ_API_KEY`
    *   `DEEPGRAM_API_KEY`
    *   *(and any others you choose to use)*

### 4. Run Locally for Development
To run the agent on your local machine with hot-reloading (automatically restarts when you save code changes), use the `dev` command:

```bash
python run.py dev
```

### 5. Run for Production (Docker & Fly.io)
The included `Dockerfile` is configured to run the agent in production mode. It uses the `start` command, which is more stable and efficient for a deployed environment.

```dockerfile
# Run the agent  
CMD ["python", "run.py", "start"]
```

### 6. Additional Execution Options

The refactored application now supports multiple execution modes:

```bash
# Production mode: HTTP server + LiveKit agent (recommended for deployment)
python run.py start

# Development mode: LiveKit agent only (recommended for local development)
python run.py dev

# Web server only: Just the HTTP health check server (useful for testing)
python run.py web
```

When deploying to a service like Fly.io, you must set the same environment variables from your `.env.local` file as "secrets" in your Fly.io application settings.

## Project Structure

The application has been refactored from a single `agent.py` file into a well-structured FastAPI application:

```
app/
├── main.py                 # FastAPI application & main entry point
├── models/                 # Data models (CallState, OrderItem, etc.)
├── services/               # Business logic (agent, validation, matching)
├── config/                 # Configuration & constants  
├── utils/                  # Utility functions
└── livekit/               # LiveKit-specific code
```

This structure improves maintainability, testability, and follows FastAPI best practices while preserving 100% of the original functionality.