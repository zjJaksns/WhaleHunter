from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, LinkPreviewOptions)

NOPREV = LinkPreviewOptions(is_disabled=True)
LINE = "━━━━━━━━━━━━━━"


def b(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def ub(text: str, url: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, url=url)


def kb(*rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows])


def head(emoji: str, title: str, sub: str | None = None) -> str:
    return f"{emoji} <b>{title}</b>\n" + (f"<i>{sub}</i>\n" if sub else "") + f"{LINE}\n"


def main_kb():
    return kb([b("🎨 Аватарки и NFT-карточки", "art")],
              [b("🐋 Киты", "whales"), b("🎯 Охотник", "hunter")],
              [b("⭐ Pro", "buy_pro"), b("🎁 Мои чеки", "my_checks")],
              [b("👤 Профиль", "profile"), b("👥 Друзья", "ref")])


def back(data: str = "menu"):
    return kb([b("⬅️ Меню" if data == "menu" else "⬅️ Назад", data)])


async def show(cb: CallbackQuery, text: str, markup=None):
    try:
        await cb.message.edit_text(text, reply_markup=markup, link_preview_options=NOPREV)
    except TelegramBadRequest:
        await cb.message.answer(text, reply_markup=markup, link_preview_options=NOPREV)
