"""Тексты юридических документов внутри бота: политика конфиденциальности и
публичная оферта. Берутся из docs/privacy_policy.txt и docs/public_offer.txt —
чтобы поправить документ, достаточно отредактировать файл и перезапустить бота.
Тот же приём, что в «Сказочном конструкторе» (skazka-bot/app/docs.py).

Показывается в Telegram постранично (в одном окне), см. legal.py и main.py.
Строки-пометки «ЧЕРНОВИК…» из начала файла в бот не попадают.
"""
from __future__ import annotations

import re
from functools import lru_cache
from html import escape as html_escape
from pathlib import Path

DOCS_DIR = Path(__file__).resolve().parent.parent / "docs"

# вид документа -> (название, файл)
DOCS: dict[str, tuple[str, str]] = {
    "privacy": ("Политика конфиденциальности", "privacy_policy.txt"),
    "offer": ("Публичная оферта", "public_offer.txt"),
}

_PAGE_LIMIT = 3300
_HEADING = re.compile(r"^\d+\.\s[^.]{3,90}$")  # «1. Кто мы и как с нами связаться»


def _split_long(paragraph: str, limit: int) -> list[str]:
    """Абзац длиннее лимита режем по строкам, а строку — по предложениям."""
    parts: list[str] = []
    current = ""
    for line in paragraph.split("\n"):
        pieces = [line] if len(line) <= limit else re.split(r"(?<=[.!?…])\s+", line)
        for piece in pieces:
            while len(piece) > limit:
                if current:
                    parts.append(current)
                    current = ""
                parts.append(piece[:limit])
                piece = piece[limit:]
            if current and len(current) + 1 + len(piece) > limit:
                parts.append(current)
                current = piece
            else:
                current = f"{current}\n{piece}" if current else piece
    if current:
        parts.append(current)
    return parts


@lru_cache(maxsize=None)
def _load(kind: str) -> tuple[str, str]:
    title, filename = DOCS[kind]
    raw = (DOCS_DIR / filename).read_text(encoding="utf-8").replace("\r\n", "\n")
    lines = raw.split("\n")
    body_lines = [
        line for line in lines[1:]            # первая строка — заголовок документа
        if not line.startswith("ЧЕРНОВИК")    # пометка для публикации — не для пользователей
    ]
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(body_lines)).strip()
    return lines[0].strip() or title, body


def title_of(kind: str) -> str:
    return DOCS[kind][0]


@lru_cache(maxsize=None)
def pages(kind: str) -> tuple[str, ...]:
    """Страницы документа в HTML; на первой странице — крупный заголовок."""
    heading, body = _load(kind)
    chunks: list[str] = []
    for paragraph in (p for p in body.split("\n\n") if p.strip()):
        chunks.extend(_split_long(paragraph, _PAGE_LIMIT) if len(paragraph) > _PAGE_LIMIT else [paragraph])

    def render(paragraph: str) -> str:
        if _HEADING.match(paragraph.strip()):
            return f"<b>{html_escape(paragraph.strip())}</b>"
        return html_escape(paragraph)

    result: list[str] = []
    current = ""
    for chunk in chunks:
        rendered = render(chunk)
        if current and len(current) + 2 + len(rendered) > _PAGE_LIMIT:
            result.append(current)
            current = rendered
        else:
            current = f"{current}\n\n{rendered}" if current else rendered
    if current:
        result.append(current)
    if not result:
        result = [""]
    result[0] = f"<b>{html_escape(heading)}</b>\n\n{result[0]}"
    return tuple(result)
