import unittest
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from system_tools import _validate_confirmation
from ui_automation_tools import is_safe_window


class TestToolSafety(unittest.TestCase):
    def test_confirmation_rejected_when_missing(self):
        msg = _validate_confirmation(None, "close application")
        self.assertIsNotNone(msg)

    def test_confirmation_accepted_when_phrase_matches(self):
        msg = _validate_confirmation("CONFIRM", "close application")
        self.assertIsNone(msg)

    def test_restricted_window_is_blocked(self):
        self.assertFalse(is_safe_window("Task Manager"))

    def test_normal_window_is_allowed(self):
        self.assertTrue(is_safe_window("WhatsApp"))


if __name__ == "__main__":
    unittest.main()
