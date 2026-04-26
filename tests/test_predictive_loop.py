import asyncio
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from predictive import build_prediction_from_text, should_auto_execute, run_prediction_cycle


class FakeStore:
    def __init__(self):
        self.signals = []
        self.actions = []
        self.status_updates = []
        self._next_action_id = 1

    async def add_predictive_signal(self, user_id, signal_type, score, session_id=None, context=None):
        self.signals.append(
            {
                "user_id": user_id,
                "signal_type": signal_type,
                "score": score,
                "session_id": session_id,
                "context": context,
            }
        )

    async def add_predicted_action(self, user_id, action_type, reason, confidence, session_id=None, metadata=None, expires_in_minutes=60):
        action_id = self._next_action_id
        self._next_action_id += 1
        self.actions.append(
            {
                "id": action_id,
                "user_id": user_id,
                "action_type": action_type,
                "reason": reason,
                "confidence": confidence,
                "session_id": session_id,
                "metadata": metadata,
                "expires_in_minutes": expires_in_minutes,
            }
        )
        return action_id

    async def set_predicted_action_status(self, action_id, status):
        self.status_updates.append({"action_id": action_id, "status": status})
        return True


class TestPredictiveLoop(unittest.IsolatedAsyncioTestCase):
    def test_build_prediction_from_follow_up_text(self):
        prediction = build_prediction_from_text("Please remind me tomorrow to follow up with the client")

        self.assertIsNotNone(prediction)
        self.assertEqual(prediction["action_type"], "follow_up_nudge")
        self.assertGreaterEqual(prediction["confidence"], 0.7)

    def test_build_prediction_from_calendar_text_auto_executes(self):
        prediction = build_prediction_from_text("Open calendar and schedule a meeting for tomorrow")

        self.assertIsNotNone(prediction)
        self.assertEqual(prediction["action_type"], "open_calendar")
        self.assertTrue(prediction["auto_execute"])
        self.assertEqual(prediction["target_app"], "outlook")

    def test_build_prediction_from_reply_text_uses_low_risk_draft(self):
        prediction = build_prediction_from_text("Draft a reply to the client")

        self.assertIsNotNone(prediction)
        self.assertEqual(prediction["action_type"], "draft_reply")
        self.assertEqual(prediction["risk_level"], "low")

    def test_build_prediction_from_research_text_stays_manual(self):
        prediction = build_prediction_from_text("Can you research the best CRM options?")

        self.assertIsNotNone(prediction)
        self.assertEqual(prediction["action_type"], "research_scout")
        self.assertFalse(prediction["auto_execute"])

    def test_auto_execute_is_only_allowed_for_low_risk_high_confidence_actions(self):
        self.assertTrue(should_auto_execute("open_calendar", 0.92, "low"))
        self.assertFalse(should_auto_execute("send_email", 0.92, "medium"))
        self.assertFalse(should_auto_execute("open_calendar", 0.82, "low"))
        self.assertTrue(should_auto_execute("draft_reply", 0.9, "low"))
        self.assertFalse(should_auto_execute("research_scout", 0.95, "medium"))

    async def test_prediction_cycle_records_suggestion_and_skips_auto_exec_for_medium_risk(self):
        store = FakeStore()
        created = await run_prediction_cycle(
            store=store,
            user_id="u1",
            session_id="s1",
            recent_texts=["Please remind me tomorrow to follow up with the client"],
        )

        self.assertEqual(len(created), 1)
        self.assertEqual(created[0]["action_type"], "follow_up_nudge")
        self.assertEqual(len(store.signals), 1)
        self.assertEqual(len(store.actions), 1)
        self.assertEqual(store.actions[0]["action_type"], "follow_up_nudge")
        self.assertEqual(store.actions[0]["metadata"]["risk_level"], "medium")
        self.assertFalse(store.actions[0]["metadata"]["auto_execute"])

    async def test_prediction_cycle_auto_executes_low_risk_calendar_request(self):
        store = FakeStore()
        executed = []

        async def executor(prediction, source_text):
            executed.append({"prediction": prediction, "source_text": source_text})
            return "opened"

        created = await run_prediction_cycle(
            store=store,
            user_id="u1",
            session_id="s1",
            recent_texts=["Open calendar and schedule a meeting for tomorrow"],
            executor=executor,
        )

        self.assertEqual(len(created), 1)
        self.assertEqual(created[0]["action_type"], "open_calendar")
        self.assertEqual(len(store.signals), 1)
        self.assertEqual(len(store.actions), 1)
        self.assertEqual(store.actions[0]["metadata"]["risk_level"], "low")
        self.assertTrue(store.actions[0]["metadata"]["auto_execute"])
        self.assertEqual(len(store.status_updates), 1)
        self.assertEqual(store.status_updates[0]["status"], "executed")
        self.assertEqual(len(executed), 1)
        self.assertEqual(executed[0]["prediction"]["action_type"], "open_calendar")

    async def test_prediction_cycle_executes_open_application_with_target_app(self):
        store = FakeStore()
        executed = []

        async def executor(prediction, source_text):
            executed.append((prediction, source_text))
            return "opened"

        created = await run_prediction_cycle(
            store=store,
            user_id="u1",
            session_id="s1",
            recent_texts=["Open WhatsApp for me"],
            executor=executor,
        )

        self.assertEqual(len(created), 1)
        self.assertEqual(created[0]["action_type"], "open_application")
        self.assertEqual(created[0]["target_app"], "whatsapp")
        self.assertEqual(len(executed), 1)
        self.assertEqual(executed[0][0]["target_app"], "whatsapp")


if __name__ == "__main__":
    unittest.main()
