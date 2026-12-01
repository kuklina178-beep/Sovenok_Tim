"""Клиент платёжного сервиса Platega (https://docs.platega.io/).

Схема для бота: создаём транзакцию (POST /v2/transaction/process) и получаем
ссылку на страницу оплаты — человек платит там картой или через СБП; потом бот
спрашивает статус (GET /transaction/{id}). Статусы: PENDING (ждёт оплаты),
CONFIRMED (оплачено), CANCELED (отменено/истекло), CHARGEBACKED (возврат
банком). Авторизация — два заголовка X-MerchantId и X-Secret (ключи выдаёт
менеджер Platega и показывает личный кабинет, «Настройки»).

Ключи в журнал не пишутся; ответы сервиса в журнал попадают обрезанными.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

CONFIRMED = "CONFIRMED"
PENDING = "PENDING"
CANCELED = "CANCELED"
CHARGEBACKED = "CHARGEBACKED"


class PlategaError(Exception):
    pass


@dataclass
class CreatedPayment:
    transaction_id: str
    url: str
    expires_in_seconds: int


@dataclass
class PaymentStatus:
    status: str
    amount: float | None
    currency: str | None


def is_configured() -> bool:
    return bool(settings.platega_merchant_id and settings.platega_secret)


def _headers() -> dict[str, str]:
    return {
        "X-MerchantId": settings.platega_merchant_id,
        "X-Secret": settings.platega_secret,
        "Content-Type": "application/json",
    }


def _new_client() -> httpx.AsyncClient:
    # Отдельная функция, чтобы в тестах подставлять поддельный транспорт.
    return httpx.AsyncClient(timeout=20)


def _parse_expires(value: str | None, default: int = 900) -> int:
    """'00:15:00' -> 900 секунд."""
    try:
        h, m, s = (int(float(x)) for x in str(value).split(":"))
        return h * 3600 + m * 60 + s
    except (ValueError, TypeError):
        return default


async def _request(method: str, path: str, **kwargs) -> httpx.Response:
    """Запрос с двумя повторами при сетевых сбоях и ответах 5xx."""
    last: Exception | None = None
    for attempt in range(1, 4):
        try:
            async with _new_client() as client:
                response = await client.request(
                    method, f"{settings.platega_base_url}{path}", headers=_headers(), **kwargs
                )
            if response.status_code >= 500:
                raise PlategaError(f"HTTP {response.status_code}")
            return response
        except (httpx.TransportError, PlategaError) as exc:
            last = exc
            if attempt < 3:
                await asyncio.sleep(attempt)
    raise PlategaError(f"сервис недоступен: {last}")


async def create_payment(
    *, amount_rub: int, description: str, order_id: str, user_id: int,
    username: str | None, return_url: str,
) -> CreatedPayment:
    if not is_configured():
        raise PlategaError("PLATEGA_MERCHANT_ID / PLATEGA_SECRET не заданы в .env")
    body = {
        "paymentDetails": {"amount": amount_rub, "currency": "RUB"},
        "description": description,
        "return": return_url,
        "failedUrl": return_url,
        "payload": order_id,
        "orderId": order_id,
        # Идентификатор плательщика нужен антифроду Platega — без него магазин
        # могут отключить (см. документацию).
        "metadata": {"userId": str(user_id), "userName": f"@{username}" if username else "no_username"},
    }
    response = await _request("POST", "/v2/transaction/process", json=body)
    if response.status_code in (401, 403):
        raise PlategaError("Platega отклонила ключи (проверьте MerchantId и Secret)")
    if response.status_code != 200:
        raise PlategaError(f"Platega вернула HTTP {response.status_code}: {response.text[:200]}")
    try:
        data = response.json()
        transaction_id = str(data["transactionId"])
        url = str(data["url"])
    except (ValueError, KeyError) as exc:
        raise PlategaError(f"неожиданный ответ Platega: {response.text[:200]}") from exc
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise PlategaError(f"ссылка на оплату не https: {url[:80]}")
    logger.info("Platega: создан платёж %s (%s ₽), страница оплаты на %s", transaction_id, amount_rub, parsed.netloc)
    return CreatedPayment(transaction_id, url, _parse_expires(data.get("expiresIn")))


async def get_status(transaction_id: str) -> PaymentStatus:
    response = await _request("GET", f"/transaction/{transaction_id}")
    if response.status_code == 404:
        raise PlategaError("транзакция не найдена")
    if response.status_code != 200:
        raise PlategaError(f"HTTP {response.status_code}: {response.text[:200]}")
    try:
        data = response.json()
        details = data.get("paymentDetails") or {}
        amount = details.get("amount")
        return PaymentStatus(
            status=str(data["status"]).upper(),
            amount=float(amount) if amount is not None else None,
            currency=details.get("currency"),
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise PlategaError(f"неожиданный ответ Platega: {response.text[:200]}") from exc
