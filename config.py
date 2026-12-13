import os

TOKEN = os.environ["BOT_TOKEN"]
DSN = os.environ["DATABASE_URL"]
ADMINS = {int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()}

# Crypto Pay (CryptoBot): токен приложения из @CryptoBot → Crypto Pay → Create App.
# Если токена нет, выплаты отмечаются вручную из админки.
CRYPTO_PAY_TOKEN = os.getenv("CRYPTO_PAY_TOKEN", "")
CRYPTO_PAY_URL = os.getenv("CRYPTO_PAY_URL", "https://pay.crypt.bot/api")  # testnet: https://testnet-pay.crypt.bot/api
