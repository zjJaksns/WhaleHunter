"""🐋 Киты: слежка за кошельками TON через TonAPI."""
import asyncio
import html
import logging
import time

import aiohttp
from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from config import TON_RE, TONAPI_KEY, lim
from db import is_pro
from ui import NOPREV, b, kb, show

log = logging.getLogger(__name__)
router = Router()
API = "https://tonapi.io/v2"
PAUSE = 0.3 if TONAPI_KEY else 1.3  # без ключа лимит ~1 rps


class Whale(StatesGroup):
    addr = State()


class RateLimited(Exception): ...


async def api_get(s: aiohttp.ClientSession, path: str, **params):
    h = {"Authorization": f"Bearer {TONAPI_KEY}"} if TONAPI_KEY else {}
    async with s.get(f"{API}{path}", params=params, headers=h,
                     timeout=aiohttp.ClientTimeout(total=20)) as r:
        if r.status == 429:
            raise RateLimited
        if r.status != 200:
            return None
        return await r.json()


def short(a: str) -> str:
    return a[:6] + "…" + a[-4:]


# ---------- UI ----------
@router.callback_query(F.data == "whales")
async def whales(cb: CallbackQuery, db, state: FSMContext):
    await state.clear()
    pro = await is_pro(db, cb.from_user.id)
    rows = await db.fetch("SELECT id, address, label FROM wallets WHERE user_id=$1 ORDER BY id", cb.from_user.id)
    text = f"🐋 <b>Киты</b> ({len(rows)}/{lim('wallets', pro)})\nСлежу за кошельками TON и пишу о каждой транзакции.\n"
    btns = []
    for r in rows:
        name = r["label"] or short(r["address"])
        text += f"\n• {html.escape(name)}"
        btns.append([b(f"🗑 {name[:30]}", f"wh_del:{r['id']}")])
    btns.append([b("➕ Добавить кошелёк", "wh_add")])
    btns.append([b("⬅️ Меню", "menu")])
    await show(cb, text, kb(*btns))
    await cb.answer()


@router.callback_query(F.data == "wh_add")
async def wh_add(cb: CallbackQuery, state: FSMContext):
    await state.set_state(Whale.addr)
    await cb.message.answer("Пришли адрес TON-кошелька (можно с подписью через пробел):\n"
                            "<code>UQ... Кит Вася</code>\n\n/cancel — отмена")
    await cb.answer()


@router.callback_query(F.data.startswith("wh_del:"))
async def wh_del(cb: CallbackQuery, db, state: FSMContext):
    await db.execute("DELETE FROM wallets WHERE id=$1 AND user_id=$2", int(cb.data.split(":")[1]), cb.from_user.id)
    await cb.answer("Удалено")
    await whales(cb, db, state)


@router.message(Whale.addr, F.text)
async def wh_save(m: Message, db, state: FSMContext):
    parts = m.text.split(maxsplit=1)
    addr, label = parts[0], (parts[1][:40] if len(parts) > 1 else None)
    if not TON_RE.match(addr):
        return await m.answer("❌ Не похоже на TON-адрес. Пришли ещё раз или /cancel")
    uid = m.from_user.id
    pro = await is_pro(db, uid)
    n = await db.fetchval("SELECT count(*) FROM wallets WHERE user_id=$1", uid)
    if n >= lim("wallets", pro):
        await state.clear()
        return await m.answer(f"Лимит {lim('wallets', pro)} кошельков. Pro увеличивает до {lim('wallets', True)} 👉 /menu")
    try:
        async with aiohttp.ClientSession() as s:
            acc = await api_get(s, f"/accounts/{addr}")
            if acc is None:
                return await m.answer("❌ Адрес не найден в сети. Проверь и пришли ещё раз.")
            ev = await api_get(s, f"/accounts/{addr}/events", limit=1)
    except Exception:
        return await m.answer("⚠️ TonAPI сейчас недоступен, попробуй позже.")
    last = max([e["timestamp"] for e in (ev or {}).get("events", [])] or [int(time.time())])
    await db.execute(
        """INSERT INTO wallets(user_id, address, label, last_ts) VALUES($1,$2,$3,$4)
           ON CONFLICT (user_id, address) DO UPDATE SET label=EXCLUDED.label""", uid, addr, label, last)
    await state.clear()
    await m.answer(f"✅ Слежу за {html.escape(label or short(addr))}. Новые транзакции пришлю сюда.",
                   reply_markup=kb([b("🐋 К списку", "whales")]))


# ---------- воркер ----------
def fmt(e: dict, label: str) -> str:
    lines = []
    for a in e.get("actions", [])[:4]:
        d = (a.get("simple_preview") or {}).get("description") or a.get("type", "action")
        lines.append("• " + html.escape(d))
    return (f"🐋 <b>{html.escape(label)}</b>\n" + "\n".join(lines) +
            f"\n<a href=\"https://tonviewer.com/transaction/{e['event_id']}\">tonviewer</a>")


async def cycle(bot: Bot, db, s: aiohttp.ClientSession):
    addrs = [r["address"] for r in await db.fetch(
        "SELECT DISTINCT w.address FROM wallets w JOIN users u ON u.id=w.user_id WHERE NOT u.banned")]
    for addr in addrs:
        data = await api_get(s, f"/accounts/{addr}/events", limit=10)
        await asyncio.sleep(PAUSE)
        if not data:
            continue
        events = sorted((e for e in data.get("events", []) if not e.get("in_progress")),
                        key=lambda e: e["timestamp"])
        subs = await db.fetch(
            """SELECT w.id, w.user_id, w.label, w.last_ts FROM wallets w JOIN users u ON u.id=w.user_id
               WHERE w.address=$1 AND NOT u.banned""", addr)
        for w in subs:
            new = [e for e in events if e["timestamp"] > w["last_ts"]]
            for e in new:
                if e.get("is_scam"):
                    continue
                try:
                    await bot.send_message(w["user_id"], fmt(e, w["label"] or short(addr)),
                                           link_preview_options=NOPREV)
                except Exception:
                    log.info("send to %s failed", w["user_id"])
            if new:
                await db.execute("UPDATE wallets SET last_ts=$1 WHERE id=$2", new[-1]["timestamp"], w["id"])


async def worker(bot: Bot, db):
    async with aiohttp.ClientSession() as s:
        while True:
            try:
                await cycle(bot, db, s)
            except RateLimited:
                await asyncio.sleep(15)
            except Exception:
                log.exception("whales cycle failed")
            await asyncio.sleep(20)
