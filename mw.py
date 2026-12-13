import logging

from aiogram import BaseMiddleware
from aiogram.types import Message

from config import ADMINS

log = logging.getLogger(__name__)

UPSERT = """
INSERT INTO users(id, username, first_name) VALUES($1, $2, $3)
ON CONFLICT (id) DO UPDATE SET username = EXCLUDED.username, first_name = EXCLUDED.first_name, last_seen = now()
RETURNING banned, (xmax = 0) AS is_new
"""


def ref_from_text(text: str, uid: int):
    parts = (text or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[0].startswith("/start"):
        return None
    arg = parts[1]
    arg = arg[4:] if arg.startswith("ref_") else arg[1:] if arg.startswith("r") else ""
    if not arg.isdigit() or int(arg) == uid:
        return None
    return int(arg)


class UserMW(BaseMiddleware):
    """Регистрирует юзера, режет забаненных, запоминает, кто его пригласил (только для новых юзеров)."""

    async def __call__(self, handler, event, data):
        u = data.get("event_from_user")
        if not u:
            return await handler(event, data)
        db = data["db"]
        row = await db.fetchrow(UPSERT, u.id, u.username, (u.first_name or "")[:64])
        data["new_user"] = row["is_new"]
        if row["banned"] and u.id not in ADMINS:
            return
        if row["is_new"] and isinstance(event, Message) and event.text:
            ref = ref_from_text(event.text, u.id)
            if ref:
                ok = await db.fetchval(
                    "SELECT 1 FROM users WHERE id=$1 AND NOT banned", ref)
                if ok:
                    await db.execute("UPDATE users SET referrer=$2 WHERE id=$1", u.id, ref)
                    await db.execute(
                        "INSERT INTO referrals(referrer_id, referred_id) VALUES($1,$2) ON CONFLICT DO NOTHING", ref, u.id)
        return await handler(event, data)
