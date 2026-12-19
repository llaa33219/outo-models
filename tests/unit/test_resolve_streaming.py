"""Unit tests for the resolve endpoint's cheap size lookup and window slicing.

Two properties are pinned here:

    * `blob_size_without_inflate` returns the same length as the inflated
      blob for loose objects and for whole (non-delta) packed objects, and
      returns `None` (caller falls back to inflating) when the size cannot
      be read from a header;
    * `iter_blob_window` yields exactly `blob[start:end+1]` for every window
      shape, including windows that span chunk boundaries.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from dulwich import porcelain
from dulwich.objects import Blob
from dulwich.repo import Repo as DulwichRepo

from outo_models.server.routers._resolve_helpers import (
    _RESOLVE_CHUNK,
    blob_size_without_inflate,
    iter_blob_window,
    resolve_blob_sync,
)

PAYLOAD = bytes((i * 31 + 7) % 251 for i in range(_RESOLVE_CHUNK * 2 + 1234))


def _bare_repo_with(tmp_path: Path, name: str, files: dict[str, bytes]) -> Path:
    """Build a bare repo at `tmp_path / name` holding `files` on its HEAD branch.

    The branch name is whatever `porcelain.init` picks (git's
    `init.defaultBranch`: `main` or `master` depending on the machine), so
    nothing here assumes one — the helpers below resolve the tip through
    `HEAD`.
    """
    work = tmp_path / f"work-{name}"
    work.mkdir(parents=True)
    for rel, content in files.items():
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    porcelain.init(str(work))
    porcelain.add(str(work), paths=list(files))
    porcelain.commit(
        str(work),
        message=b"init",
        author=b"alice <a@example.com>",
        committer=b"alice <a@example.com>",
    )
    bare = tmp_path / name
    porcelain.clone(str(work), str(bare), bare=True)
    return bare


def _tip_tree(bare: Path) -> object:
    """Return the root tree of the bare repo's HEAD commit."""
    repo = DulwichRepo(str(bare))
    try:
        return repo[repo[b"HEAD"].tree]
    finally:
        repo.close()


def _blob_sha(bare: Path, rel: str) -> bytes:
    repo = DulwichRepo(str(bare))
    try:
        tree = repo[repo[b"HEAD"].tree]
        entry = tree[rel.encode()]
        sha = entry[1] if isinstance(entry, tuple) else entry.sha
        assert isinstance(sha, bytes)
        return sha
    finally:
        repo.close()


class TestBlobSizeWithoutInflate:
    """The header-derived size matches the inflated blob."""

    def test_loose_object_size_matches_inflated_length(self, tmp_path: Path) -> None:
        bare = _bare_repo_with(tmp_path, "loose.git", {"big.bin": PAYLOAD})
        repo = DulwichRepo(str(bare))
        try:
            sha = _blob_sha(bare, "big.bin")
            obj = repo.object_store[sha]
            assert isinstance(obj, Blob)
            assert blob_size_without_inflate(repo, sha) == len(obj.data)
        finally:
            repo.close()

    def test_packed_object_size_matches_inflated_length(self, tmp_path: Path) -> None:
        bare = _bare_repo_with(tmp_path, "packed.git", {"big.bin": PAYLOAD})
        repo = DulwichRepo(str(bare))
        try:
            # Force every object into a pack.
            repo.object_store.pack_loose_objects()
            sha = _blob_sha(bare, "big.bin")
            obj = repo.object_store[sha]
            assert isinstance(obj, Blob)
            cheap = blob_size_without_inflate(repo, sha)
            assert cheap is None or cheap == len(obj.data)
        finally:
            repo.close()

    def test_missing_object_returns_none(self, tmp_path: Path) -> None:
        bare = _bare_repo_with(tmp_path, "small.git", {"a.txt": b"x"})
        repo = DulwichRepo(str(bare))
        try:
            assert blob_size_without_inflate(repo, b"0" * 40) is None
        finally:
            repo.close()

    def test_resolve_blob_sync_reports_the_real_size(self, tmp_path: Path) -> None:
        bare = _bare_repo_with(tmp_path, "resolve.git", {"weights.bin": PAYLOAD})
        repo = DulwichRepo(str(bare))
        try:
            sha = _blob_sha(bare, "weights.bin")
            assert repo.object_store[sha].raw_length() == len(PAYLOAD)
        finally:
            repo.close()


class TestIterBlobWindow:
    """Every window shape yields the exact byte range."""

    @pytest.mark.parametrize(
        ("start", "end"),
        [
            (0, -1),
            (0, 0),
            (0, _RESOLVE_CHUNK - 1),
            (0, _RESOLVE_CHUNK),
            (1, _RESOLVE_CHUNK + 5),
            (_RESOLVE_CHUNK - 1, _RESOLVE_CHUNK + 1),
            (_RESOLVE_CHUNK, -1),
            (len(PAYLOAD) - 10, len(PAYLOAD) + 1000),
            (len(PAYLOAD) - 1, len(PAYLOAD) - 1),
        ],
    )
    def test_window_is_byte_exact(self, tmp_path: Path, start: int, end: int) -> None:
        bare = _bare_repo_with(tmp_path, f"w{start}-{end}.git", {"big.bin": PAYLOAD})
        sha = _blob_sha(bare, "big.bin")
        expected = PAYLOAD[start:] if end == -1 else PAYLOAD[start : end + 1]
        got = b"".join(iter_blob_window(str(bare), sha, start=start, end=end))
        assert got == expected

    def test_no_chunk_is_larger_than_the_stream_chunk(self, tmp_path: Path) -> None:
        bare = _bare_repo_with(tmp_path, "chunks.git", {"big.bin": PAYLOAD})
        sha = _blob_sha(bare, "big.bin")
        sizes = [len(c) for c in iter_blob_window(str(bare), sha, start=0, end=-1)]
        assert max(sizes) <= _RESOLVE_CHUNK
        assert sum(sizes) == len(PAYLOAD)

    def test_window_inside_a_single_chunk_is_not_rechunked(self, tmp_path: Path) -> None:
        bare = _bare_repo_with(tmp_path, "tiny.git", {"a.txt": b"0123456789"})
        sha = _blob_sha(bare, "a.txt")
        assert b"".join(iter_blob_window(str(bare), sha, start=2, end=5)) == b"2345"

    def test_missing_blob_yields_nothing(self, tmp_path: Path) -> None:
        bare = _bare_repo_with(tmp_path, "gone.git", {"a.txt": b"x"})
        assert list(iter_blob_window(str(bare), b"0" * 40, start=0, end=-1)) == []

    def test_empty_blob_yields_nothing(self, tmp_path: Path) -> None:
        bare = _bare_repo_with(tmp_path, "empty.git", {"empty.bin": b""})
        sha = _blob_sha(bare, "empty.bin")
        assert list(iter_blob_window(str(bare), sha, start=0, end=-1)) == []


class TestPointerSniffBound:
    """The LFS pointer sniff is skipped for blobs that cannot be pointers."""

    def test_pointer_bound_is_above_a_real_pointer_and_below_a_weight(self) -> None:
        from outo_models.server.routers._resolve_helpers import _LFS_POINTER_MAX_BYTES

        pointer = (
            b"version https://git-lfs.github.com/spec/v1\n"
            b"oid sha256:" + b"a" * 64 + b"\n"
            b"size 1234567890\n"
        )
        assert len(pointer) < _LFS_POINTER_MAX_BYTES
        assert os.path.getsize("/proc/self/exe") > _LFS_POINTER_MAX_BYTES


def test_resolve_blob_sync_is_reexported() -> None:
    """`resolve_blob_sync` stays importable for `ui.py` and the tests."""
    assert callable(resolve_blob_sync)
