"""Unit tests for the streaming WSGI↔ASGI bridge and the fast side-band writer.

The git smart-HTTP service runs dulwich (a synchronous WSGI app) behind an
ASGI mount. Two properties are pinned here:

    * the bridge delivers the response in several `http.response.body`
      messages as dulwich produces them, instead of joining everything into
      one buffer, and it forwards `start_response` status / headers;
    * `_FastSidebandProtocol` frames side-band payloads byte-for-byte like
      `dulwich.protocol.Protocol.write_sideband`, without re-slicing the
      remainder of the payload for every frame (which made clone time
      quadratic in the pack size).
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterable

import pytest
from dulwich.protocol import Protocol

from outo_models.git_smart.service import _FastSidebandProtocol, _WsgiToAsgi


def _collect_sideband(protocol_cls: type[Protocol], channel: int, payload: bytes) -> bytes:
    """Return the bytes a protocol writes for one `write_sideband` call."""
    written: list[bytes] = []
    protocol = protocol_cls(lambda _size: b"", written.append)
    protocol.write_sideband(channel, payload)
    return b"".join(written)


class TestFastSidebandProtocol:
    """The fast writer is wire-identical to dulwich's own."""

    @pytest.mark.parametrize(
        "size",
        [0, 1, 65514, 65515, 65516, 131_030, 131_031, 200_000, 1024 * 1024],
    )
    @pytest.mark.parametrize("channel", [1, 2, 3])
    def test_matches_dulwich_byte_for_byte(self, size: int, channel: int) -> None:
        payload = bytes((i * 7 + channel) % 251 for i in range(size))
        expected = _collect_sideband(Protocol, channel, payload)
        actual = _collect_sideband(_FastSidebandProtocol, channel, payload)
        assert actual == expected

    def test_every_frame_is_a_valid_pkt_line(self) -> None:
        payload = b"x" * (65515 * 3 + 17)
        raw = _collect_sideband(_FastSidebandProtocol, 1, payload)
        offset = 0
        frames = 0
        while offset < len(raw):
            length = int(raw[offset : offset + 4], 16)
            assert 4 < length <= 65520
            assert raw[offset + 4] == 1
            offset += length
            frames += 1
        assert frames == 4
        assert offset == len(raw)


def _scope(path: str = "/alice/model.git/git-upload-pack") -> dict[str, object]:
    return {
        "type": "http",
        "method": "POST",
        "path": path,
        "query_string": "",
        "headers": [
            (b"content-type", b"application/x-git-upload-pack-request"),
            (b"content-length", b"4"),
        ],
    }


async def _receive() -> dict[str, object]:
    return {"type": "http.request", "body": b"0000", "more_body": False}


class TestStreamingBridge:
    """The bridge streams the WSGI response instead of buffering it."""

    async def test_response_is_delivered_in_several_body_messages(self) -> None:
        chunks = [b"a" * 4096 for _ in range(64)]

        def wsgi_app(
            _environ: dict[str, object], start_response: Callable[..., object]
        ) -> Iterable[bytes]:
            start_response("200 OK", [("Content-Type", "application/x-git-upload-pack-result")])
            return iter(chunks)

        sent: list[dict[str, object]] = []

        async def send(message: dict[str, object]) -> None:
            sent.append(message)

        bridge = _WsgiToAsgi(wsgi_app, max_body_bytes=1024)
        result = await bridge(_scope(), _receive, send)

        assert result is not None
        status_code, body = result
        assert status_code == 200
        assert body is None

        start = sent[0]
        assert start["type"] == "http.response.start"
        assert start["status"] == 200
        headers = dict(start["headers"])  # type: ignore[arg-type]
        assert headers[b"Content-Type"] == b"application/x-git-upload-pack-result"

        bodies = [m for m in sent[1:] if m["type"] == "http.response.body"]
        assert len(bodies) == len(chunks) + 1  # every chunk + the terminating empty one
        assert all(m["more_body"] is True for m in bodies[:-1])
        assert bodies[-1]["more_body"] is False
        assert b"".join(bytes(m["body"]) for m in bodies) == b"".join(chunks)  # type: ignore[arg-type]

    async def test_status_is_sent_even_without_a_body(self) -> None:
        def wsgi_app(
            _environ: dict[str, object], start_response: Callable[..., object]
        ) -> Iterable[bytes]:
            start_response("404 Not Found", [("Content-Type", "text/plain")])
            return []

        sent: list[dict[str, object]] = []

        async def send(message: dict[str, object]) -> None:
            sent.append(message)

        result = await _WsgiToAsgi(wsgi_app, max_body_bytes=1024)(_scope(), _receive, send)

        assert result is not None
        assert result[0] == 404
        assert sent[0]["type"] == "http.response.start"
        assert sent[0]["status"] == 404
        assert sent[-1] == {"type": "http.response.body", "body": b"", "more_body": False}

    async def test_wsgi_failure_surfaces_to_the_caller(self) -> None:
        def wsgi_app(
            _environ: dict[str, object], _start_response: Callable[..., object]
        ) -> Iterable[bytes]:
            raise RuntimeError("dulwich exploded")

        async def send(_message: dict[str, object]) -> None:
            return None

        with pytest.raises(RuntimeError, match="dulwich exploded"):
            await _WsgiToAsgi(wsgi_app, max_body_bytes=1024)(_scope(), _receive, send)

    async def test_client_disconnect_stops_the_producer(self) -> None:
        def wsgi_app(
            _environ: dict[str, object], start_response: Callable[..., object]
        ) -> Iterable[bytes]:
            start_response("200 OK", [])
            for _ in range(100_000):
                yield b"z" * 1024
            raise AssertionError("producer kept running after the client left")

        async def send(_message: dict[str, object]) -> None:
            raise ConnectionResetError("client went away")

        bridge = _WsgiToAsgi(wsgi_app, max_body_bytes=1024)
        with pytest.raises(ConnectionResetError):
            await bridge(_scope(), _receive, send)

        # The worker thread must notice the abandoned queue and return.
        for _ in range(200):
            if not any(t.name == "git-wsgi" and t.is_alive() for t in threading.enumerate()):
                break
            await asyncio.sleep(0.05)
        assert not any(t.name == "git-wsgi" and t.is_alive() for t in threading.enumerate())

    async def test_oversized_request_body_is_rejected_with_413(self) -> None:
        async def receive() -> dict[str, object]:
            return {"type": "http.request", "body": b"x" * 4096, "more_body": False}

        sent: list[dict[str, object]] = []

        async def send(message: dict[str, object]) -> None:
            sent.append(message)

        def wsgi_app(
            _environ: dict[str, object], _start_response: Callable[..., object]
        ) -> Iterable[bytes]:
            raise AssertionError("the WSGI app must not run for an oversized body")

        result = await _WsgiToAsgi(wsgi_app, max_body_bytes=1024)(_scope(), receive, send)

        assert result is not None
        assert result[0] == 413
        assert sent[0]["status"] == 413
