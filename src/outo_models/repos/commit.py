"""Server-side file commit into a bare repository.

The `commit_files` helper is the single seam the upload router uses to
land one or more files inside the repo's default branch without going
through the git smart-HTTP push path. The shape matches what the HF
`/api/{owner}/{name}/upload` style endpoints expose (raw multipart files
landed as a single commit on the default branch, with the actor
recorded as the author / committer).

Implementation outline:

    1. Acquire `REPO_LOCKS.acquire(owner, name)` so a concurrent push
       cannot interleave with the worktree we are about to build.
    2. Run the sync helper in a worker thread so the event loop stays
       responsive even for a multi-megabyte commit.
    3. Create a temporary non-bare worktree (sibling of the bare repo).
    4. If the bare repo already has the default branch, `fetch` it into
       the worktree so the new commit has a parent; an empty bare repo
       (the first-ever commit) just stays empty and we initialise the
       branch on commit.
    5. Materialise every uploaded file under `<worktree>/<prefix>/<name>`
       (path traversal rejected before this point).
    6. `porcelain.add` + `porcelain.commit` with `author = committer =
       "<User.username> <email>"` so the commit can be replayed by `git
       log`.
    7. `porcelain.push` the new branch back to the bare repo using a
       local file path - dulwich treats this the same as a network push
       but skips the smart-HTTP negotiation.
    8. Tear down the worktree; the on-disk state mirrors the bare repo
       after `push` so the transient directory is the only thing to
       discard.

dulwich is sync, so the worker thread wrapper is mandatory; the lock is
held across the `to_thread` await so a concurrent push cannot interleave.
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from dulwich import porcelain
from dulwich.errors import NotGitRepository
from dulwich.index import Index, IndexEntry
from dulwich.object_store import iter_tree_contents
from dulwich.objects import Blob, Commit, ObjectID
from dulwich.refs import Ref
from dulwich.repo import Repo as _DulwichRepo

from outo_models.logging import get_logger
from outo_models.repos.storage import REPO_LOCKS, repo_fs_path

_LOGGER = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class CommitFilesResult:
    """The result of `commit_files`.

    `commit_sha` is the full 40-character hex SHA-1 of the new commit.
    `paths` is the *normalized* on-repo paths that were written, in the
    same order the caller supplied them. `bytes_written` is the sum of
    every file's size BEFORE write - callers add it to user storage
    usage; the post-commit on-disk delta may differ because git packs
    and compresses.
    """

    commit_sha: str
    paths: list[str]
    bytes_written: int


def _default_branch_for(repo: _DulwichRepo, fallback: str) -> str:
    """Return `repo`'s current `HEAD` branch name, or `fallback`.

    A freshly-init'd bare repo has no `HEAD` ref at all (just a
    symbolic-ref stub); in that case we use the caller-provided default
    branch so the first commit creates it.
    """
    try:
        raw = repo.refs.read_ref(Ref(b"HEAD"))
    except (KeyError, ValueError):
        return fallback
    if not raw:
        return fallback
    # HEAD on a populated bare repo is a symbolic ref like
    # `ref: refs/heads/main\n`.
    if raw.startswith(b"ref: "):
        target = raw[len(b"ref: ") :].strip()
        if target.startswith(b"refs/heads/"):
            return target[len(b"refs/heads/") :].decode("ascii", errors="replace")
    return fallback


def _normalize_user_identity(username: str, email: str) -> bytes:
    """Format the author / committer identity dulwich expects.

    Format: `Name <email>`. Username is used as the display name when
    no real name is available, mirroring the convention in the existing
    test seeder helpers (`alice <a@example.com>`).
    """
    return f"{username} <{email}>".encode()


def _join_repo_path(prefix: str, name: str) -> Path:
    """Join an upload prefix + filename into a clean relative Path.

    Both inputs are pre-validated: prefix is a normalized segment list
    (no `..`, no leading `/`), and `name` may contain `/`-separated
    sub-paths (the multipart filename field allows them). Empty
    `name` would have been rejected by the router.
    """
    if not prefix:
        return Path(name)
    return Path(prefix) / name


def _branch_ref(branch: str) -> Ref:
    """Return the fully-qualified ref name for a branch."""
    return Ref(b"refs/heads/" + branch.encode("ascii"))


def _borrowed_worktree(worktree: Path, fs_path: Path, branch: str) -> _DulwichRepo | None:
    """Initialise a worktree that borrows the bare repo's objects.

    The worktree's object store points at the bare repository through
    `objects/info/alternates`, so no object is copied and no pack is
    regenerated — a full `porcelain.clone` of a multi-GB repository costs
    seconds of zlib re-compression on every single upload. Returns `None`
    when the bare repo has no such branch yet (an empty repo) or when
    anything about the borrow fails; the caller then falls back to a clone.
    """
    try:
        # `Repo.init` creates `<path>/.git` but not the parents, so the
        # directory itself has to exist first.
        worktree.mkdir(parents=True, exist_ok=True)
        repo = _DulwichRepo.init(str(worktree))
    except Exception:  # pragma: no cover - defensive; caller falls back
        _discard_partial_worktree(worktree)
        return None
    try:
        repo.object_store.add_alternate_path(str(fs_path / "objects"))
        with _DulwichRepo(str(fs_path)) as bare:
            try:
                tip = bare.refs[_branch_ref(branch)]
            except KeyError:
                # Empty bare repo: nothing to borrow, and the caller clones
                # into this same path, so it has to be left as it was found.
                repo.close()
                _discard_partial_worktree(worktree)
                return None
        repo.refs[_branch_ref(branch)] = tip
        repo.refs.set_symbolic_ref(Ref(b"HEAD"), _branch_ref(branch))
        return repo
    except Exception:
        with contextlib.suppress(Exception):
            repo.close()
        # A half-built worktree would make the caller's fallback clone fail
        # with `FileExistsError`, so leave the path clean.
        _discard_partial_worktree(worktree)
        return None


def _discard_partial_worktree(worktree: Path) -> None:
    """Remove whatever a failed borrow left behind under `worktree`."""
    with contextlib.suppress(OSError):
        shutil.rmtree(worktree, ignore_errors=True)
        worktree.mkdir(parents=True, exist_ok=True)


def _materialize_paths(repo: _DulwichRepo, tree_id: ObjectID, wanted: set[bytes]) -> None:
    """Check out only the tip-tree entries whose path is in `wanted`.

    Every other entry is left out of the worktree on purpose: its index
    entry is written straight from the tree in `_index_from_tree`, so the
    new commit still contains it without the bytes ever touching disk.
    """
    store = repo.object_store
    worktree = Path(repo.path)
    for entry in iter_tree_contents(store, tree_id):
        path = entry.path
        if path is None or entry.sha is None or path not in wanted:
            continue
        if entry.mode is None or (entry.mode & 0o170000) != 0o100000:
            continue  # only regular files are materialized
        target = worktree / path.decode("utf-8", errors="surrogateescape")
        target.parent.mkdir(parents=True, exist_ok=True)
        obj = store[entry.sha]
        if not isinstance(obj, Blob):
            continue
        target.write_bytes(obj.as_raw_string())


def _index_from_tree(repo: _DulwichRepo, tree_id: ObjectID, *, skip: set[bytes]) -> Index:
    """Build the worktree index from the tip tree without checking files out.

    Entries in `skip` are left out so the caller can stage the uploaded
    (or deleted) path itself. `porcelain.add` / `porcelain.remove` then
    operate on a normal index, exactly as they do after a clone.
    """
    store = repo.object_store
    index = Index(repo.index_path(), read=False)
    for entry in iter_tree_contents(store, tree_id):
        path = entry.path
        if path is None or entry.sha is None or entry.mode is None or path in skip:
            continue
        if (entry.mode & 0o170000) not in (0o100000, 0o120000):
            continue  # trees and submodules are not index entries
        index[path] = IndexEntry(
            ctime=0,
            mtime=0,
            dev=0,
            ino=0,
            mode=entry.mode,
            uid=0,
            gid=0,
            size=0,
            sha=entry.sha,
        )
    index.write()
    return index


def _tip_tree(repo: _DulwichRepo) -> ObjectID | None:
    """Return the tree id of the worktree's HEAD commit, or `None`."""
    try:
        head = repo[Ref(b"HEAD")]
    except (KeyError, NotGitRepository):
        return None
    if not isinstance(head, Commit):
        return None
    tree = head.tree
    return ObjectID(tree) if isinstance(tree, bytes) else None


def _commit_files_sync_inner(
    *,
    fs_path: Path,
    default_branch: str,
    actor_username: str,
    actor_email: str,
    files: Mapping[str, bytes],
    prefix: str,
    message: str,
    deletions: Iterable[str] | None = None,
) -> CommitFilesResult:
    """Sync helper; runs inside `asyncio.to_thread` under the repo lock.

    `deletions` is an optional iterable of repo-relative paths to remove
    from the index (and the worktree) as part of this commit; a typical
    use is a rename, where `files` carries the new content at the new
    path and `deletions` carries the old path. The additions +
    deletions land in a SINGLE commit.

    Raises:
        OSError: on filesystem failure inside the temp worktree.
        NotGitRepository: when the bare repo at `fs_path` does not exist.
    """
    bare = _DulwichRepo(str(fs_path))
    try:
        branch = _default_branch_for(bare, default_branch)
        bare.close()

        # Temp worktree parent lives next to the bare repo so the
        # `shutil.rmtree` lifecycle stays on the same filesystem. We use
        # a deterministic sibling name with `mkdtemp` for uniqueness
        # under concurrent uploads of different repos.
        worktree_parent = fs_path.parent / ".upload-worktree"
        worktree_parent.mkdir(parents=True, exist_ok=True)
        worktree = Path(tempfile.mkdtemp(prefix="wt-", dir=str(worktree_parent)))

        borrowed: _DulwichRepo | None = None
        borrowed_index: _DulwichRepo | None = None
        _borrowed_index_path = ""
        # `mkdtemp` already created `worktree`; dulwich's `Repo.init` wants
        # to create its own directory, so a cloned worktree lives in a child.
        root = worktree / "wt"
        try:
            # The worktree borrows the bare repo's objects through
            # alternates and materializes only the paths this upload
            # touches, so nothing is copied or re-packed. Anything that
            # goes wrong falls back to a full clone, which is correct (just
            # slower). An empty bare repo has no branch to borrow, so the
            # fallback clone yields an empty worktree and the first commit
            # creates the branch on push.
            wanted_rel = [_join_repo_path(prefix, rel).as_posix() for rel in files]
            deletion_paths: list[str] = []
            if deletions:
                for raw in deletions:
                    if not raw:
                        continue
                    normalized = raw.replace("\\", "").strip("/")
                    if not normalized or normalized in (".", ".."):
                        continue
                    deletion_paths.append(Path(normalized).as_posix())

            borrowed = _borrowed_worktree(root, fs_path, branch)
            tree_id = _tip_tree(borrowed) if borrowed is not None else None
            borrowed_index = borrowed
            if borrowed is not None and tree_id is not None:
                wanted_bytes = {p.encode("utf-8") for p in wanted_rel}
                deleted_bytes = {p.encode("utf-8") for p in deletion_paths}
                # Only an uploaded path that already exists needs to be on
                # disk (it is rewritten and re-staged); everything else keeps
                # its bytes in the bare repo and lives in the index only.
                _materialize_paths(borrowed, tree_id, wanted_bytes)
                _index_from_tree(borrowed, tree_id, skip=wanted_bytes | deleted_bytes)
                _borrowed_index_path = borrowed.index_path()
                borrowed.close()
            else:
                if borrowed is not None:
                    borrowed.close()
                borrowed_index = None
                # Clone the bare repo into the temp worktree: this populates
                # both the worktree's files and its index from the bare's
                # current tip so an upload-after-existing-commit retains
                # prior tree contents. An empty bare yields an empty
                # worktree; the first commit creates the branch on push.
                porcelain.clone(str(fs_path), str(root), bare=False)

            bytes_written = 0
            written_paths: list[str] = []
            for rel_name, content in files.items():
                target = root / _join_repo_path(prefix, rel_name)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
                bytes_written += len(content)
                # Store the canonical on-repo path so the router can
                # return it to the client verbatim.
                canonical = _join_repo_path(prefix, rel_name).as_posix()
                written_paths.append(canonical)

            # Deletions land before staging so a rename (= delete-old +
            # add-new) yields a single commit reflecting both halves. In the
            # borrowed worktree the path was never checked out (that is the
            # point of borrowing), so it is dropped from the index directly;
            # `porcelain.remove` would insist on a file on disk.
            if deletion_paths:
                if borrowed_index is not None:
                    index = Index(_borrowed_index_path, read=True)
                    for rel in deletion_paths:
                        with contextlib.suppress(KeyError):
                            del index[rel.encode("utf-8")]
                    index.write()
                else:
                    porcelain.remove(
                        str(root),
                        paths=deletion_paths,
                    )

            # Stage everything under the worktree. Paths must include the
            # upload prefix — `files` keys are bare names.
            porcelain.add(
                str(root),
                paths=wanted_rel,
            )

            identity = _normalize_user_identity(actor_username, actor_email)
            resolved_message = message if message else f"upload: {len(files)} file(s)"

            commit_sha = porcelain.commit(
                str(root),
                message=resolved_message.encode("utf-8"),
                author=identity,
                committer=identity,
                author_timestamp=None,  # porcelain fills `now`
                commit_timestamp=None,
                no_verify=True,
                sign=False,
                env={
                    "GIT_AUTHOR_NAME": actor_username,
                    "GIT_AUTHOR_EMAIL": actor_email,
                    "GIT_COMMITTER_NAME": actor_username,
                    "GIT_COMMITTER_EMAIL": actor_email,
                },
            )

            # Push the active branch back to the bare repo. Using a
            # local path sidesteps the smart-HTTP protocol; dulwich
            # treats it the same way.
            active = porcelain.active_branch(str(root))
            porcelain.push(
                str(root),
                str(fs_path),
                b"refs/heads/" + active + b":refs/heads/" + branch.encode("ascii"),
                force=False,
            )

            return CommitFilesResult(
                commit_sha=commit_sha.decode("ascii"),
                paths=written_paths,
                bytes_written=bytes_written,
            )
        finally:
            if borrowed is not None:
                with contextlib.suppress(Exception):
                    borrowed.close()
            # Always tear down the temp worktree; nothing inside it
            # outlives this call because every file we wrote has been
            # pushed into the bare repo above.
            shutil.rmtree(worktree, ignore_errors=True)
    finally:
        with contextlib.suppress(Exception):
            bare.close()


async def commit_files(
    *,
    owner: str,
    name: str,
    default_branch: str,
    actor_username: str,
    actor_email: str,
    files: Mapping[str, bytes],
    prefix: str,
    message: str,
    deletions: Iterable[str] | None = None,
) -> CommitFilesResult:
    """Land `files` in `<owner>/<name>` on `default_branch` as one commit.

    `files` is `{repo_relative_path: content}`. `prefix` is an optional
    directory the files are written under; the final on-repo path is
    `<prefix>/<key>` when prefix is non-empty. `actor_username` /
    `actor_email` populate the commit author + committer so the new
    commit shows up correctly in `git log`. `message` is the commit
    message; empty values fall back to a deterministic placeholder.

    `deletions` is an optional iterable of repo-relative paths to
    remove from the index + worktree in the same commit (e.g. a rename
    that pairs `files[<new_path>] = content` with
    `deletions=[<old_path>]`).

    Holds `REPO_LOCKS.acquire(owner, name)` for the duration of the
    work so a concurrent push cannot interleave.

    Raises:
        NotGitRepository: when the bare repo at `repo_fs_path(owner, name)`
            does not exist.
    """
    fs_path = repo_fs_path(owner, name)
    if not fs_path.exists():
        raise NotGitRepository(f"bare repo missing: {owner}/{name}")

    async with REPO_LOCKS.acquire(owner, name):
        return await asyncio.to_thread(
            _commit_files_sync_inner,
            fs_path=fs_path,
            default_branch=default_branch,
            actor_username=actor_username,
            actor_email=actor_email,
            files=files,
            prefix=prefix,
            message=message,
            deletions=deletions,
        )


__all__ = ["CommitFilesResult", "commit_files"]
