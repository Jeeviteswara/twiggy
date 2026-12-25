"""Settings, read once from environment variables (or a local .env file)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """Minimal .env reader. Real environment variables win over the file."""
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


_load_dotenv()

def _env(name: str) -> str:
    """A setting without stray spaces, line breaks or quotes, which are easy to paste in by accident."""
    return os.environ.get(name, "").strip().strip("\"'").strip()


DATA_DIR = ROOT / "data" / "twiggy_genie_v1"
DATABASE_URL = _env("DATABASE_URL")
_vercel_host = _env("VERCEL_PROJECT_PRODUCTION_URL")  # set by Vercel
PUBLIC_URL = _env("PUBLIC_URL") or (f"https://{_vercel_host}" if _vercel_host else "http://127.0.0.1:8000")
SQLITE_PATH = _env("SQLITE_PATH") or str(ROOT / "twiggy.db")

ORDER_STAGE_SECONDS = float(_env("ORDER_STAGE_SECONDS") or 30)
CONFIRMATION_TTL_SECONDS = float(_env("CONFIRMATION_TTL_SECONDS") or 600)
TOKEN_TTL_SECONDS = 60 * 24 * 3600

# Any provider with an OpenAI-style API. Set LLM_PROVIDER and LLM_API_KEY; the rest has defaults.
_PROVIDERS = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai",
               "gemini-3.5-flash-lite,gemini-3.1-flash-lite"),
    "groq": ("https://api.groq.com/openai/v1", "openai/gpt-oss-120b"),
    "openrouter": ("https://openrouter.ai/api/v1", ""),  # needs LLM_MODEL
}
LLM_PROVIDER = (_env("LLM_PROVIDER") or "gemini").lower()
_default_url, _default_model = _PROVIDERS.get(LLM_PROVIDER, ("", ""))
LLM_BASE_URL = _env("LLM_BASE_URL") or _default_url
# One or more models, comma separated. The later ones are backups for when the first is busy.
LLM_MODELS = [m.strip() for m in (_env("LLM_MODEL") or _default_model).split(",") if m.strip()]
# How long the model thinks before answering. Low keeps the chat quick. "default" leaves it to the provider.
LLM_REASONING_EFFORT = _env("LLM_REASONING_EFFORT") or "low"
LLM_TIMEOUT_SECONDS = float(_env("LLM_TIMEOUT_SECONDS") or 20)
LLM_API_KEY = _env("LLM_API_KEY")
DAILY_MESSAGES_PER_USER = int(_env("DAILY_MESSAGES_PER_USER") or 100)

ADMIN_KEY = _env("ADMIN_KEY")  # opens /admin; empty means the page is off

HIGH_VALUE_LIMIT = 2000  # rupees: above this the user must confirm twice
AVERAGE_SPEED_KMPH = 25  # city traffic, used for travel time
MAX_QUANTITY = 50
