#!/usr/bin/env python3
"""
Restaurant Voice Agent Entry Point

This script provides a simple entry point to run the voice agent application.
It's equivalent to the old agent.py but with improved structure.

Usage:
    python run.py start    # Production mode (HTTP server + LiveKit agent)
    python run.py dev      # Development mode (LiveKit agent only)  
    python run.py web      # Web server only
"""

from app.main import main

if __name__ == "__main__":
    main() 