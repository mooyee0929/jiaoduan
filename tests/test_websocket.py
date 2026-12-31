from __future__ import annotations

import asyncio
import base64
import hashlib
import struct
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from jiaoduan.backends.web import attach
from jiaoduan.backends.web.transport import TransportClosed
from jiaoduan.backends.web.websocket import HandshakeRefused, WebSocketTransport
from jiaoduan.core.errors import LayerError

Serve = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


async def _accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    request = (await reader.readuntil(b"\r\n\r\n")).decode()
    assert "origin" not in request.lower()
    key = next(x.split(": ")[1] for x in request.split("\r\n") if "WebSocket-Key" in x)
    digest = hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
    writer.write(
        b"HTTP/1.1 101 Switching Protocols\r\nsec-websocket-accept: "
        + base64.b64encode(digest) + b"\r\n\r\n"
    )


async def _read_client_frame(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    first, second = await reader.readexactly(2)
    assert second & 0x80, "a client frame must be masked"
    size = second & 0x7F
    if size == 126:
        (size,) = struct.unpack("!H", await reader.readexactly(2))
    elif size == 127:
        (size,) = struct.unpack("!Q", await reader.readexactly(8))
    key = await reader.readexactly(4)
    body = await reader.readexactly(size)
    return first & 0x0F, bytes(b ^ key[i % 4] for i, b in enumerate(body))


def _with_server(serve: Serve, client: Callable[[int], Awaitable[None]]) -> None:
    async def run() -> None:
        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        try:
            await asyncio.wait_for(client(server.sockets[0].getsockname()[1]), 10)
        finally:
            server.close()

    asyncio.run(run())


@pytest.mark.parametrize("size", [0, 1, 125, 126, 65535, 65536])
def test_messages_of_every_length_round_trip(size: int) -> None:
    text = "é" * (size // 2) + "x" * (size % 2)

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _accept(reader, writer)
        _, body = await _read_client_frame(reader)
        n = len(body)
        head = (
            bytes([0x81, n]) if n < 126 else struct.pack("!BBH", 0x81, 126, n) if n < 65536
            else struct.pack("!BBQ", 0x81, 127, n)
        )
        writer.write(head + body)

    async def client(port: int) -> None:
        transport = await WebSocketTransport.connect(port, "/devtools/browser/x")
        await transport.send(text)
        assert await transport.receive() == text
        await transport.close()

    _with_server(serve, client)


def test_fragments_pings_and_close() -> None:
    answered: list[tuple[int, bytes]] = []

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _accept(reader, writer)
        writer.write(b"\x01\x02he" + b"\x89\x01p" + b"\x80\x03llo")
        answered.append(await _read_client_frame(reader))
        writer.write(b"\x88\x00")

    async def client(port: int) -> None:
        transport = await WebSocketTransport.connect(port, "/x")
        assert await transport.receive() == "hello"
        with pytest.raises(TransportClosed):
            await transport.receive()

    _with_server(serve, client)
    assert answered == [(0xA, b"p")]


def test_a_refusal_is_not_a_connection() -> None:
    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")

    async def client(port: int) -> None:
        with pytest.raises(HandshakeRefused, match="403"):
            await WebSocketTransport.connect(port, "/x")

    _with_server(serve, client)


def test_attach_says_what_the_person_has_to_do(tmp_path: Path) -> None:
    async def silent(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.read()

    async def client(port: int) -> None:
        with pytest.raises(LayerError, match="does not allow") as off:
            await attach.connect(tmp_path)
        assert "chrome://inspect" in str(off.value.hint)
        (tmp_path / "DevToolsActivePort").write_text(f"{port}\n/devtools/browser/x")
        with pytest.raises(LayerError, match="nobody answered"):
            await attach.connect(tmp_path, allow_within=0.2)

    _with_server(silent, client)
    with pytest.raises(LayerError, match="not running"):
        asyncio.run(attach.connect(tmp_path))
