import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import database, main


class DatabaseMetadataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "test.db"
        self.patch_path = patch.object(database, "SQLITE_PATH", self.db_path)
        self.patch_path.start()

    def tearDown(self):
        self.patch_path.stop()
        self.temp.cleanup()

    def test_new_database_persists_and_reads_structured_message_metadata(self):
        database.init_db()
        database.create_session("session-1")
        comparison = {"source_branch": "feature/a", "files": [{"path": "src/a.py", "diff": "patch"}]}
        database.add_message("session-1", "assistant", "Compared branches.",
                             metadata={"git_comparison": comparison})
        loaded = database.get_session("session-1")
        self.assertEqual(loaded["messages"][0]["metadata"]["git_comparison"], comparison)

    def test_existing_database_is_migrated_without_losing_messages(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.executescript("""
                CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE documents (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, filename TEXT NOT NULL, created_at TEXT NOT NULL);
                INSERT INTO sessions VALUES ('old-session', 'Old', 'now', 'now');
                INSERT INTO messages(session_id, role, content, created_at) VALUES ('old-session', 'assistant', 'Existing answer', 'now');
            """)
        database.init_db()
        loaded = database.get_session("old-session")
        self.assertEqual(loaded["messages"][0]["content"], "Existing answer")
        self.assertIsNone(loaded["messages"][0]["metadata"])
        database.add_message("old-session", "assistant", "New answer", metadata={"ok": True})
        loaded = database.get_session("old-session")
        self.assertEqual(loaded["messages"][1]["metadata"], {"ok": True})

    def test_theme_preference_defaults_to_dark_and_persists_updates(self):
        database.init_db()

        self.assertEqual(main.get_theme_preference(), {"dark_theme": True})
        self.assertEqual(
            main.save_theme_preference(main.ThemePreference(dark_theme=False)),
            {"dark_theme": False}
        )
        self.assertEqual(main.get_theme_preference(), {"dark_theme": False})


if __name__ == "__main__":
    unittest.main(verbosity=2)
