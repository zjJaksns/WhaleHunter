"""Мини-клиент Crypto Pay API (CryptoBot): отправка USDT пользователю."""
from decimal import Decimal

import aiohttp

from config import CRYPTO_PAY_TOKEN, CRYPTO_PAY_URL
from db import amt


class CryptoPayError(Exception): ...


def enabled() -> bool:
    return bool(CRYPTO_PAY_TOKEN)


async def transfer(user_id: int, amount: Decimal, spend_id: str, comment: str = ""):
    payload = {"user_id": user_id, "asset": "USDT", "amount": amt(amount), "spend_id": spend_id[:64]}
    if comment:
        payload["comment"] = comment[:200]
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post(f"{CRYPTO_PAY_URL}/transfer", json=payload, headers={"Crypto-Pay-API-Token": CRYPTO_PAY_TOKEN},
                              timeout=aiohttp.ClientTimeout(total=30)) as r:
                data = await r.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError) as e:
        raise CryptoPayError(f"сеть: {e}")
    if not data.get("ok"):
        err = data.get("error") or {}
        raise CryptoPayError(err.get("name") or str(data)[:200])
    return data["result"]
