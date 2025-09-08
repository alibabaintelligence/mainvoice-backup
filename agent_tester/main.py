
import asyncio
import json
import argparse
import os
import logging

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

# Dynamically import agent and llm libraries
try:
    from agent import RestaurantAgent
    import google.generativeai as genai
    from groq import AsyncGroq
    from openai import AsyncOpenAI
except ImportError as e:
    logging.error(f"Failed to import necessary libraries: {e}")
    logging.error("Please make sure you have installed the required packages from requirements.txt")
    exit(1)

def load_menu(menu_path: str = "menu.json") -> dict:
    """Loads the menu from a JSON file."""
    try:
        with open(menu_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        logging.error(f"Menu file not found at: {menu_path}")
        exit(1)
    except json.JSONDecodeError:
        logging.error(f"Failed to decode JSON from: {menu_path}")
        exit(1)

def get_llm_client(provider: str):
    """Initializes and returns the LLM client based on the provider."""
    api_key = None
    if provider == "google":
        api_key = os.getenv("GOOGLE_API_KEY")
        if not api_key:
            raise ValueError("GOOGLE_API_KEY environment variable not set.")
        genai.configure(api_key=api_key)
        return genai.GenerativeModel('gemini-1.5-flash')
    elif provider == "groq":
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            raise ValueError("GROQ_API_KEY environment variable not set.")
        return AsyncGroq(api_key=api_key)
    elif provider == "openai":
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise ValueError("OPENAI_API_KEY environment variable not set.")
        return AsyncOpenAI(api_key=api_key)
    else:
        raise ValueError(f"Unsupported LLM provider: {provider}")

async def main():
    """Main function to run the command-line agent tester."""
    parser = argparse.ArgumentParser(description="Test the restaurant agent with different LLMs.")
    parser.add_argument(
        "--provider",
        type=str,
        default="google",
        choices=["google", "groq", "openai"],
        help="The LLM provider to use."
    )
    args = parser.parse_args()

    logging.info(f"Using LLM provider: {args.provider}")

    try:
        llm_client = get_llm_client(args.provider)
    except ValueError as e:
        logging.error(e)
        return

    menu_data = load_menu()
    agent = RestaurantAgent(menu_data=menu_data, llm=llm_client)

    print("Restaurant Agent CLI Tester")
    print("Type 'exit' to end the conversation.")
    print("-------------------------------------")

    # Initial greeting from the agent
    initial_response = await agent.respond("Hola")
    print(f"Agent: {initial_response}")

    while True:
        try:
            user_input = input("You: ")
            if user_input.lower() == 'exit':
                print("Ending conversation.")
                break

            agent_response = await agent.respond(user_input)
            print(f"Agent: {agent_response}")

        except KeyboardInterrupt:
            print("\nEnding conversation.")
            break
        except Exception as e:
            logging.error(f"An error occurred: {e}")
            break

if __name__ == "__main__":
    # To run this, you need to have your API keys set as environment variables:
    # export GOOGLE_API_KEY="your_google_api_key"
    # export GROQ_API_KEY="your_groq_api_key"
    # export OPENAI_API_KEY="your_openai_api_key"
    asyncio.run(main())
