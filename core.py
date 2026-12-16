"""Начисление наград за рефералов, антибот-капча."""
import html
import logging
import random
import time

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery

from db import dec, money, reward
from ui import b, kb

log = logging.getLogger(__name__)
router = Router()
EMOJI = ["🍎", "🚗", "🐶", "⭐", "🎈", "🍕", "🐳", "🔥"]
_captcha_sent: dict[int, float] = {}


def disp(username, first_name, uid) -> str:
    if username:
        return "@" + username
    return (first_name or "")[:14] or f"ID{uid}"


async def credit_referral(db, referred_id: int):
    """Атомарно начисляет награду пригласившему. Возвращает (referrer_id, сумма) или None."""
    r = await reward(db)
    cap = int(await dec(db, "daily_ref_cap"))
    async with db.acquire() as c, c.transaction():
        if cap > 0:  # защита от накрутки: не больше N засчитанных друзей на одного пригласившего в сутки
            ref = await c.fetchval("SELECT referrer_id FROM referrals WHERE referred_id=$1 AND NOT rewarded", referred_id)
            if ref is None:
                return None
            today = await c.fetchval("SELECT count(*) FROM referrals WHERE referrer_id=$1 AND rewarded "
                                     "AND rewarded_at >= date_trunc('day', now())", ref)
            if today >= cap:
                return None
        row = await c.fetchrow(
            """UPDATE referrals SET rewarded=TRUE, rewarded_at=now(), amount=$2
               WHERE referred_id=$1 AND NOT rewarded
                 AND referrer_id NOT IN (SELECT id FROM users WHERE banned)
               RETURNING referrer_id""", referred_id, r)
        if not row:
            return None
        await c.execute("UPDATE users SET balance=balance+$2, earned=earned+$2 WHERE id=$1", row["referrer_id"], r)
        await c.execute("INSERT INTO ledger(user_id, delta, reason) VALUES($1,$2,$3)",
                        row["referrer_id"], r, f"ref:{referred_id}")
        return row["referrer_id"], r


async def send_captcha(bot: Bot, uid: int):
    if time.time() - _captcha_sent.get(uid, 0) < 120:
        return
    _captcha_sent[uid] = time.time()
    opts = random.sample(EMOJI, 4)
    target = random.choice(opts)
    await bot.send_message(uid, f"🤖 Подтверди, что ты не бот: нажми на {target}",
                           reply_markup=kb([b(e, f"cap:{int(e == target)}") for e in opts]))


async def settle(bot: Bot, db, uid: int):
    """Вызывается, когда юзер прошёл проверку подписок: капча (один раз) → награда пригласившему."""
    row = await db.fetchrow(
        """SELECT u.captcha_ok FROM referrals r JOIN users u ON u.id=r.referred_id
           WHERE r.referred_id=$1 AND NOT r.rewarded""", uid)
    if not row:
        return
    if not row["captcha_ok"]:
        return await send_captcha(bot, uid)
    res = await credit_referral(db, uid)
    if res:
        ref_id, r = res
        u = await db.fetchrow("SELECT username, first_name FROM users WHERE id=$1", uid)
        try:
            await bot.send_message(
                ref_id, f"🎉 <b>+{money(r)}</b> — {html.escape(disp(u['username'], u['first_name'], uid))} "
                        f"запустил бота и подписался на каналы")
        except Exception:
            log.info("notify referrer %s failed", ref_id)


@router.callback_query(F.data.startswith("cap:"))
async def captcha(cb: CallbackQuery, bot: Bot, db):
    if cb.data == "cap:1":
        await db.execute("UPDATE users SET captcha_ok=TRUE WHERE id=$1", cb.from_user.id)
        await cb.answer("✅ Проверка пройдена")
        try:
            await cb.message.delete()
        except Exception:
            pass
        await settle(bot, db, cb.from_user.id)
    else:
        await cb.answer("❌ Неверно, попробуй ещё раз", show_alert=True)
        _captcha_sent.pop(cb.from_user.id, None)
        try:
            await cb.message.delete()
        except Exception:
            pass
        await send_captcha(bot, cb.from_user.id)
