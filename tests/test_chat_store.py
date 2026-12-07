import tempfile
import unittest
from pathlib import Path

import chat_store

A = "11111111-1111-1111-1111-111111111111"
B = "22222222-2222-2222-2222-222222222222"
CHAT = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"


class ChatStoreTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "chats.db"

    def messages(self, question="What is the casing size?"):
        return [
            {"role": "user", "content": question},
            {"role": "assistant", "content": "It is 9 5/8 in. (r.pdf, p. 3)", "mode": "llm",
             "meta": {"elapsed": 3.2, "followups": ["Next?"]}},
        ]

    def test_a_saved_chat_comes_back_exactly(self):
        chat_store.save_chat(CHAT, A, "r.pdf", self.messages(), self.db)
        chat = chat_store.get_chat(CHAT, A, self.db)
        self.assertEqual(chat["title"], "What is the casing size?")
        self.assertEqual([m["role"] for m in chat["messages"]], ["user", "assistant"])
        self.assertEqual(chat["messages"][1]["meta"]["followups"], ["Next?"])

    def test_saving_again_replaces_the_messages(self):
        chat_store.save_chat(CHAT, A, "r.pdf", self.messages(), self.db)
        chat_store.save_chat(CHAT, A, "r.pdf", self.messages()[:1], self.db)
        self.assertEqual(len(chat_store.get_chat(CHAT, A, self.db)["messages"]), 1)

    def test_another_browser_cannot_read_change_or_delete_it(self):
        chat_store.save_chat(CHAT, A, "r.pdf", self.messages(), self.db)
        self.assertIsNone(chat_store.get_chat(CHAT, B, self.db))
        with self.assertRaises(chat_store.ChatOwnershipError):
            chat_store.save_chat(CHAT, B, "r.pdf", self.messages(), self.db)
        self.assertFalse(chat_store.delete_chat(CHAT, B, self.db))
        self.assertEqual(chat_store.list_chats(B, db_path=self.db), [])

    def test_list_is_newest_first_per_report_and_skips_empty_chats(self):
        chat_store.save_chat("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", A, "r.pdf", self.messages("first"), self.db)
        chat_store.save_chat(CHAT, A, "r.pdf", self.messages("second"), self.db)
        chat_store.save_chat("cccccccc-cccc-cccc-cccc-cccccccccccc", A, "other.pdf", self.messages("x"), self.db)
        chat_store.save_chat("dddddddd-dddd-dddd-dddd-dddddddddddd", A, "r.pdf", [], self.db)
        titles = [c["title"] for c in chat_store.list_chats(A, "r.pdf", db_path=self.db)]
        self.assertEqual(titles, ["second", "first"])

    def test_deleting_a_report_removes_its_chats(self):
        chat_store.save_chat(CHAT, A, "r.pdf", self.messages(), self.db)
        self.assertEqual(chat_store.delete_for_document("r.pdf", self.db), 1)
        self.assertIsNone(chat_store.get_chat(CHAT, A, self.db))

    def test_bad_messages_are_dropped_and_long_titles_shortened(self):
        saved = chat_store.save_chat(CHAT, A, "r.pdf", [
            {"role": "system", "content": "x"}, {"role": "user", "content": 5}, "nope",
            {"role": "user", "content": "q " * 100},
        ], self.db)
        self.assertEqual(saved, 1)
        self.assertTrue(chat_store.get_chat(CHAT, A, self.db)["title"].endswith("…"))


class BootstrapTests(unittest.TestCase):
    def test_returns_every_chat_and_the_latest_chat_of_each_report_in_full(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        db = Path(directory.name) / "chats.db"
        old, new, other = ("e" * 8 + "-eeee-eeee-eeee-" + "e" * 12, "f" * 8 + "-ffff-ffff-ffff-" + "f" * 12, CHAT)
        msgs = lambda q: [{"role": "user", "content": q}, {"role": "assistant", "content": "a"}]
        chat_store.save_chat(old, A, "r.pdf", msgs("older"), db)
        chat_store.save_chat(new, A, "r.pdf", msgs("newer"), db)
        chat_store.save_chat(other, A, "s.pdf", msgs("other report"), db)
        chat_store.save_chat("12345678-1234-1234-1234-123456789012", B, "r.pdf", msgs("someone else"), db)
        result = chat_store.bootstrap(A, db_path=db)
        self.assertEqual(len(result["chats"]), 3)
        self.assertEqual(set(result["latest"]), {"r.pdf", "s.pdf"})
        self.assertEqual(result["latest"]["r.pdf"]["title"], "newer")
        self.assertEqual(len(result["latest"]["r.pdf"]["messages"]), 2)
