import asyncio
import logging
import os
from pathlib import Path

import asyncpg
from aiogram import Bot, Dispatcher

from promo import router as promo_router

logging.basicConfig(level=logging.INFO)

TOKEN = os.environ["BOT_TOKEN"]
DSN = os.environ["DATABASE_URL"]  # Railway подставляет сам, если подключен Postgres


async def main():
    db = await asyncpg.create_pool(DSN)
    await db.execute(Path(__file__).with_name("schema.sql").read_text())
    bot = Bot(TOKEN)
    dp = Dispatcher()
    dp["db"] = db  # инжектится в хендлеры по имени
    dp.include_router(promo_router)
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
