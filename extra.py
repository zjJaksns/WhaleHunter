"""Промокоды, ежедневный бонус, история выводов."""
import html
import re
from datetime import datetime, timezone

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from db import dec, money
from ui import b, kb, show

router = Router()
CODE_RE = re.compile(r"^[A-Z0-9_]{3,20}$")


class Promo(StatesGroup):
    code = State()


async def redeem(db, uid: int, code: str) -> str:
    code = code.strip().upper()[:32]
    async with db.acquire() as c, c.transaction():
        p = await c.fetchrow("SELECT * FROM promocodes WHERE code=$1 FOR UPDATE", code)
        if not p or not p["active"]:
            return "❌ Такого промокода нет."
        if p["used"] >= p["max_uses"]:
            return "😔 Этот промокод уже закончился."
        if await c.fetchval("SELECT 1 FROM promo_uses WHERE code=$1 AND user_id=$2", code, uid):
            return "Ты уже активировал этот промокод."
        await c.execute("INSERT INTO promo_uses(code, user_id) VALUES($1,$2)", code, uid)
        await c.execute("UPDATE promocodes SET used=used+1 WHERE code=$1", code)
        await c.execute("UPDATE users SET balance=balance+$2 WHERE id=$1", uid, p["amount"])
        await c.execute("INSERT INTO ledger(user_id, delta, reason) VALUES($1,$2,$3)", uid, p["amount"], f"promo:{code}")
    return f"🎉 Промокод активирован: <b>+{money(p['amount'])}</b> на баланс!"


@router.callback_query(F.data == "promo")
async def promo_ask(cb: CallbackQuery, state: FSMContext):
    await state.set_state(Promo.code)
    await cb.message.answer("🎟 Пришли промокод одним сообщением.\n/cancel — отмена")
    await cb.answer()


@router.message(Command("promo"))
async def promo_cmd(m: Message, command: CommandObject, db, state: FSMContext):
    if command.args:
        await state.clear()
        return await m.answer(await redeem(db, m.from_user.id, command.args))
    await state.set_state(Promo.code)
    await m.answer("🎟 Пришли промокод одним сообщением.\n/cancel — отмена")


@router.message(Promo.code, F.text)
async def promo_got(m: Message, db, state: FSMContext):
    await state.clear()
    await m.answer(await redeem(db, m.from_user.id, m.text), reply_markup=kb([b("‹ Меню", "menu")]))


@router.callback_query(F.data == "bonus")
async def bonus(cb: CallbackQuery, db):
    amount = await dec(db, "bonus")
    uid = cb.from_user.id
    if amount <= 0:
        return await cb.answer("Бонус сейчас отключён", show_alert=True)
    if not await db.fetchval("SELECT 1 FROM referrals WHERE referrer_id=$1 AND rewarded LIMIT 1", uid):
        return await cb.answer("🎁 Ежедневный бонус открывается после первого приглашённого друга. Забери ссылку в «Заработать»!",
                               show_alert=True)
    row = await db.fetchrow("UPDATE users SET balance=balance+$2, last_bonus=now() WHERE id=$1 "
                            "AND (last_bonus IS NULL OR last_bonus < now() - interval '24 hours') RETURNING balance", uid, amount)
    if not row:
        last = await db.fetchval("SELECT last_bonus FROM users WHERE id=$1", uid)
        left = 24 * 3600 - (datetime.now(timezone.utc) - last).total_seconds()
        h, m = divmod(max(0, int(left)) // 60, 60)
        return await cb.answer(f"Следующий бонус через {h}ч {m}м ⏱", show_alert=True)
    await db.execute("INSERT INTO ledger(user_id, delta, reason) VALUES($1,$2,'bonus')", uid, amount)
    await cb.answer(f"🎁 +{money(amount)} — ежедневный бонус! Баланс: {money(row['balance'])}", show_alert=True)


@router.callback_query(F.data == "wdhist")
async def wdhist(cb: CallbackQuery, db):
    rows = await db.fetch("SELECT id, amount, fee, status, created_at FROM withdrawals WHERE user_id=$1 ORDER BY id DESC LIMIT 10",
                          cb.from_user.id)
    mark = {"paid": "✅ выплачено", "pending": "⏳ в обработке", "processing": "⏳ в обработке", "rejected": "❌ отклонено"}
    lines = [f"#{r['id']} · <b>{money(r['amount'] - r['fee'])}</b> · {mark.get(r['status'], r['status'])} · {r['created_at']:%d.%m}" for r in rows]
    await show(cb, "📜 <b>Мои выводы</b>\n\n" + ("\n".join(lines) or "Пока выводов не было."),
               kb([b("💵 Вывести деньги", "wd")], [b("‹ Назад", "profile")]))
    await cb.answer()
