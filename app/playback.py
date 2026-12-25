"""Shared changes to playback state. Call inside a database transaction."""


def volume(conn, value=None):
    if value is not None:
        value = max(0, min(100, int(value)))
        conn.execute("UPDATE player SET volume=? WHERE id=1", (value,))
    return conn.execute("SELECT volume FROM player WHERE id=1").fetchone()[0]


def advance(conn, target, reason):
    changed = conn.execute(
        "DELETE FROM queue WHERE id=? AND id=(SELECT MIN(id) FROM queue)", (target,)
    ).rowcount
    if changed:
        conn.execute("UPDATE vote_messages SET outcome=? WHERE queue_id=?", (reason, target))
    return bool(changed)


def pause(conn, target, paused):
    return bool(
        conn.execute(
            """UPDATE queue SET paused=?,revision=revision+1
           WHERE id=? AND id=(SELECT MIN(id) FROM queue)""",
            (int(paused), target),
        ).rowcount
    )
