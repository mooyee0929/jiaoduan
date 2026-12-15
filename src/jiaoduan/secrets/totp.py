"""Time-based one-time passwords (RFC 6238), so a sign-in code never has to be shown to anyone."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import struct
import time

from jiaoduan.core.errors import INVALID_ARGS, LayerError


def decode_seed(seed: str) -> bytes:
    cleaned = seed.replace(" ", "").replace("-", "").upper()
    padded = cleaned + "=" * (-len(cleaned) % 8)
    try:
        key = base64.b32decode(padded)
    except (binascii.Error, ValueError) as exc:
        raise LayerError(INVALID_ARGS, "that is not a base32 one-time-password seed") from exc
    if not key:
        raise LayerError(INVALID_ARGS, "the one-time-password seed is empty")
    return key


def totp(seed: str, *, at: float | None = None, digits: int = 6, step: int = 30) -> str:
    counter = int((time.time() if at is None else at) // step)
    digest = hmac.new(decode_seed(seed), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10**digits).zfill(digits)
