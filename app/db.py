"""База бота «Совёнок Тим» (SQLite): пользователи, платежи, напоминания.

Написана заново по тому, как её вызывают billing.py и bot.py. Срок подписки не
хранится отдельно, а считается из оплаченных платежей: каждый засчитанный платёж
продлевает доступ на 30 дней к оставшемуся сроку; платёж с чарджбэком не считается.
"""
from __future__ import annotations

import asyncio
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

from app.config import settings

SUBSCRIPTION_DAYS = 30
_lock = threading.Lock()


def now() -> datetime:
    return datetime.now(timezone.utc)


def _connect() -> sqlite3.Connection:
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def _do(fn):
    """Выполняет fn(conn) под замком и коммитит (SQLite — в одном потоке за раз)."""
    with _lock:
        conn = _connect()
        try:
            result = fn(conn)
            conn.commit()
            return result
        finally:
            conn.close()


async def _run(fn):
    return await asyncio.to_thread(_do, fn)


def _iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).isoformat()


def _parse(s: str) -> datetime:
    return datetime.fromisoformat(s)


async def init() -> None:
    def go(c):
        c.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY, consent_ver TEXT, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS payments (
                order_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, amount_rub REAL NOT NULL,
                transaction_id TEXT, status TEXT NOT NULL DEFAULT 'PENDING',
                created_at TEXT NOT NULL, credited_at TEXT);
            CREATE TABLE IF NOT EXISTS reminders (
                user_id INTEGER NOT NULL, key TEXT NOT NULL, PRIMARY KEY (user_id, key));
        """)
    await _run(go)


# --- пользователи -----------------------------------------------------------

async def ensure_user(user_id: int) -> dict:
    def go(c):
        c.execute("INSERT OR IGNORE INTO users (user_id, created_at) VALUES (?, ?)", (user_id, _iso(now())))
        return dict(c.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone())
    return await _run(go)


async def set_consent(user_id: int, version: str) -> None:
    await _run(lambda c: c.execute("UPDATE users SET consent_ver = ? WHERE user_id = ?", (version, user_id)))


async def delete_user(user_id: int) -> None:
    """Удаляет Telegram ID и согласие. Записи об оплате остаются (нужны для учёта по закону)."""
    def go(c):
        c.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
        c.execute("DELETE FROM reminders WHERE user_id = ?", (user_id,))
    await _run(go)


# --- платежи ----------------------------------------------------------------

async def create_payment_row(order_id: str, user_id: int, amount_rub, transaction_id: str) -> None:
    await _run(lambda c: c.execute(
        "INSERT INTO payments (order_id, user_id, amount_rub, transaction_id, created_at) VALUES (?,?,?,?,?)",
        (order_id, user_id, float(amount_rub), transaction_id, _iso(now()))))


async def get_payment(order_id: str) -> dict | None:
    def go(c):
        row = c.execute("SELECT * FROM payments WHERE order_id = ?", (order_id,)).fetchone()
        return dict(row) if row else None
    return await _run(go)


async def set_payment_status(order_id: str, status: str, only_if: str | None = None) -> bool:
    def go(c):
        if only_if:
            cur = c.execute("UPDATE payments SET status = ? WHERE order_id = ? AND status = ?", (status, order_id, only_if))
        else:
            cur = c.execute("UPDATE payments SET status = ? WHERE order_id = ?", (status, order_id))
        return cur.rowcount == 1
    return await _run(go)


async def claim_payment_credit(order_id: str) -> bool:
    """True — только первому, кто успел засчитать платёж; дальше всегда False."""
    def go(c):
        cur = c.execute(
            "UPDATE payments SET credited_at = ?, status = 'CONFIRMED' WHERE order_id = ? AND credited_at IS NULL",
            (_iso(now()), order_id))
        return cur.rowcount == 1
    return await _run(go)


async def list_pending_payments(max_age_minutes: int) -> list[dict]:
    border = _iso(now() - timedelta(minutes=max_age_minutes))
    def go(c):
        rows = c.execute("SELECT * FROM payments WHERE status = 'PENDING' AND created_at >= ?", (border,)).fetchall()
        return [dict(r) for r in rows]
    return await _run(go)


async def expire_old_payments(max_age_minutes: int) -> None:
    border = _iso(now() - timedelta(minutes=max_age_minutes))
    await _run(lambda c: c.execute(
        "UPDATE payments SET status = 'EXPIRED' WHERE status = 'PENDING' AND created_at < ?", (border,)))


# --- подписки ---------------------------------------------------------------

async def subscriptions() -> dict[int, datetime]:
    """{user_id: до какого момента оплачено}. Платежи идут по порядку зачисления;
    каждый добавляет 30 дней к оставшемуся сроку (но не к давно истёкшему)."""
    def go(c):
        rows = c.execute("SELECT user_id, credited_at FROM payments "
                         "WHERE credited_at IS NOT NULL AND status = 'CONFIRMED' ORDER BY credited_at").fetchall()
        ends: dict[int, datetime] = {}
        for r in rows:
            paid = _parse(r["credited_at"])
            start = max(ends.get(r["user_id"], paid), paid)
            ends[r["user_id"]] = start + timedelta(days=SUBSCRIPTION_DAYS)
        return ends
    return await _run(go)


# --- напоминания ------------------------------------------------------------

async def reminded(user_id: int, key: str) -> bool:
    """True — такое напоминание уже отправляли; иначе отмечает его и возвращает False."""
    def go(c):
        cur = c.execute("INSERT OR IGNORE INTO reminders (user_id, key) VALUES (?, ?)", (user_id, key))
        return cur.rowcount == 0
    return await _run(go)
