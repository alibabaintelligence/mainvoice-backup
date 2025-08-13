
import sys
import logging
import threading
from pathlib import Path

import uvicorn
from fastapi import FastAPI

# Add the parent directory to the path so we can import from app
sys.path.append(str(Path(__file__).parent.parent))

from app.config.settings import LOGGING_CONFIG, SILENCED_LOGGERS, HTTP_SERVER_CONFIG
from app.livekit.entrypoint import run_livekit_agent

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


@app.get("/")
async def root():
    """Health check endpoint."""
    logger.info("GET / endpoint was hit")
    return {"status": "ok", "message": "Voice agent is running"}


@app.get("/health")
async def health():
    """Health check endpoint."""
    return {"status": "healthy", "service": "restaurant-voice-assistant"}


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
        sys.exit(1)