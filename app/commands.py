"""Message parsing shared by the two bot transports."""

import re

from service import Request, Service
from urls import InvalidVideoURL, extract_candidates, parse_source

BUTTON = r"^(?:skip|unskip|pause|resume|quieter|louder):[1-9][0-9]{0,18}\Z"


def button_request(event_id, chat_id, user_id, data):
    if not re.fullmatch(BUTTON, data):
        return None
    action, target = data.split(":", 1)
    argument = {"quieter": "-10", "louder": "+10"}.get(action, "")
    return Request(
        event_id, chat_id, user_id, "volume" if argument else action, argument, target=int(target)
    )


COMMANDS = Service.ACTIONS - {"invalid"}


def expand_links(text, entities):
    # Telegram offsets are UTF-16 units. Preserve the order of hidden and plain links.
    raw = text.encode("utf-16-le")
    for entity in sorted(entities, key=lambda item: item.offset, reverse=True):
        if entity.type == "text_link" and entity.url:
            start = 2 * entity.offset
            end = start + 2 * entity.length
            raw = raw[:start] + (" " + entity.url + " ").encode("utf-16-le") + raw[end:]
    return raw.decode("utf-16-le").strip()


def parse_action(text, bot_username):
    if text.startswith("/"):
        parts = text.split(maxsplit=1)
        name, sep, target = parts[0][1:].partition("@")
        arg = parts[1].strip() if len(parts) > 1 else ""
        if sep and target.casefold() != bot_username.casefold():
            return None
        name = name.lower()
        if name not in COMMANDS:
            return None
        if name != "volume" and bool(arg) != (name in {"add", "remove", "seek"}):
            return ("invalid", "")
        return name, arg
    candidates = extract_candidates(text)
    if not candidates:
        return None
    supported = []
    for url in candidates:
        try:
            parse_source(url)
        except InvalidVideoURL:
            continue
        supported.append(url)
    return ("add", " ".join(supported)) if supported else None
