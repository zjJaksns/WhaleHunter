"""🛠 Админ-панель: статистика, спонсоры (ОП), рассылка, юзеры, заказы минта."""
import asyncio
import html
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramRetryAfter
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

import subs
from config import ADMINS
from promo import extend_pro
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
    done = State()


def panel_kb():
    return kb([b("📊 Статистика", "adm:stats"), b("📢 Спонсоры (ОП)", "adm:sp")],
              [b("📣 Рассылка", "adm:bc"), b("👤 Юзер", "adm:usr")],
              [b("🪙 Заказы минта", "adm:ord"), b("🎟 Промокоды", "adm:promo")],
              [b("⬅️ Меню", "menu")])


@router.message(Command("admin"))
async def admin(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("🛠 <b>Админ-панель</b>", reply_markup=panel_kb())


@router.callback_query(F.data == "adm")
async def admin_cb(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await show(cb, "🛠 <b>Админ-панель</b>", panel_kb())
    await cb.answer()


BACK = kb([b("⬅️ Админка", "adm")])


# ---------- статистика ----------
@router.callback_query(F.data == "adm:stats")
async def stats(cb: CallbackQuery, db):
    v = await db.fetchrow("""SELECT
      (SELECT count(*) FROM users) total,
      (SELECT count(*) FROM users WHERE created_at > now() - interval '1 day') new24,
      (SELECT count(*) FROM users WHERE last_seen > now() - interval '1 day') dau,
      (SELECT count(*) FROM users WHERE pro_until > now()) pro,
      (SELECT count(*) FROM users WHERE banned) banned,
      (SELECT count(*) FROM wallets) wallets,
      (SELECT count(*) FROM hunts WHERE active) hunts,
      (SELECT count(*) FROM art_gen) arts,
      (SELECT count(*) FROM mint_orders WHERE status='pending') pend,
      (SELECT count(*) FROM sponsors WHERE active) sp""")
    await show(cb, (f"📊 <b>Статистика</b>\n\n👥 Юзеров: {v['total']} (+{v['new24']} за 24ч)\n"
                    f"🔥 Активны за 24ч: {v['dau']}\n⭐ Pro: {v['pro']}\n🚫 Бан: {v['banned']}\n\n"
                    f"🐋 Кошельков: {v['wallets']}\n🎯 Активных поисков: {v['hunts']}\n"
                    f"🎨 Генераций: {v['arts']}\n🪙 Заказов в ожидании: {v['pend']}\n"
                    f"📢 Активных спонсоров: {v['sp']}"), BACK)
    await cb.answer()


# ---------- спонсоры ----------
@router.callback_query(F.data == "adm:sp")
async def sp_list(cb: CallbackQuery, db, state: FSMContext = None):
    rows = await db.fetch("SELECT * FROM sponsors ORDER BY id")
    text = "📢 <b>Обязательные подписки</b>\n\n" + (
        "\n".join(f"{'✅' if r['active'] else '⏸'} {html.escape(r['title'])} — {r['url']}" for r in rows)
        or "Пока пусто. Добавь канал — бот должен быть в нём админом.")
    btns = [[b(("⏸ " if r["active"] else "▶️ ") + r["title"][:22], f"adm:sp_t:{r['id']}"),
             b("🗑", f"adm:sp_d:{r['id']}")] for r in rows]
    btns += [[b("➕ Добавить канал", "adm:sp_add")], [b("⬅️ Админка", "adm")]]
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
    await cb.message.answer("Добавь бота админом в канал/чат, затем пришли:\n"
                            "• <code>@username</code> канала, или\n• ID вида <code>-100…</code>, или\n"
                            "• любой пост из канала пересланным сообщением (для приватных).\n\n/cancel — отмена")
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
        url = (f"https://t.me/{chat.username}" if chat.username
               else (chat.invite_link or await bot.export_chat_invite_link(chat.id)))
    except Exception as e:
        return await m.answer(f"❌ Не получилось: {html.escape(str(e)[:150])}")
    await db.execute(
        """INSERT INTO sponsors(chat_id, title, url) VALUES($1,$2,$3)
           ON CONFLICT (chat_id) DO UPDATE SET title=EXCLUDED.title, url=EXCLUDED.url, active=TRUE""",
        chat.id, chat.title or str(chat.id), url)
    subs.ok_until.clear()
    await state.clear()
    await m.answer(f"✅ Добавлен: {html.escape(chat.title or '')}", reply_markup=kb([b("📢 К списку", "adm:sp")]))


# ---------- рассылка ----------
@router.callback_query(F.data == "adm:bc")
async def bc_start(cb: CallbackQuery, state: FSMContext):
    await state.set_state(St.bcast)
    await cb.message.answer("Пришли сообщение для рассылки (текст, фото, видео — что угодно).\n/cancel — отмена")
    await cb.answer()


@router.message(St.bcast)
async def bc_preview(m: Message, state: FSMContext):
    await state.update_data(chat=m.chat.id, mid=m.message_id)
    await m.answer("Так увидят юзеры ⬆️ Отправить всем?",
                   reply_markup=kb([b("✅ Отправить", "adm:bc_go"), b("❌ Отмена", "adm")]),
                   reply_to_message_id=m.message_id)


async def run_bcast(bot: Bot, db, chat: int, mid: int, admin_id: int):
    ids = [r["id"] for r in await db.fetch("SELECT id FROM users WHERE NOT banned")]
    ok = fail = 0
    for uid in ids:
        for attempt in (1, 2):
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
    pro = f"⭐ до {r['pro_until']:%d.%m.%Y}" if r["pro_until"] and r["pro_until"].timestamp() > __import__("time").time() else "нет"
    refs = await db.fetchval("SELECT count(*) FROM users WHERE referrer=$1", uid)
    text = (f"👤 <code>{uid}</code> @{r['username'] or '—'}\nPro: {pro}\nБан: {'да' if r['banned'] else 'нет'}\n"
            f"Рефералов: {refs}\nС нами с {r['created_at']:%d.%m.%Y}")
    return text, kb([b("+7 дн Pro", f"adm:u_pro:{uid}:7"), b("+30 дн Pro", f"adm:u_pro:{uid}:30")],
                    [b("✅ Разбанить" if r["banned"] else "🚫 Забанить", f"adm:u_ban:{uid}:{0 if r['banned'] else 1}")],
                    [b("⬅️ Админка", "adm")])


@router.callback_query(F.data == "adm:usr")
async def usr_start(cb: CallbackQuery, state: FSMContext):
    await state.set_state(St.user)
    await cb.message.answer("Пришли ID юзера:")
    await cb.answer()


@router.message(St.user, F.text)
async def usr_find(m: Message, db, state: FSMContext):
    if not m.text.strip().isdigit():
        return await m.answer("Нужен числовой ID.")
    await state.clear()
    text, markup = await card(db, int(m.text.strip()))
    await m.answer(text, reply_markup=markup)


@router.callback_query(F.data.startswith("adm:u_pro:"))
async def usr_pro(cb: CallbackQuery, db):
    _, _, uid, days = cb.data.split(":")
    await extend_pro(db, int(uid), int(days))
    text, markup = await card(db, int(uid))
    await show(cb, text, markup)
    await cb.answer(f"+{days} дн.")


@router.callback_query(F.data.startswith("adm:u_ban:"))
async def usr_ban(cb: CallbackQuery, db):
    _, _, uid, flag = cb.data.split(":")
    await db.execute("UPDATE users SET banned=$2 WHERE id=$1", int(uid), flag == "1")
    text, markup = await card(db, int(uid))
    await show(cb, text, markup)
    await cb.answer()


# ---------- заказы минта ----------
@router.callback_query(F.data == "adm:ord")
async def orders(cb: CallbackQuery, db):
    rows = await db.fetch(
        """SELECT o.id, o.user_id, o.ton_address, a.prompt, a.file_id FROM mint_orders o
           JOIN art_gen a ON a.id=o.art_id WHERE o.status='pending' ORDER BY o.id LIMIT 10""")
    await show(cb, f"🪙 Заказов в ожидании: {len(rows)}", BACK)
    for r in rows:
        await cb.message.answer_photo(
            r["file_id"], caption=(f"#{r['id']} · юзер <code>{r['user_id']}</code>\n"
                                   f"Адрес: <code>{r['ton_address']}</code>\n<i>{html.escape(r['prompt'][:200])}</i>"),
            reply_markup=kb([b("✅ Выдан", f"adm:od:{r['id']}")]))
    await cb.answer()


@router.callback_query(F.data.startswith("adm:od:"))
async def order_done(cb: CallbackQuery, state: FSMContext):
    await state.set_state(St.done)
    await state.update_data(oid=int(cb.data.split(":")[2]))
    await cb.message.answer("Пришли ссылку на заминченный NFT (tonviewer / getgems):")
    await cb.answer()


@router.message(St.done, F.text)
async def order_link(m: Message, bot: Bot, db, state: FSMContext):
    oid = (await state.get_data())["oid"]
    await state.clear()
    uid = await db.fetchval("UPDATE mint_orders SET status='done', result=$2 WHERE id=$1 RETURNING user_id",
                            oid, m.text.strip())
    if uid:
        try:
            await bot.send_message(uid, f"🪙 Твой NFT готов! Заказ #{oid}\n{m.text.strip()}")
        except Exception:
            pass
    await m.answer(f"✅ Заказ #{oid} закрыт.", reply_markup=kb([b("🪙 Заказы", "adm:ord")]))


# ---------- промокоды ----------
@router.callback_query(F.data == "adm:promo")
async def promo_help(cb: CallbackQuery):
    await show(cb, ("🎟 <b>Промокоды</b>\n\nСоздание и управление — командами из promo-модуля "
                    "(формат смотри в /newpromo без аргументов)."), BACK)
    await cb.answer()
