import os
import re

TOKEN = os.environ["BOT_TOKEN"]
DSN = os.environ["DATABASE_URL"]
ADMINS = {int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()}

MINT_PRICE = int(os.getenv("MINT_PRICE", "150"))  # Stars
REF_DAYS = int(os.getenv("REF_DAYS", "3"))
TONAPI_KEY = os.getenv("TONAPI_KEY", "")
HUNTER_PROXY = os.getenv("HUNTER_PROXY") or None
IMAGE_API = os.getenv(
    "IMAGE_API",
    "https://image.pollinations.ai/prompt/{prompt}?width=1024&height=1024&nologo=true&seed={seed}")

# (free, pro)
LIMITS = {"wallets": (3, 30), "hunts": (2, 20), "art_day": (3, 30)}


def lim(name: str, pro: bool) -> int:
    return LIMITS[name][1 if pro else 0]


TON_RE = re.compile(r"^(?:[EU]Q[A-Za-z0-9_\-]{46}|-?\d:[0-9a-fA-F]{64})$")
