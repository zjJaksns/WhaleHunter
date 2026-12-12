"""Обязательные подписки (ОП): проверка + middleware-гейт."""
import logging
import time

from aiogram import BaseMiddleware, Bot, F, Router
from aiogram.types import CallbackQuery, Message

from config import ADMINS
from ui import b, kb, main_kb, ub

log = logging.getLogger(__name__)
router = Router()
ok_until: dict[int, float] = {}  # кэш «уже подписан» на 60 сек
CACHE_SEC = 60


async def missing(bot: Bot, db, uid: int):
    rows = await db.fetch("SELECT chat_id, title, url FROM sponsors WHERE active ORDER BY id")
    out = []
    for r in rows:
        try:
            mem = await bot.get_chat_member(r["chat_id"], uid)
        except Exception as e:  # бот не админ / канал удалён — не блокируем юзера
            log.warning("sponsor %s check failed: %s", r["chat_id"], e)
            continue
        if mem.status in ("left", "kicked") or (
                mem.status == "restricted" and not getattr(mem, "is_member", True)):
            out.append(r)
    return out


def gate_kb(rows):
    btns = [[ub(f"📢 {r['title'][:40]}", r["url"])] for r in rows]
    btns.append([b("✅ Я подписался", "check_subs")])
    return kb(*btns)


GATE_TEXT = "🔒 Чтобы пользоваться ботом, подпишись на наших спонсоров и нажми «Я подписался»:"


class SubGate(BaseMiddleware):
    async def __call__(self, handler, event, data):
        u = data.get("event_from_user")
        if u is None or u.id in ADMINS:
            return await handler(event, data)
        if isinstance(event, Message) and event.successful_payment:
            return await handler(event, data)
        if isinstance(event, CallbackQuery) and event.data == "check_subs":
            return await handler(event, data)
        if ok_until.get(u.id, 0) > time.time():
            return await handler(event, data)
        miss = await missing(data["bot"], data["db"], u.id)
        if not miss:
            ok_until[u.id] = time.time() + CACHE_SEC
            return await handler(event, data)
        if isinstance(event, CallbackQuery):
            await event.answer()
            await event.message.answer(GATE_TEXT, reply_markup=gate_kb(miss))
        else:
            await event.answer(GATE_TEXT, reply_markup=gate_kb(miss))


@router.callback_query(F.data == "check_subs")
async def check(cb: CallbackQuery, bot: Bot, db):
    miss = await missing(bot, db, cb.from_user.id)
    if miss:
        return await cb.answer("❌ Ты подписан не на все каналы", show_alert=True)
    ok_until[cb.from_user.id] = time.time() + CACHE_SEC
    await cb.answer("✅ Готово!")
    try:
        await cb.message.delete()
    except Exception:
        pass
    await cb.message.answer("✅ Подписки подтверждены. Меню:", reply_markup=main_kb())
