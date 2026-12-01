"""Пропуск в игру после оплаты подписки: подпись ECDSA P-256 (Telegram ID + срок).

Игра живёт на GitHub Pages без своего сервера, поэтому бот выдаёт оплатившему
«пропуск» — строку «<id>.<срок>.<подпись>». Игра проверяет подпись открытым ключом
(он вшит в data.js), а секретный ключ лежит только на сервере (data/access_key.pem)
и создаётся сам при первом запуске. Подделать пропуск, прочитав код игры, нельзя.
"""
from __future__ import annotations

import base64

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from app.config import settings

_key: ec.EllipticCurvePrivateKey | None = None


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _clean_pem(raw: str) -> bytes:
    """Терпимо к типичным ошибкам вставки: кавычки, «ИМЯ=», \\n вместо переводов строк."""
    raw = raw.strip().strip("'\"")
    if "=" in raw.split("-----", 1)[0]:
        raw = raw[raw.index("-----"):]
    raw = raw.replace("\\n", "\n").replace("\r", "")
    if "-----BEGIN" in raw and "\n" not in raw.strip():
        body = raw.replace("-----BEGIN PRIVATE KEY-----", "").replace("-----END PRIVATE KEY-----", "").replace(" ", "")
        raw = "-----BEGIN PRIVATE KEY-----\n" + "\n".join(body[i:i + 64] for i in range(0, len(body), 64)) + "\n-----END PRIVATE KEY-----\n"
    return raw.strip().encode() + b"\n"


def _private_key() -> ec.EllipticCurvePrivateKey:
    global _key
    if _key is None:
        if settings.access_private_key:
            _key = serialization.load_pem_private_key(_clean_pem(settings.access_private_key), password=None)
        elif settings.access_key_path.exists():
            _key = serialization.load_pem_private_key(settings.access_key_path.read_bytes(), password=None)
        else:
            raise RuntimeError("ключ пропуска не задан: нужна переменная ACCESS_PRIVATE_KEY (или файл access_key.pem)")
    return _key


def public_key_b64() -> str:
    """Открытый ключ (65 байт, несжатая точка) — его вшиваем в игру."""
    return _b64(_private_key().public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))


def token(user_id: int, until_ts: int) -> str:
    """Пропуск «<id>.<до когда, unix>.<подпись r||s в base64url>» (формат подписи — как в WebCrypto).
    Срок подписан вместе с id: продлить пропуск, поправив число, нельзя."""
    der = _private_key().sign(f"tim1:{user_id}:{until_ts}".encode(), ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    return f"{user_id}.{until_ts}.{_b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


if __name__ == "__main__":  # python -m app.access — показать открытый ключ для сборки игры
    print(public_key_b64())
