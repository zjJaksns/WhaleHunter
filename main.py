import asyncio
import logging
from pathlib import Path

import asyncpg
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand, ErrorEvent, FSInputFile

import admin, core, extra, ref, subs, wd
from config import ADMINS, DSN, TOKEN
from db import set_setting, setting
from schema import SCHEMA
from mw import UserMW

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


async def on_error(event: ErrorEvent):
    logging.getLogger("bot").exception("update failed", exc_info=event.exception)
    u = event.update
    try:
        if u.callback_query:
            await u.callback_query.answer("⚠️ Что-то пошло не так, попробуй ещё раз", show_alert=True)
        elif u.message:
            await u.message.answer("⚠️ Что-то пошло не так, попробуй ещё раз")
    except Exception:
        pass
    return True


async def install_banner(bot: Bot, db):
    """Один раз заливает banner.gif как баннер бота (нужно, чтобы админ уже нажал /start у бота)."""
    p = Path(__file__).with_name("banner.gif")
    if not p.exists() or await setting(db, "banner_auto") or await setting(db, "banner_id"):
        return
    for admin_id in ADMINS:
        try:
            msg = await bot.send_animation(admin_id, FSInputFile(p),
                                           caption="🖼 Баннер установлен. Сменить: /admin → Настройки → Баннер.")
        except Exception:
            continue
        await set_setting(db, "banner_id", msg.animation.file_id)
        await set_setting(db, "banner_type", "animation")
        await set_setting(db, "banner_auto", "1")
        return
    logging.getLogger(__name__).info("banner not installed: admin has not started the bot yet")


async def main():
    db = await asyncpg.create_pool(DSN)
    await db.execute(SCHEMA)

    bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp["db"] = db

    dp.errors.register(on_error)
    for obs in (dp.message, dp.callback_query):
        obs.outer_middleware(UserMW())
        obs.outer_middleware(subs.SubGate())

    for r in (subs.router, core.router, admin.router, ref.router, wd.router, extra.router):
        dp.include_router(r)

    await bot.set_my_commands([BotCommand(command="start", description="Главное меню"),
                               BotCommand(command="promo", description="Ввести промокод"),
                               BotCommand(command="id", description="Мой ID")])
    await bot.delete_webhook(drop_pending_updates=True)
    await install_banner(bot, db)
    try:
        await dp.start_polling(bot)
    finally:
        await db.close()


if __name__ == "__main__":
    asyncio.run(main())
