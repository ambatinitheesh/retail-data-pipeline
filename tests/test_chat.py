import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import Mock, patch

from test_pipeline import ROOT

with patch.object(sys, "path", [str(ROOT / "scripts"), *sys.path]):
    import chat_server
    from chat_store import ChatStore


class ChatStorageTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "chats.sqlite"
        self.store = ChatStore(self.path)
        self.chat = self.store.create()

    def enqueue(self):
        return self.store.enqueue(self.chat["id"], "Hello", "insights", "staging_orders")

    def test_history_survives_reload_and_isolated_chats(self):
        message_id = self.enqueue()
        self.store.update(message_id, "done", "Saved answer", {"tools": []})
        other = self.store.create()
        restored = ChatStore(self.path)
        self.assertEqual(restored.get(self.chat["id"])["messages"][-1]["content"], "Saved answer")
        self.assertEqual(restored.get(other["id"])["messages"], [])
        restored.rename(self.chat["id"], "My analysis")
        self.assertEqual(restored.get(self.chat["id"])["title"], "My analysis")
        restored.delete(self.chat["id"])
        with self.assertRaises(KeyError):
            restored.get(self.chat["id"])

    def test_in_progress_chat_blocks_duplicate_send_and_delete(self):
        self.enqueue()
        with self.assertRaises(ValueError):
            self.enqueue()
        with self.assertRaises(ValueError):
            self.store.delete(self.chat["id"])

    def test_recovery_marks_interrupted_requests(self):
        message_id = self.enqueue()
        self.store.recover()
        self.assertEqual(self.store.message(message_id)["status"], "error")

    def test_approval_is_one_time_and_decline_does_not_queue(self):
        message_id = self.enqueue()
        self.store.update(message_id, "awaiting_approval", "Review", {"sql": "SELECT country FROM staging_orders"})
        self.assertFalse(self.store.review(message_id, "decline"))
        self.assertEqual(self.store.message(message_id)["status"], "declined")
        with self.assertRaises(ValueError):
            self.store.review(message_id, "approve")


class ChatEngineTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.app = chat_server.ChatApp(Path(self.directory.name) / "chats.sqlite")
        self.addCleanup(self.app.executor.shutdown, wait=True)
        self.chat = self.app.store.create()

    def test_proposal_is_saved_without_executing(self):
        mid = self.app.store.enqueue(self.chat["id"], "Countries", "explore", "staging_orders")
        with patch.object(chat_server, "propose_sql", return_value={"sql": "SELECT country FROM public.staging_orders", "reason": "Country list"}):
            with patch.object(chat_server, "run_analysis_sql") as execute:
                self.app.process(mid)
        execute.assert_not_called()
        self.assertEqual(self.app.store.message(mid)["status"], "awaiting_approval")

    def test_approved_execution_uses_saved_sql_and_runs_once(self):
        mid = self.app.store.enqueue(self.chat["id"], "Countries", "explore", "staging_orders")
        query = "SELECT country FROM public.staging_orders"
        self.app.store.update(mid, "awaiting_approval", "Review", {"sql": query})
        schema = {"columns": ["table_name", "column_name", "data_type"],
                  "rows": [["staging_orders", "country", "text"]], "truncated": False}
        result = {"columns": ["country"], "rows": [["UK"]], "returned_rows": 1, "truncated": False}
        self.assertTrue(self.app.store.review(mid, "approve"))
        with self.assertRaises(ValueError):
            self.app.store.review(mid, "approve")
        with patch.object(chat_server, "get_schema", return_value=schema):
            with patch.object(chat_server, "run_analysis_sql", return_value=result) as execute:
                self.app.process(mid, approved=True)
        execute.assert_called_once_with(query)
        self.assertEqual(self.app.store.message(mid)["payload"]["result"], result)

    def test_history_passed_to_answer_function(self):
        old = self.app.store.enqueue(self.chat["id"], "First question", "insights", "staging_orders")
        self.app.store.update(old, "done", "First answer")
        mid = self.app.store.enqueue(self.chat["id"], "Explain that", "insights", "staging_orders")
        with patch.object(chat_server, "answer_question", return_value="Explanation") as answer:
            self.app.process(mid)
        self.assertEqual(answer.call_args.kwargs["history"], [
            {"role": "user", "content": "First question"},
            {"role": "assistant", "content": "First answer"},
        ])


class ChatHTTPTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.app = chat_server.ChatApp(Path(self.directory.name) / "chats.sqlite")
        self.addCleanup(self.app.executor.shutdown, wait=True)
        self.server = chat_server.ThreadingHTTPServer(("127.0.0.1", 0), chat_server.handler_for(self.app))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def test_create_and_reopen_chat_through_api(self):
        request = Request(self.url + "/api/chats", data=b"{}", headers={
            "Content-Type": "application/json", "X-Retail-Client": "local-ui"})
        with urlopen(request) as response:
            created = json.load(response)
        with urlopen(self.url + "/api/chats/" + created["id"]) as response:
            self.assertEqual(json.load(response)["messages"], [])
        with urlopen(self.url + "/") as response:
            self.assertIn(b"Your data.", response.read())
            self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])

    def test_cross_origin_and_missing_header_blocked(self):
        for headers in ({"Content-Type": "application/json"}, {
            "Content-Type": "application/json", "X-Retail-Client": "local-ui", "Origin": "https://example.com"
        }):
            request = Request(self.url + "/api/chats", data=b"{}", headers=headers)
            with self.assertRaises(HTTPError) as error:
                urlopen(request)
            self.assertEqual(error.exception.code, 403)

    def test_static_path_traversal_not_served(self):
        with self.assertRaises(HTTPError) as error:
            urlopen(self.url + "/../.env")
        self.assertEqual(error.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
