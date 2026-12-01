"""Именной диплом выпускника Школы Мудрых Сов: картинка PNG и PDF для печати (A4)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app.config import BASE_DIR, MSK, settings

FONTS = BASE_DIR / "assets" / "fonts"
IMG = BASE_DIR / "assets" / "img"
OUT = settings.db_path.parent / "diplomas"
W, H = 2480, 3508  # A4, 300 dpi
VIOLET, INK, SOFT, GOLD = (106, 75, 232), (46, 42, 74), (111, 107, 140), (232, 154, 30)
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа",
          "сентября", "октября", "ноября", "декабря"]


_FILES = {"PTSerif-Bold.ttf": "LiberationSerif-Bold.ttf", "PTSerif-Italic.ttf": "LiberationSerif-Italic.ttf",
          "PTSerif-Regular.ttf": "LiberationSerif-Regular.ttf"}


def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / _FILES.get(name, name)), size)


def _center(d: ImageDraw.ImageDraw, y: int, text: str, font, fill) -> int:
    box = d.textbbox((0, 0), text, font=font)
    d.text(((W - (box[2] - box[0])) / 2 - box[0], y), text, font=font, fill=fill)
    return y + (box[3] - box[1])


def _fit(d, text, name, size, max_w):
    while size > 40:
        f = _font(name, size)
        if d.textbbox((0, 0), text, font=f)[2] <= max_w:
            return f
        size -= 8
    return _font(name, size)


def _round_paste(canvas: Image.Image, key: str, cx: int, cy: int, side: int) -> None:
    im = Image.open(IMG / f"{key}.png").convert("RGB").resize((side, side), Image.LANCZOS)
    mask = Image.new("L", (side, side), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, side - 1, side - 1), fill=255)
    canvas.paste(im, (cx - side // 2, cy - side // 2), mask)


def make(user_id: int, name: str, stars: int, medals: int, topics: list[str]) -> tuple[Path, Path]:
    img = Image.new("RGB", (W, H), (255, 253, 246))
    d = ImageDraw.Draw(img)
    # двойная рамка
    for i, (pad, wdt, col) in enumerate([(70, 22, VIOLET), (130, 8, GOLD)]):
        d.rounded_rectangle((pad, pad, W - pad, H - pad), radius=90 - i * 30, outline=col, width=wdt)
    y = 300
    y = _center(d, y, "ДИПЛОМ", _font("PTSerif-Bold.ttf", 260), VIOLET) + 60
    y = _center(d, y, "выпускника Школы Мудрых Сов", _font("PTSerif-Italic.ttf", 110), SOFT) + 120
    _round_paste(img, "01_mascot/22_trophy", W // 2, y + 380, 760)
    y += 820
    y = _center(d, y, "вручается", _font("PTSerif-Italic.ttf", 100), SOFT) + 60
    nm = name.strip() or "моему другу"
    y = _center(d, y, nm, _fit(d, nm, "PTSerif-Bold.ttf", 240, W - 500), INK) + 110
    y = _center(d, y, "за то, что пролетел(а) все 8 островов", _font("PTSerif-Regular.ttf", 90), INK) + 30
    y = _center(d, y, "и готов(а) к школе!", _font("PTSerif-Bold.ttf", 120), VIOLET) + 110
    y = _center(d, y, f"Собрано звёзд: {stars}  ·  Наград: {medals}", _font("PTSerif-Regular.ttf", 80), SOFT) + 50
    if topics:
        f = _font("PTSerif-Italic.ttf", 64)
        line, lines = "", []
        for t in ["Освоено: " + topics[0]] + topics[1:]:
            cand = (line + ", " + t) if line else t
            if d.textbbox((0, 0), cand, font=f)[2] > W - 600:
                lines.append(line + ",")
                line = t
            else:
                line = cand
        lines.append(line)
        for ln in lines[:4]:
            y = _center(d, y, ln, f, SOFT) + 22
    now = datetime.now(MSK)
    _center(d, H - 420, f"{now.day} {MONTHS[now.month - 1]} {now.year} г.", _font("PTSerif-Regular.ttf", 80), INK)
    _center(d, H - 300, "Совёнок Тим", _font("PTSerif-Bold.ttf", 90), VIOLET)
    OUT.mkdir(parents=True, exist_ok=True)
    png, pdf = OUT / f"{user_id}.png", OUT / f"{user_id}.pdf"
    img.save(pdf, "PDF", resolution=300)
    img.resize((W // 2, H // 2), Image.LANCZOS).save(png, optimize=True)
    return png, pdf
