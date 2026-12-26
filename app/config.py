import os
from dataclasses import dataclass, field, fields
from pathlib import Path

from dotenv import dotenv_values, load_dotenv

from platform_utils import state_directory


@dataclass(frozen=True, slots=True, kw_only=True)
class QueueLimits:
    skip_votes: int = 3
    max_queue_size: int = 50
    max_user_queue_size: int = 5
    user_rate_limit: int = 30
    group_rate_limit: int = 300
    rate_window_seconds: int = 60
    max_message_length: int = 2048

    def __post_init__(self):
        if (
            not 1 <= self.skip_votes <= 100
            or not 1 <= self.max_user_queue_size <= self.max_queue_size <= 500
        ):
            raise ValueError("Invalid queue limits")
        if (
            not 1 <= self.user_rate_limit <= 1000
            or not 1 <= self.group_rate_limit <= 10000
            or not 1 <= self.rate_window_seconds <= 3600
            or not 64 <= self.max_message_length <= 4096
        ):
            raise ValueError("Invalid rate limits")

    @classmethod
    def limit_fields(cls):
        return [item for item in fields(cls) if isinstance(item.default, int)]

    @classmethod
    def limits_from_env(cls):
        return {f.name: int(os.getenv(f.name.upper(), str(f.default))) for f in cls.limit_fields()}


@dataclass(frozen=True, slots=True)
class OurSettings(QueueLimits):
    allowed_chat_id: str
    admin_user_ids: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Settings(QueueLimits):
    token: str = field(repr=False)
    allowed_chat_id: int
    admin_user_ids: frozenset[int]
    db_path: Path

    def __post_init__(self):
        QueueLimits.__post_init__(self)
        if (
            not -(2**53 - 1) <= self.allowed_chat_id < 0
            or not self.admin_user_ids
            or any(not 0 < x < 2**53 for x in self.admin_user_ids)
        ):
            raise ValueError("Invalid chat/admin configuration")

    @classmethod
    def from_env(cls):
        load_dotenv(STATE / ".env", override=False)
        token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
        if not token:
            raise ValueError("Missing token")

        return cls(
            token,
            int(os.environ["ALLOWED_CHAT_ID"]),
            frozenset(int(x.strip()) for x in os.environ["ADMIN_USER_IDS"].split(",") if x.strip()),
            database_path(),
            **cls.limits_from_env(),
        )


ROOT = Path(__file__).resolve().parent
STATE = state_directory()


def database_path():
    return STATE / (os.getenv("DB_PATH") or "data/bot.sqlite3")


def load_local_settings(*, shared_only=False):
    keys = ("TELEGRAM_BOT_TOKEN", "ALLOWED_CHAT_ID", "ADMIN_USER_IDS")
    directories = [ROOT.parent, ROOT]
    if directory := os.getenv("DJ_SETTINGS_DIR"):
        directories.insert(0, Path(directory))
    for directory in directories:
        for name in (".env", ".env.txt", "env", "env.txt"):
            path = directory / name
            if not path.is_file():
                continue
            values = dotenv_values(path, encoding="utf-8-sig")
            # Only import application settings. Keep the queue in its existing location.
            allowed = {
                "PLAYER_PROXY",
                "STREAM_HOSTS",
                "PLAYER_ADBLOCK",
            }
            if not shared_only:
                allowed.update((*keys, "TELEGRAM_PROXY"))
            allowed.update(field.name.upper() for field in Settings.limit_fields())
            for key in allowed:
                if (values.get(key) or "").strip():
                    os.environ[key] = values[key].strip()
            return path
