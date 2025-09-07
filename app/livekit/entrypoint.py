import os
import json
import asyncio
import logging
import time
from pathlib import Path
from datetime import datetime
import pytz

from ..baml_client.sync_client import b
from ..baml_client.types import Menu, OrderStatus, Conversation, Message
from app.services.admin_portal import (
    send_call_to_admin_portal,
    complete_call_to_admin_portal,
)

# Set BAML log level using environment variable instead of deprecated function
import os
os.environ['BAML_LOG'] = 'WARN'

from livekit.agents import (
    AgentSession,
    JobContext,
    JobProcess,
    cli,
    WorkerOptions,
)
from livekit.agents.voice import room_io
from livekit.agents import BackgroundAudioPlayer, AudioConfig, BuiltinAudioClip
from livekit.api import LiveKitAPI
from livekit import api
from livekit.plugins import (
    deepgram,
    groq,
    google,
    silero,
    elevenlabs,
    noise_cancellation,
)
from livekit import rtc

from ..models.order import CallState
from ..services.order_validator import OrderValidator
from ..services.agent import RestaurantAgent
from ..services.call_recording import (
    CallRecordingService,
    GoogleCloudStorageProvider,
    AWSS3StorageProvider,
)
from ..config.settings import (
    API_KEYS,
    VAD_CONFIG,
    AGENT_SESSION_CONFIG,
    BACKGROUND_AUDIO_CONFIG,
    CLOUD_STORAGE_CONFIG,
    RECORDING_CONFIG,
    LIVEKIT_CONFIG,
)

logger = logging.getLogger(__name__)


def get_settings_path():
    return Path(__file__).parent.parent.parent / "settings.json"


def get_agent_status():
    try:
        settings_path = get_settings_path()
        print(f"🔍 DEBUG: Reading settings from: {settings_path}")
        with open(settings_path, "r") as f:
            settings = json.load(f)
        print(f"🔍 DEBUG: Settings loaded: {settings}")
    except FileNotFoundError:
        print(f"🔍 DEBUG: Settings file not found, defaulting to active")
        return True, None  # Default to active if settings file not found

    # Check manual override first
    agent_on_service = settings.get("agent_on_service", True)
    print(f"🔍 DEBUG: agent_on_service value: {agent_on_service}")
    if not agent_on_service:
        return False, "agent_off_service"

    # Check schedule
    tz_str = settings.get("timezone", "America/Mexico_City")
    try:
        tz = pytz.timezone(tz_str)
    except pytz.UnknownTimeZoneError:
        return True, None  # Default to active if timezone is invalid

    now = datetime.now(tz)
    current_day = now.strftime("%A").lower()
    current_time = now.strftime("%H:%M")

    schedule = settings.get("schedule", {})
    day_schedule = schedule.get(current_day)

    if day_schedule and day_schedule.get("start") and day_schedule.get("end"):
        if not (day_schedule["start"] <= current_time < day_schedule["end"]):
            return False, "store_closed_schedule"

    return True, None


def prewarm(proc: JobProcess):
    """Prewarm function to initialize components before the agent starts."""
    proc.userdata["vad"] = silero.VAD.load(**VAD_CONFIG)


async def entrypoint(ctx: JobContext):
    """Main entrypoint for the LiveKit voice assistant."""
    call_id = ctx.room.name.split("-")[-1]  # Extract short ID for logging
    logger.info(f"📞 NEW SESSION [{call_id}]")

    agent_is_active, reason = get_agent_status()
    logger.info(f"🔍 DEBUG: Agent status check - active: {agent_is_active}, reason: {reason}")
    if not agent_is_active:
        logger.info(f"Agent is not active: {reason}")
        session = AgentSession(
            allow_interruptions=False,
            tts=elevenlabs.TTS(
                voice_id="tTQzD8U9VSnJgfwC6HbY",
                model="eleven_flash_v2_5",
                voice_settings=elevenlabs.VoiceSettings(
                    stability=0.8,
                    similarity_boost=0.75,
                    speed=1.08,
                ),
            ),
        )
        
        # Create a simple agent for the transfer message
        # Create minimal components for the transfer
        call_state = CallState()
        dummy_menu = type('Menu', (), {'restaurant_name': 'Todo Empanadas'})()
        dummy_validator = type('Validator', (), {})()
        
        simple_agent = RestaurantAgent(dummy_menu, call_state, dummy_validator)
        
        # Start the session with the simple agent
        await session.start(
            agent=simple_agent,
            room=ctx.room,
        )

        # await session.say(
        #     text="Todo Empanadas Magma Towers ahora está cerrado, gracias por su preferencia.",
        #     allow_interruptions=False,
        # )
        
        # Transfer to store's number instead of saying the store is closed
        try:
            transfer_response = await simple_agent.transfer_call(
                reason="agent_disabled",
                message_to_customer="",
                transfer_to=None  # Will use default from environment
            )
            
            # Send the transfer response to the user
            if transfer_response:
                logger.info(f"📢 Sending transfer response to user: {transfer_response}")
                await session.say(
                    text=transfer_response,
                    allow_interruptions=False,
                )
            else:
                # Fallback message if transfer fails
                await session.say(
                    text="Redirigiendo llamada",
                    allow_interruptions=False,
                )
        except Exception as e:
            logger.error(f"❌ Transfer failed: {e}")
            # Fallback message if transfer fails
            await session.say(
                text="Un momento, te comunico con la tienda.",
                allow_interruptions=False,
            )
        
        # Wait a moment for the message to be delivered
        await asyncio.sleep(2)
        
        # Use proper LiveKit shutdown method instead of session.close()
        ctx.shutdown(reason="Agent disabled - transferred to store")
        return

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
    admin_portal_tasks: dict[str, asyncio.Task] = {}
    call_state.call_start_time = datetime.now()  # Track when the call started
    call_state.room_name = ctx.room.name  # Store room name for transfers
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
        model="nova-3-general",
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
        model="gemini-2.5-flash-preview-05-20",
        temperature=0.0,
    )
    raw_conversation = []
    prev_order_status = OrderStatus(
        is_confirmed=False, transfer_request=False, ready_to_confirm=False
    )
    order_finalized = False  # Track if order has been finalized to prevent duplicates
    transfer_attempted = False  # Track if a transfer has been attempted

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
        voice_settings=elevenlabs.VoiceSettings(
            stability=0.8,
            similarity_boost=0.75,
            speed=1.08,
        ),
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
            nonlocal prev_order_status, order_finalized, transfer_attempted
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

                    logger.info(
                        f"📋 BAML Order Status: {order_status.model_dump_json()}"
                    )

                    # Check for transfer requests
                    if (
                        hasattr(order_status, "transfer_request")
                        and order_status.transfer_request
                        and not transfer_attempted
                    ):
                        logger.info(f"🔄 TRANSFER REQUEST DETECTED")
                        transfer_attempted = True  # Set flag to prevent re-triggering

                        # Use a simple transfer message without asking for reason
                        message = "Un momento, te comunico con un compañero."

                        # Execute the transfer function and get the response message
                        try:
                            transfer_response = await restaurant_agent.transfer_call(
                                reason="customer_request", message_to_customer=message
                            )
                            # Send the transfer response to the user (e.g., phone number for web clients)
                            if transfer_response:
                                logger.info(
                                    f"📢 Sending transfer response to user: {transfer_response}"
                                )
                                await session.generate_reply(
                                    instructions=f"Di exactamente esto al cliente: {transfer_response}"
                                )

                            # Reset transfer_request to prevent re-triggering
                            order_status.transfer_request = False
                            prev_order_status = order_status
                            logger.info(
                                "✅ Transfer handled, reset transfer_request to False"
                            )
                        except Exception as e:
                            logger.error(f"Transfer failed: {e}")
                            # Reset even on failure to prevent infinite loop
                            order_status.transfer_request = False
                            prev_order_status = order_status

                    elif (
                        order_status.is_confirmed
                        and order_status.user_name
                        and order_status.user_phone
                        and order_status.order_items
                    ):
                        if not order_finalized:
                            logger.info(
                                "🎉 Order confirmed: %s", order_status.model_dump_json()
                            )
                            asyncio.create_task(restaurant_agent.finalize_order())
                            order_finalized = (
                                True  # Mark order as finalized to prevent duplicates
                            )

                            # Reset order to empty state after confirmation
                            prev_order_status = OrderStatus(
                                is_confirmed=False,
                                transfer_request=False,
                                ready_to_confirm=False,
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

        async def handle_session_close():
            logger.info(f"Session closing...")

            # Save conversation log when call ends
            conversation_data = await restaurant_agent.save_conversation_log(call_id)
            if restaurant_agent.participant_sid is not None:
                try:
                    result_uid = await asyncio.wait_for(
                        admin_portal_tasks[restaurant_agent.participant_sid], timeout=1
                    )
                except asyncio.TimeoutError:
                    result_uid = None

                if result_uid is not None:
                    asyncio.create_task(
                        complete_call_to_admin_portal(
                            uid=result_uid, content=conversation_data
                        )
                    )

            logger.info(f"Call {call_id} ended - conversation saved")

            # Stop recording if it was started
            if egress_id and RECORDING_CONFIG["enabled"]:
                logger.info(f"🎙️ Stopping recording for session {call_id}...")
                livekit_api = None
                try:
                    livekit_api = LiveKitAPI(
                        url=LIVEKIT_CONFIG["url"],
                        api_key=LIVEKIT_CONFIG["api_key"],
                        api_secret=LIVEKIT_CONFIG["api_secret"],
                    )

                    logger.info(f"   - Sending stop request for egress ID: {egress_id}")
                    await livekit_api.egress.stop_egress(
                        api.StopEgressRequest(egress_id=egress_id)
                    )
                    logger.info(f"🛑✅ Recording STOPPED successfully")

                except Exception as e:
                    logger.error(f"❌ Failed to stop recording: {e}")
                    if "EGRESS_FAILED" in str(e):
                        logger.info(f"   - Egress had already failed, no need to stop")
                    else:
                        logger.error(
                            f"   - Recording may still be running in background"
                        )
                finally:
                    # Always close the API client
                    if livekit_api:
                        await livekit_api.aclose()

                # Save recording metadata (only if egress was successfully started)
                if recording_service and egress_id:
                    call_duration = (
                        restaurant_agent.call_state.conversation_log[-1]["elapsed_time"]
                        if restaurant_agent.call_state.conversation_log
                        else 0
                    )

                    # Calculate expected file path
                    from datetime import datetime

                    recording_format = RECORDING_CONFIG["format"]
                    file_extension = "ogg" if recording_format == "ogg" else "mp4"
                    now = datetime.now()
                    expected_filepath = f"recordings/{now.year}/{now.month:02d}/{now.day:02d}/call_{call_id}_{now.strftime('%H%M%S')}.{file_extension}"

                    metadata = {
                        "session_id": call_id,
                        "room_name": ctx.room.name,
                        "restaurant": menu_data.restaurant_name,
                        "duration": call_duration,
                        "duration_formatted": f"{int(call_duration//60)}:{int(call_duration%60):02d}",
                        "customer_name": (
                            restaurant_agent.current_order_status.user_name
                            if restaurant_agent.current_order_status
                            else None
                        ),
                        "customer_phone": (
                            restaurant_agent.current_order_status.user_phone
                            if restaurant_agent.current_order_status
                            else None
                        ),
                        "egress_id": egress_id,
                        "storage_provider": CLOUD_STORAGE_CONFIG["provider"],
                        "bucket": CLOUD_STORAGE_CONFIG["gcs"]["bucket_name"],
                        "expected_file": expected_filepath,
                    }

                    logger.info(f"📊 📊 📊 RECORDING SUMMARY 📊 📊 📊")
                    logger.info(f"   📞 Call ID: {call_id}")
                    logger.info(f"   ⏱️  Duration: {metadata['duration_formatted']}")
                    logger.info(
                        f"   👤 Customer: {metadata['customer_name'] or 'Unknown'}"
                    )
                    logger.info(f"   🗂️  Egress ID: {egress_id}")
                    logger.info(f"")
                    logger.info(f"🎯 🎯 🎯 FILE LOCATION INFO 🎯 🎯 🎯")
                    logger.info(f"   📦 Bucket: {metadata['bucket']}")
                    logger.info(f"   📄 Expected file: {expected_filepath}")
                    logger.info(
                        f"   🌐 Full GCS URL: gs://{metadata['bucket']}/{expected_filepath}"
                    )
                    logger.info(f"")
                    logger.info(f"⏳ ⏳ ⏳ NEXT STEPS ⏳ ⏳ ⏳")
                    logger.info(f"   1. Wait 30-60 seconds for LiveKit processing")
                    logger.info(
                        f"   2. Check GCS bucket: gsutil ls gs://{metadata['bucket']}/recordings/"
                    )
                    logger.info(
                        f"   3. If file missing after 5 min, check LiveKit Dashboard"
                    )
                    logger.info(
                        f"   4. LiveKit Dashboard may be SLOW to update status!"
                    )
                    logger.info(f"")

                    # Try to check if file exists (async task to not block)
                    async def check_file_later():
                        import asyncio

                        await asyncio.sleep(30)  # Wait 30 seconds
                        try:
                            from google.cloud import storage

                            client = storage.Client()
                            bucket = client.bucket(metadata["bucket"])
                            blob = bucket.blob(expected_filepath)
                            if blob.exists():
                                logger.info(
                                    f"🎉 🎉 🎉 RECORDING FOUND IN GCS! 🎉 🎉 🎉"
                                )
                                logger.info(
                                    f"   📄 File: gs://{metadata['bucket']}/{expected_filepath}"
                                )
                                logger.info(f"   📏 Size: {blob.size} bytes")
                            else:
                                logger.warning(f"⚠️ ⚠️ ⚠️ FILE NOT FOUND YET ⚠️ ⚠️ ⚠️")
                                logger.warning(
                                    f"   📄 Expected: gs://{metadata['bucket']}/{expected_filepath}"
                                )
                                logger.warning(
                                    f"   ⏰ May still be processing... check again later"
                                )
                        except Exception as e:
                            logger.error(f"❌ Failed to check GCS: {e}")

                    # Start background file check
                    asyncio.create_task(check_file_later())

        asyncio.create_task(handle_session_close())

    # Use the conversation_item_added event for cleaner tracking
    session.on("conversation_item_added", on_conversation_item_added)
    session.on("close", on_session_close)

    # Start the session with the agent
    await session.start(
        agent=restaurant_agent,
        room=ctx.room,
        room_input_options=room_io.RoomInputOptions(
            # noise_cancellation=noise_cancellation.BVCTelephony(),
        ),
    )

    # Initialize recording if enabled
    egress_id = None
    recording_service = None

    if RECORDING_CONFIG["enabled"]:
        logger.info("🎙️ Recording is ENABLED - Initializing recording service...")
        try:
            # Initialize storage provider
            if CLOUD_STORAGE_CONFIG["provider"] == "gcs":
                logger.info(
                    f"📦 Connecting to Google Cloud Storage bucket: {CLOUD_STORAGE_CONFIG['gcs']['bucket_name']}"
                )
                storage_provider = GoogleCloudStorageProvider(
                    bucket_name=CLOUD_STORAGE_CONFIG["gcs"]["bucket_name"],
                    credentials_path=CLOUD_STORAGE_CONFIG["gcs"]["credentials_path"],
                )
                logger.info("✅ Successfully connected to GCS")
            elif CLOUD_STORAGE_CONFIG["provider"] == "s3":
                # storage_provider = AWSS3StorageProvider(
                #     bucket_name=CLOUD_STORAGE_CONFIG["s3"]["bucket_name"],
                #     region=CLOUD_STORAGE_CONFIG["s3"]["region"]
                # )
                logger.warning("⚠️ AWS S3 not implemented yet, disabling recording")
                RECORDING_CONFIG["enabled"] = False

            if RECORDING_CONFIG["enabled"]:
                recording_service = CallRecordingService(storage_provider)

                # Start LiveKit Egress recording
                logger.info("🔌 Connecting to LiveKit Egress service...")
                livekit_api = LiveKitAPI(
                    url=LIVEKIT_CONFIG["url"],
                    api_key=LIVEKIT_CONFIG["api_key"],
                    api_secret=LIVEKIT_CONFIG["api_secret"],
                )

                # Configure room composite recording
                now = datetime.now()
                recording_format = RECORDING_CONFIG["format"]
                file_extension = "ogg" if recording_format == "ogg" else "mp4"
                filepath = f"recordings/{now.year}/{now.month:02d}/{now.day:02d}/call_{call_id}_{now.strftime('%H%M%S')}.{file_extension}"

                logger.info(f"📝 Recording configuration:")
                logger.info(f"   - Room: {ctx.room.name}")
                logger.info(
                    f"   - Format: {recording_format.upper()} {'(Opus codec)' if recording_format == 'ogg' else '(AAC codec)'}"
                )
                logger.info(f"   - Path: {filepath}")
                logger.info(f"   - Storage: {CLOUD_STORAGE_CONFIG['provider'].upper()}")

                # Select file type based on format
                if recording_format == "ogg":
                    file_type = api.EncodedFileType.Value("OGG")
                else:  # mp4
                    file_type = api.EncodedFileType.Value("MP4")

                # Configure file output - try without GCP config first to test basic recording
                file_output = api.EncodedFileOutput(
                    filepath=filepath,
                    file_type=file_type,
                )

                # Add GCP upload after creation (if the constructor method doesn't work)
                if CLOUD_STORAGE_CONFIG["provider"] == "gcs":
                    try:
                        gcp_config = api.GCPUpload(
                            bucket=CLOUD_STORAGE_CONFIG["gcs"]["bucket_name"]
                        )

                        # If credentials path is specified, read and include them
                        if CLOUD_STORAGE_CONFIG["gcs"]["credentials_path"]:
                            with open(
                                CLOUD_STORAGE_CONFIG["gcs"]["credentials_path"], "r"
                            ) as f:
                                credentials_json = f.read()
                            gcp_config.credentials = credentials_json
                            logger.info(
                                f"📋 Using service account credentials from: {CLOUD_STORAGE_CONFIG['gcs']['credentials_path']}"
                            )
                        else:
                            logger.warning(
                                f"⚠️ No credentials path specified - LiveKit server must have default GCP credentials"
                            )

                        file_output.gcp.CopyFrom(gcp_config)
                        logger.info(
                            f"✅ GCP upload configured for bucket: {CLOUD_STORAGE_CONFIG['gcs']['bucket_name']}"
                        )
                    except Exception as e:
                        logger.warning(
                            f"⚠️ Failed to configure GCP upload, recording locally only: {e}"
                        )
                        logger.info(f"   File will be saved to LiveKit server storage")

                # Create egress request
                req = api.RoomCompositeEgressRequest(
                    room_name=ctx.room.name,
                    audio_only=True,
                    file_outputs=[file_output],
                )

                # Start recording
                logger.info("🚀 Starting LiveKit Egress recording...")
                logger.info(f"📋 EGRESS REQUEST DETAILS:")
                logger.info(f"   - Room: {ctx.room.name}")
                logger.info(f"   - File path: {filepath}")
                logger.info(f"   - File type: {recording_format.upper()}")
                logger.info(
                    f"   - GCS bucket: {CLOUD_STORAGE_CONFIG['gcs']['bucket_name']}"
                )
                logger.info(
                    f"   - Full GCS path: gs://{CLOUD_STORAGE_CONFIG['gcs']['bucket_name']}/{filepath}"
                )
                logger.info(
                    f"   - Credentials: {'✅ LOADED' if CLOUD_STORAGE_CONFIG['gcs']['credentials_path'] else '❌ NOT SET'}"
                )

                try:
                    import time

                    start_time = time.time()
                    egress_response = (
                        await livekit_api.egress.start_room_composite_egress(req)
                    )
                    end_time = time.time()
                    egress_id = egress_response.egress_id

                    logger.info(f"✅ EGRESS STARTED SUCCESSFULLY!")
                    logger.info(f"   - Egress ID: {egress_id}")
                    logger.info(f"   - Request took: {end_time - start_time:.2f}s")
                    logger.info(
                        f"   - Status: {egress_response.status if hasattr(egress_response, 'status') else 'UNKNOWN'}"
                    )
                    logger.info(
                        f"   - 🎯 EXPECTED FILE LOCATION: gs://{CLOUD_STORAGE_CONFIG['gcs']['bucket_name']}/{filepath}"
                    )
                    logger.info(f"   - 🕐 FILE SHOULD APPEAR IN GCS AFTER CALL ENDS")

                except Exception as e:
                    logger.error(f"❌ FAILED TO START EGRESS: {e}")
                    logger.error(f"   - Error type: {type(e).__name__}")
                    logger.error(f"   - Room: {ctx.room.name}")
                    logger.error(
                        f"   - Bucket: {CLOUD_STORAGE_CONFIG['gcs']['bucket_name']}"
                    )
                    egress_id = None
                finally:
                    # Close the API client when done with startup
                    await livekit_api.aclose()

        except Exception as e:
            logger.error(f"❌ Failed to start recording: {e}")
            logger.error(f"   Recording will be DISABLED for this session")
            # Continue without recording
    else:
        logger.info("🔇 Recording is DISABLED (ENABLE_RECORDING=false)")

    # Add background audio for realistic sound
    bg_audio_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "bg_noise2.mp3"
    )
    logger.info(f"🎵 Loading background audio from: {bg_audio_path}")

    if not os.path.exists(bg_audio_path):
        logger.warning(f"⚠️ Background audio file not found at: {bg_audio_path}")
        # Fallback to builtin ambient sound
        background_audio = BackgroundAudioPlayer(
            ambient_sound=AudioConfig(
                BuiltinAudioClip.OFFICE_AMBIENCE,
                volume=BACKGROUND_AUDIO_CONFIG["ambient_volume"],
            ),
            stream_timeout_ms=BACKGROUND_AUDIO_CONFIG["stream_timeout_ms"],
        )
    else:
        logger.info(
            f"✅ Background audio file found, size: {os.path.getsize(bg_audio_path)} bytes"
        )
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
    phone_number = None
    if participant.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP:
        phone_number = participant.attributes.get("sip.phoneNumber", None)
        if phone_number:
            logger.info(f"📞 Caller identified with phone number: {phone_number}")
            call_state.user_phone = phone_number
            # Manually update the agent's state since it was already initialized
            if restaurant_agent.current_order_status:
                restaurant_agent.current_order_status.user_phone = phone_number
    logger.info(f"starting voice assistant for participant {participant.identity}")

    # Tell admin portal
    admin_portal_tasks[participant.sid] = asyncio.create_task(
        send_call_to_admin_portal(
            customer_phone_number=phone_number, restaurant_id=menu_data.restaurant_id
        )
    )
    restaurant_agent.participant_sid = participant.sid

    # Store participant identity for transfers
    call_state.participant_identity = participant.identity

    # Generate initial greeting
    restaurant_name = menu_data.restaurant_name
    greeting_instruction = f"""
################################################################################
# SALUDO INICIAL
################################################################################
Eres Ana, cajera de {restaurant_name}.
Da una bienvenida MUY BREVE y natural.
Pregunta si el pedido es para recoger o a domicilio.
Ejemplo: "{restaurant_name}, te atiende Ana, ¿tu pedido es para recoger o a domicilio?"
NO des información adicional, solo saluda y haz la pregunta.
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
