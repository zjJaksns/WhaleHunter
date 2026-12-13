from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (CallbackQuery, CopyTextButton, InlineKeyboardButton,
                           InlineKeyboardMarkup, LinkPreviewOptions, Message)

from db import setting

NOPREV = LinkPreviewOptions(is_disabled=True)


def b(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def ub(text: str, url: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, url=url)


def cb_copy(text: str, value: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, copy_text=CopyTextButton(text=value))


def kb(*rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows])


def back(data: str = "menu"):
    return kb([b("‹ Назад", data)])


async def send_screen(msg: Message, db, text: str, markup=None):
    """Новое сообщение с баннером (если админ его задал)."""
    fid, typ = await setting(db, "banner_id"), await setting(db, "banner_type")
    try:
        if fid and typ == "animation":
            return await msg.answer_animation(fid, caption=text, reply_markup=markup)
        if fid and typ == "photo":
            return await msg.answer_photo(fid, caption=text, reply_markup=markup)
    except TelegramBadRequest:
        pass
    return await msg.answer(text, reply_markup=markup, link_preview_options=NOPREV)


async def show(cb: CallbackQuery, text: str, markup=None):
    """Редактирует текущий экран (подпись, если это медиа-сообщение)."""
    m = cb.message
    try:
        if m.photo or m.animation or m.video:
            await m.edit_caption(caption=text, reply_markup=markup)
        else:
            await m.edit_text(text, reply_markup=markup, link_preview_options=NOPREV)
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            await m.answer(text, reply_markup=markup, link_preview_options=NOPREV)
