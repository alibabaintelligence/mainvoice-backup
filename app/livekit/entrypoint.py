import os
import json
import asyncio
import logging
import time
from pathlib import Path
from datetime import datetime
from ..baml_client.sync_client import b
from ..baml_client.types import Menu, OrderStatus, Conversation, Message
from app.baml_client.config import set_log_level

set_log_level("WARN")

from livekit.agents import (
    AgentSession,
    JobContext,
    JobProcess,
    cli,
    WorkerOptions,
)
from livekit.agents.voice import room_io
from livekit.agents import BackgroundAudioPlayer, AudioConfig, BuiltinAudioClip
from livekit.plugins import (
    deepgram,
    groq,
    google,
    silero,
    elevenlabs,
    noise_cancellation,
)

from ..models.order import CallState
from ..services.order_validator import OrderValidator
from ..services.agent import RestaurantAgent
from ..config.settings import (
    API_KEYS,
    VAD_CONFIG,
    AGENT_SESSION_CONFIG,
    BACKGROUND_AUDIO_CONFIG,
)

logger = logging.getLogger(__name__)


def prewarm(proc: JobProcess):
    """Prewarm function to initialize components before the agent starts."""
    proc.userdata["vad"] = silero.VAD.load(**VAD_CONFIG)


async def entrypoint(ctx: JobContext):
    """Main entrypoint for the LiveKit voice assistant."""
    call_id = ctx.room.name.split("-")[-1]  # Extract short ID for logging
    logger.info(f"📞 NEW SESSION [{call_id}]")

    # Load menu data - OPTION 1: Use pre-parsed data (recommended)
    try:
        # Import the pre-parsed menu data instead of parsing every time
        from parsed_menu_data import menu_data
        logger.info("Loaded pre-parsed menu for %s", menu_data.restaurant_name)
    except ImportError:
        # Fallback: Parse menu data from JSON (original method)
        logger.info("Pre-parsed menu not found, falling back to JSON parsing")
        menu_path = Path(__file__).parent.parent.parent / "menu_data.json"
        try:
            with open(menu_path, "r") as f:
                temp_menu_data = json.load(f)
                temp_menu_data_str = json.dumps(temp_menu_data)
                menu_data = b.parse.GetMenu(temp_menu_data_str)
            logger.info("Loaded menu for %s", menu_data.restaurant_name)
        except Exception as e:
            logger.error("Failed to load menu data: %s", e)
            return

    # Initialize components
    call_state = CallState()
    call_state.call_start_time = datetime.now()  # Track when the call started
    validator = OrderValidator(menu_data, API_KEYS["groq"])
    restaurant_agent = RestaurantAgent(menu_data, call_state, validator)

    # ============================================================================
    # OPTION 3: Gemini Live API (Recommended for best quality)
    # ============================================================================
    # if API_KEYS["google"]:
    #     logger.info("🔥🔥🔥 Using Gemini Live API: gemini-2.5-flash-preview")
    #     session = AgentSession(
    #         llm=google.beta.realtime.RealtimeModel(
    #             model="gemini-2.5-flash-preview-native-audio-dialog",
    #             voice="Laomedeia",
    #             temperature=0.8,
    #             language="es-US",
    #         ),
    #         allow_interruptions=True,
    #         min_consecutive_speech_delay=0.40,
    #     )
    # ============================================================================
    # OPTION 1: OpenAI Realtime API
    # ============================================================================
    # elif API_KEYS["openai"] and os.getenv("USE_OPENAI_REALTIME", "false").lower() == "true":
    #     logger.info("Using OpenAI Realtime API")
    #     from openai.types.beta.realtime.session import TurnDetection
    #     session = AgentSession(
    #         llm=openai.realtime.RealtimeModel(
    #             model="gpt-4o-realtime-preview",
    #             voice="sage",
    #             temperature=1.0,
    #             speed=1.05,
    #             turn_detection=TurnDetection(
    #                 type="semantic_vad",
    #                 eagerness="auto",
    #                 create_response=True,
    #                 interrupt_response=True,
    #             )
    #         ),
    #     )
    # ============================================================================
    # OPTION 2: STT-LLM-TTS Pipeline
    # ============================================================================

    # Create STT-LLM-TTS pipeline components
    stt = deepgram.STT(
        model="nova-2-general",
        language="es-ES",
        smart_format=True,
        punctuate=True,
        filler_words=True,
        interim_results=True,
    )

    # Groq LLM (Using function calling compatible model)
    # llm = groq.LLM(
    #     model="meta-llama/llama-4-maverick-17b-128e-instruct",
    #     temperature=0.0,
    #     parallel_tool_calls=True,
    # )

    llm = google.LLM(
        model="gemini-2.5-flash",
        temperature=0.0,
    )
    raw_conversation = []
    prev_order_status = OrderStatus(is_confirmed=False)
    order_finalized = False  # Track if order has been finalized to prevent duplicates

    # llm = openai.LLM(
    #     model="gpt-4o-mini",
    #     temperature=0.0,
    #     parallel_tool_calls=True,
    # )

    # Rime TTS (commented out)
    # tts = rime.TTS(
    #     model="mistv2",
    #     speaker="isa",
    #     speed_alpha=0.87,
    #     # reduce_latency=True,
    #     lang="spa",
    #     temperature=1.0,
    # )

    # ElevenLabs TTS
    tts = elevenlabs.TTS(
        voice_id="tTQzD8U9VSnJgfwC6HbY",
        model="eleven_flash_v2_5",
        # voice_settings=VoiceSettings(
        #     stability=0.5,
        #     similarity_boost=0.75,
        #     speed=1.0,
        #     style=0.0,
        #     use_speaker_boost=True,
        # )
    )

    # VAD configuration
    vad: silero.VAD = ctx.proc.userdata["vad"]

    # Create agent session with STT-LLM-TTS pipeline
    session = AgentSession(
        turn_detection=AGENT_SESSION_CONFIG["turn_detection"],
        vad=vad,
        stt=stt,
        llm=llm,
        tts=tts,
        allow_interruptions=AGENT_SESSION_CONFIG["allow_interruptions"],
        # give X ms buffer after Deepgram silence to avoid premature cutoff
        min_endpointing_delay=AGENT_SESSION_CONFIG["min_endpointing_delay"],
        max_endpointing_delay=AGENT_SESSION_CONFIG["max_endpointing_delay"],
    )

    # ============================================================================

    # Add event listener for conversation tracking
    def on_conversation_item_added(event):
        """Called when a conversation item is added to the chat history."""
        async def process_conversation_item():
            nonlocal prev_order_status, order_finalized
            try:
                # Get the role (user or assistant)
                role = event.item.role

                # Get the text content
                text_content = event.item.text_content

                # Log based on role
                new_message = Message(role=str(role), content=str(text_content))
                raw_conversation.append(new_message)
                conversation = Conversation(messages=raw_conversation)
                if role == "user":
                    logger.info(f"🎤 User said: {text_content}")
                    restaurant_agent.log_conversation_turn("user", text_content)
                elif role == "assistant":
                    # # LiveKit classes and tools logs
                    # logger.info(restaurant_agent.call_state.get_summary())
                    logger.info(f"🤖 Assistant said: {text_content}")
                    restaurant_agent.log_conversation_turn("assistant", text_content)
                    
                    # Run BAML in background to avoid blocking audio
                    order_status = await asyncio.to_thread(
                        b.GenerateOrder,
                        menu=menu_data,
                        conversation=conversation,
                        last_order_status=prev_order_status,
                    )
                    restaurant_agent.update_conversation_and_order_status(
                        conversation, order_status
                    )

                    logger.info(f"📋 BAML Order Status: {order_status.model_dump_json()}")
                    
                    if (
                        order_status.is_confirmed
                        and order_status.user_name
                        and order_status.user_phone
                    ):
                        if not order_finalized:
                            logger.info(
                                "🎉 Order confirmed: %s", order_status.model_dump_json()
                            )
                            asyncio.create_task(restaurant_agent.finalize_order())
                            order_finalized = True # Mark order as finalized to prevent duplicates
                            
                            # Reset order to empty state after confirmation
                            prev_order_status = OrderStatus(
                                is_confirmed=False,
                                user_name=order_status.user_name,
                                user_phone=order_status.user_phone,
                            )
                        else:
                            logger.warning(
                                "⚠️ Attempted to confirm order again but it was already finalized. Ignoring duplicate confirmation."
                            )
                            prev_order_status = order_status
                    else:
                        prev_order_status = order_status

            except Exception as e:
                logger.debug(f"Error processing conversation item: {e}")
        
        # Create task to run async processing
        asyncio.create_task(process_conversation_item())

    def on_session_close(event):
        """Called when the session closes."""
        logger.info(f"Session closing...")
        # Save conversation log when call ends
        asyncio.create_task(restaurant_agent.save_conversation_log(call_id))
        logger.info(f"Call {call_id} ended - conversation saved")

    # Use the conversation_item_added event for cleaner tracking
    session.on("conversation_item_added", on_conversation_item_added)
    session.on("close", on_session_close)

    # Start the session with the agent
    await session.start(
        agent=restaurant_agent,
        room=ctx.room,
        room_input_options=room_io.RoomInputOptions(
            noise_cancellation=noise_cancellation.BVCTelephony(),
        ),
    )

    # Add background audio for realistic sound
    bg_audio_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bg_noise2.mp3")
    logger.info(f"🎵 Loading background audio from: {bg_audio_path}")
    
    if not os.path.exists(bg_audio_path):
        logger.warning(f"⚠️ Background audio file not found at: {bg_audio_path}")
        # Fallback to builtin ambient sound
        background_audio = BackgroundAudioPlayer(
            ambient_sound=AudioConfig(
                BuiltinAudioClip.OFFICE_AMBIENCE,
                volume=BACKGROUND_AUDIO_CONFIG["ambient_volume"]
            ),
            stream_timeout_ms=BACKGROUND_AUDIO_CONFIG["stream_timeout_ms"],
        )
    else:
        logger.info(f"✅ Background audio file found, size: {os.path.getsize(bg_audio_path)} bytes")
        background_audio = BackgroundAudioPlayer(
            ambient_sound=AudioConfig(
                str(bg_audio_path),
                volume=BACKGROUND_AUDIO_CONFIG["ambient_volume"],
            ),
            stream_timeout_ms=BACKGROUND_AUDIO_CONFIG["stream_timeout_ms"],
        )
    
    try:
        await background_audio.start(room=ctx.room, agent_session=session)
        logger.info("🎵 Background audio started successfully")
    except Exception as e:
        logger.error(f"❌ Failed to start background audio: {e}")
        # Continue without background audio

    # Wait for the first participant to connect
    participant = await ctx.wait_for_participant()
    logger.info(f"starting voice assistant for participant {participant.identity}")

    # Generate initial greeting
    restaurant_name = menu_data.restaurant_name
    greeting_instruction = f"""
################################################################################
# SALUDO INICIAL
################################################################################
Eres Ana, cajera de {restaurant_name}.
Da una bienvenida MUY BREVE y natural.
Ejemplo: "{restaurant_name}, te atiende Ana, ¿en qué te puedo ayudar?"
NO des información adicional, solo saluda.
"""

    await session.generate_reply(instructions=greeting_instruction)
    logger.info("Voice assistant started and greeting delivered")


def run_livekit_agent():
    """Run the LiveKit agent with CLI."""
    logger.info("🚀 Voice agent is starting up!")

    # Log environment variables for testing purposes
    logger.info("🔧 ENVIRONMENT VARIABLES CHECK:")
    env_vars = {
        "LIVEKIT_URL": os.getenv("LIVEKIT_URL", "❌ NOT SET"),
        "LIVEKIT_API_KEY": os.getenv("LIVEKIT_API_KEY", "❌ NOT SET"),
        "LIVEKIT_API_SECRET": os.getenv("LIVEKIT_API_SECRET", "❌ NOT SET"),
        "OPENAI_API_KEY": API_KEYS["openai"] or "❌ NOT SET",
        "GROQ_API_KEY": API_KEYS["groq"] or "❌ NOT SET",
        "DEEPGRAM_API_KEY": API_KEYS["deepgram"] or "❌ NOT SET",
        "ELEVEN_API_KEY": API_KEYS["eleven"] or "❌ NOT SET",
        "GOOGLE_API_KEY": API_KEYS["google"] or "❌ NOT SET",
    }

    for var_name, var_value in env_vars.items():
        if var_value == "❌ NOT SET":
            logger.warning(f"   {var_name}: {var_value}")
        else:
            # Show only first 8 characters for security
            masked_value = f"{var_value[:8]}..." if len(var_value) > 8 else var_value
            logger.info(f"   {var_name}: ✅ {masked_value}")

    cli.run_app(
        WorkerOptions(
            entrypoint_fnc=entrypoint,
            prewarm_fnc=prewarm,
        ),
    )
