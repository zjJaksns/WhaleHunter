# WhaleHunter Bot

Telegram-бот (aiogram 3 + PostgreSQL). Сейчас: промокоды/чеки и оплата Pro через Telegram Stars.
Дальше: модули «Киты» и «Охотник».

## Локальный запуск
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # заполни значения
export $(grep -v '^#' .env | xargs)
python main.py
```

## Деплой: GitHub + Railway
1. Залей репозиторий на GitHub (см. команды ниже).
2. Railway → New Project → Deploy from GitHub repo → выбери репозиторий.
3. В проекте: + New → Database → PostgreSQL.
4. В сервисе бота → Variables:
   - `BOT_TOKEN` — токен от @BotFather
   - `DATABASE_URL` — Add Reference → Postgres → `DATABASE_URL`
   - `ADMIN_IDS` — твой Telegram ID (через запятую, если несколько)
   - `PRO_PRICE`, `PRO_DAYS` — по желанию
5. Deploy. Бот работает как worker (polling), порт и домен не нужны.

```bash
git init && git add . && git commit -m "init"
git branch -M main
git remote add origin https://github.com/USER/whalehunter-bot.git
git push -u origin main
```

## Команды
- `/promo КОД` — активировать код
- `t.me/<бот>?start=chk_КОД` — чек-ссылка
- `/newpromo percent|fixed|days ЗНАЧЕНИЕ АКТИВАЦИЙ ЧАСОВ` — админ, пример: `/newpromo percent 30 50 48h`
- `/promostats КОД` — админ, статистика

Callback-кнопки для общего меню: `my_checks` (🎁 Мои чеки), `buy_pro` (⭐ Купить Pro).
