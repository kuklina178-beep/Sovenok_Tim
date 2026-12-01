"""Настройки проекта: всё берётся из .env, ничего не захардкожено."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

# Москва без перехода на летнее время — фиксированного смещения достаточно,
# и не нужен пакет tzdata на Windows.
MSK = timezone(timedelta(hours=3))


def _admin_ids() -> tuple[int, ...]:
    raw = os.getenv("ADMIN_IDS", "")
    # берём только числа: «Id: 123456», «@userinfobot 123456», «123456, 789» — всё сойдёт
    return tuple(int(x) for x in re.findall(r"-?\d+", raw))


@dataclass(frozen=True)
class Settings:
    bot_token: str = os.getenv("BOT_TOKEN", "")
    admin_ids: tuple[int, ...] = field(default_factory=_admin_ids)
    support_contact: str = os.getenv("SUPPORT_CONTACT", "")
    # Сколько заданий в одной игре и сколько игр в день. Лимит — забота о
    # ребёнке (10–15 минут в день), а не про деньги: админов он не касается.
    tasks_per_session: int = int(os.getenv("TASKS_PER_SESSION", "8"))
    sessions_per_day: int = int(os.getenv("SESSIONS_PER_DAY", "3"))
    # Yandex SpeechKit (API v3) — озвучка вопросов: дошкольник ещё не читает.
    # Без ключа бот работает текстом, кнопка «голос» просто не появится.
    yandex_api_key: str = os.getenv("YANDEX_API_KEY", "")
    tts_voice: str = os.getenv("TTS_VOICE", "jane")
    tts_role: str = os.getenv("TTS_ROLE", "good")
    tts_speed: float = float(os.getenv("TTS_SPEED", "0.9"))
    # Еженедельный отчёт родителю: день недели (0 — понедельник, 6 — воскресенье)
    # и час по Москве.
    report_weekday: int = int(os.getenv("REPORT_WEEKDAY", "6"))
    report_hour: int = int(os.getenv("REPORT_HOUR", "19"))
    # Версия согласия: поменяли текст — все увидят экран согласия заново.
    terms_version: str = os.getenv("TERMS_VERSION", "2026-10-12")
    privacy_url: str = os.getenv("PRIVACY_URL", "").strip()
    # Адрес мини-приложения (GitHub Pages). Пусто — кнопки «Открыть игру» нет.
    miniapp_url: str = (os.getenv("MINIAPP_URL") or "https://kuklina178-beep.github.io/ryzhik-academy/sovenok/").strip()
    bot_username: str = os.getenv("BOT_USERNAME", "SovenokTim_bot")
    # Оплата доступа к школе через Platega (ключи — только в .env на сервере).
    platega_merchant_id: str = os.getenv("PLATEGA_MERCHANT_ID", "").strip()
    platega_secret: str = os.getenv("PLATEGA_SECRET", "").strip()
    platega_base_url: str = os.getenv("PLATEGA_BASE_URL", "https://app.platega.io").rstrip("/")
    price_rub: int = int(os.getenv("PRICE_RUB", "990"))
    # Бесплатно — одна игра (8 заданий); считаем по заданиям (число уходит в сборку игры).
    free_tasks: int = int(os.getenv("FREE_TASKS", "8"))
    # Ключ подписи «пропуска» в игру: создаётся на сервере сам, наружу не уходит.
    # На BotHost переживает перезапуски только папка DATA_DIR — всё хранится там.
    data_dir: Path = Path(os.getenv("DATA_DIR") or (BASE_DIR / "data"))
    # Закрытый ключ пропуска (PEM) — в переменной ACCESS_PRIVATE_KEY или в файле data/access_key.pem.
    access_private_key: str = os.getenv("ACCESS_PRIVATE_KEY", "")
    access_key_path: Path = Path(os.getenv("DATA_DIR") or (BASE_DIR / "data")) / "access_key.pem"
    tasks_path: Path = BASE_DIR / "tasks.json"
    db_path: Path = Path(os.getenv("DATA_DIR") or (BASE_DIR / "data")) / "bot.db"
    audio_dir: Path = Path(os.getenv("DATA_DIR") or (BASE_DIR / "data")) / "audio"


settings = Settings()
