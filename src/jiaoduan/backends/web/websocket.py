"""CDP over a WebSocket on this machine: how a Chrome that is already running is reached.

Only what Chrome's DevTools endpoint needs of RFC 6455: a client, text messages, no extensions.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import os
import struct

from jiaoduan.backends.web.transport import TransportClosed

_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_MAX_MESSAGE_BYTES = 1 << 30
_CONTINUATION, _TEXT, _CLOSE, _PING = 0x0, 0x1, 0x8, 0x9
_PONG = 0xA
_FINAL = 0x80
_MASKED = 0x80


class HandshakeRefused(ConnectionError):
    """The endpoint answered, but did not accept the connection."""


def _frame(opcode: int, payload: bytes) -> bytes:
    """One final frame, masked as the protocol asks of clients."""
    size = len(payload)
    if size < 126:
        head = struct.pack("!BB", _FINAL | opcode, _MASKED | size)
    elif size < 1 << 16:
        head = struct.pack("!BBH", _FINAL | opcode, _MASKED | 126, size)
    else:
        head = struct.pack("!BBQ", _FINAL | opcode, _MASKED | 127, size)
    key = os.urandom(4)
    pad = (key * (size // 4 + 1))[:size]
    masked = (int.from_bytes(payload, "big") ^ int.from_bytes(pad, "big")).to_bytes(size, "big")
    return head + key + masked


class WebSocketTransport:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._reader = reader
        self._writer = writer
        self._closed = False

    @classmethod
    async def connect(cls, port: int, path: str) -> WebSocketTransport:
        """Raises OSError when nothing listens, HandshakeRefused when Chrome says no."""
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            key = base64.b64encode(os.urandom(16)).decode()
            writer.write((
                f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\n"
                f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode())
            await writer.drain()
            try:
                answer = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
            except (asyncio.IncompleteReadError, ConnectionResetError) as exc:
                raise HandshakeRefused("the connection was closed without an answer") from exc
            status, *headers = answer.split("\r\n")
            if status.split(" ")[1:2] != ["101"]:
                raise HandshakeRefused(status)
            accept = base64.b64encode(hashlib.sha1((key + _GUID).encode()).digest()).decode()
            pairs = (header.partition(":") for header in headers)
            fields = {name.strip().lower(): value.strip() for name, _, value in pairs}
            if fields.get("sec-websocket-accept") != accept:
                raise HandshakeRefused("the answer is not from a WebSocket endpoint")
        except BaseException:
            writer.close()
            raise
        return cls(reader, writer)

    async def send(self, message: str) -> None:
        await self._write(_TEXT, message.encode("utf-8"))

    async def _write(self, opcode: int, payload: bytes) -> None:
        if self._closed:
            raise TransportClosed("transport is not open")
        try:
            self._writer.write(_frame(opcode, payload))
            await self._writer.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise TransportClosed(f"browser socket closed while writing: {exc}") from exc

    async def receive(self) -> str:
        parts: list[bytes] = []
        total = 0
        while True:
            final, opcode, payload = await self._read_frame()
            if opcode == _CLOSE:
                raise TransportClosed("Chrome closed the connection")
            if opcode == _PING:
                await self._write(_PONG, payload)
            elif opcode in (_TEXT, _CONTINUATION):
                parts.append(payload)
                total += len(payload)
                if total > _MAX_MESSAGE_BYTES:
                    raise TransportClosed("a message from Chrome is too large")
                if final:
                    return b"".join(parts).decode("utf-8")

    async def _read_frame(self) -> tuple[bool, int, bytes]:
        try:
            first, second = await self._reader.readexactly(2)
            size = second & 0x7F
            if size == 126:
                (size,) = struct.unpack("!H", await self._reader.readexactly(2))
            elif size == 127:
                (size,) = struct.unpack("!Q", await self._reader.readexactly(8))
            if size > _MAX_MESSAGE_BYTES:
                raise TransportClosed("a message from Chrome is too large")
            return bool(first & _FINAL), first & 0x0F, await self._reader.readexactly(size)
        except (asyncio.IncompleteReadError, ConnectionResetError) as exc:
            raise TransportClosed("browser socket reached end of file") from exc

    async def close(self) -> None:
        if self._closed:
            return
        with contextlib.suppress(TransportClosed):
            await self._write(_CLOSE, b"")
        self._closed = True
        self._writer.close()
