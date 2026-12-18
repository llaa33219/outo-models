"""End-to-end tests for `download_repo` (orchestration + parallel downloads)."""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from outo_models_cli.downloader import DownloadConfig, download_repo
from outo_models_cli.http import build_async_client

SERVER = "http://dl.test"
TOKEN = "pat-abc"


@pytest.fixture
def mock_server() -> Iterator[_MockServer]:
    yield _MockServer()


class _MockServer:
    """Build `httpx.MockTransport` handlers for the orchestration test.

    `build` returns the Basic-auth transfer client; `build_api` returns the
    Bearer client `download_repo` uses for the tree listing.
    """

    def build(self, handler: Any) -> httpx.AsyncClient:
        return build_async_client(SERVER, TOKEN, transport=httpx.MockTransport(handler))

    def build_api(self, handler: Any) -> httpx.AsyncClient:
        return build_async_client(SERVER, TOKEN, transport=httpx.MockTransport(handler))


def _files_response(entries: list[dict[str, Any]]) -> httpx.Response:
    return httpx.Response(200, json={"path": "", "entries": entries})


async def test_download_repo_handles_three_files(tmp_path: Path, mock_server: _MockServer) -> None:
    """3-file repo → every file lands byte-exact in `<local_dir>/<path>`."""
    contents = {
        "a.txt": b"alpha " * 100,
        "b.bin": bytes(range(256)) * 4,
        "sub/c.txt": b"charlie",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.params.get("path", "")
        if request.url.path.endswith("/files"):
            if path == "":
                entries = [
                    {
                        "name": "a.txt",
                        "path": "a.txt",
                        "kind": "file",
                        "size_bytes": len(contents["a.txt"]),
                    },
                    {
                        "name": "b.bin",
                        "path": "b.bin",
                        "kind": "file",
                        "size_bytes": len(contents["b.bin"]),
                    },
                    {"name": "sub", "path": "sub", "kind": "dir", "size_bytes": None},
                ]
            elif path == "sub":
                entries = [
                    {
                        "name": "c.txt",
                        "path": "sub/c.txt",
                        "kind": "file",
                        "size_bytes": len(contents["sub/c.txt"]),
                    },
                ]
            else:
                entries = []
            return _files_response(entries)
        for key, body in contents.items():
            if request.url.path.endswith("/resolve/main/" + key):
                return httpx.Response(200, content=body)
        return httpx.Response(404)

    cfg = DownloadConfig(revision="main", local_dir=tmp_path / "out", max_workers=2)
    async with (
        mock_server.build(handler) as client,
        mock_server.build_api(handler) as api_client,
    ):
        outcomes = await download_repo(
            client=client,
            base_url=SERVER,
            token=TOKEN,
            owner="alice",
            name="bert",
            config=cfg,
            api_client=api_client,
        )

    out_dir = tmp_path / "out"
    for path, body in contents.items():
        target = out_dir / path
        assert target.exists(), f"missing: {path}"
        assert target.read_bytes() == body, f"corrupt: {path}"
    assert len(outcomes) == 3
    assert all(not o.resumed for o in outcomes)


async def test_download_repo_resume_path(tmp_path: Path, mock_server: _MockServer) -> None:
    """Pre-existing .part → next run asks for Range → server replies 206."""
    full = b"x" * 1024
    existing = full[:300]
    out_dir = tmp_path / "out"
    (out_dir / "sub").mkdir(parents=True)
    part_path = out_dir / "sub" / "f.bin.part"
    part_path.write_bytes(existing)

    seen_range: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.params.get("path", "")
        if request.url.path.endswith("/files"):
            if path == "":
                return _files_response(
                    [
                        {"name": "sub", "path": "sub", "kind": "dir", "size_bytes": None},
                    ]
                )
            if path == "sub":
                return _files_response(
                    [
                        {
                            "name": "f.bin",
                            "path": "sub/f.bin",
                            "kind": "file",
                            "size_bytes": len(full),
                        },
                    ]
                )
            return _files_response([])
        if "/resolve/main/sub/f.bin" in request.url.path:
            seen_range["range"] = request.headers.get("range", "")
            if seen_range["range"]:
                start = int(seen_range["range"].split("=")[1].rstrip("-"))
                return httpx.Response(206, content=full[start:])
            return httpx.Response(200, content=full)
        return httpx.Response(404)

    cfg = DownloadConfig(revision="main", local_dir=out_dir, max_workers=1)
    async with (
        mock_server.build(handler) as client,
        mock_server.build_api(handler) as api_client,
    ):
        outcomes = await download_repo(
            client=client,
            base_url=SERVER,
            token=TOKEN,
            owner="alice",
            name="bert",
            config=cfg,
            api_client=api_client,
        )

    assert outcomes[0].resumed
    assert (out_dir / "sub" / "f.bin").read_bytes() == full
    assert seen_range["range"] == f"bytes={len(existing)}-"


async def test_download_repo_streams_64_mib_random_file(
    tmp_path: Path,
    mock_server: _MockServer,
) -> None:
    """A 64 MiB random payload downloads byte-exact through the streamer."""
    size = 64 * 1024 * 1024
    payload = secrets.token_bytes(size)
    digest = hashlib.sha256(payload).hexdigest()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/files"):
            return _files_response(
                [
                    {"name": "blob.bin", "path": "blob.bin", "kind": "file", "size_bytes": size},
                ]
            )
        if request.url.path.endswith("/resolve/main/blob.bin"):
            return httpx.Response(
                200,
                headers={"Content-Length": str(size)},
                content=payload,
            )
        return httpx.Response(404)

    cfg = DownloadConfig(revision="main", local_dir=tmp_path / "out", max_workers=1)
    async with (
        mock_server.build(handler) as client,
        mock_server.build_api(handler) as api_client,
    ):
        outcomes = await download_repo(
            client=client,
            base_url=SERVER,
            token=TOKEN,
            owner="alice",
            name="bert",
            config=cfg,
            api_client=api_client,
        )

    target = tmp_path / "out" / "blob.bin"
    assert target.exists()
    assert hashlib.sha256(target.read_bytes()).hexdigest() == digest
    assert outcomes[0].bytes_downloaded == size


async def test_tree_listing_uses_a_bearer_client(tmp_path: Path, mock_server: _MockServer) -> None:
    """The tree listing must carry `Authorization: Bearer <token>`.

    The server authenticates `/api/repos/{owner}/{name}/files` with the
    Bearer PAT (`get_current_user_optional`) while `/resolve/...` and the
    LFS endpoint take HTTP Basic (`resolve_git_identity`). A private repo
    answered 404 for a Basic-only listing, so `download_repo` lists through
    a Bearer client built from `base_url` + `token`.
    """
    body = b"payload" * 10
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, request.headers.get("Authorization")))
        if request.url.path.endswith("/files"):
            return _files_response(
                [{"name": "a.bin", "path": "a.bin", "kind": "file", "size_bytes": len(body)}]
            )
        if request.url.path.endswith("/resolve/main/a.bin"):
            return httpx.Response(200, content=body)
        return httpx.Response(404)

    cfg = DownloadConfig(revision="main", local_dir=tmp_path / "out", max_workers=1)
    async with (
        mock_server.build(handler) as basic_client,
        mock_server.build_api(handler) as api_client,
    ):
        outcomes = await download_repo(
            client=basic_client,
            base_url=SERVER,
            token=TOKEN,
            owner="alice",
            name="bert",
            config=cfg,
            api_client=api_client,
        )

    listing = [auth for path, auth in seen if path.endswith("/files")]
    transfer = [auth for path, auth in seen if "/resolve/" in path]
    assert listing == [f"Bearer {TOKEN}"]
    assert transfer and all(a == f"Bearer {TOKEN}" for a in transfer)
    assert (tmp_path / "out" / "a.bin").read_bytes() == body
    assert len(outcomes) == 1


async def test_explicit_api_client_is_used_for_listing(
    tmp_path: Path, mock_server: _MockServer
) -> None:
    """An injected `api_client` replaces the internally built Bearer client."""
    body = b"x" * 32
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("Authorization"))
        if request.url.path.endswith("/files"):
            return _files_response(
                [{"name": "a.bin", "path": "a.bin", "kind": "file", "size_bytes": len(body)}]
            )
        if request.url.path.endswith("/resolve/main/a.bin"):
            return httpx.Response(200, content=body)
        return httpx.Response(404)

    cfg = DownloadConfig(revision="main", local_dir=tmp_path / "out", max_workers=1)
    async with (
        mock_server.build(handler) as basic_client,
        build_async_client(
            SERVER, "other-token", transport=httpx.MockTransport(handler)
        ) as api_client,
    ):
        await download_repo(
            client=basic_client,
            base_url=SERVER,
            token=TOKEN,
            owner="alice",
            name="bert",
            config=cfg,
            api_client=api_client,
        )

    assert "Bearer other-token" in seen
    assert (tmp_path / "out" / "a.bin").read_bytes() == body
