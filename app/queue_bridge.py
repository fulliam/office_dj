"""JSON interface between the Electron main process and the shared queue."""

import json
import math
import os
import sys
from contextlib import closing

from dotenv import load_dotenv

from config import STATE, database_path
from database import Database
from playback import advance, pause, volume

QUEUE_COLUMNS = "id, source, paused, revision, seek_seconds, failure"


def read_queue(db, snapshot):
    with closing(db.connect()) as conn:
        conn.execute("BEGIN")
        if not snapshot:
            return [
                dict(row) for row in conn.execute(f"SELECT {QUEUE_COLUMNS} FROM queue ORDER BY id")
            ]
        rows = conn.execute(f"""
            SELECT {QUEUE_COLUMNS},
                (SELECT COUNT(*) FROM skip_requests WHERE queue_id=queue.id) votes
            FROM queue ORDER BY id
        """)
        return {
            "rows": [dict(row) for row in rows],
            "volume": volume(conn),
            "threshold": int(os.getenv("SKIP_VOTES") or "3"),
        }


def confirmed_end(position, duration):
    if not math.isfinite(position) or position <= 0:
        return False
    if duration == "live":
        return True
    return (
        math.isfinite(duration) and duration > 0 and position >= duration - min(2, duration * 0.1)
    )


def update_track(conn, action, track_id, args):
    # The head can change between a player event and this transaction.
    head = conn.execute("SELECT MIN(id) FROM queue").fetchone()[0]
    if track_id != head:
        return False
    if action == "finish":
        if not confirmed_end(*json.loads(args[0])):
            raise SystemExit("Unconfirmed playback end")
        return advance(conn, track_id, "Воспроизведение завершено")
    reason = args[0][:100] if action == "failure" else ""
    conn.execute("UPDATE queue SET failure=? WHERE id=?", (reason, track_id))
    return True


def dispatch(db, action, *args):
    if action in {"queue", "snapshot"}:
        return read_queue(db, snapshot=action == "snapshot")
    with db.transaction() as conn:
        if action == "volume":
            return volume(conn, int(args[0]))
        track_id = int(args[0])
        if action == "next":
            return advance(conn, track_id, "Пропущено в плеере")
        if action in {"pause", "resume"}:
            return pause(conn, track_id, action == "pause")
        if action in {"finish", "failure", "playing"}:
            return update_track(conn, action, track_id, args[1:])
        if action == "ack":
            conn.execute(
                "UPDATE queue SET seek_seconds=NULL WHERE id=? AND revision=?",
                (track_id, int(args[1])),
            )
            return True
        raise SystemExit("Invalid action")


if __name__ == "__main__":
    load_dotenv(STATE / ".env")
    result = dispatch(Database(database_path()), *sys.argv[1:])
    print(json.dumps(result, ensure_ascii=False))
