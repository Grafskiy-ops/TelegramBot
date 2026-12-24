"""Шифрование сумм финансов (PIN-код известен только пользователю).

Суммы операций (`transactions.amount`) и балансов (`finance_accounts.amount`)
хранятся в базе зашифрованными: строка вида «enc:v1:<base64>» вместо целого
числа копеек. Ключ шифрования (MK, 32 байта) случайный; на сервере он НИГДЕ
не хранится — в базе лежит только «обёрнутый» ключ (wrapped_key): MK,
зашифрованный ключом KEK, который выводится из PIN-кода пользователя
(PBKDF2-SHA512) прямо в браузере (WebCrypto). Без PIN-кода (или ключа
восстановления = самого MK) суммы не прочитать даже при полном доступе к
файлам сервера. Сервер получает MK только на время конкретного запроса —
в заголовке X-Finance-Key — и держит его только в оперативной памяти.

Формат blob-строк (одинаковый в Python и в браузерном WebCrypto):
base64( nonce(12 байт) || AES-256-GCM(шифротекст || тег(16 байт)) ).
AAD: для сумм — b"ga-amount", для verifier — b"ga-verifier", для wrapped_key
(клиентская сторона) — b"ga-wrap".

Значение amount может быть трёх видов:
  * int — старая открытая сумма (защита ещё не включена) — читается как есть;
  * «enc:v1:...» — зашифрованная сумма — нужен ключ, иначе FinanceLockedError;
  * «lost» — сумма утрачена (пользователь сбросил защиту, забыв PIN
    и ключ восстановления) — читается как None.
"""

from __future__ import annotations

import base64
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ENC_PREFIX = "enc:v1:"
LOST_MARK = "lost"
VERIFIER_TEXT = b"ga-fin-ok:v1"
AAD_AMOUNT = b"ga-amount"
AAD_VERIFIER = b"ga-verifier"
NONCE_LEN = 12


class FinanceLockedError(Exception):
    """Сумму не расшифровать: нет ключа, неверный ключ или неизвестный формат."""


def encrypt_amount(key: bytes | None, amount: int) -> int | str:
    """Целые копейки -> то, что ляжет в колонку amount.

    key is None — защита не включена, сумма хранится открытым числом (как раньше).
    """
    if key is None:
        return amount
    nonce = os.urandom(NONCE_LEN)
    sealed = AESGCM(key).encrypt(nonce, str(amount).encode(), AAD_AMOUNT)
    return ENC_PREFIX + base64.b64encode(nonce + sealed).decode()


def decrypt_amount(key: bytes | None, value) -> int | None:
    """Значение из колонки amount -> целые копейки (None — сумма утрачена).

    Открытые числа проходят без ключа, зашифрованные требуют ключ.
    """
    if isinstance(value, int):
        return value
    if value == LOST_MARK:
        return None
    if isinstance(value, str) and value.startswith(ENC_PREFIX):
        if key is None:
            raise FinanceLockedError("нет ключа расшифровки")
        try:
            raw = base64.b64decode(value[len(ENC_PREFIX):])
            plain = AESGCM(key).decrypt(raw[:NONCE_LEN], raw[NONCE_LEN:], AAD_AMOUNT)
            return int(plain)
        except (InvalidTag, ValueError) as exc:
            raise FinanceLockedError("не удалось расшифровать сумму") from exc
    raise FinanceLockedError("неизвестный формат суммы")


def seal(key: bytes, plaintext: bytes, aad: bytes) -> str:
    """Шифрует строку в формат base64(nonce || ct||tag) — как в браузере."""
    nonce = os.urandom(NONCE_LEN)
    return base64.b64encode(nonce + AESGCM(key).encrypt(nonce, plaintext, aad)).decode()


def open_sealed(key: bytes, blob: str, aad: bytes) -> bytes:
    """Расшифровывает blob формата base64(nonce || ct||tag). Ошибка -> FinanceLockedError."""
    try:
        raw = base64.b64decode(blob)
        return AESGCM(key).decrypt(raw[:NONCE_LEN], raw[NONCE_LEN:], aad)
    except (InvalidTag, ValueError) as exc:
        raise FinanceLockedError("неверный ключ") from exc


def verify_key(verifier_blob: str, key: bytes) -> bool:
    """Подходит ли ключ MK: verifier расшифровывается в известный текст."""
    try:
        return open_sealed(key, verifier_blob, AAD_VERIFIER) == VERIFIER_TEXT
    except FinanceLockedError:
        return False


def is_valid_blob(value: object, max_len: int = 400) -> bool:
    """Похоже ли значение на blob формата base64(nonce || ct||tag) разумной длины."""
    if not isinstance(value, str) or not value or len(value) > max_len:
        return False
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, TypeError):
        return False
    return len(raw) > NONCE_LEN + 16


def is_valid_salt(value: object) -> bool:
    """Соль PBKDF2: base64 от 16–32 случайных байт."""
    if not isinstance(value, str) or not value or len(value) > 64:
        return False
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, TypeError):
        return False
    return 16 <= len(raw) <= 32
