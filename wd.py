"""Вывод денег: лимиты (мин/макс), комиссия, пауза, авто-выплата или ручная обработка в админке."""
import html
import logging
import math
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery

import cryptopay
from config import ADMINS
from core import disp
from db import dec, flag, min_withdraw, money, reward
from ui import b, kb, show

log = logging.getLogger(__name__)
router = Router()


async def plan(c, uid: int) -> dict:
    """Считает, что можно вывести сейчас. c — пул или соединение. -> {'err': текст} или {'amount','fee','payout','bal'}"""
    if not await flag(c, "wd_enabled"):
        return {"err": "Вывод временно приостановлен. Загляни позже 🙏"}
    bal = await c.fetchval("SELECT balance FROM users WHERE id=$1", uid)
    pend = await c.fetchrow("SELECT id, amount FROM withdrawals WHERE user_id=$1 AND status IN ('pending','processing')", uid)
    if pend:
        return {"err": f"Заявка #{pend['id']} на {money(pend['amount'])} уже в обработке ⏳"}
    mw, mx = await min_withdraw(c), await dec(c, "max_withdraw")
    if bal < mw:
        need = math.ceil((mw - bal) / await reward(c))
        return {"err": f"Минимум для вывода {money(mw)}. Твой баланс {money(bal)}.\nОсталось пригласить {need} чел."}
    cd = float(await dec(c, "wd_cooldown"))
    if cd > 0:
        last = await c.fetchval("SELECT created_at FROM withdrawals WHERE user_id=$1 AND status<>'rejected' "
                                "ORDER BY id DESC LIMIT 1", uid)
        if last:
            wait = cd * 3600 - (datetime.now(timezone.utc) - last).total_seconds()
            if wait > 0:
                h, m = divmod(int(wait) // 60, 60)
                return {"err": f"Следующий вывод будет доступен через {h}ч {m}м ⏱"}
    amount = min(bal, mx) if mx > 0 else bal
    fee = (amount * await dec(c, "wd_fee") / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
    return {"amount": amount, "fee": fee, "payout": amount - fee, "bal": bal}


@router.callback_query(F.data == "wd")
async def wd(cb: CallbackQuery, db):
    p = await plan(db, cb.from_user.id)
    if "err" in p:
        return await cb.answer(p["err"], show_alert=True)
    lines = [f"Сумма вывода: <b>{money(p['amount'])}</b>"]
    if p["fee"] > 0:
        lines += [f"Комиссия: {money(p['fee'])}", f"Придёт на CryptoBot: <b>{money(p['payout'])}</b>"]
    if p["amount"] < p["bal"]:
        lines.append(f"<i>Остаток {money(p['bal'] - p['amount'])} останется на балансе (лимит на один вывод).</i>")
    await show(cb, ("💵 <b>Вывод средств</b>\n\n<blockquote>" + "\n".join(lines) + "\nКуда: <b>CryptoBot</b> (USDT, твой аккаунт Telegram)</blockquote>\n"
                    "Перед выводом убедись, что запускал @CryptoBot — иначе выплата не пройдёт.\n\nПодтвердить заявку?"),
               kb([b("✅ Подтвердить", "wd_ok")], [b("‹ Отмена", "menu")]))
    await cb.answer()


@router.callback_query(F.data == "wd_ok")
async def wd_ok(cb: CallbackQuery, bot: Bot, db):
    uid = cb.from_user.id
    async with db.acquire() as c, c.transaction():
        await c.fetchval("SELECT balance FROM users WHERE id=$1 FOR UPDATE", uid)
        p = await plan(c, uid)
        if "err" in p:
            return await cb.answer(p["err"], show_alert=True)
        await c.execute("UPDATE users SET balance=balance-$2 WHERE id=$1", uid, p["amount"])
        wid = await c.fetchval("INSERT INTO withdrawals(user_id, amount, fee) VALUES($1,$2,$3) RETURNING id", uid, p["amount"], p["fee"])
        await c.execute("INSERT INTO ledger(user_id, delta, reason) VALUES($1,$2,$3)", uid, -p["amount"], f"withdraw:{wid}")
    u = await db.fetchrow("SELECT username, first_name FROM users WHERE id=$1", uid)
    who = f"{html.escape(disp(u['username'], u['first_name'], uid))} (<code>{uid}</code>)"
    fee_txt = f" (комиссия {money(p['fee'])})" if p["fee"] > 0 else ""
    # авто-выплата
    auto_ok, auto_text = False, ""
    limit = await dec(db, "auto_limit")
    if cryptopay.enabled() and await flag(db, "auto_pay") and 0 < p["payout"] <= limit:
        auto_ok, auto_text = await pay_via_cryptobot(bot, db, wid)
    if auto_ok:
        await show(cb, f"✅ <b>Выплата #{wid} отправлена!</b>\n\n<b>{money(p['payout'])}</b> уже на твоём CryptoBot.", kb([b("‹ Меню", "menu")]))
        note = f"🤖 <b>Автовыплата #{wid}</b>\n{who} — <b>{money(p['payout'])}</b>{fee_txt}"
        markup = None
    else:
        await show(cb, f"✅ <b>Заявка #{wid} создана</b>\n\nК выплате: <b>{money(p['payout'])}</b>{fee_txt}. Деньги придут на твой CryptoBot после проверки.",
                   kb([b("‹ Меню", "menu")]))
        note = f"💸 <b>Новая заявка #{wid}</b>\n{who} — <b>{money(p['payout'])}</b>{fee_txt}"
        if auto_text:
            note += f"\n⚠️ Автовыплата не прошла: {auto_text}"
        markup = wd_admin_kb(wid)
    await cb.answer()
    for a in ADMINS:
        try:
            await bot.send_message(a, note, reply_markup=markup)
        except Exception:
            pass


def wd_admin_kb(wid: int):
    rows = []
    if cryptopay.enabled():
        rows.append([b("💸 Выплатить через CryptoBot", f"adm:wd_pay:{wid}")])
    rows.append([b("✅ Выплачено вручную", f"adm:wd_man:{wid}"), b("❌ Отклонить", f"adm:wd_rej:{wid}")])
    return kb(*rows)


# ---- обработка (вызывается из админки и авто-выплаты) ----
async def finish_paid(bot: Bot, db, wid: int, note: str):
    row = await db.fetchrow("UPDATE withdrawals SET status='paid', processed_at=now(), note=$2 WHERE id=$1 "
                            "AND status IN ('pending','processing') RETURNING user_id, amount, fee", wid, note)
    if not row:
        return None
    payout = row["amount"] - row["fee"]
    await db.execute("UPDATE users SET withdrawn=withdrawn+$2 WHERE id=$1", row["user_id"], payout)
    try:
        await bot.send_message(row["user_id"], f"✅ Выплата <b>{money(payout)}</b> отправлена на твой CryptoBot. Спасибо!")
    except Exception:
        pass
    return {**dict(row), "payout": payout}


async def pay_via_cryptobot(bot: Bot, db, wid: int):
    """-> (ok, текст)"""
    row = await db.fetchrow("UPDATE withdrawals SET status='processing' WHERE id=$1 AND status='pending' "
                            "RETURNING user_id, amount, fee", wid)
    if not row:
        return False, "Заявка уже обработана"
    payout = Decimal(row["amount"]) - Decimal(row["fee"])
    try:
        await cryptopay.transfer(row["user_id"], payout, f"wd{wid}", f"Выплата #{wid}")
    except cryptopay.CryptoPayError as e:
        await db.execute("UPDATE withdrawals SET status='pending' WHERE id=$1", wid)
        hint = {"INSUFFICIENT_FUNDS": "На балансе приложения Crypto Pay не хватает USDT — пополни кошелёк в @CryptoBot.",
                "USER_NOT_FOUND": "Юзер не запускал @CryptoBot — пусть нажмёт Start там.",
                "SPEND_ID_ALREADY_USED": "Эта выплата уже проходила — проверь историю в @CryptoBot и отметь «вручную»."}.get(str(e), "")
        return False, f"❌ Crypto Pay: {html.escape(str(e))}\n{hint}".strip()
    await finish_paid(bot, db, wid, "cryptobot")
    return True, f"✅ Заявка #{wid}: {money(payout)} выплачено через CryptoBot"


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
