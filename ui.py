from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, LinkPreviewOptions)

NOPREV = LinkPreviewOptions(is_disabled=True)


def b(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def ub(text: str, url: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, url=url)


def kb(*rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows])


def main_kb():
    return kb([b("🐋 Киты", "whales"), b("🎯 Охотник", "hunter")],
              [b("🎨 AI-арт / NFT", "art")],
              [b("🎁 Мои чеки", "my_checks"), b("⭐ Pro", "buy_pro")],
              [b("👤 Профиль", "profile"), b("👥 Рефералка", "ref")])


def back(data: str = "menu"):
    return kb([b("⬅️ Меню" if data == "menu" else "⬅️ Назад", data)])


async def show(cb: CallbackQuery, text: str, markup=None):
    try:
        await cb.message.edit_text(text, reply_markup=markup, link_preview_options=NOPREV)
    except TelegramBadRequest:
        await cb.message.answer(text, reply_markup=markup, link_preview_options=NOPREV)
