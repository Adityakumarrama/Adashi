import unittest
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from memory import MemoryStore, MAX_MEMORY_CONTENT_LENGTH


class TestMemoryGuards(unittest.IsolatedAsyncioTestCase):
    async def test_save_memory_rejects_empty_content_without_db(self):
        store = MemoryStore()
        result = await store.save_memory("u1", "")
        self.assertFalse(result)

    async def test_save_memory_rejects_over_limit_without_db(self):
        store = MemoryStore()
        too_long = "x" * (MAX_MEMORY_CONTENT_LENGTH + 1)
        result = await store.save_memory("u1", too_long)
        self.assertFalse(result)

    async def test_append_chat_rejects_empty_content_without_db(self):
        store = MemoryStore()
        result = await store.append_chat_message("s1", "user", "")
        self.assertFalse(result)

    async def test_append_chat_rejects_over_limit_without_db(self):
        store = MemoryStore()
        too_long = "x" * 10001
        result = await store.append_chat_message("s1", "user", too_long)
        self.assertFalse(result)


if __name__ == "__main__":
    unittest.main()
