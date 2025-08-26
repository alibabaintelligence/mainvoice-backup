import os
from dotenv import load_dotenv

# Load environment variables
load_dotenv(dotenv_path=".env.local")

# Backend configuration
WANSOFT_BACKEND_URL = "https://todoempanadas-wansoft.fly.dev/crear-orden-wansoft/"
WANSOFT_BUSINESS_ID = "7a993b817eab405c9233eeb86047a077"
WHATSAPP_BACKEND_URL = "https://livekit-whatsapp-backend.fly.dev"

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
    "livekit.plugins",
    "livekit.rtc",
    "baml",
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

ADMIN_PORTAL_KEYS = {
    "admin_api_key": get_api_key("ADMIN_API_KEY"),
    "admin_api_endpoint": get_api_key("ADMIN_API_ENDPOINT")
}

# VAD Configuration - Optimized for real-time performance
VAD_CONFIG = {
    "min_speech_duration": 0.1,      # Increased from 0.05 to 0.1 for faster detection
    "min_silence_duration": 0.3,      # Increased from 0.20 to 0.3 for more stable detection
    "activation_threshold": 0.5,      # Increased from 0.45 to 0.5 for more precise detection
}

# Agent Session Configuration - Optimized for better turn-taking
AGENT_SESSION_CONFIG = {
    "turn_detection": "vad",
    "allow_interruptions": True,
    "min_endpointing_delay": 0.05,   # Reduced from 0.10 for faster turn-taking
    "max_endpointing_delay": 2.0,    # Reduced from 3.0 for more responsive conversation
}

# Background Audio Configuration - Optimized to prevent interruptions
BACKGROUND_AUDIO_CONFIG = {
    "stream_timeout_ms": 30000,      # Increased from 10000ms to 30000ms for more stability
    "ambient_volume": 0.13,           # Reduced from 0.5 to 0.3 for less interference
    "thinking_volume": 0.2,          # Reduced thinking volume
}

# HTTP Server Configuration
HTTP_SERVER_CONFIG = {
    "host": "0.0.0.0",
    "port": 8080,
    "log_level": "info",
}

# Cloud Storage Configuration
CLOUD_STORAGE_CONFIG = {
    "provider": os.getenv("STORAGE_PROVIDER", "gcs"),  # "gcs" or "s3"
    "gcs": {
        "bucket_name": os.getenv("GCS_BUCKET_NAME", "riko-call-recordings"),
        "credentials_path": os.getenv("GOOGLE_APPLICATION_CREDENTIALS"),  # Optional
    },
    "s3": {
        "bucket_name": os.getenv("S3_BUCKET_NAME", "restaurant-call-recordings"),
        "region": os.getenv("AWS_REGION", "us-east-1"),
    }
}

# Recording Configuration
RECORDING_CONFIG = {
    "enabled": os.getenv("ENABLE_RECORDING", "false").lower() == "true",
    "format": os.getenv("RECORDING_FORMAT", "ogg").lower(),  # "ogg" or "mp4" (LiveKit Egress supported formats)
    "sample_rate": 48000,  # Sample rate in Hz (48kHz recommended for LiveKit)
    "channels": 1,  # Mono audio for voice calls
    "cleanup_days": 7,  # Delete local recordings after 7 days
}