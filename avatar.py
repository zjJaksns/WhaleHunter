"""Рендер аватарок с ником и NFT-карточек (Pillow). Картинки НЕ отправляются в блокчейн — это просто изображения."""
import io
import os
import random

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

BASE = os.path.dirname(os.path.abspath(__file__))
FONT_PATHS = [
    os.path.join(BASE, "DejaVuSans-Bold.ttf"),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
]

BACKDROPS = {  # название: (центр, край)
    "Midnight Blue": ((52, 92, 190), (8, 16, 52)),
    "Emerald": ((30, 150, 112), (4, 40, 34)),
    "Crimson": ((200, 50, 70), (52, 6, 18)),
    "Violet": ((136, 72, 210), (28, 10, 60)),
    "Amber": ((232, 156, 40), (70, 34, 4)),
    "Ocean": ((36, 160, 200), (6, 36, 62)),
    "Rose": ((226, 96, 150), (64, 12, 40)),
    "Graphite": ((96, 104, 120), (16, 18, 26)),
}
SYMBOLS = ["Star", "Diamond", "Circle", "Triangle"]
RARITIES = [("Common", 58, "#9aa4b2"), ("Uncommon", 25, "#4cc38a"), ("Rare", 11, "#4c9aff"),
            ("Epic", 5, "#b266ff"), ("Legendary", 1, "#ffb020")]


def font(size: int):
    for p in FONT_PATHS:
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def clean_nick(s: str, limit: int = 24) -> str:
    out = "".join(ch for ch in s.strip() if ch.isprintable() and ord(ch) < 0x2190)
    return out[:limit].strip()


def _fit(draw, text, max_w, size, min_size=28, stroke=0):
    while size > min_size:
        f = font(size)
        box = draw.textbbox((0, 0), text, font=f, stroke_width=stroke)
        if box[2] - box[0] <= max_w:
            return f
        size -= 4
    return font(min_size)


def _load(raw: bytes, size) -> Image.Image:
    return ImageOps.fit(Image.open(io.BytesIO(raw)).convert("RGB"), size, Image.LANCZOS)


def _jpeg(im: Image.Image) -> bytes:
    out = io.BytesIO()
    im.convert("RGB").save(out, "JPEG", quality=93)
    return out.getvalue()


# ---------- аватарка с ником ----------
def make_avatar(raw: bytes, nick: str | None) -> bytes:
    W = 1024
    im = _load(raw, (W, W))
    if nick:
        mask = Image.new("L", (W, W), 0)
        md = ImageDraw.Draw(mask)
        for y in range(560, W):
            md.line([(0, y), (W, y)], fill=int(215 * ((y - 560) / (W - 560)) ** 1.3))
        im = Image.composite(Image.new("RGB", (W, W), (0, 0, 0)), im, mask)
        d = ImageDraw.Draw(im)
        f = _fit(d, nick, int(W * 0.68), 120, stroke=4)
        box = d.textbbox((0, 0), nick, font=f, stroke_width=4)
        tw, th = box[2] - box[0], box[3] - box[1]
        d.text(((W - tw) / 2 - box[0], 820 - box[1]), nick, font=f, fill="white",
               stroke_width=4, stroke_fill=(0, 0, 0))
        d.rounded_rectangle([(W - tw) / 2, 820 + th + 28, (W + tw) / 2, 820 + th + 36], 4, fill=(255, 255, 255))
    return _jpeg(im)


# ---------- NFT-карточка ----------
def _pill(d, xy, text, f, fill, color="white"):
    box = d.textbbox((0, 0), text, font=f)
    w, h = box[2] - box[0] + 44, box[3] - box[1] + 26
    x, y = xy
    d.rounded_rectangle([x, y, x + w, y + h], h // 2, fill=fill)
    d.text((x + 22 - box[0], y + 13 - box[1]), text, font=f, fill=color)
    return w, h


def _symbol(d, kind, cx, cy, r, fill):
    if kind == "Star":
        import math
        pts = []
        for i in range(10):
            ang = -math.pi / 2 + i * math.pi / 5
            rr = r if i % 2 == 0 else r * 0.45
            pts.append((cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
        d.polygon(pts, fill=fill)
    elif kind == "Diamond":
        d.polygon([(cx, cy - r), (cx + r * .75, cy), (cx, cy + r), (cx - r * .75, cy)], fill=fill)
    elif kind == "Triangle":
        d.polygon([(cx, cy - r), (cx + r, cy + r * .8), (cx - r, cy + r * .8)], fill=fill)
    else:
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill)


def pick_traits(rng=random):
    rar = rng.choices(RARITIES, weights=[r[1] for r in RARITIES])[0]
    permille = {"Common": rng.uniform(20, 60), "Uncommon": rng.uniform(8, 20), "Rare": rng.uniform(3, 8),
                "Epic": rng.uniform(1, 3), "Legendary": rng.uniform(0.1, 1)}[rar[0]]
    return {"backdrop": rng.choice(list(BACKDROPS)), "symbol": rng.choice(SYMBOLS), "rarity": rar[0],
            "rarity_color": rar[2], "permille": round(permille, 1), "number": rng.randint(1, 9999)}


def make_card(raw: bytes, nick: str | None, t: dict) -> bytes:
    W, H = 1080, 1350
    inner, outer = BACKDROPS[t["backdrop"]]
    grad = Image.radial_gradient("L").resize((W, H), Image.LANCZOS)
    bg = Image.composite(Image.new("RGB", (W, H), outer), Image.new("RGB", (W, H), inner), grad)
    # узор из символов
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    tint = tuple(min(255, c + 90) for c in inner) + (34,)
    step = 150
    for row, y in enumerate(range(40, H, step)):
        for x in range(-40 + (step // 2 if row % 2 else 0), W, step):
            _symbol(od, t["symbol"], x, y, 26, tint)
    bg = Image.alpha_composite(bg.convert("RGBA"), ov)
    # арт со скруглением, тенью и рамкой
    S, ax, ay = 800, 140, 150
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle([ax, ay + 26, ax + S, ay + S + 26], 70, fill=(0, 0, 0, 150))
    bg = Image.alpha_composite(bg, shadow.filter(ImageFilter.GaussianBlur(28)))
    art = _load(raw, (S, S)).convert("RGBA")
    m = Image.new("L", (S, S), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, S - 1, S - 1], 64, fill=255)
    bg.paste(art, (ax, ay), m)
    d = ImageDraw.Draw(bg, "RGBA")
    d.rounded_rectangle([ax - 5, ay - 5, ax + S + 5, ay + S + 5], 70, outline=(255, 255, 255, 120), width=5)
    # плашки сверху
    f_s = font(34)
    _pill(d, (ax, 52), f"#{t['number']:04d}", f_s, (0, 0, 0, 110))
    rar_txt = f"{t['rarity']} · {t['permille']}‰"
    box = d.textbbox((0, 0), rar_txt, font=f_s)
    rw = box[2] - box[0] + 44
    _pill(d, (ax + S - rw, 52), rar_txt, f_s, tuple(int(t["rarity_color"][i:i + 2], 16) for i in (1, 3, 5)) + (230,),
          color="white")
    # ник и характеристики
    y = ay + S + 70
    if nick:
        f = _fit(d, nick, 860, 104, stroke=3)
        b = d.textbbox((0, 0), nick, font=f, stroke_width=3)
        d.text(((W - (b[2] - b[0])) / 2 - b[0], y - b[1]), nick, font=f, fill="white", stroke_width=3,
               stroke_fill=(0, 0, 0, 120))
        y += (b[3] - b[1]) + 40
    f_t = font(32)
    chips = [f"Backdrop  {t['backdrop']}", f"Symbol  {t['symbol']}"]
    widths = [d.textbbox((0, 0), c, font=f_t)[2] + 44 for c in chips]
    x = (W - sum(widths) - 24) / 2
    for c, w in zip(chips, widths):
        _pill(d, (x, y), c, f_t, (0, 0, 0, 100))
        x += w + 24
    f_f = font(26)
    foot = "AI COLLECTIBLE · WHALEHUNTER"
    fb = d.textbbox((0, 0), foot, font=f_f)
    d.text(((W - (fb[2] - fb[0])) / 2, H - 70), foot, font=f_f, fill=(255, 255, 255, 120))
    return _jpeg(bg)
