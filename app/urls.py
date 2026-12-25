import os
import re
from urllib.parse import parse_qs, urlsplit

YOUTUBE = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtube-nocookie.com",
}


class InvalidVideoURL(ValueError):
    pass


def stream_hosts():
    return {
        host.strip().lower()
        for host in os.getenv("STREAM_HOSTS", "").split(",")
        if re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", host.strip().lower())
    }


def canonical_url(source):
    return source if source.startswith("https://") else "https://youtu.be/" + source


def parse_source(raw):
    if not raw or len(raw) > 2048 or re.search(r"[\s\\\x00-\x1f\x7f]", raw):
        raise InvalidVideoURL()
    if "://" not in raw:
        raw = "https://" + raw
    try:
        p = urlsplit(raw)
        host = p.netloc.lower()
        if host in YOUTUBE and p.scheme in ("http", "https"):
            path = p.path.rstrip("/")
            if host == "youtu.be":
                vid = path[1:]
            elif path == "/watch":
                (vid,) = parse_qs(p.query).get("v", [])
            else:
                vid = re.fullmatch(r"/(?:shorts|live|embed|v)/([^/]+)", path)
                vid = vid and vid[1]
            if vid and re.fullmatch(r"[a-zA-Z0-9_-]{11}", vid):
                return vid
        elif p.scheme == "https" and host in stream_hosts() and p.path:
            return p._replace(netloc=host, fragment="").geturl()
    except ValueError:
        pass
    raise InvalidVideoURL()


def extract_candidates(text):
    return [
        s.rstrip(".,!)]>")
        for s in re.findall(
            r"(?i)(?<![\w./@-])(?:https?://|(?:www\.|m\.|music\.)?(?:youtube\.com|youtu\.be)/)[^\s<>]+",
            text,
        )
    ]
