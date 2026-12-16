"""🛠 Админ-панель: статистика, выплаты, спонсоры (ОП), конкурс, рассылка, юзеры, настройки."""
import asyncio
import html
import logging
import re
from decimal import Decimal, InvalidOperation

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramRetryAfter
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

import cryptopay
import subs
import wd
from config import ADMINS
from core import disp
from db import dec, money, set_setting, setting
from ui import b, kb, show

log = logging.getLogger(__name__)
router = Router()
router.message.filter(F.from_user.id.in_(ADMINS))
router.callback_query.filter(F.from_user.id.in_(ADMINS))
_tasks: set[asyncio.Task] = set()


class St(StatesGroup):
    sponsor = State()
    bcast = State()
    user = State()
    bal = State()
    contest = State()
    setting = State()
    promo = State()


def panel_kb():
    return kb([b("📊 Статистика", "adm:stats"), b("💸 Выплаты", "adm:wd")],
              [b("📢 Спонсоры (ОП)", "adm:sp"), b("🏆 Конкурс", "adm:ct")],
              [b("📣 Рассылка", "adm:bc"), b("👤 Юзер", "adm:usr")],
              [b("🎟 Промокоды", "adm:pc"), b("📈 Динамика", "adm:dyn")],
              [b("📜 История выплат", "adm:wdh"), b("⚙️ Настройки", "adm:set")], [b("‹ В меню", "menu")])


BACK = kb([b("‹ Админка", "adm")])
HEAD = "🛠 <b>Админ-панель</b>"


@router.message(Command("admin"))
async def admin(m: Message, state: FSMContext):
    await state.clear()
    await m.answer(HEAD, reply_markup=panel_kb())


@router.callback_query(F.data == "adm")
async def admin_cb(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await show(cb, HEAD, panel_kb())
    await cb.answer()


# ---------- статистика ----------
@router.callback_query(F.data == "adm:stats")
async def stats(cb: CallbackQuery, db):
    v = await db.fetchrow("""SELECT
      (SELECT count(*) FROM users) total,
      (SELECT count(*) FROM users WHERE created_at > now() - interval '1 day') new24,
      (SELECT count(*) FROM users WHERE last_seen > now() - interval '1 day') dau,
      (SELECT count(*) FROM users WHERE banned) banned,
      (SELECT count(*) FROM referrals WHERE rewarded) refs,
      (SELECT count(*) FROM referrals WHERE NOT rewarded) wait,
      (SELECT COALESCE(sum(balance),0) FROM users) bal,
      (SELECT COALESCE(sum(withdrawn),0) FROM users) paid,
      (SELECT count(*) FROM withdrawals WHERE status IN ('pending','processing')) pw,
      (SELECT COALESCE(sum(amount),0) FROM withdrawals WHERE status IN ('pending','processing')) pws,
      (SELECT count(*) FROM sponsors WHERE active) sp""")
    await show(cb, (f"📊 <b>Статистика</b>\n\n👥 Юзеров: <b>{v['total']}</b> (+{v['new24']} за 24ч)\n🔥 Активны за 24ч: {v['dau']}\n"
                    f"🚫 В бане: {v['banned']}\n\n🤝 Засчитанных рефералов: <b>{v['refs']}</b>\n⏳ Ждут подписки/проверки: {v['wait']}\n\n"
                    f"💰 Балансы юзеров: <b>{money(v['bal'])}</b>\n⏳ В заявках на вывод: {money(v['pws'])} ({v['pw']} шт.)\n"
                    f"💵 Уже выплачено: {money(v['paid'])}\n<i>Долг перед юзерами: {money(v['bal'] + v['pws'])}</i>\n\n"
                    f"📢 Активных спонсоров: {v['sp']}"), BACK)
    await cb.answer()


# ---------- выплаты ----------
@router.callback_query(F.data == "adm:wd")
async def wd_list(cb: CallbackQuery, db):
    rows = await db.fetch("""SELECT w.id, w.user_id, w.amount, w.fee, u.username, u.first_name FROM withdrawals w
                             JOIN users u ON u.id=w.user_id WHERE w.status='pending' ORDER BY w.id LIMIT 10""")
    await show(cb, f"💸 <b>Заявки на вывод</b>: {len(rows)}" + ("" if rows else "\nПусто 🎉"), BACK)
    for r in rows:
        await cb.message.answer(f"💸 <b>Заявка #{r['id']}</b>\n{html.escape(disp(r['username'], r['first_name'], r['user_id']))} "
                                f"(<code>{r['user_id']}</code>) — <b>{money(r['amount'] - r['fee'])}</b>", reply_markup=wd.wd_admin_kb(r["id"]))
    await cb.answer()


@router.callback_query(F.data.startswith("adm:wd_pay:"))
async def wd_pay(cb: CallbackQuery, bot: Bot, db):
    await cb.answer("Отправляю…")
    ok, text = await wd.pay_via_cryptobot(bot, db, int(cb.data.split(":")[2]))
    await show(cb, text, None if ok else cb.message.reply_markup)


@router.callback_query(F.data.startswith("adm:wd_man:"))
async def wd_manual(cb: CallbackQuery, bot: Bot, db):
    wid = int(cb.data.split(":")[2])
    row = await wd.finish_paid(bot, db, wid, "manual")
    await cb.answer()
    await show(cb, f"✅ Заявка #{wid} отмечена выплаченной ({money(row['payout'])})" if row else "Заявка уже обработана")


@router.callback_query(F.data.startswith("adm:wd_rej:"))
async def wd_reject(cb: CallbackQuery, bot: Bot, db):
    wid = int(cb.data.split(":")[2])
    row = await wd.reject(bot, db, wid)
    await cb.answer()
    await show(cb, f"❌ Заявка #{wid} отклонена, {money(row['amount'])} вернулись юзеру" if row else "Заявка уже обработана")


@router.callback_query(F.data == "adm:wdh")
async def wd_history(cb: CallbackQuery, db):
    rows = await db.fetch("""SELECT w.id, w.amount, w.fee, w.status, w.processed_at, w.note, u.username, u.first_name, w.user_id
                             FROM withdrawals w JOIN users u ON u.id=w.user_id WHERE w.status IN ('paid','rejected')
                             ORDER BY w.processed_at DESC NULLS LAST LIMIT 15""")
    lines = [f"#{r['id']} · {html.escape(disp(r['username'], r['first_name'], r['user_id']))} · <b>{money(r['amount'] - r['fee'])}</b> · "
             f"{'✅' if r['status'] == 'paid' else '❌'} {r['processed_at']:%d.%m %H:%M}" + (f" ({r['note']})" if r["note"] else "") for r in rows]
    total = await db.fetchval("SELECT COALESCE(sum(amount - fee),0) FROM withdrawals WHERE status='paid'")
    await show(cb, f"📜 <b>История выплат</b> (всего выплачено {money(total)})\n\n" + ("\n".join(lines) or "Пока пусто"), BACK)
    await cb.answer()


# ---------- спонсоры ----------
@router.callback_query(F.data == "adm:sp")
async def sp_list(cb: CallbackQuery, db):
    rows = await db.fetch("SELECT * FROM sponsors ORDER BY id")
    text = "📢 <b>Обязательные подписки</b>\n\n" + (
        "\n".join(f"{'✅' if r['active'] else '⏸'} {html.escape(r['title'])} — {r['url']}" for r in rows)
        or "Пока пусто. Добавь канал: бот должен быть в нём админом.")
    btns = [[b(("⏸ " if r["active"] else "▶️ ") + r["title"][:22], f"adm:sp_t:{r['id']}"), b("🗑", f"adm:sp_d:{r['id']}")] for r in rows]
    btns += [[b("➕ Добавить канал", "adm:sp_add")], [b("‹ Админка", "adm")]]
    await show(cb, text, kb(*btns))
    await cb.answer()


@router.callback_query(F.data.startswith("adm:sp_t:"))
async def sp_toggle(cb: CallbackQuery, db):
    await db.execute("UPDATE sponsors SET active = NOT active WHERE id=$1", int(cb.data.split(":")[2]))
    subs.ok_until.clear()
    await sp_list(cb, db)


@router.callback_query(F.data.startswith("adm:sp_d:"))
async def sp_del(cb: CallbackQuery, db):
    await db.execute("DELETE FROM sponsors WHERE id=$1", int(cb.data.split(":")[2]))
    subs.ok_until.clear()
    await sp_list(cb, db)


@router.callback_query(F.data == "adm:sp_add")
async def sp_add(cb: CallbackQuery, state: FSMContext):
    await state.set_state(St.sponsor)
    await cb.message.answer("Добавь бота админом в канал/чат, затем пришли:\n• <code>@username</code> канала, или\n"
                            "• ID вида <code>-100…</code>, или\n• любой пост из канала пересланным сообщением (для приватных).\n\n/cancel — отмена")
    await cb.answer()


@router.message(St.sponsor)
async def sp_save(m: Message, bot: Bot, db, state: FSMContext):
    ref = None
    fo = getattr(m, "forward_origin", None)
    if fo is not None and getattr(fo, "chat", None) is not None:
        ref = fo.chat.id
    elif m.text:
        t = m.text.strip()
        ref = t if t.startswith("@") else (int(t) if t.lstrip("-").isdigit() else None)
    if ref is None:
        return await m.answer("Не понял. Пришли @username, ID или пересланный пост.")
    try:
        chat = await bot.get_chat(ref)
        me = await bot.me()
        mem = await bot.get_chat_member(chat.id, me.id)
        if mem.status not in ("administrator", "creator"):
            return await m.answer("❌ Бот не админ в этом канале. Сделай админом и пришли ещё раз.")
        url = f"https://t.me/{chat.username}" if chat.username else (chat.invite_link or await bot.export_chat_invite_link(chat.id))
    except Exception as e:
        return await m.answer(f"❌ Не получилось: {html.escape(str(e)[:150])}")
    await db.execute("""INSERT INTO sponsors(chat_id, title, url) VALUES($1,$2,$3)
                        ON CONFLICT (chat_id) DO UPDATE SET title=EXCLUDED.title, url=EXCLUDED.url, active=TRUE""",
                     chat.id, chat.title or str(chat.id), url)
    subs.ok_until.clear()
    await state.clear()
    await m.answer(f"✅ Добавлен: {html.escape(chat.title or '')}", reply_markup=kb([b("📢 К списку", "adm:sp")]))


# ---------- конкурс ----------
async def contest_top(db, c, n=3):
    return await db.fetch(
        """SELECT u.id, u.username, u.first_name, count(*) n FROM referrals r JOIN users u ON u.id=r.referrer_id
           WHERE r.rewarded AND NOT u.banned AND r.rewarded_at BETWEEN $1 AND $2
           GROUP BY u.id ORDER BY n DESC, min(r.rewarded_at) LIMIT $3""", c["starts_at"], c["ends_at"], n)


@router.callback_query(F.data == "adm:ct")
async def ct(cb: CallbackQuery, db):
    c = await db.fetchrow("SELECT * FROM contests WHERE status='active' ORDER BY id DESC LIMIT 1")
    if not c:
        return await show(cb, "🏆 <b>Конкурс</b>\n\nАктивного конкурса нет.",
                          kb([b("➕ Создать конкурс", "adm:ct_new")], [b("‹ Админка", "adm")]))
    top = await contest_top(db, c)
    lines = "\n".join(f"{i + 1}. {html.escape(disp(r['username'], r['first_name'], r['id']))} — {r['n']}" for i, r in enumerate(top))
    await show(cb, (f"🏆 <b>Конкурс #{c['id']}</b>\nПриз: <b>{money(c['prize'])}</b>\nДо: {c['ends_at']:%d.%m %H:%M} UTC\n\n"
                    + (lines or "Пока нет участников") + "\n\n<i>Приз начисляется на баланс победителя (1 место).</i>"),
               kb([b("🏁 Завершить и наградить", f"adm:ct_win:{c['id']}")], [b("⛔ Закрыть без награды", f"adm:ct_close:{c['id']}")],
                  [b("‹ Админка", "adm")]))
    await cb.answer()


@router.callback_query(F.data == "adm:ct_new")
async def ct_new(cb: CallbackQuery, state: FSMContext):
    await state.set_state(St.contest)
    await cb.message.answer("Пришли приз в $ и длительность в часах через пробел, например:\n<code>18 24</code>\n\n/cancel — отмена")
    await cb.answer()


@router.message(St.contest, F.text)
async def ct_create(m: Message, db, state: FSMContext):
    try:
        prize, hours = m.text.split()
        prize, hours = Decimal(prize.replace(",", ".")), float(hours.replace(",", "."))
        assert 0 < prize <= 100000 and 0 < hours <= 24 * 60
    except Exception:
        return await m.answer("Формат: <code>приз часы</code>, например <code>18 24</code>")
    await db.execute("UPDATE contests SET status='closed' WHERE status='active'")
    await db.execute("INSERT INTO contests(prize, ends_at) VALUES($1, now() + $2::float8 * interval '1 hour')", prize, hours)
    await state.clear()
    await m.answer(f"✅ Конкурс создан: приз {money(prize)}, {hours:g} ч.", reply_markup=kb([b("🏆 К конкурсу", "adm:ct")]))


@router.callback_query(F.data.startswith("adm:ct_close:"))
async def ct_close(cb: CallbackQuery, db):
    await db.execute("UPDATE contests SET status='closed' WHERE id=$1", int(cb.data.split(":")[2]))
    await cb.answer("Закрыт")
    await ct(cb, db)


@router.callback_query(F.data.startswith("adm:ct_win:"))
async def ct_win(cb: CallbackQuery, bot: Bot, db):
    cid = int(cb.data.split(":")[2])
    async with db.acquire() as c, c.transaction():
        row = await c.fetchrow("UPDATE contests SET status='closed' WHERE id=$1 AND status='active' RETURNING *", cid)
        if not row:
            return await cb.answer("Уже закрыт", show_alert=True)
        top = await contest_top(c, row, 1)
        if top:
            w = top[0]
            await c.execute("UPDATE contests SET winner_id=$2 WHERE id=$1", cid, w["id"])
            await c.execute("UPDATE users SET balance=balance+$2 WHERE id=$1", w["id"], row["prize"])
            await c.execute("INSERT INTO ledger(user_id, delta, reason) VALUES($1,$2,$3)", w["id"], row["prize"], f"contest:{cid}")
    if top:
        try:
            await bot.send_message(w["id"], f"🏆 Ты выиграл конкурс! <b>+{money(row['prize'])}</b> на баланс 🎉")
        except Exception:
            pass
        text = f"🏁 Конкурс завершён. Победитель: {html.escape(disp(w['username'], w['first_name'], w['id']))} ({w['n']} друзей), приз {money(row['prize'])} начислен."
    else:
        text = "🏁 Конкурс завершён, участников не было."
    await show(cb, text, BACK)
    await cb.answer()


# ---------- рассылка ----------
@router.callback_query(F.data == "adm:bc")
async def bc_start(cb: CallbackQuery, state: FSMContext):
    await state.set_state(St.bcast)
    await cb.message.answer("Пришли сообщение для рассылки (текст, фото, видео — что угодно).\n/cancel — отмена")
    await cb.answer()


@router.message(St.bcast)
async def bc_preview(m: Message, state: FSMContext):
    await state.update_data(chat=m.chat.id, mid=m.message_id)
    await m.answer("Так увидят юзеры ⬆️ Отправить всем?", reply_markup=kb([b("✅ Отправить", "adm:bc_go"), b("❌ Отмена", "adm")]),
                   reply_to_message_id=m.message_id)


async def run_bcast(bot: Bot, db, chat: int, mid: int, admin_id: int):
    ids = [r["id"] for r in await db.fetch("SELECT id FROM users WHERE NOT banned")]
    ok = fail = 0
    for uid in ids:
        for _ in (1, 2):
            try:
                await bot.copy_message(uid, chat, mid)
                ok += 1
                break
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after)
            except Exception:
                fail += 1
                break
        await asyncio.sleep(0.05)
    await bot.send_message(admin_id, f"📣 Рассылка завершена: ✅ {ok}, ❌ {fail}")


@router.callback_query(F.data == "adm:bc_go")
async def bc_go(cb: CallbackQuery, bot: Bot, db, state: FSMContext):
    d = await state.get_data()
    await state.clear()
    if "mid" not in d:
        return await cb.answer("Нет сообщения", show_alert=True)
    t = asyncio.create_task(run_bcast(bot, db, d["chat"], d["mid"], cb.from_user.id))
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
    await show(cb, "📣 Рассылка запущена, пришлю итог.", BACK)
    await cb.answer()


# ---------- юзеры ----------
async def card(db, uid: int):
    r = await db.fetchrow("SELECT * FROM users WHERE id=$1", uid)
    if not r:
        return "Юзер не найден", BACK
    refs = await db.fetchval("SELECT count(*) FROM referrals WHERE referrer_id=$1 AND rewarded", uid)
    by = f"\nПришёл от: <code>{r['referrer']}</code>" if r["referrer"] else ""
    text = (f"👤 <code>{uid}</code> @{r['username'] or '—'}\nБаланс: <b>{money(r['balance'])}</b> · заработано {money(r['earned'])} · "
            f"выведено {money(r['withdrawn'])}\nДрузей: {refs}{by}\nБан: {'да' if r['banned'] else 'нет'}\nС нами с {r['created_at']:%d.%m.%Y}")
    return text, kb([b("💰 Изменить баланс", f"adm:u_bal:{uid}"), b("🧾 Операции", f"adm:u_led:{uid}")],
                    [b("✅ Разбанить" if r["banned"] else "🚫 Забанить", f"adm:u_ban:{uid}:{0 if r['banned'] else 1}")],
                    [b("‹ Админка", "adm")])


@router.callback_query(F.data == "adm:usr")
async def usr_start(cb: CallbackQuery, state: FSMContext):
    await state.set_state(St.user)
    await cb.message.answer("Пришли ID юзера:")
    await cb.answer()


@router.message(St.user, F.text)
async def usr_find(m: Message, db, state: FSMContext):
    t = m.text.strip()
    if t.isdigit():
        uid = int(t)
    else:
        uid = await db.fetchval("SELECT id FROM users WHERE lower(username)=lower($1)", t.lstrip("@"))
        if not uid:
            return await m.answer("Не нашёл такого юзера. Пришли числовой ID или @username.")
    await state.clear()
    text, markup = await card(db, uid)
    await m.answer(text, reply_markup=markup)


@router.callback_query(F.data.startswith("adm:u_ban:"))
async def usr_ban(cb: CallbackQuery, db):
    _, _, uid, flag = cb.data.split(":")
    await db.execute("UPDATE users SET banned=$2 WHERE id=$1", int(uid), flag == "1")
    text, markup = await card(db, int(uid))
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(F.data.startswith("adm:u_led:"))
async def usr_ledger(cb: CallbackQuery, db):
    uid = int(cb.data.split(":")[2])
    rows = await db.fetch("SELECT delta, reason, created_at FROM ledger WHERE user_id=$1 ORDER BY id DESC LIMIT 12", uid)
    lines = [f"{r['created_at']:%d.%m %H:%M} · <b>{'+' if r['delta'] > 0 else ''}{money(r['delta'])}</b> · {html.escape(r['reason'])}" for r in rows]
    await show(cb, f"🧾 <b>Операции {uid}</b>\n\n" + ("\n".join(lines) or "Пусто"), kb([b("‹ К юзеру", f"adm:u_card:{uid}")]))
    await cb.answer()


@router.callback_query(F.data.startswith("adm:u_card:"))
async def usr_card(cb: CallbackQuery, db):
    text, markup = await card(db, int(cb.data.split(":")[2]))
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(F.data.startswith("adm:u_bal:"))
async def usr_bal(cb: CallbackQuery, state: FSMContext):
    await state.set_state(St.bal)
    await state.update_data(uid=int(cb.data.split(":")[2]))
    await cb.message.answer("На сколько изменить баланс? Пришли число со знаком, например <code>+0.5</code> или <code>-1</code>")
    await cb.answer()


@router.message(St.bal, F.text)
async def usr_bal_apply(m: Message, db, state: FSMContext):
    uid = (await state.get_data())["uid"]
    try:
        delta = Decimal(m.text.strip().replace(",", "."))
        assert abs(delta) <= 100000
    except (InvalidOperation, AssertionError):
        return await m.answer("Пришли число, например <code>+0.5</code>")
    row = await db.fetchrow("UPDATE users SET balance=balance+$2 WHERE id=$1 AND balance+$2 >= 0 RETURNING balance", uid, delta)
    await state.clear()
    if not row:
        return await m.answer("❌ Юзер не найден или баланс ушёл бы в минус.")
    await db.execute("INSERT INTO ledger(user_id, delta, reason) VALUES($1,$2,'admin')", uid, delta)
    text, markup = await card(db, uid)
    await m.answer(text, reply_markup=markup)


# ---------- динамика ----------
@router.callback_query(F.data == "adm:dyn")
async def dynamics(cb: CallbackQuery, db):
    rows = await db.fetch("""SELECT d::date AS day,
        (SELECT count(*) FROM users WHERE created_at::date = d::date) AS new,
        (SELECT count(*) FROM referrals WHERE rewarded_at::date = d::date) AS refs
        FROM generate_series(current_date - 6, current_date, interval '1 day') d ORDER BY day DESC""")
    v = await db.fetchrow("""SELECT count(*) FILTER (WHERE created_at >= date_trunc('day', now())) d,
        count(*) FILTER (WHERE created_at >= date_trunc('month', now())) m,
        count(*) FILTER (WHERE last_seen >= date_trunc('day', now())) dau,
        count(*) FILTER (WHERE last_seen >= now() - interval '30 days') mau FROM users""")
    top = await db.fetch("""SELECT u.id, u.username, u.first_name, count(*) c, u.balance FROM referrals r JOIN users u ON u.id=r.referrer_id
                            WHERE r.rewarded GROUP BY u.id ORDER BY c DESC LIMIT 5""")
    lines = "\n".join(f"{r['day']:%d.%m} · +{r['new']} юзеров · {r['refs']} засчитано" for r in rows)
    tl = "\n".join(f"{i + 1}. {html.escape(disp(r['username'], r['first_name'], r['id']))} — {r['c']} (баланс {money(r['balance'])})" for i, r in enumerate(top))
    await show(cb, (f"📈 <b>Динамика</b> (UTC)\n\nНовых сегодня: <b>{v['d']}</b> · за месяц: <b>{v['m']}</b>\n"
                    f"Активных сегодня: {v['dau']} · за 30 дней: {v['mau']}\n\n<b>7 дней</b>\n{lines}\n\n<b>Топ рефоводов</b>\n{tl or '—'}"), BACK)
    await cb.answer()


# ---------- промокоды ----------
@router.callback_query(F.data == "adm:pc")
async def pc_list(cb: CallbackQuery, db, state: FSMContext):
    await state.clear()
    rows = await db.fetch("SELECT * FROM promocodes WHERE active ORDER BY created_at DESC LIMIT 15")
    text = "🎟 <b>Промокоды</b>\n\n" + ("\n".join(f"<code>{r['code']}</code> — {money(r['amount'])} · {r['used']}/{r['max_uses']}" for r in rows) or "Активных нет.")
    btns = [[b(f"🗑 {r['code']}", f"adm:pc_d:{r['code']}")] for r in rows]
    btns += [[b("➕ Создать", "adm:pc_new")], [b("‹ Админка", "adm")]]
    await show(cb, text, kb(*btns))
    await cb.answer()


@router.callback_query(F.data.startswith("adm:pc_d:"))
async def pc_del(cb: CallbackQuery, db, state: FSMContext):
    await db.execute("UPDATE promocodes SET active=FALSE WHERE code=$1", cb.data.split(":", 2)[2])
    await pc_list(cb, db, state)


@router.callback_query(F.data == "adm:pc_new")
async def pc_new(cb: CallbackQuery, state: FSMContext):
    await state.set_state(St.promo)
    await cb.message.answer("Пришли: <code>КОД сумма активаций</code>\nНапример: <code>AMNIAM 0.2 50</code> — код даёт $0.20, 50 активаций.\n/cancel — отмена")
    await cb.answer()


@router.message(St.promo, F.text)
async def pc_create(m: Message, db, state: FSMContext):
    try:
        code, amount, uses = m.text.split()
        code, amount, uses = code.upper(), Decimal(amount.replace(",", ".")), int(uses)
        assert re.fullmatch(r"[A-Z0-9_]{3,20}", code) and Decimal("0.01") <= amount <= 100 and 1 <= uses <= 100000
    except Exception:
        return await m.answer("Формат: <code>КОД сумма активаций</code> (код A–Z, 0–9, _ от 3 до 20 символов). Например <code>AMNIAM 0.2 50</code>")
    if await db.fetchval("SELECT 1 FROM promocodes WHERE code=$1", code):
        return await m.answer("Такой код уже есть, придумай другой.")
    await db.execute("INSERT INTO promocodes(code, amount, max_uses) VALUES($1,$2,$3)", code, amount, uses)
    await state.clear()
    await m.answer(f"✅ Промокод <code>{code}</code>: {money(amount)} × {uses} активаций", reply_markup=kb([b("🎟 К списку", "adm:pc")]))


# ---------- настройки ----------
D = Decimal
NUMS = {  # ключ: (короткое имя, полное имя, тип, мин, макс)
    "reward": ("💰 Награда", "Награда за друга", "money", D("0.01"), D("100")),
    "min_withdraw": ("⬇️ Мин. вывод", "Минимум вывода", "money", D("0.01"), D("100000")),
    "max_withdraw": ("⬆️ Макс. вывод", "Максимум за один вывод (0 = без лимита)", "money0", D("0"), D("1000000")),
    "wd_cooldown": ("⏱ Пауза", "Пауза между выводами, часов (0 = нет)", "int", D("0"), D("720")),
    "wd_fee": ("🧾 Комиссия", "Комиссия вывода, % (0 = нет)", "pct", D("0"), D("50")),
    "daily_ref_cap": ("🛡 Друзей/сутки", "Макс. засчитанных друзей на человека в сутки (0 = без лимита)", "int", D("0"), D("100000")),
    "bonus": ("🎁 Бонус", "Ежедневный бонус, $ (0 = выкл)", "money0", D("0"), D("100")),
    "auto_limit": ("🤖 Лимит авто", "Авто-выплата без проверки до суммы, $ (0 = выкл)", "money0", D("0"), D("100000")),
}
TOGGLES = {"wd_enabled": "💵 Вывод", "auto_pay": "🤖 Авто-выплата"}


def fmt_val(kind: str, v: str) -> str:
    if kind in ("money", "money0"):
        return money(v)
    return f"{v}%" if kind == "pct" else v


@router.callback_query(F.data == "adm:set")
async def set_menu(cb: CallbackQuery, db, state: FSMContext):
    await state.clear()
    lines = [f"{NUMS[k][1]}: <b>{fmt_val(NUMS[k][2], await setting(db, k))}</b>" for k in NUMS]
    sup = await setting(db, "support") or "—"
    ban = "есть ✅" if await setting(db, "banner_id") else "нет"
    on = {k: await setting(db, k) == "1" for k in TOGGLES}
    pay = "включена" if cryptopay.enabled() else "недоступна (нет CRYPTO_PAY_TOKEN)"
    text = ("⚙️ <b>Настройки</b>\n\n" + "\n".join(lines) + f"\n\n🛟 Поддержка: {html.escape(sup)}\n🏷 Название: {html.escape(await setting(db, 'title'))}\n"
            f"🖼 Баннер: {ban}\n🤖 Crypto Pay: {pay}")
    keys = list(NUMS)
    rows = [[b(NUMS[k][0], f"adm:s:{k}") for k in keys[i:i + 2]] for i in range(0, len(keys), 2)]
    rows.append([b(f"{'✅' if on[k] else '⛔'} {TOGGLES[k]}", f"adm:tg:{k}") for k in TOGGLES])
    rows += [[b("🛟 Поддержка", "adm:s:support"), b("🏷 Название", "adm:s:title")],
             [b("🖼 Баннер", "adm:s:banner"), b("🗑 Убрать баннер", "adm:banner_off")], [b("‹ Админка", "adm")]]
    await show(cb, text, kb(*rows))
    await cb.answer()


@router.callback_query(F.data.startswith("adm:tg:"))
async def toggle(cb: CallbackQuery, db, state: FSMContext):
    key = cb.data.split(":")[2]
    if key not in TOGGLES:
        return await cb.answer()
    new = "0" if await setting(db, key) == "1" else "1"
    if key == "auto_pay" and new == "1" and not cryptopay.enabled():
        return await cb.answer("Сначала добавь CRYPTO_PAY_TOKEN в Railway", show_alert=True)
    await set_setting(db, key, new)
    await set_menu(cb, db, state)


@router.callback_query(F.data == "adm:banner_off")
async def banner_off(cb: CallbackQuery, db, state: FSMContext):
    await set_setting(db, "banner_id", "")
    await set_setting(db, "banner_type", "")
    await set_setting(db, "banner_auto", "1")
    await cb.answer("Баннер убран")
    await set_menu(cb, db, state)


HINTS = {"support": "Пришли @username или ссылку t.me/… для кнопки «Поддержка» (или <code>-</code>, чтобы убрать)",
         "title": "Пришли название бота (до 40 символов)", "banner": "Пришли фото или GIF-анимацию для баннера"}


@router.callback_query(F.data.startswith("adm:s:"))
async def set_ask(cb: CallbackQuery, db, state: FSMContext):
    key = cb.data.split(":")[2]
    await state.set_state(St.setting)
    await state.update_data(key=key)
    if key in NUMS:
        hint = f"{NUMS[key][1]}\nСейчас: <b>{fmt_val(NUMS[key][2], await setting(db, key))}</b>\nПришли новое число."
    else:
        hint = HINTS[key]
    await cb.message.answer(hint + "\n\n/cancel — отмена")
    await cb.answer()


@router.message(St.setting)
async def set_save(m: Message, db, state: FSMContext):
    key = (await state.get_data())["key"]
    if key == "banner":
        if m.animation:
            await set_setting(db, "banner_id", m.animation.file_id)
            await set_setting(db, "banner_type", "animation")
        elif m.photo:
            await set_setting(db, "banner_id", m.photo[-1].file_id)
            await set_setting(db, "banner_type", "photo")
        else:
            return await m.answer("Нужно фото или GIF.")
        await set_setting(db, "banner_auto", "1")
    else:
        t = (m.text or "").strip()
        if key in NUMS:
            _, _, kind, lo, hi = NUMS[key]
            try:
                v = Decimal(t.replace(",", "."))
            except InvalidOperation:
                return await m.answer("Пришли число, например <code>0.05</code>")
            if not (lo <= v <= hi) or (kind == "int" and v != v.to_integral_value()):
                return await m.answer(f"Допустимо от {lo} до {hi}" + (" (целое число)" if kind == "int" else ""))
            if key == "min_withdraw":
                mx = await dec(db, "max_withdraw")
                if mx > 0 and v > mx:
                    return await m.answer(f"Минимум не может быть больше максимума ({money(mx)}).")
            if key == "max_withdraw" and v > 0 and v < await dec(db, "min_withdraw"):
                return await m.answer("Максимум не может быть меньше минимума. Или 0 — без лимита.")
            t = str(int(v)) if kind == "int" else f"{v:.1f}" if kind == "pct" else f"{v:.2f}"
        elif key == "support":
            if t == "-":
                t = ""
            elif t.startswith("@"):
                t = "https://t.me/" + t[1:]
            elif t.startswith("t.me/"):
                t = "https://" + t
            elif not t.startswith("https://t.me/"):
                return await m.answer("Нужен @username или ссылка вида https://t.me/…")
        elif key == "title":
            if not t or len(t) > 40:
                return await m.answer("От 1 до 40 символов.")
        await set_setting(db, key, t)
    await state.clear()
    await m.answer("✅ Сохранено", reply_markup=kb([b("⚙️ Настройки", "adm:set")]))
