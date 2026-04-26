import asyncio
import os
import time
import logging
import sys
import json
import inspect
from collections import deque
from dotenv import load_dotenv

# Load env variables BEFORE any local module imports
load_dotenv()

# Configure structured logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('adashi_agent.log'),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger('adashi.agent')


def _log_python_environment() -> None:
    """Log interpreter details and warn when project venv is not being used."""
    try:
        project_python = os.path.join(os.getcwd(), ".venv", "Scripts", "python.exe")
        alt_project_python = os.path.join(os.getcwd(), "venv", "Scripts", "python.exe")
        current = os.path.normcase(os.path.abspath(sys.executable))
        expected = os.path.normcase(os.path.abspath(project_python))
        alt_expected = os.path.normcase(os.path.abspath(alt_project_python))

        logger.info(f"Python executable: {current}")
        if os.path.exists(project_python) and current not in {expected, alt_expected}:
            logger.warning(
                "Interpreter mismatch detected. You are not using the project virtual environment. "
                f"Expected: {expected} | Current: {current}. "
                "Run with: .\\.venv\\Scripts\\python.exe agent.py dev"
            )
    except Exception as e:
        logger.debug(f"Failed to log python environment details: {e}")


_log_python_environment()

from livekit import agents
from livekit.agents import AgentSession, Agent, ConversationItemAddedEvent
from livekit.plugins import google
from google import genai
from prompts import AGENT_INSTRUCTION, SESSION_INSTRUCTION
from tools import get_weather, search_web, send_email, read_unread_emails, read_website_content
from memory import (
    memory_store,
    save_memory,
    recall_memory,
    search_chat_history,
    optimize_memories,
    get_reliability_summary,
    list_predicted_actions,
    respond_to_predicted_action,
    save_screen_context,
    save_structured_memory,
    list_structured_memory,
    list_marketplace_skills,
    set_marketplace_skill,
)
from predictive import run_prediction_cycle
from system_tools import (
    open_application,
    close_application,
    take_screenshot,
    control_volume,
    get_system_info,
    lock_screen,
    control_brightness,
    get_focused_window_screenshot,
)
from ui_automation_tools import (
    list_active_windows,
    inspect_active_window,
    inspect_window_ui,
    interact_with_ui,
    browse_open_url,
    browse_snapshot,
    browse_click,
    browse_type,
)
from whatsapp_tools import (
    send_whatsapp_message,
    check_new_messages,
    read_whatsapp_messages,
    get_chat_history,
    init_whatsapp,
)

# Wake Word capability removed per user request
WAKEWORD_AVAILABLE = False

MAX_TYPED_MESSAGE_LENGTH = int(os.getenv("ADASHI_MAX_TYPED_MESSAGE_LENGTH", "2000"))
MAX_TYPED_MESSAGES_PER_WINDOW = int(os.getenv("ADASHI_MAX_TYPED_MESSAGES_PER_WINDOW", "12"))
TYPED_MESSAGE_WINDOW_SECONDS = int(os.getenv("ADASHI_TYPED_MESSAGE_WINDOW_SECONDS", "30"))
CHAT_PERSIST_QUEUE_SIZE = int(os.getenv("ADASHI_CHAT_PERSIST_QUEUE_SIZE", "200"))
PERSIST_ASSISTANT_MESSAGES = os.getenv("ADASHI_PERSIST_ASSISTANT_MESSAGES", "0").lower() in {"1", "true", "yes", "on"}
VOICE_STYLE_PROFILE = os.getenv("ADASHI_VOICE_STYLE", "executive").strip().lower()
ENABLE_STARTUP_REPLY = os.getenv("ADASHI_ENABLE_STARTUP_REPLY", "0").lower() in {"1", "true", "yes", "on"}

REALTIME_CONNECT_TIMEOUT = float(os.getenv("ADASHI_REALTIME_CONNECT_TIMEOUT", "20"))
REALTIME_CONNECT_MAX_RETRY = int(os.getenv("ADASHI_REALTIME_CONNECT_MAX_RETRY", "8"))
REALTIME_CONNECT_RETRY_INTERVAL = float(os.getenv("ADASHI_REALTIME_CONNECT_RETRY_INTERVAL", "1.5"))


def _classify_specialist(text: str) -> str:
    lowered = text.lower()
    if any(k in lowered for k in ["email", "whatsapp", "message", "follow up", "reply"]):
        return "comms-agent"
    if any(k in lowered for k in ["open", "close", "screenshot", "volume", "window", "system"]):
        return "ops-agent"
    if any(k in lowered for k in ["search", "research", "find", "website", "summarize"]):
        return "research-agent"
    return "general-agent"


def _build_voice_profile_instruction() -> str:
    profiles = {
        "executive": "Use crisp, direct sentences. Maximize signal, minimize filler.",
        "calm": "Speak softly, reassuringly, and avoid abrupt directives.",
        "roaster": "Be witty and sharp, but never rude or unsafe.",
        "concise": "Use one to three short sentences whenever possible.",
    }
    behavior = profiles.get(VOICE_STYLE_PROFILE, profiles["executive"])
    return (
        "\n# VOICE PROFILE:\n"
        f"- ACTIVE PROFILE: {VOICE_STYLE_PROFILE}\n"
        f"- BEHAVIOR: {behavior}\n"
    )


def _build_realtime_model():
    """Create model from env with safe fallback."""
    configured = os.getenv(
        "ADASHI_REALTIME_MODEL",
        "gemini-2.5-flash-native-audio-preview-12-2025"
    )
    fallback = os.getenv(
        "ADASHI_FALLBACK_REALTIME_MODEL",
        "gemini-2.5-flash-native-audio-preview-12-2025"
    )
    fallback_2 = os.getenv(
        "ADASHI_FALLBACK_REALTIME_MODEL_2",
        ""
    )

    livekit_version = str(getattr(agents, "__version__", "0.0.0"))

    # Some model names are valid only for Vertex Live API, not Gemini API v1beta.
    # Guard them proactively to avoid session-fatal 1008 policy violations.
    blocked_for_gemini_api = {
        "gemini-2.0-flash-live-001",
        # Not valid for Gemini Live bidiGenerateContent on current API version.
        "gemini-2.0-flash-exp",
    }

    ordered_candidates = [configured, fallback, fallback_2]

    candidates = []
    for name in ordered_candidates:
        normalized = (name or "").strip()
        if not normalized:
            continue
        if normalized in blocked_for_gemini_api or normalized.startswith("gemini-live-"):
            logger.warning(
                "Model '%s' is not supported on current Gemini Live API configuration; skipping.",
                normalized,
            )
            continue
        if normalized not in candidates:
            candidates.append(normalized)

    logger.info("Realtime model selection candidates (LiveKit %s): %s", livekit_version, candidates)

    last_error = None
    for model_name in candidates:
        try:
            logger.info(f"Initializing Gemini realtime model: {model_name}")
            return google.beta.realtime.RealtimeModel(
                model=model_name,
                voice="Aoede",
                temperature=0.6,
                conn_options=agents.APIConnectOptions(
                    max_retry=REALTIME_CONNECT_MAX_RETRY,
                    retry_interval=REALTIME_CONNECT_RETRY_INTERVAL,
                    timeout=REALTIME_CONNECT_TIMEOUT,
                ),
            )
        except Exception as e:
            last_error = e
            logger.warning(f"Realtime model init failed ({model_name}): {e}")

    raise RuntimeError(f"Failed to initialize any realtime model candidate: {last_error}")


def _audit_event(event_name: str, **kwargs):
    payload = {"event": event_name, "ts": int(time.time()), **kwargs}
    try:
        logger.info(json.dumps(payload, ensure_ascii=True))
    except Exception:
        logger.info(f"event={event_name} payload={kwargs}")


class Assistant(Agent):
    def __init__(self) -> None:
        super().__init__(
            instructions=AGENT_INSTRUCTION,
            llm=_build_realtime_model(),
            tools=[
                # Utility tools
                get_weather,
                search_web,
                send_email,
                read_unread_emails,
                read_website_content,
                # Memory tools
                save_memory,
                recall_memory,
                search_chat_history,
                optimize_memories,
                # System control tools
                open_application,
                close_application,
                take_screenshot,
                control_volume,
                get_system_info,
                lock_screen,
                control_brightness,
                get_focused_window_screenshot,
                # UI Automation Tools
                list_active_windows,
                inspect_active_window,
                inspect_window_ui,
                interact_with_ui,
                browse_open_url,
                browse_snapshot,
                browse_click,
                browse_type,
                # Communication 
                send_whatsapp_message,
                read_whatsapp_messages,
                get_chat_history,
                # Advanced features tools
                get_reliability_summary,
                list_predicted_actions,
                respond_to_predicted_action,
                save_screen_context,
                save_structured_memory,
                list_structured_memory,
                list_marketplace_skills,
                set_marketplace_skill,
            ],
        )


async def entrypoint(ctx: agents.JobContext):
    await ctx.connect()
    startup_ts = time.time()
    
    # Initialize the PostgreSQL memory store and run self-maintenance
    await memory_store.init()
    await memory_store.record_runtime_event(
        session_id=ctx.room.name,
        event_type="session_connect",
        component="agent",
        status="ok",
        latency_ms=int((time.time() - startup_ts) * 1000),
        payload={"phase": "startup"},
    )
    # Optimization deferred — will run after participant joins with correct user_id

    # Context recovery, Interaction tracking & Emotional Intelligence
    session_id = ctx.room.name
    last_interaction_time = time.time()
    detected_mood = "neutral"
    user_id = "default_user"
    typed_message_timestamps = deque()
    persist_queue: asyncio.Queue[tuple[str, str] | None] = asyncio.Queue(maxsize=CHAT_PERSIST_QUEUE_SIZE)

    async def _persist_worker() -> None:
        while True:
            item = await persist_queue.get()
            if item is None:
                persist_queue.task_done()
                break
            role, content = item
            try:
                start = time.time()
                await memory_store.append_chat_message(
                    session_id=session_id,
                    role=role,
                    content=content,
                )
                await memory_store.record_runtime_event(
                    session_id=session_id,
                    event_type="chat_persist",
                    component="memory",
                    status="ok",
                    latency_ms=int((time.time() - start) * 1000),
                    payload={"role": role},
                )
            except Exception as e:
                logging.error(f"Background persistence failed: {e}")
                await memory_store.record_runtime_event(
                    session_id=session_id,
                    event_type="chat_persist",
                    component="memory",
                    status="error",
                    payload={"role": role, "error": str(e)},
                )
            finally:
                persist_queue.task_done()

    recent_history = await memory_store.get_recent_history(session_id, limit=10)
    
    history_prompt = ""
    if recent_history:
        history_prompt = "\n\n# Previous Conversation Transcript:\n"
        for msg in recent_history:
            history_prompt += f"[{msg['role'].upper()}]: {msg['content']}\n"
        history_prompt += "\nUse this history to understand context if the user refers to past topics."

    agent = Assistant()
    session_init_params = inspect.signature(AgentSession.__init__).parameters
    if "turn_handling" in session_init_params:
        # Newer LiveKit API
        session = AgentSession(
            turn_handling={
                "turn_detection": "stt",
                "endpointing": {
                    "mode": "dynamic",
                    "min_delay": 0.2,
                    "max_delay": 1.0,
                },
            },
            preemptive_generation=True,
            aec_warmup_duration=1.0,
        )
    else:
        # Older LiveKit API (e.g., 1.2.x) - use equivalent low-latency settings.
        session = AgentSession(
            min_endpointing_delay=0.2,
            max_endpointing_delay=1.0,
            allow_interruptions=True,
            discard_audio_if_uninterruptible=True,
            min_interruption_duration=0.2,
            min_interruption_words=0,
            false_interruption_timeout=2.0,
            resume_false_interruption=True,
            preemptive_generation=True,
        )

    await session.start(
        room=ctx.room,
        agent=agent,
    )

    # Start persistence worker only after session is fully initialized.
    asyncio.create_task(_persist_worker())

    try:
        remote = next(iter(ctx.room.remote_participants.values()), None)
        if remote and remote.identity:
            user_id = remote.identity
    except Exception:
        pass

    async def _execute_prediction_action(prediction: dict, source_text: str) -> str | None:
        action_type = str(prediction.get("action_type", ""))
        target_app = str(prediction.get("target_app") or "").strip()

        if action_type in {"open_calendar", "open_application"}:
            if not target_app:
                target_app = "outlook" if action_type == "open_calendar" else ""
            if not target_app:
                return None

            result = await open_application(None, target_app)
            await memory_store.record_runtime_event(
                session_id=session_id,
                event_type="prediction_action_exec",
                component="predictive",
                status="ok",
                payload={
                    "action_type": action_type,
                    "target_app": target_app,
                    "result": result,
                },
            )
            return result

        if action_type == "draft_reply":
            await memory_store.store_memory_entity(
                user_id=user_id,
                entity_type="draft_reply",
                content={
                    "source_text": source_text,
                    "suggestion": "Draft a concise reply based on the latest request.",
                    "prediction": prediction,
                },
                confidence=float(prediction.get("confidence", 0.75)),
                source="predictive",
            )
            await memory_store.record_runtime_event(
                session_id=session_id,
                event_type="prediction_action_exec",
                component="predictive",
                status="ok",
                payload={"action_type": action_type, "result": "draft stored"},
            )
            return "Stored a draft reply suggestion."

        if action_type == "summarize_context":
            await memory_store.store_memory_entity(
                user_id=user_id,
                entity_type="summary_request",
                content={
                    "source_text": source_text,
                    "prediction": prediction,
                },
                confidence=float(prediction.get("confidence", 0.75)),
                source="predictive",
            )
            await memory_store.record_runtime_event(
                session_id=session_id,
                event_type="prediction_action_exec",
                component="predictive",
                status="ok",
                payload={"action_type": action_type, "result": "summary request stored"},
            )
            return "Stored a summary request for follow-up."

        return None

    prediction_interval_seconds = int(os.getenv("ADASHI_PREDICTION_INTERVAL_SECONDS", "120"))

    async def _prediction_worker() -> None:
        last_signature: str | None = None
        while True:
            await asyncio.sleep(prediction_interval_seconds)
            try:
                recent_history = await memory_store.get_recent_history(session_id, limit=12)
                recent_texts = [
                    str(item.get("content", "")).strip()
                    for item in recent_history
                    if str(item.get("role", "")).lower() == "user" and str(item.get("content", "")).strip()
                ]
                if not recent_texts:
                    continue

                signature = "|".join(recent_texts[-5:])
                if signature == last_signature:
                    continue

                last_signature = signature
                created = await run_prediction_cycle(
                    store=memory_store,
                    user_id=user_id,
                    session_id=session_id,
                    recent_texts=recent_texts[-5:],
                    executor=_execute_prediction_action,
                )
                if created:
                    await memory_store.record_runtime_event(
                        session_id=session_id,
                        event_type="prediction_cycle",
                        component="predictive",
                        status="ok",
                        payload={"created": len(created)},
                    )
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logging.warning(f"Prediction worker failed: {e}")
                await memory_store.record_runtime_event(
                    session_id=session_id,
                    event_type="prediction_cycle",
                    component="predictive",
                    status="error",
                    payload={"error": str(e)},
                )

    asyncio.create_task(_prediction_worker())


    # Vision is now handled externally via Adashi Lens (WebRTC Client)
    logging.info("Awaiting Adashi Lens vision uplink...")

    # Wake Word gating logic removed

    # Middleware to filter/gate audio based on wake word
    # For now, we use a simpler integration: instruct Gemini to only reply if spoken to
    # but also add a "software gate" that suppresses replies unless triggered.
    
    def _build_mood_instruction() -> str:
        """Build the emotional adaptation instruction based on current mood."""
        return (
            "\n# EMOTIONAL ADAPTATION:\n"
            f"- CURRENT USER MOOD: {detected_mood}\n"
            "- If mood is 'stressed': Drop the roasts, be ruthlessly efficient and concise (Wise Executive mode).\n"
            "- If mood is 'happy': Be extra witty and playful (Confident Roaster mode).\n"
        )

    @session.on("user_speech_committed")
    def on_speech(msg):
        nonlocal detected_mood, last_interaction_time
        text = msg.text.lower() if msg.text else ""
        
        # Interaction tracking
        last_interaction_time = time.time()
        
        # Emotional Intelligence: Simple Sentiment Analysis
        stress_markers = ["deadline", "urgent", "quick", "fast", "shut up", "no time", "immediately", "hurry"]
        positive_markers = ["great", "awesome", "good", "haha", "lol", "nice", "love", "smart"]
        
        old_mood = detected_mood
        if any(marker in text for marker in stress_markers):
            detected_mood = "stressed"
        elif any(marker in text for marker in positive_markers):
            detected_mood = "happy"
        else:
            detected_mood = "neutral"
        
        # Dynamically update instructions when mood changes
        if detected_mood != old_mood:
            logging.info(f"Mood changed: {old_mood} -> {detected_mood}")
            _audit_event("mood_changed", old=old_mood, new=detected_mood, session_id=session_id)
            asyncio.create_task(session.update_instructions(
                instructions=SESSION_INSTRUCTION + history_prompt + _build_mood_instruction() + _build_voice_profile_instruction()
            ))

        # Multi-agent routing and predictive signals
        specialist = _classify_specialist(text)
        _audit_event("specialist_routed", specialist=specialist, session_id=session_id)
        asyncio.create_task(memory_store.record_runtime_event(
            session_id=session_id,
            event_type="specialist_route",
            component="orchestrator",
            status="ok",
            payload={"specialist": specialist},
        ))

    # --- Conversation Persistence ---
    @session.on("conversation_item_added")
    def on_item_added(event: ConversationItemAddedEvent):
        nonlocal last_interaction_time
        # Save both user and assistant messages to chat history
        if event.item.role in ["user", "assistant"]:
            if event.item.role == "assistant" and not PERSIST_ASSISTANT_MESSAGES:
                return
            last_interaction_time = time.time()
            try:
                persist_queue.put_nowait((event.item.role, event.item.text_content or ""))
                _audit_event("conversation_item_queued", role=event.item.role, session_id=session_id)
                asyncio.create_task(memory_store.record_runtime_event(
                    session_id=session_id,
                    event_type="conversation_item_queued",
                    component="session",
                    status="ok",
                    payload={"role": event.item.role},
                ))
            except asyncio.QueueFull:
                logging.warning("Chat persistence queue is full; dropping current persistence event.")
                _audit_event("conversation_item_dropped", role=event.item.role, session_id=session_id)
                asyncio.create_task(memory_store.record_runtime_event(
                    session_id=session_id,
                    event_type="conversation_item_queued",
                    component="session",
                    status="error",
                    payload={"role": event.item.role, "reason": "queue_full"},
                ))

    if ENABLE_STARTUP_REPLY:
        try:
            await session.generate_reply(
                instructions=SESSION_INSTRUCTION + history_prompt + _build_mood_instruction() + _build_voice_profile_instruction(),
            )
        except Exception as e:
            logging.warning(f"Initial generate_reply skipped due to startup timeout/error: {e}")
            asyncio.create_task(memory_store.record_runtime_event(
                session_id=session_id,
                event_type="startup_generate_reply",
                component="session",
                status="error",
                payload={"error": str(e)},
            ))

    # --- Listen for typed text messages from the web UI ---
    @ctx.room.on("data_received")
    def on_data_received(data, *args, **kwargs):
        nonlocal typed_message_timestamps
        try:
            # LiveKit may pass raw bytes or a DataPacket object with a .data field.
            raw = data.data if hasattr(data, "data") else data
            payload = json.loads(raw.decode("utf-8"))
            if payload.get("type") == "user_message" and payload.get("text"):
                user_text = str(payload["text"]).strip()
                if not user_text:
                    return
                if len(user_text) > MAX_TYPED_MESSAGE_LENGTH:
                    _audit_event("typed_message_rejected", reason="too_long", session_id=session_id)
                    return

                now = time.time()
                while typed_message_timestamps and (now - typed_message_timestamps[0]) > TYPED_MESSAGE_WINDOW_SECONDS:
                    typed_message_timestamps.popleft()
                if len(typed_message_timestamps) >= MAX_TYPED_MESSAGES_PER_WINDOW:
                    _audit_event("typed_message_rejected", reason="rate_limited", session_id=session_id)
                    return
                typed_message_timestamps.append(now)

                logging.info(f"Received typed message from UI: {user_text}")
                _audit_event("typed_message_received", session_id=session_id, char_count=len(user_text))
                asyncio.create_task(memory_store.record_runtime_event(
                    session_id=session_id,
                    event_type="typed_message_received",
                    component="ui",
                    status="ok",
                    payload={"char_count": len(user_text)},
                ))

                specialist = _classify_specialist(user_text)
                asyncio.create_task(memory_store.record_runtime_event(
                    session_id=session_id,
                    event_type="specialist_route",
                    component="orchestrator",
                    status="ok",
                    payload={"specialist": specialist, "source": "typed"},
                ))

                async def _respond_to_typed_input() -> None:
                    await session.generate_reply(user_input=user_text)

                asyncio.create_task(_respond_to_typed_input())
            elif payload.get("type") == "screen_context":
                app_name = str(payload.get("app_name") or "screen-share")[:120]
                confidence = float(payload.get("confidence") or 0.6)
                context_data = payload.get("context")
                if not isinstance(context_data, dict):
                    context_data = {
                        "sharing": bool(payload.get("sharing", False)),
                        "source": str(payload.get("source") or "frontend"),
                    }

                async def _persist_screen_context() -> None:
                    ok = await memory_store.save_screen_context(
                        session_id=session_id,
                        app_name=app_name,
                        context=context_data,
                        confidence=max(0.0, min(confidence, 1.0)),
                    )
                    await memory_store.record_runtime_event(
                        session_id=session_id,
                        event_type="screen_context_uplink",
                        component="vision",
                        status="ok" if ok else "error",
                        payload={"app_name": app_name, "ok": ok},
                    )

                asyncio.create_task(_persist_screen_context())
        except Exception as e:
            logging.warning(f"Failed to parse data message: {e}")
            asyncio.create_task(memory_store.record_runtime_event(
                session_id=session_id,
                event_type="typed_message_parse",
                component="ui",
                status="error",
                payload={"error": str(e)},
            ))

    # --- Background monitoring removed ---
    # WhatsApp is initialized lazily inside tool calls to avoid cross-job startup races.


if __name__ == "__main__":
    agents.cli.run_app(agents.WorkerOptions(entrypoint_fnc=entrypoint))