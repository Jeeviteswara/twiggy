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

DATA_DIR = ROOT / "data" / "twiggy_genie_v1"
DATABASE_URL = os.environ.get("DATABASE_URL", "")
PUBLIC_URL = os.environ.get("PUBLIC_URL") or "http://127.0.0.1:8000"
SQLITE_PATH = os.environ.get("SQLITE_PATH", str(ROOT / "twiggy.db"))

ORDER_STAGE_SECONDS = float(os.environ.get("ORDER_STAGE_SECONDS") or 30)
CONFIRMATION_TTL_SECONDS = float(os.environ.get("CONFIRMATION_TTL_SECONDS") or 600)
TOKEN_TTL_SECONDS = 60 * 24 * 3600

HIGH_VALUE_LIMIT = 2000  # rupees: above this the user must confirm twice
AVERAGE_SPEED_KMPH = 25  # city traffic, used for travel time
MAX_QUANTITY = 50
