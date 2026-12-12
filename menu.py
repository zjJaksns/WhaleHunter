import html
from datetime import datetime, timezone

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, User

from config import REF_DAYS, lim
from db import is_pro
from promo import handle_code
from ui import back, head, main_kb, show

router = Router()


async def home_text(db, u: User) -> str:
    pro = await is_pro(db, u.id)
    badge = "⭐ Pro" if pro else "Free"
    return (head("🐋", "WhaleHunter", f"Привет, {html.escape(u.first_name or 'друг')}!  ·  {badge}") +
            "🎨 <b>Аватарки и NFT-карточки</b> — рисую по описанию, с твоим ником\n"
            "🐋 <b>Киты</b> — слежу за кошельками TON\n"
            "🎯 <b>Охотник</b> — новые объявления и падение цен\n\n"
            "Выбирай 👇")


@router.message(CommandStart())
async def start(m: Message, command: CommandObject, db, state: FSMContext):
    await state.clear()
    arg = command.args or ""
    if arg.startswith("chk_"):
        await handle_code(m, db, arg[4:])
    await m.answer(await home_text(db, m.from_user), reply_markup=main_kb())


@router.message(Command("menu"))
async def menu_cmd(m: Message, db, state: FSMContext):
    await state.clear()
    await m.answer(await home_text(db, m.from_user), reply_markup=main_kb())


@router.message(Command("cancel"))
async def cancel(m: Message, db, state: FSMContext):
    await state.clear()
    await m.answer("Отменено.\n\n" + await home_text(db, m.from_user), reply_markup=main_kb())


@router.message(Command("help"))
async def help_cmd(m: Message):
    await m.answer(head("ℹ️", "Команды") +
                   "/start — главное меню\n/art <i>описание</i> — быстрая аватарка с ником\n"
                   "/promo <i>КОД</i> — ввести промокод\n/cancel — отменить действие")


@router.callback_query(F.data == "menu")
async def menu_cb(cb: CallbackQuery, db, state: FSMContext):
    await state.clear()
    await show(cb, await home_text(db, cb.from_user), main_kb())
    await cb.answer()


@router.callback_query(F.data == "profile")
async def profile(cb: CallbackQuery, db):
    uid = cb.from_user.id
    u = await db.fetchrow("SELECT pro_until FROM users WHERE id=$1", uid)
    pro = bool(u and u["pro_until"] and u["pro_until"] > datetime.now(timezone.utc))
    w = await db.fetchval("SELECT count(*) FROM wallets WHERE user_id=$1", uid)
    h = await db.fetchval("SELECT count(*) FROM hunts WHERE user_id=$1", uid)
    a = await db.fetchval(
        "SELECT count(*) FROM art_gen WHERE user_id=$1 AND created_at >= date_trunc('day', now())", uid)
    status = f"⭐ Pro до {u['pro_until']:%d.%m.%Y}" if pro else "Free"
    await show(cb, (head("👤", "Профиль") + f"ID: <code>{uid}</code>\nСтатус: <b>{status}</b>\n\n"
                    f"🐋 Кошельки: <b>{w}/{lim('wallets', pro)}</b>\n"
                    f"🎯 Поиски: <b>{h}/{lim('hunts', pro)}</b>\n"
                    f"🎨 Генерации сегодня: <b>{a}/{lim('art_day', pro)}</b>"), back())
    await cb.answer()


@router.callback_query(F.data == "ref")
async def ref(cb: CallbackQuery, bot: Bot, db):
    me = await bot.me()
    n = await db.fetchval("SELECT count(*) FROM users WHERE referrer=$1", cb.from_user.id)
    await show(cb, (head("👥", "Друзья", f"+{REF_DAYS} дн. Pro за каждого приглашённого") +
                    f"Твоя ссылка:\nhttps://t.me/{me.username}?start=ref_{cb.from_user.id}\n\n"
                    f"Приглашено: <b>{n}</b>"), back())
    await cb.answer()
