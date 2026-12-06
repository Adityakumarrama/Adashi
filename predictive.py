from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Awaitable, Callable

FOLLOW_UP_KEYWORDS = ("remind", "follow up", "follow-up", "tomorrow", "later", "don't forget")
CALENDAR_KEYWORDS = ("open calendar", "schedule a meeting", "create event", "book a meeting")
REPLY_KEYWORDS = ("draft reply", "reply to", "respond to", "write a reply", "compose a reply")
APP_KEYWORDS = ("open app", "launch", "start whatsapp", "open whatsapp", "open email")
SUMMARY_KEYWORDS = ("summarize", "recap", "catch me up", "what happened", "brief me")
SEARCH_KEYWORDS = ("find", "search", "look up", "research", "what is")

APP_TARGETS: dict[str, tuple[str, ...]] = {
    "whatsapp": ("whatsapp", "whats app", "wa"),
    "outlook": ("outlook", "email", "mail"),
    "chrome": ("chrome", "browser", "google chrome"),
    "edge": ("edge", "microsoft edge"),
    "notepad": ("notepad", "notes"),
}

# Only these may run without the user clicking "accept". None of them sends
# anything or deletes anything.
LOW_RISK_AUTOMATIONS = {"open_calendar", "draft_reply", "open_application", "summarize_context"}

# First match wins, so order matters: specific intents before broad ones.
# (keywords, action_type, reason, confidence, risk_level, target_app)
RULES: tuple[tuple[tuple[str, ...], str, str, float, str, str | None], ...] = (
    (CALENDAR_KEYWORDS, "open_calendar", "User appears to want calendar access or scheduling help.", 0.93, "low", "outlook"),
    (REPLY_KEYWORDS, "draft_reply", "User appears to want a reply drafted.", 0.9, "low", "outlook"),
    (APP_KEYWORDS, "open_application", "User appears to want an application opened.", 0.91, "low", None),
    (SUMMARY_KEYWORDS, "summarize_context", "User appears to want a recap or summary.", 0.88, "low", None),
    (SEARCH_KEYWORDS, "research_scout", "User appears to want research or search assistance.", 0.8, "medium", None),
    (FOLLOW_UP_KEYWORDS, "follow_up_nudge", "User referenced a delayed commitment or reminder pattern.", 0.74, "medium", None),
)


@dataclass(frozen=True)
class PredictionResult:
    action_type: str
    reason: str
    confidence: float
    risk_level: str
    auto_execute: bool
    target_app: str | None = None


def should_auto_execute(action_type: str, confidence: float, risk_level: str) -> bool:
    return risk_level == "low" and confidence >= 0.9 and action_type in LOW_RISK_AUTOMATIONS


def _infer_target_app(normalized: str) -> str | None:
    for app_name, keywords in APP_TARGETS.items():
        if any(keyword in normalized for keyword in keywords):
            return app_name
    return None


def build_prediction_from_text(text: str) -> dict[str, Any] | None:
    normalized = (text or "").strip().lower()
    if not normalized:
        return None

    for keywords, action_type, reason, confidence, risk_level, target_app in RULES:
        if any(keyword in normalized for keyword in keywords):
            if action_type == "open_application":
                target_app = _infer_target_app(normalized)
            return asdict(PredictionResult(
                action_type=action_type,
                reason=reason,
                confidence=confidence,
                risk_level=risk_level,
                auto_execute=should_auto_execute(action_type, confidence, risk_level),
                target_app=target_app,
            ))
    return None


async def run_prediction_cycle(
    store: Any,
    user_id: str,
    session_id: str,
    recent_texts: list[str],
    executor: Callable[[dict[str, Any], str], Awaitable[str | None]] | None = None,
) -> list[dict[str, Any]]:
    created: list[dict[str, Any]] = []

    for text in recent_texts:
        prediction = build_prediction_from_text(text)
        if not prediction:
            continue

        await store.add_predictive_signal(
            user_id=user_id,
            signal_type=prediction["action_type"],
            score=prediction["confidence"],
            session_id=session_id,
            context={"excerpt": text[:200], "risk_level": prediction["risk_level"]},
        )

        action_id = await store.add_predicted_action(
            user_id=user_id,
            action_type=prediction["action_type"],
            reason=prediction["reason"],
            confidence=prediction["confidence"],
            session_id=session_id,
            metadata={
                "risk_level": prediction["risk_level"],
                "auto_execute": prediction["auto_execute"],
                "source_excerpt": text[:200],
            },
            expires_in_minutes=15 if prediction["auto_execute"] else 60,
        )

        if prediction["auto_execute"]:
            executed = True
            if executor is not None:
                try:
                    await executor(prediction, text)
                except Exception:
                    # Leave it as "suggested" so the user can still act on it.
                    executed = False
            if executed and action_id is not None:
                await store.set_predicted_action_status(action_id, "executed")

        created.append(prediction)

    return created
