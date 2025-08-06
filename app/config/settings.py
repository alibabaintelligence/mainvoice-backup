import os
from dotenv import load_dotenv

# Load environment variables
load_dotenv(dotenv_path=".env.local")

# Backend configuration
WANSOFT_BACKEND_URL = "https://todoempanadas-wansoft.fly.dev/crear-orden-wansoft/"

# Logging configuration
LOGGING_CONFIG = {
    "level": "WARNING",
    "format": "%(asctime)s %(levelname)-8s [%(name)s] %(message)s",
    "datefmt": "%Y-%m-%d %H:%M:%S",
}

# Silenced loggers for STT-LLM-TTS pipeline
SILENCED_LOGGERS = [
    "httpx",
    "httpcore", 
    "openai",
    "openai._base_client",
    "httpcore.http11",
    "livekit.agents",
    "livekit",
    "websockets.client",
]

# API Keys
def get_api_key(key_name: str) -> str:
    """Get API key from environment variables."""
    return os.getenv(key_name, "")

# LiveKit Configuration
LIVEKIT_CONFIG = {
    "url": get_api_key("LIVEKIT_URL"),
    "api_key": get_api_key("LIVEKIT_API_KEY"), 
    "api_secret": get_api_key("LIVEKIT_API_SECRET"),
}

# Service API Keys
API_KEYS = {
    "groq": get_api_key("GROQ_API_KEY"),
    "openai": get_api_key("OPENAI_API_KEY"),
    "deepgram": get_api_key("DEEPGRAM_API_KEY"),
    "eleven": get_api_key("ELEVEN_API_KEY"),
    "google": get_api_key("GOOGLE_API_KEY"),
}

# VAD Configuration
VAD_CONFIG = {
    "min_speech_duration": 0.05,  # detecta arranque en 50 ms
    "min_silence_duration": 0.20,  # sólo 200 ms de silencio para cerrar
    "activation_threshold": 0.45,  # umbral un poco más sensible
}

# Agent Session Configuration
AGENT_SESSION_CONFIG = {
    "turn_detection": "vad",
    "allow_interruptions": True,
    "min_endpointing_delay": 0.10,  # prueba 0.05-0.10
    "max_endpointing_delay": 3.0,
}

# Background Audio Configuration
BACKGROUND_AUDIO_CONFIG = {
    "stream_timeout_ms": 10000,  # Increased from 3000ms to 10000ms
    "ambient_volume": 0.5,
    "thinking_volume": 0.5,
}

# HTTP Server Configuration
HTTP_SERVER_CONFIG = {
    "host": "0.0.0.0",
    "port": 8080,
    "log_level": "info",
} 