"""Запуск: python main.py (то же, что run.py)"""
import asyncio
import logging
import os
from logging.handlers import RotatingFileHandler

from app.config import settings

settings.data_dir.mkdir(parents=True, exist_ok=True)
os.makedirs("logs", exist_ok=True)
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[RotatingFileHandler("logs/bot.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8"),
              logging.StreamHandler()],
)

from app.bot import main  # noqa: E402  (после настройки журнала)

if __name__ == "__main__":
    if not settings.bot_token:
        raise SystemExit("BOT_TOKEN не задан")
    asyncio.run(main())
