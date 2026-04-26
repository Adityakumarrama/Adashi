from __future__ import annotations

from dataclasses import dataclass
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

LOW_RISK_AUTOMATIONS = {"open_calendar", "draft_reply", "open_application", "summarize_context"}


@dataclass(frozen=True)
class PredictionResult:
    action_type: str
    reason: str
    confidence: float
    risk_level: str
    auto_execute: bool
    target_app: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_type": self.action_type,
            "reason": self.reason,
            "confidence": self.confidence,
            "risk_level": self.risk_level,
            "auto_execute": self.auto_execute,
            "target_app": self.target_app,
        }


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

    if any(keyword in normalized for keyword in CALENDAR_KEYWORDS):
        confidence = 0.93
        risk_level = "low"
        action_type = "open_calendar"
        auto_execute = should_auto_execute(action_type, confidence, risk_level)
        return PredictionResult(
            action_type=action_type,
            reason="User appears to want calendar access or scheduling help.",
            confidence=confidence,
            risk_level=risk_level,
            auto_execute=auto_execute,
            target_app="outlook",
        ).to_dict()

    if any(keyword in normalized for keyword in REPLY_KEYWORDS):
        confidence = 0.9
        risk_level = "low"
        action_type = "draft_reply"
        auto_execute = should_auto_execute(action_type, confidence, risk_level)
        return PredictionResult(
            action_type=action_type,
            reason="User appears to want a reply drafted.",
            confidence=confidence,
            risk_level=risk_level,
            auto_execute=auto_execute,
            target_app="outlook",
        ).to_dict()

    if any(keyword in normalized for keyword in APP_KEYWORDS):
        confidence = 0.91
        risk_level = "low"
        action_type = "open_application"
        auto_execute = should_auto_execute(action_type, confidence, risk_level)
        target_app = _infer_target_app(normalized)
        return PredictionResult(
            action_type=action_type,
            reason="User appears to want an application opened.",
            confidence=confidence,
            risk_level=risk_level,
            auto_execute=auto_execute,
            target_app=target_app,
        ).to_dict()

    if any(keyword in normalized for keyword in SUMMARY_KEYWORDS):
        confidence = 0.88
        risk_level = "low"
        action_type = "summarize_context"
        auto_execute = should_auto_execute(action_type, confidence, risk_level)
        return PredictionResult(
            action_type=action_type,
            reason="User appears to want a recap or summary.",
            confidence=confidence,
            risk_level=risk_level,
            auto_execute=auto_execute,
        ).to_dict()

    if any(keyword in normalized for keyword in SEARCH_KEYWORDS):
        confidence = 0.8
        risk_level = "medium"
        action_type = "research_scout"
        auto_execute = should_auto_execute(action_type, confidence, risk_level)
        return PredictionResult(
            action_type=action_type,
            reason="User appears to want research or search assistance.",
            confidence=confidence,
            risk_level=risk_level,
            auto_execute=auto_execute,
        ).to_dict()

    if any(keyword in normalized for keyword in FOLLOW_UP_KEYWORDS):
        confidence = 0.74
        risk_level = "medium"
        action_type = "follow_up_nudge"
        auto_execute = should_auto_execute(action_type, confidence, risk_level)
        return PredictionResult(
            action_type=action_type,
            reason="User referenced a delayed commitment or reminder pattern.",
            confidence=confidence,
            risk_level=risk_level,
            auto_execute=auto_execute,
        ).to_dict()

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
            expires_in_minutes=prediction["auto_execute"] and 15 or 60,
        )

        if prediction["auto_execute"]:
            executed = False

            if executor is not None:
                try:
                    await executor(prediction, text)
                    executed = True
                except Exception:
                    # Keep action as suggested so it can be surfaced for manual review.
                    executed = False
            else:
                # No executor was provided, so treat auto-execution as a local no-op success.
                executed = True

            if executed and action_id is not None and hasattr(store, "set_predicted_action_status"):
                await store.set_predicted_action_status(action_id, "executed")

        created.append(prediction)

    return created