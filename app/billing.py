"""Подписка на Школу Мудрых Сов через Platega: 990 ₽ за 30 дней.

1. В игре закончились бесплатные игры (или подписка) → «Оформить подписку»
   открывает чат с ботом (/start buy) → start_checkout создаёт платёж Platega.
2. Оплату замечает фоновая poll_loop (раз в 10 с) или кнопка «Я оплатил(а)».
3. CONFIRMED → check_payment РОВНО ОДИН РАЗ (db.claim_payment_credit) продлевает
   подписку на 30 дней (к оставшемуся сроку) и присылает кнопку игры с пропуском.
4. reminder_loop напоминает за 3 дня, за 1 день и в день окончания — с кнопкой
   «Продлить». Автосписания нет: Platega не даёт сохранять карту (только разовые
   платежи), поэтому продление — в один нажим по напоминанию.

Платёж, где сумма в Platega не совпала с ценой, не засчитывается — админам
приходит предупреждение.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from datetime import datetime
from enum import Enum

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from app import db, platega
from app.config import MSK, settings

logger = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS = 10
PENDING_MAX_AGE_MINUTES = 30
SUBS: dict[int, datetime] = {}  # до какого момента оплачено (загружается при старте)


class CheckResult(Enum):
    CREDITED = "credited"
    ALREADY = "already"
    WAITING = "waiting"
    CANCELED = "canceled"
    MISMATCH = "mismatch"
    CHARGEBACK = "chargeback"
    ERROR = "error"


async def load_subs() -> None:
    SUBS.clear()
    SUBS.update(await db.subscriptions())


def until(user_id: int) -> datetime | None:
    return SUBS.get(user_id)


def is_paid(user_id: int) -> bool:
    end = SUBS.get(user_id)
    return user_id in settings.admin_ids or (end is not None and end > db.now())


def fmt_date(d: datetime) -> str:
    return d.astimezone(MSK).strftime("%d.%m.%Y")


def renew_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=f"💳 Продлить на месяц — {settings.price_rub} ₽", callback_data="buy")]])


async def _notify_admins(bot: Bot, text: str) -> None:
    for admin_id in settings.admin_ids:
        try:
            await bot.send_message(admin_id, text)
        except Exception:
            logger.warning("Не удалось написать админу %s", admin_id)


async def start_checkout(bot: Bot, chat_id: int, user_id: int, username: str | None) -> str | None:
    """Создаёт платёж и присылает ссылку. Возвращает текст ошибки или None."""
    if not platega.is_configured():
        return "Оплата пока не подключена — загляните чуть позже или напишите в «🆘 Помощь»."
    order_id = uuid.uuid4().hex
    try:
        created = await platega.create_payment(
            amount_rub=settings.price_rub, description="Совёнок Тим — подписка на месяц",
            order_id=order_id, user_id=user_id, username=username,
            return_url=f"https://t.me/{settings.bot_username}")
    except platega.PlategaError:
        logger.exception("Не удалось создать платёж Platega (пользователь %s)", user_id)
        return "Не получилось создать счёт. Попробуйте ещё раз через минуту 🙏"
    await db.create_payment_row(order_id, user_id, settings.price_rub, created.transaction_id)
    end = until(user_id)
    extra = (f"\n\nСейчас подписка действует до {fmt_date(end)} — месяц прибавится к этому сроку."
             if end and end > db.now() else "")
    minutes = max(1, created.expires_in_seconds // 60)
    await bot.send_message(
        chat_id,
        f"🎓 <b>Школа Мудрых Сов — {settings.price_rub} ₽ в месяц</b>\n\n"
        "Все 8 островов, все задания и уровни, звания, медали, раскраски и именной диплом. "
        f"Без автосписаний: за 3 дня до конца месяца бот напомнит и предложит продлить.{extra}\n\n"
        f"Нажмите «Оплатить» — откроется защищённая страница оплаты (карта или СБП). Ссылка действует "
        f"{minutes} мин. После оплаты доступ откроется сам, обычно в течение минуты.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"💳 Оплатить {settings.price_rub} ₽", url=created.url)],
            [InlineKeyboardButton(text="🔄 Я оплатил(а) — проверить", callback_data=f"paycheck:{order_id}")],
        ]))
    return None


async def check_payment(bot: Bot, order_id: str, game_button: Callable[[int], WebAppInfo | None]) -> CheckResult:
    """Спрашивает Platega о платеже и, если он оплачен, продлевает подписку."""
    row = await db.get_payment(order_id)
    if row is None or not row["transaction_id"]:
        return CheckResult.ERROR
    if row["credited_at"] is not None:
        return CheckResult.ALREADY
    try:
        state = await platega.get_status(row["transaction_id"])
    except platega.PlategaError:
        logger.warning("Platega: не удалось узнать статус платежа %s", order_id)
        return CheckResult.ERROR

    if state.status == platega.CONFIRMED:
        amount_wrong = state.amount is not None and abs(state.amount - row["amount_rub"]) > 0.01
        currency_wrong = bool(state.currency) and state.currency.upper() != "RUB"
        if amount_wrong or currency_wrong:
            if await db.set_payment_status(order_id, "MISMATCH", only_if="PENDING"):
                await _notify_admins(bot, f"⚠️ Платёж {order_id}: сумма не совпала (ожидали {row['amount_rub']} ₽, "
                                          f"в Platega {state.amount} {state.currency}). Доступ НЕ открыт, проверьте.")
            return CheckResult.MISMATCH
        if not await db.claim_payment_credit(order_id):
            return CheckResult.ALREADY
        user_id = row["user_id"]
        await load_subs()
        app = game_button(user_id)
        try:
            await bot.send_message(
                user_id,
                f"🎉 Оплата прошла — Школа Мудрых Сов открыта до {fmt_date(SUBS[user_id])}!\n\n"
                "Нажмите кнопку ниже — совёнок Тим уже ждёт. Все острова, задания, медали и диплом доступны.",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(text="🦉 Играть дальше", web_app=app)]]) if app else None)
        except Exception:
            logger.exception("Подписка по платежу %s продлена, но сообщение не ушло", order_id)
        await _notify_admins(bot, f"💰 Подписка — {row['amount_rub']} ₽ (пользователь {user_id}, "
                                  f"до {fmt_date(SUBS[user_id])})")
        return CheckResult.CREDITED

    if state.status == platega.CANCELED:
        if await db.set_payment_status(order_id, "CANCELED", only_if="PENDING"):
            try:
                await bot.send_message(row["user_id"], "Оплата не прошла или время ссылки истекло. "
                                                       "Можно попробовать снова:", reply_markup=renew_kb())
            except Exception:
                pass
        return CheckResult.CANCELED

    if state.status == platega.CHARGEBACKED:
        if await db.set_payment_status(order_id, "CHARGEBACKED"):
            await load_subs()  # возвращённый платёж больше не продлевает подписку
            await _notify_admins(bot, f"⚠️ Платёж {order_id} ({row['amount_rub']} ₽, пользователь {row['user_id']}) "
                                      "возвращён банком (чарджбэк).")
        return CheckResult.CHARGEBACK
    return CheckResult.WAITING


async def poll_loop(bot: Bot, game_button: Callable[[int], WebAppInfo | None]) -> None:
    """Пока бот жив — раз в 10 секунд проверяет ожидающие платежи."""
    while True:
        try:
            if platega.is_configured():
                await db.expire_old_payments(PENDING_MAX_AGE_MINUTES)
                for row in await db.list_pending_payments(PENDING_MAX_AGE_MINUTES):
                    try:
                        await check_payment(bot, row["order_id"], game_button)
                    except Exception:
                        logger.exception("Ошибка проверки платежа %s", row["order_id"])
        except Exception:
            logger.exception("Ошибка фоновой проверки платежей")
        await asyncio.sleep(POLL_INTERVAL_SECONDS)


async def reminder_loop(bot: Bot) -> None:
    """Раз в час: напоминание о продлении за 3 дня, за 1 день и в день окончания."""
    while True:
        try:
            now = db.now()
            for uid, end in list(SUBS.items()):
                left = (end - now).total_seconds() / 86400
                stamp = end.date().isoformat()  # у каждого срока — свои напоминания
                if 0 < left <= 3:
                    key, text = (f"1d:{stamp}", "Завтра заканчивается подписка на Школу Мудрых Сов 🦉") if left <= 1 \
                        else (f"3d:{stamp}", f"Через {int(left) + 1} дня заканчивается подписка на Школу Мудрых Сов 🦉")
                elif -7 < left <= 0:
                    key, text = f"end:{stamp}", "Подписка на Школу Мудрых Сов закончилась — совёнок Тим скучает 🦉"
                else:
                    continue
                if await db.reminded(uid, key):
                    continue
                try:
                    await bot.send_message(uid, f"{text}\n\nДоступ до {fmt_date(end)}. Продлите на месяц, "
                                                "чтобы не потерять ни дня занятий:", reply_markup=renew_kb())
                except Exception:
                    logger.warning("Не удалось напомнить о продлении пользователю %s", uid)
        except Exception:
            logger.exception("Ошибка напоминаний о подписке")
        await asyncio.sleep(3600)
