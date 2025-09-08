"""
Example usage of the Restaurant Agent LLM Tester
"""

import asyncio
import json
from test_framework import RestaurantAgentTester, InteractiveTester


async def example_interactive_session():
    """Example of running an interactive session."""
    
    # Load menu data
    with open("menu.json", "r") as f:
        menu_data = json.load(f)
    
    # Start interactive session with Google Gemini
    tester = InteractiveTester(menu_data)
    await tester.start_interactive_session("google")


async def example_automated_tests():
    """Example of running automated tests."""
    
    # Load menu data
    with open("menu.json", "r") as f:
        menu_data = json.load(f)
    
    # Define test cases
    test_cases = [
        {
            "name": "greeting_test",
            "input": "Hola",
            "expected_intent": "greeting",
            "expected_behavior": "Should respond with a friendly greeting"
        },
        {
            "name": "pickup_test",
            "input": "Es para recoger",
            "expected_intent": "pickup_confirmation",
            "expected_behavior": "Should confirm pickup and ask for party size"
        },
        {
            "name": "menu_inquiry_test",
            "input": "¿Qué empanadas tienen?",
            "expected_intent": "menu_inquiry",
            "expected_behavior": "Should list empanada options without numbered lists"
        }
    ]
    
    # Run tests with different providers
    providers = ["google", "openai", "groq"]
    
    for provider in providers:
        print(f"\n🧪 Testing with {provider.upper()}")
        print("=" * 40)
        
        tester = RestaurantAgentTester(menu_data)
        results = await tester.test_agent_with_llm(provider, test_cases)
        
        # Display results
        for result in results:
            status = "✅ PASS" if result.success else "❌ FAIL"
            print(f"{status} {result.message}")
            if result.error:
                print(f"   Error: {result.error}")


if __name__ == "__main__":
    print("Restaurant Agent LLM Tester Examples")
    print("=" * 50)
    
    choice = input("Choose example:\n1. Interactive session\n2. Automated tests\nEnter choice (1 or 2): ")
    
    if choice == "1":
        asyncio.run(example_interactive_session())
    elif choice == "2":
        asyncio.run(example_automated_tests())
    else:
        print("Invalid choice. Please run again and select 1 or 2.")

