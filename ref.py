"""Экраны пользователя: меню, заработок, профиль, рефералы, топ, конкурс, правила."""
import html
import math
from datetime import datetime, timezone
from urllib.parse import quote

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, User

from config import ADMINS
from core import disp
from db import dec, min_withdraw, money, reward, setting
from ui import b, back, cb_copy, kb, send_screen, show, ub

router = Router()


def wd_range(mw, mxw) -> str:
    return f"от {money(mw)}" + (f" до {money(mxw)}" if mxw > 0 else "")


def mask(name: str) -> str:
    name = name.lstrip("@")
    return html.escape((name[:3] if len(name) > 3 else name[:1]) + "***")


def left(dt) -> str:
    s = int((dt - datetime.now(timezone.utc)).total_seconds())
    if s <= 0:
        return "завершён"
    h, m = divmod(s // 60, 60)
    return f"{h}ч {m}м" if h < 24 else f"{h // 24}д {h % 24}ч"


async def active_contest(db):
    return await db.fetchrow("SELECT * FROM contests WHERE status='active' ORDER BY id DESC LIMIT 1")


async def home_content(db, uid: int):
    u = await db.fetchrow("SELECT balance, earned FROM users WHERE id=$1", uid)
    friends = await db.fetchval("SELECT count(*) FROM referrals WHERE referrer_id=$1 AND rewarded", uid)
    title, r, mw = await setting(db, "title"), await reward(db), await min_withdraw(db)
    mxw = await dec(db, "max_withdraw")
    text = (f"💎 <b>{html.escape(title)}</b>\n<i>Приглашай друзей — получай реальные USDT!</i>\n\n"
            f"<blockquote>💰 Баланс: <b>{money(u['balance'])}</b>\n👥 Друзей: <b>{friends}</b>\n"
            f"📈 Заработано: <b>{money(u['earned'])}</b></blockquote>\n"
            f"<blockquote>🎯 {money(r)} за каждого друга\n⚡ Вывод {wd_range(mw, mxw)} → CryptoBot</blockquote>")
    rows = [[b("💸 Заработать", "earn")]]
    c = await active_contest(db)
    if c and c["ends_at"] > datetime.now(timezone.utc):
        rows.append([b(f"🏆 Конкурс · {money(c['prize'])} · {left(c['ends_at'])}", "contest")])
    rows += [[b("👤 Профиль", "profile"), b("📊 Топ", "top")], [b("💵 Вывести деньги", "wd")]]
    extra_row = [b("🎟 Промокод", "promo")]
    if await dec(db, "bonus") > 0:
        extra_row.append(b("🎁 Бонус", "bonus"))
    rows.append(extra_row)
    last = [b("ℹ️ Как это работает", "how")]
    sup = await setting(db, "support")
    if sup:
        last.append(ub("🛟 Поддержка", sup))
    rows.append(last)
    if uid in ADMINS:
        rows.append([b("🛠 Админка", "adm")])
    return text, kb(*rows)


async def send_home(msg: Message, db, user: User):
    text, markup = await home_content(db, user.id)
    await send_screen(msg, db, text, markup)


@router.message(CommandStart())
async def start(m: Message, db, state: FSMContext):
    await state.clear()
    await send_home(m, db, m.from_user)


@router.message(Command("menu"))
async def menu_cmd(m: Message, db, state: FSMContext):
    await state.clear()
    await send_home(m, db, m.from_user)


@router.message(Command("cancel"))
async def cancel(m: Message, db, state: FSMContext):
    await state.clear()
    await send_home(m, db, m.from_user)


@router.message(Command("id"))
async def my_id(m: Message):
    await m.answer(f"Твой ID: <code>{m.from_user.id}</code>\nАдмин: {'да ✅' if m.from_user.id in ADMINS else 'нет'}"
                   + ("" if m.from_user.id in ADMINS else "\n\nЧтобы стать админом, добавь этот ID в переменную "
                                                           "<code>ADMIN_IDS</code> в Railway."))


@router.message(Command("admin"))
async def admin_denied(m: Message):  # админам эту команду перехватывает admin.router раньше
    await m.answer(f"⛔ Нет доступа. Твой ID: <code>{m.from_user.id}</code>")


@router.callback_query(F.data == "menu")
async def menu_cb(cb: CallbackQuery, db, state: FSMContext):
    await state.clear()
    text, markup = await home_content(db, cb.from_user.id)
    await show(cb, text, markup)
    await cb.answer()


# ---------- заработать ----------
@router.callback_query(F.data == "earn")
async def earn(cb: CallbackQuery, bot: Bot, db):
    uid = cb.from_user.id
    me = await bot.me()
    link = f"https://t.me/{me.username}?start=r{uid}"
    n = await db.fetchval("SELECT count(*) FROM referrals WHERE referrer_id=$1 AND rewarded", uid)
    got = await db.fetchval("SELECT COALESCE(sum(amount),0) FROM referrals WHERE referrer_id=$1 AND rewarded", uid)
    r = await reward(db)
    share = f"https://t.me/share/url?url={quote(link)}&text={quote('Забирай USDT за приглашения 💸')}"
    await show(cb, (f"💸 <b>Зарабатывай вместе с нами</b>\n\n🔗 Твоя личная ссылка:\n<blockquote><code>{link}</code></blockquote>\n"
                    f"<blockquote>🎯 <b>{money(r)}</b> за каждого друга, который запустит бота и подпишется на каналы\n"
                    f"👥 Уже пригласил: <b>{n}</b> · заработано <b>{money(got)}</b></blockquote>\n"
                    f"<i>Кидай ссылку в чаты, сторис, каналы и друзьям — чем больше людей, тем больше денег!</i>"),
               kb([ub("↪️ Поделиться с друзьями", share)], [cb_copy("📋 Скопировать ссылку", link)],
                  [b("👥 Мои рефералы", "myrefs")], [b("‹ Назад", "menu")]))
    await cb.answer()


# ---------- профиль ----------
@router.callback_query(F.data == "profile")
async def profile(cb: CallbackQuery, db):
    uid = cb.from_user.id
    u = await db.fetchrow("SELECT balance, earned, withdrawn, created_at FROM users WHERE id=$1", uid)
    friends = await db.fetchval("SELECT count(*) FROM referrals WHERE referrer_id=$1 AND rewarded", uid)
    r, mw = await reward(db), await min_withdraw(db)
    if u["balance"] >= mw:
        prog = "✅ Можно выводить деньги!"
    else:
        prog = f"⚡ До вывода осталось пригласить <b>{math.ceil((mw - u['balance']) / r)}</b> чел."
    await show(cb, (f"👤 <b>Твой профиль</b>\n\n<blockquote>🆔 ID: <code>{uid}</code>\n"
                    f"📅 С нами с: {u['created_at']:%d.%m.%Y}</blockquote>\n"
                    f"<blockquote>💰 Баланс: <b>{money(u['balance'])}</b>\n📈 Заработано всего: {money(u['earned'])}\n"
                    f"💵 Выведено: {money(u['withdrawn'])}\n👥 Друзей: {friends}</blockquote>\n{prog}"),
               kb([b("💵 Вывести деньги", "wd"), b("📜 Мои выводы", "wdhist")], [b("👥 Мои рефералы", "myrefs"), b("💸 Заработать", "earn")],
                  [b("📈 Статистика", "stats")], [b("‹ Назад", "menu")]))
    await cb.answer()


@router.callback_query(F.data == "stats")
async def stats(cb: CallbackQuery, db):
    g = await db.fetchrow("""SELECT count(*) total,
        count(*) FILTER (WHERE created_at >= date_trunc('day', now())) d,
        count(*) FILTER (WHERE created_at >= date_trunc('month', now())) m,
        count(*) FILTER (WHERE last_seen >= now() - interval '24 hours') online FROM users WHERE NOT banned""")
    p = await db.fetchrow("""SELECT
        count(*) FILTER (WHERE rewarded_at >= date_trunc('day', now())) d,
        count(*) FILTER (WHERE rewarded_at >= date_trunc('month', now())) m,
        COALESCE(sum(amount) FILTER (WHERE rewarded_at >= date_trunc('day', now())), 0) ed,
        COALESCE(sum(amount) FILTER (WHERE rewarded_at >= date_trunc('month', now())), 0) em
        FROM referrals WHERE referrer_id=$1 AND rewarded""", cb.from_user.id)
    await show(cb, ("📈 <b>Статистика</b>\n\n<b>Все пользователи бота</b>\n"
                    f"<blockquote>👥 Всего: <b>{g['total']}</b>\n🆕 За сегодня: <b>+{g['d']}</b>\n"
                    f"📅 За месяц: <b>+{g['m']}</b>\n🔥 Онлайн за 24ч: <b>{g['online']}</b></blockquote>\n"
                    "<b>Твои приглашения</b>\n"
                    f"<blockquote>Сегодня: <b>{p['d']}</b> друзей · {money(p['ed'])}\n"
                    f"За месяц: <b>{p['m']}</b> друзей · {money(p['em'])}</blockquote>\n"
                    "<i>Время по UTC</i>"), kb([b("💸 Заработать", "earn")], [b("‹ Назад", "profile")]))
    await cb.answer()


@router.callback_query(F.data == "myrefs")
async def myrefs(cb: CallbackQuery, db):
    rows = await db.fetch(
        """SELECT r.rewarded, u.username, u.first_name, u.id FROM referrals r JOIN users u ON u.id=r.referred_id
           WHERE r.referrer_id=$1 ORDER BY r.id DESC LIMIT 15""", cb.from_user.id)
    total = await db.fetchval("SELECT count(*) FROM referrals WHERE referrer_id=$1", cb.from_user.id)
    lines = [f"{'✅' if r['rewarded'] else '⏳'} {mask(disp(r['username'], r['first_name'], r['id']))}" for r in rows]
    await show(cb, ("👥 <b>Мои рефералы</b>\n\n" + ("\n".join(lines) if lines else "Пока никого. Раздай свою ссылку 👇")
                    + f"\n\nВсего перешло: {total}\n<i>✅ засчитан · ⏳ ждёт подписки и проверки</i>"),
               kb([b("💸 Заработать", "earn")], [b("‹ Назад", "profile")]))
    await cb.answer()


# ---------- топ ----------
@router.callback_query(F.data == "top")
async def top(cb: CallbackQuery, db):
    rows = await db.fetch(
        """SELECT u.id, u.username, u.first_name, count(*) c FROM referrals r JOIN users u ON u.id=r.referrer_id
           WHERE r.rewarded AND NOT u.banned GROUP BY u.id ORDER BY c DESC, min(r.rewarded_at) LIMIT 10""")
    medals = ["🥇", "🥈", "🥉"] + ["▫️"] * 7
    lines = [f"{medals[i]} {mask(disp(r['username'], r['first_name'], r['id']))} — <b>{r['c']}</b>" for i, r in enumerate(rows)]
    mine = await db.fetchval("SELECT count(*) FROM referrals WHERE referrer_id=$1 AND rewarded", cb.from_user.id)
    await show(cb, ("📊 <b>Топ по приглашениям</b>\n\n" + ("\n".join(lines) or "Пока пусто — стань первым!")
                    + f"\n\nТвои друзья: <b>{mine}</b>"), kb([b("💸 Заработать", "earn")], [b("‹ Назад", "menu")]))
    await cb.answer()


# ---------- конкурс ----------
@router.callback_query(F.data == "contest")
async def contest(cb: CallbackQuery, db):
    c = await active_contest(db)
    if not c:
        await cb.answer("Сейчас конкурса нет", show_alert=True)
        return
    rows = await db.fetch(
        """SELECT u.id, u.username, u.first_name, count(*) n FROM referrals r JOIN users u ON u.id=r.referrer_id
           WHERE r.rewarded AND NOT u.banned AND r.rewarded_at BETWEEN $1 AND $2
           GROUP BY u.id ORDER BY n DESC, min(r.rewarded_at) LIMIT 5""", c["starts_at"], c["ends_at"])
    mine = await db.fetchval(
        "SELECT count(*) FROM referrals WHERE referrer_id=$1 AND rewarded AND rewarded_at BETWEEN $2 AND $3",
        cb.from_user.id, c["starts_at"], c["ends_at"])
    medals = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣"]
    lines = [f"{medals[i]} {mask(disp(r['username'], r['first_name'], r['id']))} — <b>{r['n']}</b>" for i, r in enumerate(rows)]
    await show(cb, (f"🏆 <b>Конкурс рефералов</b>\n\n<blockquote>🎁 Приз: <b>{money(c['prize'])}</b>\n"
                    f"⏳ Осталось: <b>{left(c['ends_at'])}</b></blockquote>\nПобеждает тот, кто пригласит больше друзей.\n\n"
                    + ("\n".join(lines) or "Пока никого — начни первым!") + f"\n\nТвои приглашения: <b>{mine}</b>"),
               kb([b("💸 Заработать", "earn")], [b("‹ Назад", "menu")]))
    await cb.answer()


# ---------- правила ----------
@router.callback_query(F.data == "how")
async def how(cb: CallbackQuery, db):
    r, mw = await reward(db), await min_withdraw(db)
    mxw, fee, cd = await dec(db, "max_withdraw"), await dec(db, "wd_fee"), await dec(db, "wd_cooldown")
    cap = int(await dec(db, "daily_ref_cap"))
    lim_lines = f"• Вывод: {wd_range(mw, mxw)} за раз" + (f"\n• Комиссия вывода: {fee.normalize():f}%" if fee > 0 else "") \
        + (f"\n• Пауза между выводами: {cd.normalize():f} ч" if cd > 0 else "") \
        + (f"\n• Засчитываем до {cap} друзей в сутки" if cap > 0 else "")
    await show(cb, (f"ℹ️ <b>Как это работает</b>\n\n<blockquote>1️⃣ Возьми личную ссылку в разделе «Заработать»\n"
                    f"2️⃣ Отправь её друзьям, в чаты и соцсети\n3️⃣ За каждого нового пользователя — <b>{money(r)}</b> на баланс\n"
                    f"4️⃣ Накопил {money(mw)}? Выводи на CryptoBot</blockquote>\n📜 <b>Правила</b>\n"
                    f"<blockquote>{lim_lines}\n• Засчитываются только новые пользователи бота, прошедшие проверку и подписавшиеся на каналы\n"
                    f"• Накрутка, боты и фейки = бан без выплаты\n• Заявки на вывод проверяются вручную</blockquote>\n"
                    f"💎 Выплаты в USDT на твой аккаунт @CryptoBot"),
               kb([b("💸 Начать зарабатывать", "earn")], [b("‹ Назад", "menu")]))
    await cb.answer()
