"""🎯 Охотник: слежка за поисковой выдачей (пока Авито, best-effort) — новые объявления и падение цены."""
import asyncio
import html
import logging
import random
from urllib.parse import parse_qs, urlparse

import aiohttp
from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from bs4 import BeautifulSoup

from config import HUNTER_PROXY, lim
from db import is_pro
from ui import b, kb, show

log = logging.getLogger(__name__)
router = Router()
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")


class Hunt(StatesGroup):
    url = State()
    price = State()


class FetchError(Exception): ...


# ---------- парсинг ----------
async def fetch_html(s: aiohttp.ClientSession, url: str) -> str:
    try:
        async with s.get(url, proxy=HUNTER_PROXY, timeout=aiohttp.ClientTimeout(total=25),
                         headers={"User-Agent": UA, "Accept-Language": "ru-RU,ru;q=0.9"}) as r:
            if r.status != 200:
                raise FetchError(f"HTTP {r.status}")
            text = await r.text()
    except aiohttp.ClientError as e:
        raise FetchError(str(e)[:80])
    low = text.lower()
    if "captcha" in low or "доступ ограничен" in low:
        raise FetchError("капча / блокировка по IP (нужен прокси HUNTER_PROXY)")
    return text


def parse_avito(page: str) -> list[dict]:
    soup = BeautifulSoup(page, "html.parser")
    items = []
    for el in soup.select('[data-marker="item"]'):
        iid = el.get("data-item-id") or el.get("id")
        a = el.select_one('a[data-marker="item-title"]') or el.select_one("a[href]")
        if not iid or not a or not a.get("href"):
            continue
        href = a["href"]
        pm = el.select_one('meta[itemprop="price"]')
        try:
            price = int(float(pm["content"])) if pm and pm.get("content") else 0
        except ValueError:
            price = 0
        items.append({"id": str(iid), "title": (a.get("title") or a.get_text(" ", strip=True))[:120],
                      "price": price, "url": href if href.startswith("http") else "https://www.avito.ru" + href})
    return items


async def fetch_items(s, url: str) -> list[dict]:
    host = (urlparse(url).hostname or "").lower()
    if not (host == "avito.ru" or host.endswith(".avito.ru")):
        raise FetchError("пока поддерживается только avito.ru")
    items = parse_avito(await fetch_html(s, url))
    if not items:
        raise FetchError("объявления не найдены (изменилась вёрстка или пустая выдача)")
    return items


def make_title(url: str) -> str:
    u = urlparse(url)
    q = parse_qs(u.query).get("q", [""])[0]
    return (q or u.path.strip("/").split("/")[-1] or u.hostname or "Поиск")[:50]


def rub(n: int) -> str:
    return f"{n:,}".replace(",", " ") + " ₽" if n else "цена не указана"


# ---------- UI ----------
@router.callback_query(F.data == "hunter")
async def hunter(cb: CallbackQuery, db, state: FSMContext):
    await state.clear()
    pro = await is_pro(db, cb.from_user.id)
    rows = await db.fetch("SELECT * FROM hunts WHERE user_id=$1 ORDER BY id", cb.from_user.id)
    text = (f"🎯 <b>Охотник</b> ({len(rows)}/{lim('hunts', pro)})\n"
            f"Слежу за поиском Авито: новые объявления и падение цен. "
            f"Проверка раз в {10 if pro else 30} мин.\n")
    btns = []
    for r in rows:
        mark = "▶️" if r["active"] else "⏸"
        warn = " ⚠️" if r["last_error"] else ""
        cap = f" · до {rub(r['max_price'])}" if r["max_price"] else ""
        text += f"\n{mark} {html.escape(r['title'])}{cap}{warn}"
        btns.append([b(f"{mark} {r['title'][:22]}", f"hu_t:{r['id']}"), b("🗑", f"hu_del:{r['id']}")])
    btns.append([b("➕ Добавить поиск", "hu_add")])
    btns.append([b("⬅️ Меню", "menu")])
    await show(cb, text, kb(*btns))
    await cb.answer()


@router.callback_query(F.data == "hu_add")
async def hu_add(cb: CallbackQuery, state: FSMContext):
    await state.set_state(Hunt.url)
    await cb.message.answer("Настрой поиск и фильтры на avito.ru, потом скопируй ссылку из адресной строки "
                            "и пришли сюда.\n\n/cancel — отмена")
    await cb.answer()


@router.message(Hunt.url, F.text)
async def hu_url(m: Message, state: FSMContext):
    url = m.text.strip()
    if not url.startswith("http"):
        return await m.answer("Нужна ссылка, начинающаяся с https://")
    await state.update_data(url=url)
    await state.set_state(Hunt.price)
    await m.answer("Максимальная цена в ₽ для уведомлений? Пришли число или 0 — без лимита.")


@router.message(Hunt.price, F.text)
async def hu_price(m: Message, db, state: FSMContext):
    try:
        price = max(0, int(m.text.replace(" ", "")))
    except ValueError:
        return await m.answer("Пришли число, например 50000, или 0.")
    url = (await state.get_data())["url"]
    uid = m.from_user.id
    pro = await is_pro(db, uid)
    if await db.fetchval("SELECT count(*) FROM hunts WHERE user_id=$1", uid) >= lim("hunts", pro):
        await state.clear()
        return await m.answer(f"Лимит {lim('hunts', pro)} поисков. Pro даёт до {lim('hunts', True)} 👉 /menu")
    wait = await m.answer("🔎 Проверяю ссылку…")
    try:
        async with aiohttp.ClientSession() as s:
            items = await fetch_items(s, url)
    except FetchError as e:
        await state.clear()
        return await wait.edit_text(f"❌ Не получилось: {html.escape(str(e))}")
    hid = await db.fetchval(
        """INSERT INTO hunts(user_id, url, title, max_price, last_checked) VALUES($1,$2,$3,$4,now())
           RETURNING id""", uid, url, make_title(url), price)
    await db.executemany("INSERT INTO hunt_seen(hunt_id,item_id,price) VALUES($1,$2,$3) ON CONFLICT DO NOTHING",
                         [(hid, it["id"], it["price"]) for it in items])  # старые не спамим
    await state.clear()
    await wait.edit_text(f"✅ Поиск добавлен. Сейчас в выдаче {len(items)} объявлений — "
                         f"пришлю только новые и подешевевшие.", reply_markup=kb([b("🎯 К списку", "hunter")]))


@router.callback_query(F.data.startswith("hu_t:"))
async def hu_toggle(cb: CallbackQuery, db, state: FSMContext):
    await db.execute("UPDATE hunts SET active = NOT active WHERE id=$1 AND user_id=$2",
                     int(cb.data.split(":")[1]), cb.from_user.id)
    await hunter(cb, db, state)


@router.callback_query(F.data.startswith("hu_del:"))
async def hu_del(cb: CallbackQuery, db, state: FSMContext):
    await db.execute("DELETE FROM hunts WHERE id=$1 AND user_id=$2", int(cb.data.split(":")[1]), cb.from_user.id)
    await hunter(cb, db, state)


# ---------- воркер ----------
async def check_hunt(bot: Bot, db, s, h):
    items = await fetch_items(s, h["url"])
    seen = {r["item_id"]: r["price"] for r in
            await db.fetch("SELECT item_id, price FROM hunt_seen WHERE hunt_id=$1", h["id"])}
    notes = []
    for it in items:
        old = seen.get(it["id"])
        kind = None
        if old is None:
            kind = "new"
        elif it["price"] and old and it["price"] < old:
            kind = "drop"
        if kind is None:
            continue
        await db.execute(
            """INSERT INTO hunt_seen(hunt_id,item_id,price) VALUES($1,$2,$3)
               ON CONFLICT (hunt_id,item_id) DO UPDATE SET price=EXCLUDED.price""", h["id"], it["id"], it["price"])
        if h["max_price"] and it["price"] and it["price"] > h["max_price"]:
            continue
        notes.append((kind, it, old))
    for kind, it, old in notes[:5]:
        head = "🆕 Новое" if kind == "new" else f"📉 Подешевело (было {rub(old)})"
        await bot.send_message(
            h["user_id"], f"🎯 {html.escape(h['title'])}\n{head}\n<b>{html.escape(it['title'])}</b>\n"
                          f"{rub(it['price'])}\n{it['url']}")
    if len(notes) > 5:
        await bot.send_message(h["user_id"], f"…и ещё {len(notes) - 5} по поиску «{html.escape(h['title'])}»")


async def cycle(bot: Bot, db, s):
    due = await db.fetch(
        """SELECT h.* FROM hunts h JOIN users u ON u.id=h.user_id
           WHERE h.active AND NOT u.banned AND (h.last_checked IS NULL OR h.last_checked <
             now() - make_interval(mins => CASE WHEN u.pro_until > now() THEN 10 ELSE 30 END))
           ORDER BY h.last_checked NULLS FIRST LIMIT 20""")
    for h in due:
        err = None
        try:
            await check_hunt(bot, db, s, h)
        except FetchError as e:
            err = str(e)[:200]
        except Exception:
            log.exception("hunt %s failed", h["id"])
            err = "внутренняя ошибка"
        await db.execute("UPDATE hunts SET last_checked=now(), last_error=$2 WHERE id=$1", h["id"], err)
        await asyncio.sleep(random.uniform(3, 7))


async def worker(bot: Bot, db):
    async with aiohttp.ClientSession() as s:
        while True:
            try:
                await cycle(bot, db, s)
            except Exception:
                log.exception("hunter cycle failed")
            await asyncio.sleep(60)
