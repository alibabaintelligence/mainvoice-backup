"""
CLI interface for testing the restaurant agent with different LLMs
"""

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Dict, Any, List
import logging

import typer
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn

from .test_framework import RestaurantAgentTester, InteractiveTester

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

app = typer.Typer(help="Restaurant Agent LLM Tester")
console = Console()


def load_menu_data(menu_path: str = "menu.json") -> Dict[str, Any]:
    """Load menu data from JSON file."""
    try:
        with open(menu_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        console.print(f"[red]Menu file not found at: {menu_path}[/red]")
        console.print("[yellow]Please make sure the menu.json file exists in the current directory.[/yellow]")
        sys.exit(1)
    except json.JSONDecodeError as e:
        console.print(f"[red]Failed to decode JSON from: {menu_path}[/red]")
        console.print(f"[red]Error: {e}[/red]")
        sys.exit(1)


def check_api_keys(provider: str) -> bool:
    """Check if required API keys are set."""
    api_key_env = {
        "openai": "OPENAI_API_KEY",
        "google": "GOOGLE_API_KEY", 
        "groq": "GROQ_API_KEY"
    }
    
    env_var = api_key_env.get(provider)
    if not env_var:
        return False
    
    api_key = os.getenv(env_var)
    if not api_key:
        console.print(f"[red]❌ {env_var} environment variable not set.[/red]")
        console.print(f"[yellow]Please set your {provider.upper()} API key:[/yellow]")
        console.print(f"[cyan]export {env_var}='your_api_key_here'[/cyan]")
        return False
    
    return True


@app.command()
def interactive(
    provider: str = typer.Option("google", help="LLM provider (openai, google, groq)"),
    menu_path: str = typer.Option("menu.json", help="Path to menu JSON file")
):
    """Start an interactive testing session with the restaurant agent."""
    
    # Validate provider
    if provider not in ["openai", "google", "groq"]:
        console.print(f"[red]❌ Invalid provider: {provider}[/red]")
        console.print("[yellow]Valid providers: openai, google, groq[/yellow]")
        raise typer.Exit(1)
    
    # Check API key
    if not check_api_keys(provider):
        raise typer.Exit(1)
    
    # Load menu data
    console.print(f"[blue]📋 Loading menu from: {menu_path}[/blue]")
    menu_data = load_menu_data(menu_path)
    
    # Start interactive session
    async def run_interactive():
        tester = InteractiveTester(menu_data)
        await tester.start_interactive_session(provider)
    
    console.print(f"[green]🚀 Starting interactive session with {provider.upper()}[/green]")
    asyncio.run(run_interactive())


@app.command()
def test(
    provider: str = typer.Option("google", help="LLM provider (openai, google, groq)"),
    menu_path: str = typer.Option("menu.json", help="Path to menu JSON file"),
    test_file: str = typer.Option("test_cases.json", help="Path to test cases JSON file")
):
    """Run automated test cases against the restaurant agent."""
    
    # Validate provider
    if provider not in ["openai", "google", "groq"]:
        console.print(f"[red]❌ Invalid provider: {provider}[/red]")
        console.print("[yellow]Valid providers: openai, google, groq[/yellow]")
        raise typer.Exit(1)
    
    # Check API key
    if not check_api_keys(provider):
        raise typer.Exit(1)
    
    # Load menu data
    console.print(f"[blue]📋 Loading menu from: {menu_path}[/blue]")
    menu_data = load_menu_data(menu_path)
    
    # Load test cases
    try:
        with open(test_file, "r", encoding="utf-8") as f:
            test_cases = json.load(f)
    except FileNotFoundError:
        console.print(f"[yellow]⚠️ Test file not found: {test_file}[/yellow]")
        console.print("[blue]Creating sample test file...[/blue]")
        create_sample_test_file(test_file)
        console.print(f"[green]✅ Created sample test file: {test_file}[/green]")
        console.print("[yellow]Please edit the test file and run the command again.[/yellow]")
        raise typer.Exit(0)
    except json.JSONDecodeError as e:
        console.print(f"[red]❌ Failed to decode test file: {e}[/red]")
        raise typer.Exit(1)
    
    # Run tests
    async def run_tests():
        tester = RestaurantAgentTester(menu_data)
        
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            console=console
        ) as progress:
            task = progress.add_task(f"Running tests with {provider.upper()}...", total=None)
            
            results = await tester.test_agent_with_llm(provider, test_cases)
            
            progress.update(task, description="Tests completed!")
        
        # Display results
        display_test_results(results)
    
    console.print(f"[green]🧪 Running automated tests with {provider.upper()}[/green]")
    asyncio.run(run_tests())


def create_sample_test_file(test_file: str):
    """Create a sample test file with common test cases."""
    sample_tests = [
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
        },
        {
            "name": "menu_inquiry",
            "input": "¿Qué empanadas tienen?",
            "expected_intent": "menu_inquiry",
            "expected_behavior": "Should list some empanada options without using numbered lists"
        },
        {
            "name": "order_item",
            "input": "Quiero una empanada de carne",
            "expected_intent": "order_item",
            "expected_behavior": "Should acknowledge the order and ask for more items or modifications"
        },
        {
            "name": "delivery_request",
            "input": "¿Hacen servicio a domicilio?",
            "expected_intent": "delivery_request",
            "expected_behavior": "Should respond that they don't do delivery and offer to transfer"
        },
        {
            "name": "human_request",
            "input": "Quiero hablar con una persona",
            "expected_intent": "human_request",
            "expected_behavior": "Should immediately offer to transfer to a human"
        }
    ]
    
    with open(test_file, "w", encoding="utf-8") as f:
        json.dump(sample_tests, f, indent=2, ensure_ascii=False)


def display_test_results(results: List):
    """Display test results in a formatted table."""
    table = Table(title="Test Results")
    table.add_column("Test Name", style="cyan")
    table.add_column("Status", style="bold")
    table.add_column("Message", style="white")
    table.add_column("Events", style="dim")
    
    passed = 0
    failed = 0
    
    for result in results:
        status = "✅ PASS" if result.success else "❌ FAIL"
        status_style = "green" if result.success else "red"
        
        events_count = len(result.events)
        events_text = f"{events_count} events"
        
        table.add_row(
            result.message.split("'")[1] if "'" in result.message else "Unknown",
            f"[{status_style}]{status}[/{status_style}]",
            result.message,
            events_text
        )
        
        if result.success:
            passed += 1
        else:
            failed += 1
    
    console.print(table)
    
    # Summary
    total = passed + failed
    summary_panel = Panel(
        f"Total Tests: {total}\n"
        f"Passed: {passed}\n"
        f"Failed: {failed}\n"
        f"Success Rate: {(passed/total*100):.1f}%" if total > 0 else "No tests run",
        title="Test Summary",
        border_style="green" if failed == 0 else "red"
    )
    console.print(summary_panel)


@app.command()
def setup():
    """Setup the testing environment and create sample files."""
    console.print("[blue]🔧 Setting up Restaurant Agent Tester...[/blue]")
    
    # Create sample menu file if it doesn't exist
    if not Path("menu.json").exists():
        console.print("[yellow]📋 Creating sample menu.json...[/yellow]")
        sample_menu = {
            "restaurant_name": "Todo Empanadas",
            "restaurant_id": "test_restaurant",
            "items": [
                {
                    "id": "carne_tradicional",
                    "name": "Carne Tradicional",
                    "price": 25,
                    "category": "empanadas"
                },
                {
                    "id": "humita",
                    "name": "Humita",
                    "price": 25,
                    "category": "empanadas"
                },
                {
                    "id": "champinones",
                    "name": "Champiñones",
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
        
        with open("menu.json", "w", encoding="utf-8") as f:
            json.dump(sample_menu, f, indent=2, ensure_ascii=False)
        
        console.print("[green]✅ Created sample menu.json[/green]")
    
    # Create sample test file
    if not Path("test_cases.json").exists():
        console.print("[yellow]🧪 Creating sample test_cases.json...[/yellow]")
        create_sample_test_file("test_cases.json")
        console.print("[green]✅ Created sample test_cases.json[/green]")
    
    # Display setup instructions
    setup_panel = Panel(
        "Setup Complete! 🎉\n\n"
        "Next steps:\n"
        "1. Set your API keys:\n"
        "   export OPENAI_API_KEY='your_key'\n"
        "   export GOOGLE_API_KEY='your_key'\n"
        "   export GROQ_API_KEY='your_key'\n\n"
        "2. Run interactive testing:\n"
        "   python -m test_llm.cli interactive --provider google\n\n"
        "3. Run automated tests:\n"
        "   python -m test_llm.cli test --provider google",
        title="Setup Instructions",
        border_style="green"
    )
    console.print(setup_panel)


if __name__ == "__main__":
    app()

