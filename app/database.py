"""SQLite schema, legacy queue migration and transactional writes."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path

QUEUE = """CREATE TABLE IF NOT EXISTS queue(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL UNIQUE,
    owner_id INTEGER NOT NULL,
    created_ms INTEGER NOT NULL,
    paused INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 0,
    seek_seconds INTEGER
) STRICT"""
VOTES = """CREATE TABLE IF NOT EXISTS skip_requests(
    queue_id INTEGER REFERENCES queue(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    update_id INTEGER NOT NULL UNIQUE REFERENCES processed_updates(update_id),
    created_ms INTEGER NOT NULL, PRIMARY KEY(queue_id,user_id)
) STRICT"""


class Database:
    def __init__(self, path):
        self.path = Path(path)

    def connect(self):
        c = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA synchronous=FULL")
        return c

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        c = self.connect()
        try:
            c.execute("PRAGMA journal_mode=WAL")
        finally:
            c.close()
        with self.transaction() as c:
            c.execute(
                """CREATE TABLE IF NOT EXISTS processed_updates(
                    update_id INTEGER PRIMARY KEY,
                    created_ms INTEGER NOT NULL
                ) STRICT"""
            )
            c.execute(
                """CREATE TABLE IF NOT EXISTS rate_limits(
                    scope TEXT NOT NULL,
                    subject_id INTEGER NOT NULL,
                    window_start_ms INTEGER NOT NULL,
                    hits INTEGER NOT NULL,
                    PRIMARY KEY(scope,subject_id)
                ) STRICT"""
            )
            c.execute("""CREATE TABLE IF NOT EXISTS ourmessanger_ids(
                id INTEGER PRIMARY KEY,
                kind TEXT NOT NULL,
                external_id TEXT NOT NULL,
                UNIQUE(kind, external_id)
            ) STRICT""")
            c.execute("""CREATE TABLE IF NOT EXISTS ourmessanger_cards(
                chat_id TEXT PRIMARY KEY, queue_id INTEGER NOT NULL,
                message_id TEXT NOT NULL, content TEXT NOT NULL
            ) STRICT""")
            c.execute("""CREATE TABLE IF NOT EXISTS player(
                id INTEGER PRIMARY KEY CHECK(id=1),
                volume INTEGER NOT NULL CHECK(volume BETWEEN 0 AND 100)
            ) STRICT""")
            c.execute("INSERT OR IGNORE INTO player VALUES (1,75)")
            c.execute("""CREATE TABLE IF NOT EXISTS vote_messages(
                chat_id INTEGER PRIMARY KEY, queue_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL, caption TEXT NOT NULL,
                votes INTEGER NOT NULL, threshold INTEGER NOT NULL, outcome TEXT
            ) STRICT""")
            if "video_id" in {r["name"] for r in c.execute("PRAGMA table_info(queue)")}:
                # Preserve stable numbers even when all earlier orders were removed.
                seq = c.execute("SELECT seq FROM sqlite_sequence WHERE name='queue'").fetchone()
                c.execute("ALTER TABLE queue RENAME TO old_queue")
                c.execute("ALTER TABLE skip_requests RENAME TO old_votes")
                c.execute(QUEUE)
                c.execute(VOTES)
                c.execute(
                    "INSERT INTO queue(id,source,owner_id,created_ms) SELECT id,video_id,owner_id,created_ms FROM old_queue"
                )
                if seq:
                    c.execute("DELETE FROM sqlite_sequence WHERE name='queue'")
                    c.execute("INSERT INTO sqlite_sequence VALUES ('queue',?)", (seq[0],))
                c.execute("INSERT INTO skip_requests SELECT * FROM old_votes")
                for table in ("old_votes", "old_queue", "transactions", "users"):
                    c.execute(f"DROP TABLE {table}")
            else:
                c.execute(QUEUE)
                c.execute(VOTES)

            if "failure" not in {r["name"] for r in c.execute("PRAGMA table_info(queue)")}:
                c.execute("ALTER TABLE queue ADD COLUMN failure TEXT NOT NULL DEFAULT ''")

    @contextmanager
    def transaction(self):
        c = self.connect()
        try:
            c.execute("BEGIN IMMEDIATE")
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise
        finally:
            c.close()
