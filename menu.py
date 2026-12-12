from datetime import datetime, timezone

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from config import REF_DAYS, lim
from promo import handle_code
from ui import back, main_kb, show

router = Router()

HELLO = ("🐋 <b>WhaleHunter</b>\n\n"
         "🐋 Киты — слежу за кошельками TON\n"
         "🎯 Охотник — ловлю новые объявления и падение цен\n"
         "🎨 AI-арт — рисую картинки и минтим в NFT\n\nВыбирай:")


@router.message(CommandStart())
async def start(m: Message, command: CommandObject, db, state: FSMContext):
    await state.clear()
    arg = command.args or ""
    if arg.startswith("chk_"):
        await handle_code(m, db, arg[4:])
    await m.answer(HELLO, reply_markup=main_kb())


@router.message(Command("menu"))
async def menu_cmd(m: Message, state: FSMContext):
    await state.clear()
    await m.answer(HELLO, reply_markup=main_kb())


@router.message(Command("cancel"))
async def cancel(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Отменено.", reply_markup=main_kb())


@router.callback_query(F.data == "menu")
async def menu_cb(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await show(cb, HELLO, main_kb())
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
    await show(cb, (f"👤 <b>Профиль</b>\nID: <code>{uid}</code>\nСтатус: {status}\n\n"
                    f"🐋 Кошельки: {w}/{lim('wallets', pro)}\n"
                    f"🎯 Поиски: {h}/{lim('hunts', pro)}\n"
                    f"🎨 Генерации сегодня: {a}/{lim('art_day', pro)}"), back())
    await cb.answer()


@router.callback_query(F.data == "ref")
async def ref(cb: CallbackQuery, bot: Bot, db):
    me = await bot.me()
    n = await db.fetchval("SELECT count(*) FROM users WHERE referrer=$1", cb.from_user.id)
    await show(cb, (f"👥 <b>Рефералка</b>\nЗа каждого друга: +{REF_DAYS} дн. Pro.\n\n"
                    f"Твоя ссылка:\nhttps://t.me/{me.username}?start=ref_{cb.from_user.id}\n\n"
                    f"Приглашено: {n}"), back())
    await cb.answer()
