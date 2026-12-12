import asyncio
import logging
from pathlib import Path

import asyncpg
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand

import admin, art, hunter, menu, promo, subs, whales
from config import DSN, TOKEN
from mw import UserMW

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


async def main():
    db = await asyncpg.create_pool(DSN)
    await db.execute(Path(__file__).with_name("schema.sql").read_text())

    bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp["db"] = db

    for obs in (dp.message, dp.callback_query):
        obs.outer_middleware(UserMW())
        obs.outer_middleware(subs.SubGate())

    for r in (subs.router, admin.router, promo.router, menu.router,
              whales.router, hunter.router, art.router):
        dp.include_router(r)

    await bot.set_my_commands([BotCommand(command="start", description="Главное меню"),
                               BotCommand(command="art", description="Быстрая аватарка с ником"),
                               BotCommand(command="promo", description="Ввести промокод"),
                               BotCommand(command="help", description="Помощь")])
    try:
        await bot.set_my_short_description("Аватарки и NFT-карточки с твоим ником, слежка за китами TON и ценами")
        await bot.set_my_description("🐋 WhaleHunter\n\n🎨 Рисую аватарки и NFT-карточки по описанию, с твоим ником\n"
                                     "🐋 Слежу за кошельками TON\n🎯 Ловлю новые объявления и падение цен")
    except Exception:
        logging.getLogger(__name__).warning("set description failed")
    await bot.delete_webhook(drop_pending_updates=True)
    workers = [asyncio.create_task(whales.worker(bot, db)), asyncio.create_task(hunter.worker(bot, db))]
    try:
        await dp.start_polling(bot)
    finally:
        for w in workers:
            w.cancel()
        await db.close()


if __name__ == "__main__":
    asyncio.run(main())
