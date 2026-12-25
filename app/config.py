import os
from dataclasses import dataclass, field, fields
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True, slots=True)
class Settings:
    token: str = field(repr=False)
    allowed_chat_id: int
    admin_user_ids: frozenset[int]
    db_path: Path
    skip_votes: int = 3
    max_queue_size: int = 50
    max_user_queue_size: int = 5
    user_rate_limit: int = 30
    group_rate_limit: int = 300
    rate_window_seconds: int = 60
    max_message_length: int = 2048

    def __post_init__(self):
        if (
            not -(2**53 - 1) <= self.allowed_chat_id < 0
            or not self.admin_user_ids
            or any(not 0 < x < 2**53 for x in self.admin_user_ids)
        ):
            raise ValueError("Invalid chat/admin configuration")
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
    def from_env(cls):
        load_dotenv(STATE / ".env", override=False)
        token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
        if not token:
            raise ValueError("Missing token")

        options = {
            f.name: int(os.getenv(f.name.upper(), str(f.default))) for f in cls.limit_fields()
        }
        return cls(
            token,
            int(os.environ["ALLOWED_CHAT_ID"]),
            frozenset(int(x.strip()) for x in os.environ["ADMIN_USER_IDS"].split(",") if x.strip()),
            database_path(),
            **options,
        )


ROOT = Path(__file__).resolve().parent
STATE = Path.home() / "Library" / "Application Support" / "DJ-kuca"


def database_path():
    return STATE / (os.getenv("DB_PATH") or "data/bot.sqlite3")
