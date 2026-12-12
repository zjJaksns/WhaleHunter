"""🎨 Аватарки с ником и NFT-карточки. Это только картинки: в блокчейн ничего не отправляется."""
import asyncio
import html
import logging
import random
from urllib.parse import quote

import aiohttp
from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, Message

import avatar
from config import IMAGE_API, lim
from db import is_pro
from ui import b, head, kb, show

log = logging.getLogger(__name__)
router = Router()

MODES = {"avatar": "🖼 Аватарка с ником", "card": "💎 NFT-карточка"}
STYLES = {
    "anime": ("🌸 Аниме", "anime style, vibrant colors, clean lineart, highly detailed"),
    "cyber": ("🌃 Киберпанк", "cyberpunk, neon lights, futuristic, highly detailed"),
    "3d": ("🧸 3D-мульт", "3d render, pixar style, soft lighting, cute, smooth"),
    "pixel": ("👾 Пиксель-арт", "pixel art, 16-bit, retro game style"),
    "real": ("📷 Реализм", "photorealistic, cinematic lighting, sharp focus, 8k"),
    "space": ("🌌 Космос", "cosmic fantasy, nebula, glowing, epic digital art"),
    "meme": ("😎 Комикс", "funny cartoon, bold outlines, flat colors, comic style"),
    "auto": ("✨ Без стиля", ""),
}


class Art(StatesGroup):
    desc = State()
    nick = State()


def build_prompt(mode: str, desc: str, style: str) -> str:
    base = "profile picture, centered subject" if mode == "avatar" else "collectible character artwork, centered subject"
    return ", ".join(p for p in (desc, STYLES.get(style, STYLES["auto"])[1], base, "no text, no watermark") if p)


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


# ---------- генерация ----------
async def generate(msg: Message, db, uid: int, mode: str, style: str, desc: str, nick: str | None):
    pro = await is_pro(db, uid)
    used, cap = await used_today(db, uid), lim("art_day", pro)
    if used >= cap:
        return await msg.answer(
            head("⏳", "Лимит на сегодня исчерпан", f"{used}/{cap} генераций") +
            f"Pro даёт до {lim('art_day', True)} в день.", reply_markup=kb([b("⭐ Pro", "buy_pro")], [b("⬅️ Меню", "menu")]))
    wait = await msg.answer("🎨 Рисую… (до минуты)")
    try:
        raw = await fetch_image(build_prompt(mode, desc, style))
    except Exception:
        log.exception("image gen failed")
        return await wait.edit_text("😔 Генератор не ответил. Попробуй ещё раз чуть позже.",
                                    reply_markup=kb([b("🎨 Заново", "art")]))
    await wait.edit_text("🖌 Дорабатываю…")
    traits = None
    if mode == "card":
        traits = avatar.pick_traits()
        img = await asyncio.to_thread(avatar.make_card, raw, nick, traits)
    else:
        img = await asyncio.to_thread(avatar.make_avatar, raw, nick)
    aid = await db.fetchval(
        "INSERT INTO art_gen(user_id, prompt, mode, style, nick) VALUES($1,$2,$3,$4,$5) RETURNING id",
        uid, desc[:500], mode, style, nick)
    if traits:
        title = f"💎 <b>NFT-карточка #{traits['number']:04d}</b> · {traits['rarity']} ({traits['permille']}‰)"
    else:
        title = "🖼 <b>Аватарка готова</b>"
    caption = (f"{title}\n<i>{html.escape(desc[:180])}</i>\n"
               f"Стиль: {STYLES.get(style, STYLES['auto'])[0]} · сегодня {used + 1}/{cap}")
    sent = await msg.answer_photo(
        BufferedInputFile(img, "art.jpg"), caption=caption,
        reply_markup=kb([b("🔄 Ещё вариант", f"art_re:{aid}"), b("🎨 Новое", "art")], [b("⬅️ Меню", "menu")]))
    await db.execute("UPDATE art_gen SET file_id=$1 WHERE id=$2", sent.photo[-1].file_id, aid)
    await wait.delete()


# ---------- меню и выбор ----------
async def menu_content(db, uid: int):
    pro = await is_pro(db, uid)
    text = (head("🎨", "Аватарки и NFT-карточки", "рисую по описанию, добавляю твой ник") +
            "🖼 <b>Аватарка</b> — картинка с ником, готова для профиля\n"
            "💎 <b>NFT-карточка</b> — коллекционная карточка с номером, редкостью и фоном\n\n"
            f"Сегодня: <b>{await used_today(db, uid)}/{lim('art_day', pro)}</b>")
    return text, kb([b(MODES["avatar"], "art_mode:avatar")], [b(MODES["card"], "art_mode:card")],
                    [b("⬅️ Меню", "menu")])


@router.callback_query(F.data == "art")
async def art_menu(cb: CallbackQuery, db, state: FSMContext):
    await state.clear()
    text, markup = await menu_content(db, cb.from_user.id)
    await show(cb, text, markup)
    await cb.answer()


@router.message(Command("art"))
async def art_cmd(m: Message, command: CommandObject, db, state: FSMContext):
    await state.clear()
    if command.args:
        u = m.from_user
        nick = avatar.clean_nick("@" + u.username if u.username else (u.first_name or ""))
        return await generate(m, db, u.id, "avatar", "auto", command.args.strip()[:300], nick or None)
    text, markup = await menu_content(db, m.from_user.id)
    await m.answer(text, reply_markup=markup)


@router.callback_query(F.data.startswith("art_mode:"))
async def pick_mode(cb: CallbackQuery, state: FSMContext):
    mode = cb.data.split(":")[1]
    await state.update_data(mode=mode)
    keys = [k for k in STYLES if k != "auto"]
    rows = [[b(STYLES[k][0], f"art_style:{k}") for k in keys[i:i + 2]] for i in range(0, len(keys), 2)]
    rows += [[b(STYLES["auto"][0], "art_style:auto")], [b("⬅️ Назад", "art")]]
    await show(cb, head("🎭", MODES.get(mode, "Стиль"), "выбери стиль") + "Какой образ нужен?", kb(*rows))
    await cb.answer()


@router.callback_query(F.data.startswith("art_style:"))
async def pick_style(cb: CallbackQuery, state: FSMContext):
    await state.update_data(style=cb.data.split(":")[1])
    await state.set_state(Art.desc)
    await show(cb, head("✍️", "Опиши, кого нарисовать") +
               "Например:\n<code>whale in a hoodie with sunglasses</code>\n"
               "<code>робот-самурай на крыше ночью</code>\n\n"
               "<i>Лучше всего работают описания на английском.</i>",
               kb([b("⬅️ Назад", f"art_mode:{(await state.get_data()).get('mode', 'avatar')}")]))
    await cb.answer()


@router.message(Art.desc, F.text)
async def got_desc(m: Message, state: FSMContext):
    await state.update_data(desc=m.text.strip()[:300])
    await state.set_state(Art.nick)
    rows = []
    if m.from_user.username:
        rows.append([b(f"@{m.from_user.username}", "art_nick:me")])
    rows.append([b("🚫 Без ника", "art_nick:none")])
    await m.answer(head("🏷", "Какой ник написать?") + "Пришли текст сообщением или выбери кнопку:",
                   reply_markup=kb(*rows))


async def run(msg: Message, db, state: FSMContext, uid: int, nick: str | None):
    d = await state.get_data()
    await state.clear()
    if not d.get("desc"):
        return await msg.answer("Сессия сбросилась, начни заново 👉 /menu")
    await generate(msg, db, uid, d.get("mode", "avatar"), d.get("style", "auto"), d["desc"], nick)


@router.callback_query(F.data.startswith("art_nick:"), Art.nick)
async def pick_nick(cb: CallbackQuery, db, state: FSMContext):
    u = cb.from_user
    nick = None
    if cb.data.endswith(":me"):
        nick = avatar.clean_nick("@" + u.username if u.username else (u.first_name or "")) or None
    await cb.answer()
    await run(cb.message, db, state, u.id, nick)


@router.message(Art.nick, F.text)
async def got_nick(m: Message, db, state: FSMContext):
    await run(m, db, state, m.from_user.id, avatar.clean_nick(m.text) or None)


@router.callback_query(F.data.startswith("art_re:"))
async def reroll(cb: CallbackQuery, db):
    r = await db.fetchrow("SELECT prompt, mode, style, nick FROM art_gen WHERE id=$1 AND user_id=$2",
                          int(cb.data.split(":")[1]), cb.from_user.id)
    await cb.answer()
    if r:
        await generate(cb.message, db, cb.from_user.id, r["mode"] or "avatar", r["style"] or "auto",
                       r["prompt"], r["nick"])
