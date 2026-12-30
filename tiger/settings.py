"""The model's server, from the environment (or .env): TIGER_MODEL, TIGER_PROVIDER (ollama or openai), TIGER_BASE_URL,
TIGER_API_KEY, TIGER_NUM_CTX."""
import os
from dataclasses import dataclass

from dotenv import find_dotenv, load_dotenv

OPENAI_HOST = "api.openai.com"
OPENAI_URL = f"https://{OPENAI_HOST}/v1"  # TIGER_PROVIDER=openai with no URL


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


@dataclass
class Settings:
    model: str
    url: str
    key: str = ""
    provider: str = "ollama"
    num_ctx: int = 65536

    @classmethod
    def from_env(cls, model: str | None = None) -> "Settings":
        load_dotenv(find_dotenv(usecwd=True))
        url = _env("TIGER_BASE_URL").rstrip("/")
        provider = _env("TIGER_PROVIDER").lower() or (
            "openai" if url.endswith("/v1") or OPENAI_HOST in url else "ollama")
        return cls(model=model or _env("TIGER_MODEL", default="gpt-oss:20b"),
                   url=url or (OPENAI_URL if provider == "openai" else "http://localhost:11434"),
                   key=_env("TIGER_API_KEY") or (
                       _env("OPENAI_API_KEY") if provider == "openai" else ""),
                   provider=provider, num_ctx=int(_env("TIGER_NUM_CTX", default="65536")))
