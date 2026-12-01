"""Карточки-картинки для заданий и сообщений совёнка (Pillow).

Ребёнок ещё не читает, поэтому к вопросу приходит картинка: главный предмет,
а под ним — картинки вариантов в том же порядке, что и кнопки. Для счёта
рисуются кучки предметов, для «что дальше?» — ряд, для памяти — что запомнить.

Картинки из assets/img с прозрачным фоном кладутся на белые «плашки» поверх
кремового фона — в стиле приложения. Если какой-то картинки ещё нет на
диске (наборы 12–14 не сгенерированы), карточка рисуется без неё; если не
осталось ничего — возвращается None и бот шлёт задание текстом.
Готовые карточки кэшируются в data/cards.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from app.config import BASE_DIR, settings

IMG_DIR = BASE_DIR / "assets" / "img"
CACHE_DIR = settings.db_path.parent / "cards"
W, H = 1080, 720
BG = (241, 246, 234)
# Плитка — ровно цвет фона картинок (design/slice_grid.py: TILE_BG), края сливаются.
TILE = (254, 247, 232)
SHADOW = (29, 39, 66, 40)
ORANGE = (255, 122, 61)


def asset(key: str | None) -> Path | None:
    if not key:
        return None
    p = IMG_DIR / f"{key}.png"
    return p if p.exists() else None


def _open(key: str) -> Image.Image:
    return Image.open(IMG_DIR / f"{key}.png").convert("RGBA")


def _tile(canvas: Image.Image, box: tuple[int, int, int, int], key: str | None, radius: int = 40) -> None:
    x0, y0, x1, y1 = box
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((x0, y0 + 10, x1, y1 + 10), radius, fill=SHADOW)
    canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(12)))
    ImageDraw.Draw(canvas).rounded_rectangle(box, radius, fill=TILE)
    if key:
        side = int(min(x1 - x0, y1 - y0) * 0.96)
        im = _open(key).resize((side, side), Image.LANCZOS)
        # картинка непрозрачная — скругляем её углы так же, как у плитки
        mask = Image.new("L", im.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, side - 1, side - 1), max(1, radius - (x1 - x0 - side) // 2), fill=255)
        im.putalpha(mask)
        canvas.alpha_composite(im, (x0 + (x1 - x0 - side) // 2, y0 + (y1 - y0 - side) // 2))


def _row(canvas: Image.Image, keys: list[str], top: int, bottom: int, max_side: int, gap: int = 28) -> None:
    n = len(keys)
    side = min(max_side, bottom - top, (W - 80 - gap * (n - 1)) // n)
    x = (W - (side * n + gap * (n - 1))) // 2
    y = top + (bottom - top - side) // 2
    for key in keys:
        _tile(canvas, (x, y, x + side, y + side), key, radius=max(18, side // 7))
        x += side + gap


def _plus(canvas: Image.Image, cx: int, cy: int, size: int = 56) -> None:
    d = ImageDraw.Draw(canvas)
    t = size // 4
    d.rounded_rectangle((cx - size // 2, cy - t // 2, cx + size // 2, cy + t // 2), t // 2, fill=ORANGE)
    d.rounded_rectangle((cx - t // 2, cy - size // 2, cx + t // 2, cy + size // 2), t // 2, fill=ORANGE)


def _groups(canvas: Image.Image, groups: list[list], op: str, top: int, bottom: int) -> None:
    """Кучки предметов: каждая — плашка с сеткой одинаковых картинок."""
    n = len(groups)
    gap = 90 if op else 40
    box_w = (W - 80 - gap * (n - 1)) // n
    box_h = bottom - top
    x = 40

    def layout(count: int) -> tuple[int, int]:
        cols = min(count, 4)
        return cols, -(-count // cols)

    # Один размер предмета на все кучки — иначе «2» кажется больше «3».
    cell = min(min((box_w - 40) // c, (box_h - 40) // r, 220) for c, r in (layout(g[1]) for g in groups))
    for i, (key, count) in enumerate(groups):
        cols, rows = layout(count)
        ImageDraw.Draw(canvas).rounded_rectangle((x, top, x + box_w, bottom), 40, fill=TILE)
        im = _open(key).resize((int(cell * 0.92), int(cell * 0.92)), Image.LANCZOS)
        gx = x + (box_w - cell * cols) // 2
        gy = top + (box_h - cell * rows) // 2
        for j in range(count):
            r, c = divmod(j, cols)
            canvas.alpha_composite(im, (gx + c * cell, gy + r * cell))
        if op == "+" and i < n - 1:
            _plus(canvas, x + box_w + gap // 2, (top + bottom) // 2)
        x += box_w + gap


def _render(spec: dict) -> Image.Image | None:
    main, opts = spec.get("main"), spec.get("options") or []
    seq, groups = spec.get("sequence") or [], spec.get("groups") or []
    if not (main or opts or seq or groups):
        return None
    canvas = Image.new("RGBA", (W, H), BG + (255,))
    top_part = bool(main or seq or groups)
    split = 400 if (top_part and opts) else H - 50
    if seq:
        _row(canvas, seq, 50, split - 20, 240, gap=20)
    elif groups:
        _groups(canvas, groups, spec.get("op", ""), 50, split - 20)
    elif main:
        side = split - 80 if opts else 560
        x = (W - side) // 2
        y = 50 if opts else (H - side) // 2
        _tile(canvas, (x, y, x + side, y + side), main, radius=56)
    if opts:
        _row(canvas, opts, split if top_part else 60, H - 50, 300 if not top_part else 260)
    return canvas.convert("RGB")


def _cached(spec: dict) -> Path | None:
    # В ключ входит и время изменения картинок: перерезали картинку — карточка
    # нарисуется заново, а не возьмётся старая из кэша.
    refs = [spec.get("main")] + list(spec.get("options") or []) + list(spec.get("sequence") or [])
    refs += [g[0] for g in spec.get("groups") or []]
    stamps = {r: int(asset(r).stat().st_mtime) for r in refs if r and asset(r)}
    key = hashlib.sha1(json.dumps([spec, stamps], sort_keys=True).encode()).hexdigest()[:20]
    path = CACHE_DIR / f"{key}.png"
    if path.exists():
        return path
    img = _render(spec)
    if img is None:
        return None
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    img.save(path, optimize=True)
    return path


def task_card(task, options_in_order: list[str]) -> Path | None:
    """Картинка к заданию. options_in_order — варианты в порядке кнопок."""
    spec: dict = {}
    if task.option_images and len(task.option_images) == len(task.options):
        by_option = dict(zip(task.options, task.option_images))
        keys = [by_option[o] for o in options_in_order]
        if all(asset(k_) for k_ in keys):
            spec["options"] = keys
    if task.sequence and all(asset(k_) for k_ in task.sequence):
        spec["sequence"] = list(task.sequence)
    elif task.groups and all(asset(g[0]) for g in task.groups):
        spec["groups"] = [list(g) for g in task.groups]
        spec["op"] = task.groups_op
    elif asset(task.image):
        spec["main"] = task.image
    elif not spec.get("options"):
        spec["main"] = "01_mascot/03_thinking" if asset("01_mascot/03_thinking") else None
    return _cached(spec)


def row_card(keys: list[str]) -> Path | None:
    """Ряд картинок (задания на память)."""
    if not keys or not all(asset(k_) for k_ in keys):
        return None
    return _cached({"sequence": list(keys)})


def picture(key: str) -> Path | None:
    """Одна картинка на кремовом фоне — совёнок, остров."""
    return _cached({"main": key}) if asset(key) else None
