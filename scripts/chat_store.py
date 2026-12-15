"""Durable, local conversation storage. No model or database credentials stored."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


def now():
    return datetime.now(timezone.utc).isoformat()


class ChatStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS chats (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                    role TEXT NOT NULL, content TEXT NOT NULL, status TEXT NOT NULL,
                    mode TEXT NOT NULL, payload TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS messages_chat ON messages(chat_id, created_at);
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def recover(self):
        with self.connection() as db:
            db.execute("UPDATE messages SET status='error', content=? WHERE status IN ('queued','running')",
                       ("This request was interrupted by a restart. Please send it again.",))

    def create(self):
        chat = {"id": uuid4().hex, "title": "New conversation", "created_at": now(), "updated_at": now()}
        with self.connection() as db:
            db.execute("INSERT INTO chats VALUES (:id,:title,:created_at,:updated_at)", chat)
        return chat

    def list(self):
        with self.connection() as db:
            return [dict(row) for row in db.execute("""
                SELECT c.*, EXISTS(SELECT 1 FROM messages m WHERE m.chat_id=c.id
                    AND m.status IN ('queued','running')) AS busy
                FROM chats c ORDER BY updated_at DESC LIMIT 200
            """)]

    def get(self, chat_id):
        with self.connection() as db:
            row = db.execute("SELECT * FROM chats WHERE id=?", (chat_id,)).fetchone()
            if row is None:
                raise KeyError("Conversation not found")
            chat = dict(row)
            chat["messages"] = []
            for message in db.execute("SELECT * FROM messages WHERE chat_id=? ORDER BY rowid", (chat_id,)):
                item = dict(message)
                item["payload"] = json.loads(item["payload"])
                chat["messages"].append(item)
            return chat

    def rename(self, chat_id, title):
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 100:
            raise ValueError("Use a title from 1 to 100 characters")
        with self.connection() as db:
            cursor = db.execute("UPDATE chats SET title=?,updated_at=? WHERE id=?", (title.strip(), now(), chat_id))
            if not cursor.rowcount:
                raise KeyError("Conversation not found")

    def delete(self, chat_id):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM messages WHERE chat_id=? AND status IN ('queued','running')", (chat_id,)).fetchone():
                raise ValueError("Wait for the active request to finish before deleting this chat")
            if not db.execute("DELETE FROM chats WHERE id=?", (chat_id,)).rowcount:
                raise KeyError("Conversation not found")

    def enqueue(self, chat_id, content, mode, table, action=None):
        if not isinstance(content, str) or not 1 <= len(content.strip()) <= 3000:
            raise ValueError("Enter a question from 1 to 3,000 characters")
        if mode not in {"insights", "explore"}:
            raise ValueError("Unknown chat mode")
        if table not in {"staging_orders", "daily_sales", "customer_analytics", "customer_predictions"}:
            raise ValueError("Unknown table")
        if action not in {None, "summary", "top", "sales"} or (action and mode != "insights"):
            raise ValueError("Unknown quick action")
        message_id = uuid4().hex
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM chats WHERE id=?", (chat_id,)).fetchone():
                raise KeyError("Conversation not found")
            if db.execute("SELECT 1 FROM messages WHERE chat_id=? AND status IN ('queued','running')", (chat_id,)).fetchone():
                raise ValueError("This conversation already has a request in progress")
            if db.execute("SELECT COUNT(*) FROM messages WHERE status IN ('queued','running')").fetchone()[0] >= 3:
                raise ValueError("Three requests are already waiting. Please try again when one finishes")
            first = not db.execute("SELECT 1 FROM messages WHERE chat_id=?", (chat_id,)).fetchone()
            db.execute("INSERT INTO messages VALUES (?,?,?,?,?,?,?,?)",
                       (uuid4().hex, chat_id, "user", content.strip(), "done", mode, "{}", now()))
            db.execute("INSERT INTO messages VALUES (?,?,?,?,?,?,?,?)",
                       (message_id, chat_id, "assistant", "", "queued", mode,
                        json.dumps({"table": table, "question": content.strip(), "action": action}), now()))
            if first:
                db.execute("UPDATE chats SET title=? WHERE id=?", (content.strip()[:65], chat_id))
            db.execute("UPDATE chats SET updated_at=? WHERE id=?", (now(), chat_id))
        return message_id

    def message(self, message_id):
        with self.connection() as db:
            row = db.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
            if row is None:
                raise KeyError("Message not found")
            item = dict(row)
            item["payload"] = json.loads(item["payload"])
            return item

    def update(self, message_id, status, content, payload=None):
        with self.connection() as db:
            if payload is None:
                db.execute("UPDATE messages SET status=?,content=? WHERE id=?", (status, content, message_id))
            else:
                db.execute("UPDATE messages SET status=?,content=?,payload=? WHERE id=?",
                           (status, content, json.dumps(payload), message_id))
            db.execute("UPDATE chats SET updated_at=? WHERE id=(SELECT chat_id FROM messages WHERE id=?)", (now(), message_id))

    def review(self, message_id, decision):
        if decision not in {"approve", "decline"}:
            raise ValueError("Choose approve or decline")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
            if row is None:
                raise KeyError("Message not found")
            if row["status"] != "awaiting_approval":
                raise ValueError("This proposal has already been handled")
            if decision == "approve" and db.execute(
                "SELECT 1 FROM messages WHERE chat_id=? AND status IN ('queued','running')", (row["chat_id"],)
            ).fetchone():
                raise ValueError("Wait for the current request to finish")
            status = "queued" if decision == "approve" else "declined"
            content = "Approved query is waiting to run." if decision == "approve" else "Query declined. No SQL was executed."
            db.execute("UPDATE messages SET status=?,content=? WHERE id=?", (status, content, message_id))
        return decision == "approve"
