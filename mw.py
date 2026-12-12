import logging

from aiogram import BaseMiddleware
from aiogram.types import Message

from config import ADMINS, REF_DAYS
from promo import extend_pro

log = logging.getLogger(__name__)

UPSERT = """
INSERT INTO users(id, username) VALUES($1, $2)
ON CONFLICT (id) DO UPDATE SET username = EXCLUDED.username, last_seen = now()
RETURNING banned, (xmax = 0) AS is_new
"""


class UserMW(BaseMiddleware):
    """Регистрирует юзера, режет забаненных, начисляет рефералку."""

    async def __call__(self, handler, event, data):
        u = data.get("event_from_user")
        if not u:
            return await handler(event, data)
        db = data["db"]
        row = await db.fetchrow(UPSERT, u.id, u.username)
        data["new_user"] = row["is_new"]
        if row["banned"] and u.id not in ADMINS:
            return
        if row["is_new"] and isinstance(event, Message) and event.text:
            await self._referral(event, data, u.id)
        return await handler(event, data)

    async def _referral(self, m: Message, data, uid: int):
        parts = m.text.split(maxsplit=1)
        if len(parts) != 2 or not parts[0].startswith("/start") or not parts[1].startswith("ref_"):
            return
        try:
            ref = int(parts[1][4:])
        except ValueError:
            return
        if ref == uid:
            return
        db = data["db"]
        ok = await db.fetchval(
            """UPDATE users SET referrer=$2 WHERE id=$1 AND referrer IS NULL
               AND EXISTS(SELECT 1 FROM users WHERE id=$2) RETURNING id""", uid, ref)
        if not ok:
            return
        await extend_pro(db, ref, REF_DAYS)
        try:
            await data["bot"].send_message(
                ref, f"👥 По твоей ссылке пришёл новый юзер: +{REF_DAYS} дн. Pro 🎉")
        except Exception:
            log.info("ref notify failed for %s", ref)
