"""🎨 AI-арт и заказ минта NFT (оплата Stars, выдача через админку)."""
import html
import logging
import random
from urllib.parse import quote

import aiohttp
from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, LabeledPrice, Message

from config import ADMINS, IMAGE_API, MINT_PRICE, TON_RE, lim
from db import is_pro
from ui import b, kb, show

log = logging.getLogger(__name__)
router = Router()


class Art(StatesGroup):
    prompt = State()
    addr = State()


async def fetch_image(prompt: str) -> bytes:
    url = IMAGE_API.format(prompt=quote(prompt, safe=""), seed=random.randint(1, 10**9))
    async with aiohttp.ClientSession() as s:
        async with s.get(url, timeout=aiohttp.ClientTimeout(total=120)) as r:
            if r.status != 200 or not r.content_type.startswith("image"):
                raise RuntimeError(f"image api status {r.status}")
            return await r.read()


async def used_today(db, uid: int) -> int:
    return await db.fetchval(
        "SELECT count(*) FROM art_gen WHERE user_id=$1 AND created_at >= date_trunc('day', now())", uid)


async def generate(msg: Message, db, uid: int, prompt: str):
    pro = await is_pro(db, uid)
    used, cap = await used_today(db, uid), lim("art_day", pro)
    if used >= cap:
        return await msg.answer(f"Лимит на сегодня исчерпан ({cap}). Pro даёт {lim('art_day', True)} в день 👉 /menu")
    wait = await msg.answer("🎨 Рисую, это занимает до минуты…")
    try:
        img = await fetch_image(prompt)
    except Exception:
        log.exception("image gen failed")
        return await wait.edit_text("😔 Генератор не ответил. Попробуй ещё раз чуть позже.")
    aid = await db.fetchval("INSERT INTO art_gen(user_id, prompt) VALUES($1,$2) RETURNING id", uid, prompt[:500])
    sent = await msg.answer_photo(
        BufferedInputFile(img, "art.png"),
        caption=f"🎨 <i>{html.escape(prompt[:200])}</i>\nСегодня: {used + 1}/{cap}",
        reply_markup=kb([b("🔄 Ещё вариант", f"art_re:{aid}"), b(f"🪙 Минт ({MINT_PRICE} ⭐)", f"art_mint:{aid}")],
                        [b("⬅️ Меню", "menu")]))
    await db.execute("UPDATE art_gen SET file_id=$1 WHERE id=$2", sent.photo[-1].file_id, aid)
    await wait.delete()


# ---------- UI ----------
@router.callback_query(F.data == "art")
async def art_menu(cb: CallbackQuery, db, state: FSMContext):
    await state.clear()
    pro = await is_pro(db, cb.from_user.id)
    await show(cb, (f"🎨 <b>AI-арт / NFT</b>\nОпиши картинку — нарисую. Понравилась — закажи минт в TON NFT.\n"
                    f"Сегодня: {await used_today(db, cb.from_user.id)}/{lim('art_day', pro)}"),
               kb([b("✨ Создать", "art_new")], [b("⬅️ Меню", "menu")]))
    await cb.answer()


@router.callback_query(F.data == "art_new")
async def art_new(cb: CallbackQuery, state: FSMContext):
    await state.set_state(Art.prompt)
    await cb.message.answer("Опиши, что нарисовать (лучше на английском): например\n"
                            "<code>cyberpunk whale in neon ocean, digital art</code>\n\n/cancel — отмена")
    await cb.answer()


@router.message(Command("art"))
async def art_cmd(m: Message, command: CommandObject, db, state: FSMContext):
    if command.args:
        await state.clear()
        return await generate(m, db, m.from_user.id, command.args)
    await state.set_state(Art.prompt)
    await m.answer("Опиши, что нарисовать:")


@router.message(Art.prompt, F.text)
async def art_prompt(m: Message, db, state: FSMContext):
    await state.clear()
    await generate(m, db, m.from_user.id, m.text)


@router.callback_query(F.data.startswith("art_re:"))
async def art_reroll(cb: CallbackQuery, db):
    row = await db.fetchrow("SELECT prompt FROM art_gen WHERE id=$1 AND user_id=$2",
                            int(cb.data.split(":")[1]), cb.from_user.id)
    await cb.answer()
    if row:
        await generate(cb.message, db, cb.from_user.id, row["prompt"])


# ---------- минт ----------
def pay_kb(aid: int):
    return kb([b(f"⭐ Оплатить {MINT_PRICE}", f"art_pay:{aid}")], [b("✏️ Другой адрес", f"art_addr:{aid}")])


async def owned(db, aid: int, uid: int) -> bool:
    return bool(await db.fetchval("SELECT 1 FROM art_gen WHERE id=$1 AND user_id=$2 AND file_id IS NOT NULL", aid, uid))


@router.callback_query(F.data.startswith("art_mint:"))
async def mint_start(cb: CallbackQuery, db, state: FSMContext):
    aid = int(cb.data.split(":")[1])
    if not await owned(db, aid, cb.from_user.id):
        return await cb.answer("Не найдено", show_alert=True)
    addr = await db.fetchval("SELECT ton_address FROM users WHERE id=$1", cb.from_user.id)
    await cb.answer()
    if addr:
        return await cb.message.answer(f"🪙 NFT будет отправлен на:\n<code>{addr}</code>", reply_markup=pay_kb(aid))
    await state.set_state(Art.addr)
    await state.update_data(aid=aid)
    await cb.message.answer("Пришли свой TON-адрес, на который отправить NFT (UQ… / EQ…):")


@router.callback_query(F.data.startswith("art_addr:"))
async def mint_addr(cb: CallbackQuery, state: FSMContext):
    await state.set_state(Art.addr)
    await state.update_data(aid=int(cb.data.split(":")[1]))
    await cb.message.answer("Пришли новый TON-адрес:")
    await cb.answer()


@router.message(Art.addr, F.text)
async def mint_addr_save(m: Message, db, state: FSMContext):
    addr = m.text.strip()
    if not TON_RE.match(addr):
        return await m.answer("❌ Не похоже на TON-адрес. Пришли ещё раз или /cancel")
    aid = (await state.get_data())["aid"]
    await state.clear()
    await db.execute("UPDATE users SET ton_address=$2 WHERE id=$1", m.from_user.id, addr)
    await m.answer(f"🪙 NFT будет отправлен на:\n<code>{addr}</code>", reply_markup=pay_kb(aid))


@router.callback_query(F.data.startswith("art_pay:"))
async def mint_pay(cb: CallbackQuery, db, bot: Bot):
    aid = int(cb.data.split(":")[1])
    if not await owned(db, aid, cb.from_user.id):
        return await cb.answer("Не найдено", show_alert=True)
    await bot.send_invoice(cb.from_user.id, title="Минт NFT", description="Заказ минта вашей картинки в TON NFT",
                           payload=f"mint:{aid}", currency="XTR", prices=[LabeledPrice(label="Минт", amount=MINT_PRICE)])
    await cb.answer()


@router.message(F.successful_payment.invoice_payload.startswith("mint:"))
async def mint_paid(m: Message, db, bot: Bot):
    aid = int(m.successful_payment.invoice_payload.split(":")[1])
    addr = await db.fetchval("SELECT ton_address FROM users WHERE id=$1", m.from_user.id)
    oid = await db.fetchval(
        "INSERT INTO mint_orders(user_id, art_id, ton_address, charge_id) VALUES($1,$2,$3,$4) RETURNING id",
        m.from_user.id, aid, addr, m.successful_payment.telegram_payment_charge_id)
    await m.answer(f"✅ Оплачено. Заказ #{oid} принят — пришлю ссылку на NFT, как только он будет заминчен.")
    for a in ADMINS:
        try:
            await bot.send_message(a, f"🪙 Новый заказ минта #{oid} → /admin → Заказы минта")
        except Exception:
            pass
