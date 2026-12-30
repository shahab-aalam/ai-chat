import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import SQLITE_PATH


def now():
    return datetime.now(timezone.utc).isoformat()


def new_id():
    return str(uuid.uuid4())


@contextmanager
def connect():
    conn = sqlite3.connect(SQLITE_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with connect() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
            role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL,
            metadata TEXT,
            FOREIGN KEY(session_id) REFERENCES sessions(id)
        );
        CREATE TABLE IF NOT EXISTS documents (
            id TEXT PRIMARY KEY, session_id TEXT NOT NULL, filename TEXT NOT NULL,
            created_at TEXT NOT NULL, FOREIGN KEY(session_id) REFERENCES sessions(id)
        );
        CREATE TABLE IF NOT EXISTS pull_request_workflows (
            id TEXT PRIMARY KEY, session_id TEXT NOT NULL, status TEXT NOT NULL,
            data TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            FOREIGN KEY(session_id) REFERENCES sessions(id)
        );
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL
        );
        ''')
        # Backward-compatible migration for databases created before message metadata existed.
        message_columns = {row["name"] for row in db.execute("PRAGMA table_info(messages)")}
        if "metadata" not in message_columns:
            db.execute("ALTER TABLE messages ADD COLUMN metadata TEXT")


def get_setting(key):
    with connect() as db:
        row = db.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None


def set_setting(key, value):
    with connect() as db:
        db.execute(
            "INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)",
            (key, value)
        )


def create_session(session_id, title="New chat"):
    stamp = now()
    with connect() as db:
        db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", (session_id, title, stamp, stamp))


def list_sessions():
    with connect() as db:
        return [dict(r) for r in db.execute("SELECT * FROM sessions ORDER BY updated_at DESC")]


def get_session(session_id):
    with connect() as db:
        row = db.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not row:
            return None
        messages = [dict(r) for r in db.execute(
            "SELECT role, content, created_at, metadata FROM messages WHERE session_id=? ORDER BY id", (session_id,)
        )]
        for message in messages:
            raw_metadata = message.get("metadata")
            try:
                message["metadata"] = json.loads(raw_metadata) if raw_metadata else None
            except (TypeError, json.JSONDecodeError):
                message["metadata"] = None
        docs = [dict(r) for r in db.execute(
            "SELECT id, filename, created_at FROM documents WHERE session_id=? ORDER BY created_at", (session_id,)
        )]
        result = dict(row)
        result["messages"] = messages
        result["documents"] = docs
        result["pull_request_workflows"] = list_pr_workflows(session_id, db)
        return result


def create_pr_workflow(workflow):
    stamp = now()
    with connect() as db:
        db.execute(
            "INSERT INTO pull_request_workflows(id, session_id, status, data, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (workflow["id"], workflow["session_id"], workflow["status"],
             json.dumps(workflow, ensure_ascii=False), stamp, stamp)
        )
        db.execute("UPDATE sessions SET updated_at=? WHERE id=?", (stamp, workflow["session_id"]))


def get_pr_workflow(session_id, workflow_id=None):
    with connect() as db:
        if workflow_id is None:
            row = db.execute(
                "SELECT data FROM pull_request_workflows WHERE session_id=? ORDER BY updated_at DESC LIMIT 1",
                (session_id,)
            ).fetchone()
        else:
            row = db.execute(
                "SELECT data FROM pull_request_workflows WHERE session_id=? AND id=?",
                (session_id, workflow_id)
            ).fetchone()
        if not row:
            return None
        return json.loads(row["data"])


def list_pr_workflows(session_id, db=None):
    if db is not None:
        rows = db.execute(
            "SELECT data FROM pull_request_workflows WHERE session_id=? ORDER BY created_at",
            (session_id,)
        ).fetchall()
        return [json.loads(row["data"]) for row in rows]
    with connect() as connection:
        rows = connection.execute(
            "SELECT data FROM pull_request_workflows WHERE session_id=? ORDER BY created_at",
            (session_id,)
        ).fetchall()
        return [json.loads(row["data"]) for row in rows]


def update_pr_workflow(workflow):
    stamp = now()
    with connect() as db:
        cursor = db.execute(
            "UPDATE pull_request_workflows SET status=?, data=?, updated_at=? "
            "WHERE session_id=? AND id=?",
            (workflow["status"], json.dumps(workflow, ensure_ascii=False), stamp,
             workflow["session_id"], workflow["id"])
        )
        if not cursor.rowcount:
            raise ValueError("Merge request workflow was not found.")
        db.execute("UPDATE sessions SET updated_at=? WHERE id=?",
                   (stamp, workflow["session_id"]))


def update_session_title(session_id, title):
    with connect() as db:
        db.execute("UPDATE sessions SET title=?, updated_at=? WHERE id=?", (title, now(), session_id))


def add_message(session_id, role, content, metadata=None):
    with connect() as db:
        if role == "user":
            row = db.execute("SELECT title FROM sessions WHERE id=?", (session_id,)).fetchone()
            msg_count = db.execute(
                "SELECT COUNT(*) AS cnt FROM messages WHERE session_id=? AND role='user'", (session_id,)
            ).fetchone()["cnt"]
            if row and (row["title"] == "New chat" or msg_count == 0):
                clean = " ".join(content.strip().split())
                new_title = (clean[:42] + "...") if len(clean) > 42 else (clean or "New chat")
                db.execute("UPDATE sessions SET title=? WHERE id=?", (new_title, session_id))
        serialized_metadata = json.dumps(metadata, ensure_ascii=False) if metadata is not None else None
        db.execute("INSERT INTO messages(session_id, role, content, created_at, metadata) VALUES (?, ?, ?, ?, ?)",
                   (session_id, role, content, now(), serialized_metadata))
        db.execute("UPDATE sessions SET updated_at=? WHERE id=?", (now(), session_id))


def add_document(session_id, document_id, filename):
    with connect() as db:
        db.execute("INSERT INTO documents VALUES (?, ?, ?, ?)", (document_id, session_id, filename, now()))
        db.execute("UPDATE sessions SET updated_at=? WHERE id=?", (now(), session_id))


def get_document(session_id, document_id):
    with connect() as db:
        row = db.execute(
            "SELECT id, session_id, filename, created_at FROM documents WHERE id=? AND session_id=?",
            (document_id, session_id)
        ).fetchone()
        return dict(row) if row else None


def delete_document_record(session_id, document_id):
    with connect() as db:
        db.execute("DELETE FROM documents WHERE id=? AND session_id=?", (document_id, session_id))
        db.execute("UPDATE sessions SET updated_at=? WHERE id=?", (now(), session_id))


def delete_session(session_id):
    with connect() as db:
        db.execute("DELETE FROM messages WHERE session_id=?", (session_id,))
        db.execute("DELETE FROM documents WHERE session_id=?", (session_id,))
        db.execute("DELETE FROM pull_request_workflows WHERE session_id=?", (session_id,))
        db.execute("DELETE FROM sessions WHERE id=?", (session_id,))
