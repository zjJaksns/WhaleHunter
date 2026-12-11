import os
import secrets
import time
from datetime import datetime, timedelta, timezone

import asyncpg
from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, LabeledPrice, Message,
                           PreCheckoutQuery)

router = Router()

ADMINS = {int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()}
PRO_PRICE = int(os.getenv("PRO_PRICE", "250"))  # цена Pro в Stars
PRO_DAYS = int(os.getenv("PRO_DAYS", "30"))

_attempts: dict[int, list[float]] = {}


class SoldOut(Exception): ...
class Already(Exception): ...


def rate_ok(uid: int, limit: int = 5, window: int = 60) -> bool:
    now = time.time()
    hits = [t for t in _attempts.get(uid, []) if now - t < window]
    hits.append(now)
    _attempts[uid] = hits
    return len(hits) <= limit


def price_with(base: int, ptype: str, value: int) -> int:
    if ptype == "percent":
        return max(1, base * (100 - value) // 100)
    if ptype == "fixed":
        return max(1, base - value)
    return base


def label(ptype: str, value: int) -> str:
    return {"percent": f"−{value}% на Pro",
            "fixed": f"−{value} ⭐ на Pro",
            "days": f"+{value} дней Pro"}[ptype]


async def extend_pro(c, uid: int, days: int):
    await c.execute(
        """INSERT INTO users(id, pro_until) VALUES($1, now() + make_interval(days => $2))
           ON CONFLICT (id) DO UPDATE SET pro_until =
             GREATEST(COALESCE(users.pro_until, now()), now()) + make_interval(days => $2)""",
        uid, days)


async def redeem(db: asyncpg.Pool, uid: int, code: str):
    """Возвращает (status, promo). status: ok | invalid | dup | soldout"""
    try:
        async with db.acquire() as c:
            async with c.transaction():
                p = await c.fetchrow(
                    """SELECT * FROM promos WHERE code=$1 AND active
                       AND (expires_at IS NULL OR expires_at > now())""", code)
                if not p:
                    return "invalid", None
                # атомарно: счётчик растёт только пока есть места
                ok = await c.fetchval(
                    "UPDATE promos SET used=used+1 WHERE id=$1 AND used<max_uses RETURNING id",
                    p["id"])
                if not ok:
                    raise SoldOut
                ins = await c.fetchval(
                    """INSERT INTO redeems(promo_id,user_id) VALUES($1,$2)
                       ON CONFLICT DO NOTHING RETURNING id""", p["id"], uid)
                if not ins:
                    raise Already  # откатит и инкремент
                if p["type"] == "days":
                    await extend_pro(c, uid, p["value"])
                    await c.execute("UPDATE redeems SET consumed=TRUE WHERE id=$1", ins)
                return "ok", p
    except SoldOut:
        return "soldout", None
    except Already:
        return "dup", None


async def best_check(db: asyncpg.Pool, uid: int):
    return await db.fetchrow(
        """SELECT r.id, p.type, p.value FROM redeems r
           JOIN promos p ON p.id = r.promo_id
           WHERE r.user_id=$1 AND NOT r.consumed AND p.type IN ('percent','fixed')
             AND (p.expires_at IS NULL OR p.expires_at > now())
           ORDER BY CASE p.type WHEN 'percent' THEN $2*p.value/100 ELSE p.value END DESC
           LIMIT 1""", uid, PRO_PRICE)


MSG = {
    "invalid": "❌ Код не найден или истёк.",
    "dup": "⚠️ Ты уже активировал этот чек.",
    "soldout": "😔 Чек уже разобрали.",
}


async def handle_code(m: Message, db: asyncpg.Pool, code: str):
    if not rate_ok(m.from_user.id):
        return await m.answer("⏳ Слишком много попыток, подожди минуту.")
    status, p = await redeem(db, m.from_user.id, code.strip())
    if status != "ok":
        return await m.answer(MSG[status])
    if p["type"] == "days":
        text = f"🎁 Активировано: {label(p['type'], p['value'])}\nPro уже работает!"
        kb = None
    else:
        left = p["max_uses"] - p["used"] - 1
        text = (f"🎁 Тебе выпал чек!\n{label(p['type'], p['value'])}\n"
                f"Осталось активаций: {left} из {p['max_uses']}")
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="⭐ Купить со скидкой", callback_data="buy_pro")]])
    await m.answer(text, reply_markup=kb)


# ---------- пользователь ----------
@router.message(CommandStart(deep_link=True))
async def start_deeplink(m: Message, command: CommandObject, db: asyncpg.Pool):
    arg = command.args or ""
    if arg.startswith("chk_"):
        return await handle_code(m, db, arg[4:])
    await m.answer("Привет! Главное меню: /start")


@router.message(Command("promo"))
async def promo_cmd(m: Message, command: CommandObject, db: asyncpg.Pool):
    if not command.args:
        return await m.answer("Введи так: /promo КОД")
    await handle_code(m, db, command.args)


@router.callback_query(F.data == "my_checks")
async def my_checks(cb: CallbackQuery, db: asyncpg.Pool):
    rows = await db.fetch(
        """SELECT p.type, p.value, p.expires_at FROM redeems r
           JOIN promos p ON p.id=r.promo_id
           WHERE r.user_id=$1 AND NOT r.consumed
             AND (p.expires_at IS NULL OR p.expires_at > now())""", cb.from_user.id)
    if not rows:
        return await cb.answer("Активных чеков нет", show_alert=True)
    lines = []
    for r in rows:
        till = r["expires_at"].strftime("%d.%m %H:%M") if r["expires_at"] else "бессрочно"
        lines.append(f"🎁 {label(r['type'], r['value'])} · до {till}")
    await cb.message.edit_text("Мои чеки:\n\n" + "\n".join(lines))


# ---------- оплата Pro ----------
@router.callback_query(F.data == "buy_pro")
async def buy_pro(cb: CallbackQuery, bot: Bot, db: asyncpg.Pool):
    chk = await best_check(db, cb.from_user.id)
    amount, rid = PRO_PRICE, 0
    desc = f"Pro на {PRO_DAYS} дней"
    if chk:
        amount = price_with(PRO_PRICE, chk["type"], chk["value"])
        rid = chk["id"]
        desc += f" · {label(chk['type'], chk['value'])}"
    await bot.send_invoice(
        chat_id=cb.from_user.id, title="WhaleHunter Pro", description=desc,
        payload=f"pro:{rid}", currency="XTR", provider_token="",
        prices=[LabeledPrice(label="Pro", amount=amount)])
    await cb.answer()


@router.pre_checkout_query()
async def pre_checkout(q: PreCheckoutQuery):
    await q.answer(ok=True)


@router.message(F.successful_payment)
async def paid(m: Message, db: asyncpg.Pool):
    rid = int(m.successful_payment.invoice_payload.split(":")[1])
    async with db.acquire() as c:
        async with c.transaction():
            await extend_pro(c, m.from_user.id, PRO_DAYS)
            if rid:  # скидка сгорает только после реальной оплаты
                await c.execute(
                    "UPDATE redeems SET consumed=TRUE WHERE id=$1 AND user_id=$2",
                    rid, m.from_user.id)
    await m.answer(f"✅ Pro активен на {PRO_DAYS} дней. Спасибо!")


# ---------- админ ----------
@router.message(Command("newpromo"))
async def newpromo(m: Message, command: CommandObject, bot: Bot, db: asyncpg.Pool):
    if m.from_user.id not in ADMINS:
        return
    try:
        ptype, value, uses, hours = (command.args or "").split()
        assert ptype in ("percent", "fixed", "days")
        value, uses = int(value), int(uses)
        hours = int(hours.rstrip("h"))
    except Exception:
        return await m.answer("Формат: /newpromo percent|fixed|days ЗНАЧЕНИЕ АКТИВАЦИЙ ЧАСОВ\n"
                              "Пример: /newpromo percent 30 50 48h")
    code = secrets.token_urlsafe(6)
    exp = datetime.now(timezone.utc) + timedelta(hours=hours)
    await db.execute(
        """INSERT INTO promos(code,type,value,max_uses,expires_at,created_by)
           VALUES($1,$2,$3,$4,$5,$6)""", code, ptype, value, uses, exp, m.from_user.id)
    me = await bot.me()
    await m.answer(f"✅ Создан: {label(ptype, value)}\nКод: {code}\n"
                   f"Чек: https://t.me/{me.username}?start=chk_{code}")


@router.message(Command("promostats"))
async def promostats(m: Message, command: CommandObject, db: asyncpg.Pool):
    if m.from_user.id not in ADMINS or not command.args:
        return
    p = await db.fetchrow("SELECT * FROM promos WHERE code=$1", command.args.strip())
    if not p:
        return await m.answer("Не найден")
    paid_n = await db.fetchval(
        "SELECT count(*) FROM redeems WHERE promo_id=$1 AND consumed", p["id"])
    await m.answer(f"{label(p['type'], p['value'])}\nАктиваций: {p['used']}/{p['max_uses']}\n"
                   f"Использовано/куплено: {paid_n}")
