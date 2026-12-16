from decimal import Decimal

import asyncpg

DEFAULTS = {"reward": "0.05", "min_withdraw": "1.00", "support": "", "title": "AMNIAM",
            "banner_id": "", "banner_type": "", "banner_auto": "",
            "max_withdraw": "0", "wd_cooldown": "0", "wd_fee": "0", "wd_enabled": "1", "auto_pay": "0",
            "auto_limit": "0", "daily_ref_cap": "0", "bonus": "0"}
_cache: dict[str, str] = {}


async def setting(db: asyncpg.Pool, key: str) -> str:
    if key not in _cache:
        v = await db.fetchval("SELECT value FROM settings WHERE key=$1", key)
        _cache[key] = v if v is not None else DEFAULTS[key]
    return _cache[key]


async def set_setting(db: asyncpg.Pool, key: str, value: str):
    await db.execute("INSERT INTO settings(key,value) VALUES($1,$2) ON CONFLICT (key) DO UPDATE SET value=$2", key, value)
    _cache[key] = value


async def reward(db) -> Decimal:
    return Decimal(await setting(db, "reward"))


async def min_withdraw(db) -> Decimal:
    return Decimal(await setting(db, "min_withdraw"))


async def dec(db, key: str) -> Decimal:
    return Decimal(await setting(db, key))


async def flag(db, key: str) -> bool:
    return (await setting(db, key)) == "1"


def money(x) -> str:
    x = Decimal(x)
    s = f"{x:.4f}".rstrip("0")
    if len(s.split(".")[1]) < 2:
        s = f"{x:.2f}"
    return "$" + s


def amt(x) -> str:
    """Сумма для Crypto Pay: строка с точкой."""
    return f"{Decimal(x):.2f}"
