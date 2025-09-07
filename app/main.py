
import sys
import logging
import threading
import json
from pathlib import Path
from typing import Dict, Any, Optional
from datetime import datetime
import pytz

import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

# Add the parent directory to the path so we can import from app
sys.path.append(str(Path(__file__).parent.parent))

from app.config.settings import LOGGING_CONFIG, SILENCED_LOGGERS, HTTP_SERVER_CONFIG
from app.livekit.entrypoint import run_livekit_agent
from parse_menu import transform_menu

# Configure logging
logging.basicConfig(
    level=getattr(logging, LOGGING_CONFIG["level"]),
    format=LOGGING_CONFIG["format"],
    datefmt=LOGGING_CONFIG["datefmt"],
)

# Silence specific noisy loggers for STT-LLM-TTS pipeline
for logger_name in SILENCED_LOGGERS:
    if logger_name == "baml":
        logging.getLogger(logger_name).setLevel(logging.ERROR)
    else:
        logging.getLogger(logger_name).setLevel(logging.WARNING)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

# Create FastAPI app
app = FastAPI(
    title="Restaurant Voice Assistant",
    description="Advanced Restaurant Voice Agent with LiveKit integration",
    version="1.0.0",
)

# Pydantic model for menu validation
class MenuUpdate(BaseModel):
    menu_data: Dict[str, Any]

class AgentStatusUpdate(BaseModel):
    agent_on_service: bool

class ScheduleTime(BaseModel):
    start: Optional[str] = Field(None, pattern=r"^(2[0-3]|[01]?[0-9]):([0-5]?[0-9])$")
    end: Optional[str] = Field(None, pattern=r"^(2[0-3]|[01]?[0-9]):([0-5]?[0-9])$")

class ScheduleUpdate(BaseModel):
    timezone: str
    schedule: Dict[str, ScheduleTime]

def get_settings_path():
    return Path(__file__).parent.parent / "settings.json"

def read_settings():
    settings_path = get_settings_path()
    if not settings_path.exists():
        raise HTTPException(status_code=500, detail="Settings file not found")
    with open(settings_path, 'r') as f:
        return json.load(f)

def write_settings(settings: Dict[str, Any]):
    settings_path = get_settings_path()
    with open(settings_path, 'w') as f:
        json.dump(settings, f, indent=2)

@app.get("/")
async def root():
    """Health check endpoint."""
    logger.info("GET / endpoint was hit")
    return {"status": "ok", "message": "Voice agent is running"}


@app.get("/health")
async def health():
    """Health check endpoint."""
    return {"status": "healthy", "service": "restaurant-voice-assistant"}


@app.get("/menu")
async def get_menu():
    """Get the current menu data."""
    try:
        menu_file_path = Path(__file__).parent.parent / "menu_data.json"
        with open(menu_file_path, 'r', encoding='utf-8') as f:
            menu_data = json.load(f)
        return menu_data
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Menu data not found.")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to read menu data: {str(e)}")


@app.post("/webhook/menu-update")
async def update_menu(menu_update: MenuUpdate):
    """
    Webhook endpoint to receive new menu data, parse it, and update menu_data.json.
    """
    try:
        # The Pydantic model already parsed the incoming JSON string into a Python dict.
        # We can use menu_update.dict() to get it.
        # Extract the menu_data from the Pydantic model
        source_data = {"menu_data": menu_update.menu_data}
        
        logger.info(f"🔍 DEBUG: Source data keys: {list(source_data.keys())}")
        logger.info(f"🔍 DEBUG: Menu data keys: {list(menu_update.menu_data.keys())}")

        # Transform the menu data using the logic from parse_menu.py
        transformed_data = transform_menu(source_data)
        
        logger.info(f"🔍 DEBUG: Transformed data keys: {list(transformed_data.keys())}")
        logger.info(f"🔍 DEBUG: Restaurant name: {transformed_data.get('restaurant_name')}")

        # Save the transformed data to menu_data.json
        menu_file_path = Path(__file__).parent.parent / "menu_data.json"
        with open(menu_file_path, 'w', encoding='utf-8') as f:
            json.dump(transformed_data, f, indent=2, ensure_ascii=False)

        logger.info(f"[👌👌👌] Menu updated and parsed successfully via webhook.")
        
        return {
            "status": "success",
            "message": "Menu updated and parsed successfully",
            "restaurant_name": transformed_data.get("restaurant_name"),
            "timestamp": logging.Formatter().formatTime(logging.LogRecord("", 0, "", 0, "", (), None))
        }
        
    except Exception as e:
        logger.error(f"Error updating menu via webhook: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to update menu: {str(e)}"
        )

@app.get("/status")
async def get_status():
    """Get the current agent status, schedule, and time."""
    settings = read_settings()
    tz_str = settings.get("timezone", "UTC")
    try:
        tz = pytz.timezone(tz_str)
    except pytz.UnknownTimeZoneError:
        raise HTTPException(status_code=400, detail=f"Unknown timezone: {tz_str}")

    now = datetime.now(tz)
    current_day = now.strftime("%A").lower()
    current_time = now.strftime("%H:%M")

    schedule = settings.get("schedule", {})
    day_schedule = schedule.get(current_day)

    is_within_schedule = False
    if day_schedule and day_schedule.get("start") and day_schedule.get("end"):
        if day_schedule["start"] <= current_time < day_schedule["end"]:
            is_within_schedule = True

    agent_on_service = settings.get("agent_on_service", True)
    agent_is_active = agent_on_service and is_within_schedule

    return {
        "agent_on_service": agent_on_service,
        "store_open": is_within_schedule,
        "agent_is_active": agent_is_active,
        "current_time": now.isoformat(),
        "schedule": schedule,
    }

@app.post("/webhook/agent-status")
async def update_agent_status(status_update: AgentStatusUpdate):
    """Manually turn the agent on or off."""
    settings = read_settings()
    settings["agent_on_service"] = status_update.agent_on_service
    write_settings(settings)
    logger.info(f"Agent on service status updated to: {status_update.agent_on_service}")
    return {"status": "success", "agent_on_service": status_update.agent_on_service}

@app.post("/webhook/schedule")
async def update_schedule(schedule_update: ScheduleUpdate):
    """Update the agent's schedule and timezone."""
    try:
        pytz.timezone(schedule_update.timezone)
    except pytz.UnknownTimeZoneError:
        raise HTTPException(status_code=400, detail=f"Unknown timezone: {schedule_update.timezone}")

    settings = read_settings()
    settings["timezone"] = schedule_update.timezone
    settings["schedule"] = {day: times.dict() for day, times in schedule_update.schedule.items()}
    write_settings(settings)
    logger.info(f"Agent schedule updated. Timezone: {schedule_update.timezone}")
    return {"status": "success", "message": "Schedule updated successfully"}



def run_http_server():
    """Run a simple FastAPI server in the background."""
    uvicorn.run(
        app,
        host=str(HTTP_SERVER_CONFIG["host"]),
        port=int(HTTP_SERVER_CONFIG["port"]),
        log_level=str(HTTP_SERVER_CONFIG["log_level"]),
    )


def main():
    """Main entry point that decides what to run based on command line arguments."""
    if len(sys.argv) > 1:
        command = sys.argv[1]
        
        if command == "start":
            # Production mode: Start HTTP server in background, then LiveKit agent
            logger.info("🚀 Starting in production mode...")
            http_thread = threading.Thread(target=run_http_server, daemon=True)
            http_thread.start()
            logger.info("👂 HTTP server starting on port 8080 in the background.")
            
            # Run LiveKit agent (blocking)
            run_livekit_agent()
            
        elif command == "dev":
            # Development mode: Just run LiveKit agent with hot reloading
            logger.info("🔧 Starting in development mode...")
            run_livekit_agent()
            
        elif command == "web":
            # Web only mode: Just run the HTTP server
            logger.info("🌐 Starting web server only...")
            run_http_server()
            
        else:
            print(f"Unknown command: {command}")
            print("Available commands:")
            print("  start - Production mode (HTTP server + LiveKit agent)")
            print("  dev   - Development mode (LiveKit agent only)")
            print("  web   - Web server only")
            sys.exit(1)
    else:
        print("Usage: python app/main.py [start|dev|web]")
        print("  start - Production mode (HTTP server + LiveKit agent)")
        print("  dev   - Development mode (LiveKit agent only)")
        print("  web   - Web server only")
        print("  dev   - Development mode (LiveKit agent only)")
        print("  web   - Web server only")
        sys.exit(1)