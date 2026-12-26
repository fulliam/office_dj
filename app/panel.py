"""Read the same playback state for every messenger."""

from urls import canonical_url


def current_track(conn):
    return conn.execute("""
        SELECT id, source, failure, paused,
            (SELECT volume FROM player WHERE id=1) AS volume,
            (SELECT COUNT(*) FROM skip_requests WHERE queue_id=queue.id) AS votes
        FROM queue ORDER BY id LIMIT 1
    """).fetchone()


def controls(head, threshold):
    q, source, failure, paused, volume, votes = head
    caption = f"#{q} · {canonical_url(source).split('?')[0][:160]}"
    caption += f"\n{'🔊' if volume else '🔇'} Громкость {volume}%"
    if failure:
        caption += f"\n⚠️ {failure}. Заказ сохранён, повтор автоматически."
    if paused:
        caption += "  ·  ⏸ На паузе"
    text = ("⏳ Ждёт повтора" if failure else "🎧 Сейчас в плеере") + "\n" + caption
    keys = [
        [(f"⏭ Пропустить · {votes}/{threshold}", f"skip:{q}"), ("Отозвать голос", f"unskip:{q}")],
        [
            ("🔉 −10%", f"quieter:{q}"),
            ("▶ Продолжить" if paused else "⏸ Пауза", f"{'resume' if paused else 'pause'}:{q}"),
            ("🔊 +10%", f"louder:{q}"),
        ],
    ]
    return {"id": q, "caption": caption, "text": text, "buttons": keys}
