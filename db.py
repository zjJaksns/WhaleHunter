import asyncpg


async def is_pro(db: asyncpg.Pool, uid: int) -> bool:
    return bool(await db.fetchval("SELECT pro_until > now() FROM users WHERE id=$1", uid))
