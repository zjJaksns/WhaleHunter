"""Вывод денег: заявка пользователя, обработка в админке (авто через CryptoBot или вручную)."""
import html
import logging
import math
from decimal import Decimal

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery

import cryptopay
from config import ADMINS
from core import disp
from db import min_withdraw, money, reward
from ui import b, kb, show

log = logging.getLogger(__name__)
router = Router()


@router.callback_query(F.data == "wd")
async def wd(cb: CallbackQuery, db):
    uid = cb.from_user.id
    bal = await db.fetchval("SELECT balance FROM users WHERE id=$1", uid)
    pend = await db.fetchrow("SELECT id, amount FROM withdrawals WHERE user_id=$1 AND status IN ('pending','processing')", uid)
    if pend:
        return await cb.answer(f"Заявка #{pend['id']} на {money(pend['amount'])} уже в обработке ⏳", show_alert=True)
    mw, r = await min_withdraw(db), await reward(db)
    if bal < mw:
        need = math.ceil((mw - bal) / r)
        return await cb.answer(f"Минимум для вывода {money(mw)}. Твой баланс {money(bal)}.\nОсталось пригласить {need} чел.",
                               show_alert=True)
    await show(cb, (f"💵 <b>Вывод средств</b>\n\n<blockquote>Сумма: <b>{money(bal)}</b>\nКуда: <b>CryptoBot</b> (USDT, твой аккаунт Telegram)</blockquote>\n"
                    f"Перед выводом убедись, что запускал @CryptoBot — иначе выплата не пройдёт.\n\nПодтвердить заявку?"),
               kb([b("✅ Подтвердить", "wd_ok")], [b("‹ Отмена", "menu")]))
    await cb.answer()


@router.callback_query(F.data == "wd_ok")
async def wd_ok(cb: CallbackQuery, bot: Bot, db):
    uid = cb.from_user.id
    mw = await min_withdraw(db)
    async with db.acquire() as c, c.transaction():
        bal = await c.fetchval("SELECT balance FROM users WHERE id=$1 FOR UPDATE", uid)
        pend = await c.fetchval("SELECT 1 FROM withdrawals WHERE user_id=$1 AND status IN ('pending','processing')", uid)
        if pend or bal < mw:
            return await cb.answer("Заявка уже создана или баланс изменился", show_alert=True)
        await c.execute("UPDATE users SET balance=0 WHERE id=$1", uid)
        wid = await c.fetchval("INSERT INTO withdrawals(user_id, amount) VALUES($1,$2) RETURNING id", uid, bal)
        await c.execute("INSERT INTO ledger(user_id, delta, reason) VALUES($1,$2,$3)", uid, -bal, f"withdraw:{wid}")
    await show(cb, f"✅ <b>Заявка #{wid} создана</b>\n\nСумма: <b>{money(bal)}</b>. Выплата придёт на твой CryptoBot после проверки.",
               kb([b("‹ Меню", "menu")]))
    await cb.answer()
    u = await db.fetchrow("SELECT username, first_name FROM users WHERE id=$1", uid)
    for a in ADMINS:
        try:
            await bot.send_message(a, f"💸 <b>Новая заявка #{wid}</b>\n{html.escape(disp(u['username'], u['first_name'], uid))} "
                                      f"(<code>{uid}</code>) — <b>{money(bal)}</b>", reply_markup=wd_admin_kb(wid))
        except Exception:
            pass


def wd_admin_kb(wid: int):
    rows = []
    if cryptopay.enabled():
        rows.append([b("💸 Выплатить через CryptoBot", f"adm:wd_pay:{wid}")])
    rows.append([b("✅ Выплачено вручную", f"adm:wd_man:{wid}"), b("❌ Отклонить", f"adm:wd_rej:{wid}")])
    return kb(*rows)


# ---- обработка (вызывается из админки) ----
async def finish_paid(bot: Bot, db, wid: int, note: str):
    row = await db.fetchrow("UPDATE withdrawals SET status='paid', processed_at=now(), note=$2 WHERE id=$1 "
                            "AND status IN ('pending','processing') RETURNING user_id, amount", wid, note)
    if not row:
        return None
    await db.execute("UPDATE users SET withdrawn=withdrawn+$2 WHERE id=$1", row["user_id"], row["amount"])
    try:
        await bot.send_message(row["user_id"], f"✅ Выплата <b>{money(row['amount'])}</b> отправлена на твой CryptoBot. Спасибо!")
    except Exception:
        pass
    return row


async def pay_via_cryptobot(bot: Bot, db, wid: int):
    """-> (ok, текст для админа)"""
    row = await db.fetchrow("UPDATE withdrawals SET status='processing' WHERE id=$1 AND status='pending' "
                            "RETURNING user_id, amount", wid)
    if not row:
        return False, "Заявка уже обработана"
    try:
        await cryptopay.transfer(row["user_id"], Decimal(row["amount"]), f"wd{wid}", f"Выплата #{wid}")
    except cryptopay.CryptoPayError as e:
        await db.execute("UPDATE withdrawals SET status='pending' WHERE id=$1", wid)
        hint = {"INSUFFICIENT_FUNDS": "На балансе приложения Crypto Pay не хватает USDT — пополни кошелёк в @CryptoBot.",
                "USER_NOT_FOUND": "Юзер не запускал @CryptoBot — пусть нажмёт Start там.",
                "SPEND_ID_ALREADY_USED": "Эта выплата уже проходила — проверь историю в @CryptoBot и отметь «вручную»."}.get(str(e), "")
        return False, f"❌ Crypto Pay: {html.escape(str(e))}\n{hint}"
    await finish_paid(bot, db, wid, "cryptobot")
    return True, f"✅ Заявка #{wid}: {money(row['amount'])} выплачено через CryptoBot"


async def reject(bot: Bot, db, wid: int):
    async with db.acquire() as c, c.transaction():
        row = await c.fetchrow("UPDATE withdrawals SET status='rejected', processed_at=now() WHERE id=$1 "
                               "AND status='pending' RETURNING user_id, amount", wid)
        if not row:
            return None
        await c.execute("UPDATE users SET balance=balance+$2 WHERE id=$1", row["user_id"], row["amount"])
        await c.execute("INSERT INTO ledger(user_id, delta, reason) VALUES($1,$2,$3)", row["user_id"], row["amount"], f"refund:{wid}")
    try:
        await bot.send_message(row["user_id"], f"❌ Заявка #{wid} отклонена, {money(row['amount'])} вернулись на баланс. "
                                               f"Если есть вопросы — напиши в поддержку.")
    except Exception:
        pass
    return row
