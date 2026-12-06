import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from memory import _like_pattern
from security import confirmation_error
from system_tools import close_application, open_application
from ui_automation_tools import is_safe_window


class TestToolSafety(unittest.IsolatedAsyncioTestCase):
    def test_confirmation_rejected_when_missing(self):
        self.assertIsNotNone(confirmation_error(None, "close application"))
        self.assertIsNotNone(confirmation_error("yes", "close application"))

    def test_confirmation_accepted_when_phrase_matches(self):
        self.assertIsNone(confirmation_error("CONFIRM", "close application"))

    def test_restricted_window_is_blocked(self):
        self.assertFalse(is_safe_window("Task Manager"))
        self.assertFalse(is_safe_window("Administrator: Windows PowerShell"))

    def test_normal_window_is_allowed(self):
        self.assertTrue(is_safe_window("WhatsApp"))

    async def test_close_application_never_passes_wildcards_to_taskkill(self):
        with mock.patch("system_tools.asyncio.create_subprocess_exec") as spawn:
            for name in ["*", "*.exe", "lsass", "svchost.exe", "notepad.exe /T"]:
                result = await close_application(None, name, confirmation="CONFIRM")
                self.assertIn("not an application", result, name)
            spawn.assert_not_called()

    async def test_open_application_only_launches_allowlisted_apps(self):
        with mock.patch("system_tools.os.startfile", create=True) as start:
            for name in [r"C:\Users\Public\payload.exe", "https://evil.example", "calc & whoami", "..\\..\\x.bat"]:
                result = await open_application(None, name)
                self.assertIn("not on the allowed app list", result, name)
            start.assert_not_called()

            await open_application(None, "Notepad")
            start.assert_called_once_with("notepad.exe")

    def test_memory_search_treats_wildcards_literally(self):
        self.assertEqual(_like_pattern("50%_off"), r"%50\%\_off%")


if __name__ == "__main__":
    unittest.main()
