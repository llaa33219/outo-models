"""Unit tests for `outo_models.repos.commit.commit_files`.

Covers the v0.5.x file-commit seam: the helper lands one or more files
as a single commit on the default branch, optionally carrying deletions
(rename = delete-old + add-new) so the editor's rename action can reuse
the same atomic-commit path.

The existing tests around upload + edit live in
`tests/integration/test_ui_repo_page.py`; this file pins the helper's
contract directly so the rename feature can rely on the deletion seam
without going through the HTTP layer.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from dulwich import porcelain
from dulwich.repo import Repo as _DulwichRepo

from outo_models.config import get_settings
from outo_models.repos.commit import commit_files
from outo_models.repos.storage import repo_fs_path


def _seed_bare_repo(tmp_data_dir: Path, owner: str, name: str, files: dict[str, bytes]) -> None:
    """Build a bare repo seeded with the given bytes, default branch `main`."""
    work = tmp_data_dir / "src-repo"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir()
    for rel_path, content in files.items():
        target = work / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    porcelain.init(str(work))
    porcelain.add(str(work), paths=list(files.keys()))
    porcelain.commit(
        str(work),
        message=b"init",
        author=b"alice <a@example.com>",
        committer=b"alice <a@example.com>",
    )
    bare = repo_fs_path(owner, name)
    bare.parent.mkdir(parents=True, exist_ok=True)
    if bare.exists():
        shutil.rmtree(bare)
    porcelain.clone(str(work), str(bare), bare=True)


def _tree_paths(bare_path: Path) -> list[str]:
    """Return the file paths inside the default branch's tree."""
    repo = _DulwichRepo(str(bare_path))
    try:
        commit = repo[b"HEAD"]
        tree = repo[commit.tree]
        return sorted(entry.path.decode() for entry in tree.items())
    finally:
        repo.close()


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> None:
    get_settings.cache_clear()
    yield  # type: ignore[misc]
    get_settings.cache_clear()


class TestCommitFilesDeletions:
    """`commit_files` accepts an optional `deletions` argument."""

    async def test_deletions_remove_files_from_tree(self, tmp_data_dir: Path) -> None:
        _seed_bare_repo(
            tmp_data_dir,
            "alice",
            "del",
            {"README.md": b"# x", "config.json": b"old", "keep.txt": b"keep"},
        )
        result = await commit_files(
            owner="alice",
            name="del",
            default_branch="main",
            actor_username="alice",
            actor_email="a@example.com",
            files={"config.json": b"new"},
            prefix="",
            message="delete+update",
            deletions=["keep.txt"],
        )
        assert result.commit_sha
        paths = _tree_paths(repo_fs_path("alice", "del"))
        assert "config.json" in paths
        assert "keep.txt" not in paths
        assert "README.md" in paths

    async def test_deletions_empty_iterable_is_noop(self, tmp_data_dir: Path) -> None:
        """Existing callers that do NOT pass `deletions` must work unchanged.

        Verified by omitting the keyword: the result includes the written
        path, and no extra files appear in the tree.
        """
        _seed_bare_repo(
            tmp_data_dir,
            "alice",
            "noop",
            {"README.md": b"# x"},
        )
        result = await commit_files(
            owner="alice",
            name="noop",
            default_branch="main",
            actor_username="alice",
            actor_email="a@example.com",
            files={"new.txt": b"hello"},
            prefix="",
            message="add new",
        )
        assert result.commit_sha
        assert "new.txt" in result.paths
        paths = _tree_paths(repo_fs_path("alice", "noop"))
        assert paths == ["README.md", "new.txt"]

    async def test_deletions_rename_one_commit(self, tmp_data_dir: Path) -> None:
        """A rename = delete-old + add-new lands as ONE commit (one SHA)."""
        _seed_bare_repo(
            tmp_data_dir,
            "alice",
            "rename",
            {"README.md": b"# x", "old.txt": b"same content"},
        )
        result = await commit_files(
            owner="alice",
            name="rename",
            default_branch="main",
            actor_username="alice",
            actor_email="a@example.com",
            files={"new.txt": b"same content"},
            prefix="",
            message="rename old to new",
            deletions=["old.txt"],
        )
        assert result.commit_sha
        paths = _tree_paths(repo_fs_path("alice", "rename"))
        assert "old.txt" not in paths
        assert "new.txt" in paths
        # Bytes written is the new content only, not the old + new.
        assert result.bytes_written == len(b"same content")


class TestBorrowedWorktree:
    """`commit_files` borrows the bare repo's objects instead of cloning them.

    Every case here exercises the fast path (the temp worktree reads the bare
    repository through `objects/info/alternates` and materializes only the
    paths the upload touches), and asserts the committed tree through a real
    `git clone` of the bare repo, so a wrong tree cannot pass.
    """

    @staticmethod
    async def _clone_and_read(tmp_data_dir: Path, owner: str, name: str) -> dict[str, bytes]:
        """Clone the bare repo with the real `git` binary and read every file."""
        bare = repo_fs_path(owner, name)
        dest = tmp_data_dir / f"clone-{name}"
        await asyncio.to_thread(
            subprocess.run,
            ["git", "clone", "-q", str(bare), str(dest)],
            check=True,
            capture_output=True,
            env={
                **os.environ,
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_CONFIG_NOSYSTEM": "1",
            },
        )
        out: dict[str, bytes] = {}
        for path in sorted(dest.rglob("*")):
            if path.is_file() and ".git" not in path.parts:
                out[path.relative_to(dest).as_posix()] = path.read_bytes()
        return out

    async def test_existing_files_survive_byte_for_byte(self, tmp_data_dir: Path) -> None:
        old = {
            "README.md": b"# model card\n",
            "config.json": b'{"a": 1}',
            "nested/dir/weights.bin": bytes(range(256)) * 64,
            "nested/notes.txt": b"notes\n",
        }
        _seed_bare_repo(tmp_data_dir, "alice", "keep", old)
        result = await commit_files(
            owner="alice",
            name="keep",
            default_branch="main",
            actor_username="alice",
            actor_email="a@example.com",
            files={"added.bin": b"\x00\x01\x02" * 100},
            prefix="",
            message="add one",
        )
        assert result.commit_sha
        assert result.paths == ["added.bin"]
        assert result.bytes_written == 300
        files = await self._clone_and_read(tmp_data_dir, "alice", "keep")
        assert files == {**old, "added.bin": b"\x00\x01\x02" * 100}

    async def test_overwrite_existing_path(self, tmp_data_dir: Path) -> None:
        _seed_bare_repo(tmp_data_dir, "alice", "over", {"a.txt": b"old", "b.txt": b"keep"})
        await commit_files(
            owner="alice",
            name="over",
            default_branch="main",
            actor_username="alice",
            actor_email="a@example.com",
            files={"a.txt": b"new content"},
            prefix="",
            message="overwrite",
        )
        files = await self._clone_and_read(tmp_data_dir, "alice", "over")
        assert files == {"a.txt": b"new content", "b.txt": b"keep"}

    async def test_prefix_and_nested_upload(self, tmp_data_dir: Path) -> None:
        _seed_bare_repo(tmp_data_dir, "alice", "prefix", {"root.txt": b"r"})
        await commit_files(
            owner="alice",
            name="prefix",
            default_branch="main",
            actor_username="alice",
            actor_email="a@example.com",
            files={"sub/x.bin": b"x" * 10, "y.bin": b"y" * 20},
            prefix="shards",
            message="prefixed",
        )
        files = await self._clone_and_read(tmp_data_dir, "alice", "prefix")
        assert files == {
            "root.txt": b"r",
            "shards/sub/x.bin": b"x" * 10,
            "shards/y.bin": b"y" * 20,
        }

    async def test_delete_a_path_that_was_never_materialized(self, tmp_data_dir: Path) -> None:
        _seed_bare_repo(
            tmp_data_dir,
            "alice",
            "del",
            {"keep.txt": b"k", "nested/gone.txt": b"g", "other.txt": b"o"},
        )
        await commit_files(
            owner="alice",
            name="del",
            default_branch="main",
            actor_username="alice",
            actor_email="a@example.com",
            files={"new.txt": b"n"},
            prefix="",
            message="delete nested",
            deletions=["nested/gone.txt"],
        )
        files = await self._clone_and_read(tmp_data_dir, "alice", "del")
        assert files == {"keep.txt": b"k", "other.txt": b"o", "new.txt": b"n"}

    async def test_rename_keeps_everything_else(self, tmp_data_dir: Path) -> None:
        _seed_bare_repo(
            tmp_data_dir,
            "alice",
            "ren",
            {"README.md": b"# x", "old.bin": b"same content", "sibling.txt": b"s"},
        )
        await commit_files(
            owner="alice",
            name="ren",
            default_branch="main",
            actor_username="alice",
            actor_email="a@example.com",
            files={"new.bin": b"same content"},
            prefix="",
            message="rename",
            deletions=["old.bin"],
        )
        files = await self._clone_and_read(tmp_data_dir, "alice", "ren")
        assert files == {"README.md": b"# x", "sibling.txt": b"s", "new.bin": b"same content"}

    async def test_successive_uploads_see_previous_commits(self, tmp_data_dir: Path) -> None:
        _seed_bare_repo(tmp_data_dir, "alice", "twice", {"a.txt": b"a"})
        for tag in ("b", "c", "d"):
            await commit_files(
                owner="alice",
                name="twice",
                default_branch="main",
                actor_username="alice",
                actor_email="a@example.com",
                files={f"{tag}.txt": tag.encode()},
                prefix="",
                message=tag,
            )
        files = await self._clone_and_read(tmp_data_dir, "alice", "twice")
        assert files == {f"{t}.txt": t.encode() for t in "abcd"}

    async def test_empty_repo_first_commit_still_works(self, tmp_data_dir: Path) -> None:
        bare = repo_fs_path("alice", "fresh")
        bare.parent.mkdir(parents=True, exist_ok=True)
        if bare.exists():
            shutil.rmtree(bare)
        porcelain.init(str(bare), bare=True)
        result = await commit_files(
            owner="alice",
            name="fresh",
            default_branch="main",
            actor_username="alice",
            actor_email="a@example.com",
            files={"hello.txt": b"first"},
            prefix="",
            message="first",
        )
        assert result.commit_sha
        files = await self._clone_and_read(tmp_data_dir, "alice", "fresh")
        assert files == {"hello.txt": b"first"}

    async def test_bare_repo_stays_self_contained(self, tmp_data_dir: Path) -> None:
        """The temp worktree's alternates must not leak into the bare repo."""
        _seed_bare_repo(tmp_data_dir, "alice", "selfcontained", {"a.txt": b"a"})
        await commit_files(
            owner="alice",
            name="selfcontained",
            default_branch="main",
            actor_username="alice",
            actor_email="a@example.com",
            files={"b.txt": b"b"},
            prefix="",
            message="add b",
        )
        alternates = repo_fs_path("alice", "selfcontained") / "objects" / "info" / "alternates"
        assert not alternates.exists()
        # A clone with `--no-local` forces object transfer through the pack
        # protocol, so a dangling alternate would surface as a missing object.
        dest = tmp_data_dir / "clone-nolocal"
        await asyncio.to_thread(
            subprocess.run,
            [
                "git",
                "clone",
                "-q",
                "--no-local",
                str(repo_fs_path("alice", "selfcontained")),
                str(dest),
            ],
            check=True,
            capture_output=True,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
        assert (dest / "a.txt").read_bytes() == b"a"
        assert (dest / "b.txt").read_bytes() == b"b"
