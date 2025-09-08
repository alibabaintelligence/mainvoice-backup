"""
LiveKit Testing Framework for Restaurant Agent
Based on https://docs.livekit.io/agents/build/testing/
"""

import asyncio
import logging
from typing import Dict, Any, Optional, List
from dataclasses import dataclass
from livekit.agents import AgentSession
from livekit.plugins import openai, google, groq

from .agent import TestRestaurantAgent

logger = logging.getLogger(__name__)


@dataclass
class TestResult:
    """Result of a test run."""
    success: bool
    message: str
    events: List[Dict[str, Any]]
    error: Optional[str] = None


class RestaurantAgentTester:
    """Testing framework for the restaurant agent using LiveKit's testing utilities."""

    def __init__(self, menu_data: Dict[str, Any]):
        self.menu_data = menu_data
        self.test_results: List[TestResult] = []

    async def test_agent_with_llm(self, llm_provider: str, test_cases: List[Dict[str, Any]]) -> List[TestResult]:
        """Run test cases against the agent using the specified LLM provider."""
        results = []
        
        # Initialize LLM based on provider
        llm = self._get_llm_client(llm_provider)
        
        async with AgentSession(llm=llm) as session:
            agent = TestRestaurantAgent(menu_data=self.menu_data, llm=llm)
            await session.start(agent)
            
            for test_case in test_cases:
                try:
                    result = await self._run_single_test(session, test_case)
                    results.append(result)
                except Exception as e:
                    logger.error(f"Test failed: {e}")
                    results.append(TestResult(
                        success=False,
                        message=f"Test '{test_case.get('name', 'unnamed')}' failed",
                        events=[],
                        error=str(e)
                    ))
        
        return results

    async def _run_single_test(self, session: AgentSession, test_case: Dict[str, Any]) -> TestResult:
        """Run a single test case."""
        test_name = test_case.get('name', 'unnamed')
        user_input = test_case.get('input', '')
        expected_intent = test_case.get('expected_intent', '')
        expected_behavior = test_case.get('expected_behavior', '')
        
        logger.info(f"Running test: {test_name}")
        logger.info(f"User input: {user_input}")
        
        # Run the conversation turn
        result = await session.run(user_input=user_input)
        
        # Extract events for analysis
        events = []
        for event in result.events:
            event_data = {
                'type': type(event).__name__,
                'content': getattr(event, 'content', str(event)),
                'role': getattr(event, 'role', None)
            }
            events.append(event_data)
        
        # Basic validation
        success = True
        message = f"Test '{test_name}' passed"
        
        # Check if we got a response
        if not events:
            success = False
            message = f"Test '{test_name}' failed: No events generated"
        
        # If we have expected behavior, we could add more sophisticated validation here
        if expected_behavior and success:
            # For now, just log the behavior for manual inspection
            logger.info(f"Expected behavior: {expected_behavior}")
            logger.info(f"Actual events: {events}")
        
        return TestResult(
            success=success,
            message=message,
            events=events
        )

    def _get_llm_client(self, provider: str):
        """Get LLM client based on provider."""
        import os
        
        if provider == "openai":
            api_key = os.getenv("OPENAI_API_KEY")
            if not api_key:
                raise ValueError("OPENAI_API_KEY environment variable not set")
            return openai.LLM(model="gpt-4o-mini", api_key=api_key)
        
        elif provider == "google":
            api_key = os.getenv("GOOGLE_API_KEY")
            if not api_key:
                raise ValueError("GOOGLE_API_KEY environment variable not set")
            return google.LLM(model="gemini-1.5-flash", api_key=api_key)
        
        elif provider == "groq":
            api_key = os.getenv("GROQ_API_KEY")
            if not api_key:
                raise ValueError("GROQ_API_KEY environment variable not set")
            return groq.LLM(model="llama-3.1-70b-versatile", api_key=api_key)
        
        else:
            raise ValueError(f"Unsupported LLM provider: {provider}")


class InteractiveTester:
    """Interactive CLI tester for the restaurant agent."""

    def __init__(self, menu_data: Dict[str, Any]):
        self.menu_data = menu_data
        self.agent: Optional[TestRestaurantAgent] = None
        self.conversation_history: List[Dict[str, str]] = []

    async def start_interactive_session(self, llm_provider: str):
        """Start an interactive testing session."""
        import os
        
        # Initialize LLM
        if llm_provider == "openai":
            api_key = os.getenv("OPENAI_API_KEY")
            if not api_key:
                raise ValueError("OPENAI_API_KEY environment variable not set")
            from openai import AsyncOpenAI
            llm = AsyncOpenAI(api_key=api_key)
            llm.model = "gpt-4o-mini"
        
        elif llm_provider == "google":
            api_key = os.getenv("GOOGLE_API_KEY")
            if not api_key:
                raise ValueError("GOOGLE_API_KEY environment variable not set")
            import google.generativeai as genai
            genai.configure(api_key=api_key)
            llm = genai.GenerativeModel('gemini-1.5-flash')
        
        elif llm_provider == "groq":
            api_key = os.getenv("GROQ_API_KEY")
            if not api_key:
                raise ValueError("GROQ_API_KEY environment variable not set")
            from groq import AsyncGroq
            llm = AsyncGroq(api_key=api_key)
            llm.model = "llama-3.1-70b-versatile"
        
        else:
            raise ValueError(f"Unsupported LLM provider: {llm_provider}")

        # Initialize agent
        self.agent = TestRestaurantAgent(menu_data=self.menu_data, llm=llm)
        
        print(f"\n🤖 Restaurant Agent Tester - {llm_provider.upper()}")
        print("=" * 50)
        print("Type 'exit' to end the conversation.")
        print("Type 'state' to see current agent state.")
        print("Type 'history' to see conversation history.")
        print("Type 'clear' to clear conversation history.")
        print("=" * 50)

        # Initial greeting
        initial_response = await self.agent.respond("Hola")
        print(f"🤖 Agent: {initial_response}")
        self.conversation_history.append({"role": "user", "content": "Hola"})
        self.conversation_history.append({"role": "assistant", "content": initial_response})

        # Interactive loop
        while True:
            try:
                user_input = input("\n👤 You: ").strip()
                
                if user_input.lower() == 'exit':
                    print("👋 Ending conversation.")
                    break
                
                elif user_input.lower() == 'state':
                    print(f"\n📊 Current Agent State:")
                    print(self.agent.get_state_summary())
                    continue
                
                elif user_input.lower() == 'history':
                    print(f"\n📜 Conversation History:")
                    for i, msg in enumerate(self.conversation_history, 1):
                        role_emoji = "👤" if msg["role"] == "user" else "🤖"
                        print(f"{i}. {role_emoji} {msg['role'].title()}: {msg['content']}")
                    continue
                
                elif user_input.lower() == 'clear':
                    self.conversation_history.clear()
                    self.agent.current_conversation.clear()
                    print("🧹 Conversation history cleared.")
                    continue
                
                elif not user_input:
                    continue

                # Get agent response
                agent_response = await self.agent.respond(user_input)
                print(f"🤖 Agent: {agent_response}")
                
                # Update conversation history
                self.conversation_history.append({"role": "user", "content": user_input})
                self.conversation_history.append({"role": "assistant", "content": agent_response})

            except KeyboardInterrupt:
                print("\n👋 Ending conversation.")
                break
            except Exception as e:
                logger.error(f"An error occurred: {e}")
                print(f"❌ Error: {e}")
                break

