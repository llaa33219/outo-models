# git repository usage

Every outo-models repository is operated with plain git — `git clone`,
`git push`, and `git pull` are the user interface. This page describes how
[src/outo_models/git_smart](../src/outo_models/git_smart) and
[src/outo_models/repos](../src/outo_models/repos) actually behave, from
both the operator's and the user's perspective.

## URL format

Repository URLs follow the Hugging Face style.

```
https://<domain>/<owner>/<name>.git
```

Examples:

```bash
git clone https://models.example.com/alice/ll-7b.git
git clone https://models.example.com/bob/wiki-en-dataset.git
git clone https://models.example.com/alice/demo-space.git
```

The `.git` suffix is optional — the server normalizes both forms to the
same bare repo (in `git_smart.service._parse_path`).

## How transfers are served

Two properties matter for multi-GB repositories, and both are covered by
`tests/unit/test_git_smart_streaming.py` and
`tests/unit/test_resolve_streaming.py`.

* **`git clone` / `git fetch` stream.** The server runs dulwich in a worker
  thread and forwards pack bytes to the client through a bounded hand-off,
  so a clone starts delivering data immediately and a slow client applies
  back-pressure instead of growing a buffer. A push body is still buffered
  up to 512 MiB (`DEFAULT_MAX_PUSH_BYTES`) because a pack has to be
  complete before it can be unpacked; larger pushes are answered with `413`.
* **Single-file downloads (`/{owner}/{name}/resolve/{revision}/{path}`)
  read the blob size from the object header** and only sniff for an LFS
  pointer on blobs of 4 KiB or less, so a multi-GB weight is inflated once,
  not four times. `Range`, `ETag`, `Accept-Ranges` and `Content-Range`
  behave as before.

An LFS object download (`/{owner}/{name}.git/info/lfs/objects/{oid}`) is
streamed in 1 MiB chunks with a bounded read-ahead and carries an `ETag`
(the object's sha256) plus an immutable `Cache-Control`; `Range` is not
supported on that endpoint yet.

## Authentication: Basic Auth = username + PAT

The server accepts HTTP Basic auth. **The password slot must contain a
Personal Access Token (PAT)** — regular login passwords are not accepted
on git endpoints.

```bash
# Cache credentials once
git config --global credential.helper store
git clone https://alice:<PAT>@models.example.com/alice/ll-7b.git
# Or be prompted every time
git clone https://models.example.com/alice/ll-7b.git
# Username: alice
# Password: <PAT>
```

The exact credential flow the web UI guides a user through:

1. Open `https://<domain>/<your-username>` (your profile).
2. Open the profile menu (the chip with your username) and click **Access
   tokens** to open `https://<domain>/settings/tokens`.
3. Fill in **Name** (e.g. `laptop`, `ci-pipeline`), pick the **Scopes**
   checkboxes (`Read` for `git clone` only, `Read` + `Write (push repos)`
   for `git push`), and an **Expires in** TTL (30 / 90 / 365 days).
4. Click **Create**. The page re-renders with a single **Your new access
   token** panel that shows the raw token inside a copyable box. The
   token is shown **once** — copy it now; reloads and revisits never
   expose it again.
5. The panel also renders the git usage snippet:
   `git clone http(s)://<domain>/<your-username>/<repo>.git` followed by
   the guidance **Username: your username** / **Password: the token
   above** (the token itself is NOT embedded in the snippet — only in the
   copyable box).
6. From the same page you can revoke a token by clicking **Revoke** on
   its card; the action is `POST /settings/tokens/{id}/delete` and is
   CSRF-protected.

To avoid typing the token every push, run **once**:

```bash
git config --global credential.helper store
```

Then `git clone …` and `git push` will prompt for the username + token
the first time and remember the pair in `~/.git-credentials` (mode 0600)
for subsequent commands. Use `cache` instead of `store` if you'd rather
have git forget the credential after a timeout.

PAT issuance via the JSON API (alternative path for automation):

```bash
curl -b cookies.txt -H 'Content-Type: application/json' \
  -X POST https://<domain>/api/auth/tokens \
  -d '{"name":"ci-pipeline","scopes":["read","write"],"ttl_days":90}'
# {"id": 1, "name": "ci-pipeline", "prefix": "v4.local.", "scopes": [...],
#  "expires_at": "...", "token": "v4.local.<…>"}   ← shown ONCE
```

Sign out via the `Log out` link in the navbar (left side); the
confirmation tile (`GET /logout`) and CSRF-protected
`POST /logout` flow are documented in
[architecture.md](architecture.md#web-ui).

## Creating a repository from the UI

The web UI exposes `GET /new` (login-gated) which renders a form
with a kind dropdown (Model / Dataset / Space), a name field
(slug-validated), a visibility selector (private / public), an
optional description, and an accent-color select. Submitting the
form POSTs `POST /new` with the same `_csrf` double-submit cookie
contract every other UI form uses. On success the user is
redirected (303) to the new repo's overview page; on a name
conflict or validation failure the form re-renders with the error
in-page and the typed values preserved. The `space` kind delegates
to `spaces.registry.create_space` with the default `static` SDK;
the other kinds delegate to `repos.create.create_repo`.

The accent-color select picks from a curated palette of soft BLP tones
(paper-blue / mint / apricot / lilac and a few auxiliary tones), drawn
from the same BLP palette the FlatPlanet design system is built on (see
[design.md](design.md)). Owners can change or clear the color at any
time from the repo page header via `POST /{owner}/{name}/color`
(CSRF-protected, owner-only); the picker renders below the header card
for owners and is hidden for everyone else.

The generated token is PASETO v4 local and expires 90 days after issuance
by default. See [security.md](security.md#personal-access-token-pat) for
the full picture.

## The repository page (`/{owner}/{name}`)

Every public repository has a Hugging Face-style HTML page served by
`src/outo_models/server/routers/ui.py`. The page is shareable, fully
server-rendered (no JS required except for the clone-URL copy
button), and is built on the FlatPlanet design system ([design.md](design.md)):
`fp-card` surfaces, `fp-btn` buttons, `fp-badge` labels, no gradients.

### URL scheme

The page has three sub-views (tabs). Each tab is its own URL so the
active state is encoded in the path — the URL is shareable as-is.

| Tab | URL | Description |
| --- | --- | --- |
| Card | `/{owner}/{name}` | Default. Renders the README (with YAML front-matter metadata in the sidebar). |
| Files | `/{owner}/{name}/files` | One-level listing of the repo tree; `?path=` drills into subdirs. |
| Community | `/{owner}/{name}/community` | Comment thread + composer for logged-in users. |

The header row exposes the same `owner/name` title used on HF, a
**Copy clone command** button (one click pastes the full
`git clone <url>` line, not just the URL), and two sub buttons: a Like
button with the live like count, and a Follow button that targets the
repo's OWNER (not the repo itself). Both buttons render disabled for
anonymous viewers with a `title="Log in to like"` /
`title="Log in to follow"` hint; the Follow button is hidden when the
viewer IS the owner.

### Files tab — View / Edit / Upload

The Files tab listing has **Name** and **Size** columns only; clicking
a file name opens the viewer (`GET /{owner}/{name}/files/view?path=<p>`).
Edit, **Open raw**, and **Copy raw URL** live in the viewer header, so
every per-row action button was redundant. Owner / admin still get the
header **Upload** toggle, which reveals the upload form behind
`?upload=1`:

| Action | Form target | Notes |
| --- | --- | --- |
| View file | `GET /{owner}/{name}/files/view?path=<p>` | Read-only inline viewer for every viewer. The file row's name itself is the link — no separate View button. Text-like extensions and blobs ≤ 1 MiB render in a `<pre>`; images (`png`, `jpg`, `gif`, `webp`, `svg`, `bmp`, `ico`, `avif`) render as `<img>` when ≤ 10 MiB; videos (`mp4`, `webm`, `ogv`, `mov`, `m4v`) render as `<video controls preload="metadata">` when ≤ 25 MiB; everything else surfaces metadata + a download link to the raw URL. The LFS pointer route is transparent: the raw URL 302s to the LFS GET endpoint, so LFS-backed images / videos preview correctly. Public; visibility follows the repo rule. |
| Raw URL | `GET /{owner}/{name}/raw/{revision}/{path}` | Alias of the `/resolve/` endpoint under a more discoverable prefix. Serves the raw bytes (with `Range` support + ETag + LFS-pointer redirect). Reachable from the viewer header via **Open raw** (opens in a new tab) and **Copy raw URL** (copies the same absolute URL to the clipboard via `/static/clipboard.js`). |
| Edit file | `GET .../files/view?path=<p>&edit=1` + `POST /{owner}/{name}/files/edit` | Owner / admin only. The viewer panel is read-only by default; the **Edit** link in the viewer header toggles the editor with `?edit=1`. The editor renders only when the viewer is owner/admin, the file has a text-like extension, and the blob is ≤ 1 MiB. POST fields: `path`, optional `new_path` (rename), `content`, optional `message`. Rejected above 1 MiB; non-owners get 403; an `edit_error=...` query string is appended on validation failure. Lands as one commit on the default branch via `repos.commit.commit_files`; audit `repo.file_edit` (with `rename_from` / `rename_to` when the path changed). |
| Upload | `POST /{owner}/{name}/files/upload` | Owner / admin only. The upload form is hidden by default; a header **Upload** link reveals it via `?upload=1`. Same multipart shape as the JSON `/api/repos/{owner}/{name}/upload` endpoint (one or more `files[]` parts, optional `message` + `path` directory prefix). 403 for strangers / 422 on empty / 413 on per-file > 100 MiB / 413 on quota overflow. Lands through `commit_files`; audit `repo.file_upload`. |

When the viewer is rendering a file (`view` query param set), the
Files tab splits into a left column (~360–480 px on desktop) and a
large center panel (the viewer). The left column renders the SAME
`<table class="files-table">` listing as the default Files tab — same
Name / Size columns, same click-to-view name links, same breadcrumb —
only the cell padding is tightened so the two columns fit inside the
column without horizontal scroll. The viewed file's row carries an
extra `files-row--active` modifier (a 2px `--fp-accent` bar inset on the
left edge of the first cell, plus the file name in accent colour) so its
position in the tree is glanceable. With no file being viewed the listing
renders full-width as the same table — the shape it had before the split
was introduced. Both branches share one Jinja macro
(`files_listing(entries, files_path, files_upload_open, active_path)`
in `templates/repos/view.html`) so any future listing UI change shows
up in both places automatically.

When a file is open, view.html additionally emits the
`main--files-view` class on the page `<main>` (via the
`{% block main_class %}` hook in `base.html`). The CSS rule
`main.main--files-view .bg-tile__inner { max-width: min(1560px, 96vw); }`
lifts the default 1000 px content cap so the split layout gets real
horizontal room — the viewer is no longer squeezed into the narrow
card-tab width. The marker is **only** present when a file is being
viewed; every other page (including the default full-width Files
tab) inherits the normal 1000 px cap.

#### Renaming via the editor

The editor surfaces a `new_path` text input alongside the body. Submitting
with `new_path` equal to `path` (or omitted) is the existing in-place
edit flow. Submitting with `new_path` different from `path` is a rename:

1. `new_path` is validated against the same rules as upload paths
   (no `..`, no leading `/`, no backslashes).
2. If the target path already exists the request is rejected with
   `edit_error=Target path already exists` and nothing is committed.
3. The rename lands as a **single** commit containing both halves
   (delete-old + add-new); the route uses the new `deletions=` keyword
   on `commit_files` and `audit_log.detail` records
   `rename_from` / `rename_to`.
4. The response redirects to the new path's viewer URL
   (`/{owner}/{name}/files/view?path=<new>`).

Each edit / upload form posts with the `_csrf` double-submit
cookie; missing or mismatched tokens return 403.

### Form POST mutations

The page's interactive controls are real HTML forms, not fetch
calls. Each one carries the `_csrf` double-submit cookie and
rejects anonymous POSTs with a 303 redirect to `/login?next=...`.

| Action | Form target | Notes |
| --- | --- | --- |
| Like / unlike | `POST /{owner}/{name}/like` | Toggles the viewer's like; idempotent. 303 redirects back to the referring tab. |
| Comment | `POST /{owner}/{name}/comments` | Body is the `<textarea name="body">` payload; blank/over-4000-chars bodies are rejected (the JSON API at `/api/repos/{owner}/{name}/comments` is the same handler). |
| Follow / unfollow | `POST /{owner}/follow` | Toggles the viewer's follow on the OWNER (mirrors `POST /api/users/{username}/follow`). The button is hidden for the owner themselves; a hand-crafted POST still gets a 403 from the domain layer (`follow_user` raises `ForbiddenError`). |

After the domain helper mutates the row the route commits the
session so the audit-log entry (likes / follows / comments) lands
in the same transaction as the social-graph write.

### Visibility rules

The HTML page follows the same visibility rules as the JSON API.
Anonymous viewers and other users get a 404 (not a 403) on
private repos to avoid leaking existence.

## Catalog search + filter (`/models`, `/datasets`, `/spaces`)

Every catalog page (`/models`, `/datasets`, `/spaces`) renders a
**left-side filter panel** next to the results grid. The filter panel is a
FlatPlanet card (`fp-card`) laid out beside an `fp-grid fp-grid--auto`
results grid, with a `--fp-space-6` gap between the two columns — the
same chrome the rest of the app uses ([design.md](design.md)).

| Control | Form field | Effect |
| --- | --- | --- |
| Search input | `q` | Substring match (case-insensitive) on repo `name` OR `description` |
| Owner input | `owner` | Exact match on the owner's `username` (slug-validated, case-insensitive) |
| Sort select | `sort` | `recent` (default) / `downloads` / `likes` |

Submitting the form does a **GET** on the same path — the URL stays
shareable (e.g. `/models?q=nano&owner=alice&sort=likes`). A **Clear**
ghost button in the panel restores the unfiltered URL. The panel also
recaps active filters as neutral badges (`q: nano`, `owner: alice`,
`sort: likes`) so the viewer sees what's applied.

### Sorting

| `sort` value | Order |
| --- | --- |
| `recent` (default) | `Repo.id` desc — newest first |
| `downloads` | `Repo.downloads_count` desc, ties broken by `Repo.id` desc |
| `likes` | Correlated subquery `SELECT count(*) FROM repo_likes WHERE repo_id = repo.id` desc, ties broken by `Repo.id` desc |

The `likes` sort uses **one SQL** statement that batches the count —
no N+1 queries against `RepoLike`. Counts are computed in SQL, never
in Python, and the panel keeps the public-visibility filter
(`WHERE visibility = 'public'`) intact across every sort.

### Empty state

When no repos match the filter combination, the catalog shows a
friendly empty state card that prompts the viewer to **Clear
filters** to see everything (instead of the generic "No public
models yet" copy, which only renders when no repos exist at all).

## Repository kind

`Repo.kind` is one of three values (SQL `model` / `dataset` / `space`).

| Kind | Purpose | REST endpoint |
| --- | --- | --- |
| `model` | model weights + model card | `POST/GET/PATCH/DELETE /api/repos` |
| `dataset` | dataset files + README | `POST/GET/PATCH/DELETE /api/repos` |
| `space` | Spaces metadata (v1, static page) | `POST/GET/PATCH/DELETE /api/spaces` |

The same owner can have a `model` and a `dataset` with the same name —
the UNIQUE constraint is `(owner_id, kind, name)`, so different `kind`
values don't collide.

Create examples:

```bash
# Model
curl -X POST -b cookies.txt -H 'Content-Type: application/json' \
  -d '{"name":"ll-7b","kind":"model","visibility":"private","description":"... "}' \
  https://models.example.com/api/repos

# Dataset
curl -X POST ... -d '{"name":"wiki-en","kind":"dataset", ...}' \
  https://models.example.com/api/repos

# Space
curl -X POST ... -d '{"name":"demo","sdk":"gradio", ...}' \
  https://models.example.com/api/spaces
```

`kind` cannot be changed after creation (`PATCH` only exposes
`visibility` / `description`). A Space's `sdk` is also immutable in v1 —
it is the contract about what runtime the repo expects.

## Visibility

- `private` — only the owner and admins can read / write
- `public` — anyone (including anonymous) can `git clone`

Anonymous clients can only:

- `git clone` / `git pull` / `git fetch` public repos (PULL only)
- `GET /api/repos`, `GET /{owner}/{name}` pages (no 404 leakage)

Anonymous `clone` against a private repo triggers a WWW-Authenticate
challenge; even with a valid PAT, non-owners get `403 Forbidden`. See the
visibility matrix in [security.md](security.md) and
[architecture.md](architecture.md).

## First push

```bash
cd my-model
git init
git remote add origin https://models.example.com/alice/my-model.git
git add .
git commit -m "initial"
git push -u origin main
```

Steps the server runs on `git push`:

1. URL → `(owner, name)` → look up the `Repo` row (404 if missing)
2. `Authorization: Basic ...` → match username / PAT → resolve the `User`
3. `authorize(user, repo, owner, PUSH)` — must be the owner or an admin
4. `check_push_allowed(session, owner, Content-Length)` — quota overflow
   → 413
5. WSGI↔ASGI adapter → dulwich handles the pack → response
6. On success (2xx):
   - Acquire `REPO_LOCKS.acquire(owner, name)` for per-repo serialization
   - Insert a `Revision` row for each newly advanced `refs/heads/*`
   - Refresh `Repo.size_bytes`
   - Increment `UserUsage.used_bytes` by the delta (clamped to zero)
   - Record `AuditLog(action="repo.push", detail=...)`

LFS requests don't go through the regular push pipeline — they go through
a separate dispatcher
([`git_smart/lfs.py`](../src/outo_models/git_smart/lfs.py)). See
[LFS usage](#lfs-usage-v2) below.

## Quota 413

`check_push_allowed` returns 413 immediately when
`used + incoming > max_bytes`. The response body is a plain-text English
message (`QuotaExceededError`).

```
HTTP/1.1 413 Request Entity Too Large
Content-Type: text/plain; charset=utf-8

quota exceeded: used=12582912000 + incoming=2147483648 > max=10737418240
```

Resolutions:

- Delete unused repos (`DELETE /api/repos/<owner>/<name>` or via the UI)
- Ask the operator for a quota bump
  (`outo-models admin quota set <name> 50GiB`)
- The hourly `quota_reconcile_job` re-measures disk usage, so you don't
  need to wait for the next tick after deleting files — the next push
  re-runs `add_usage` and corrects the drift

## LFS usage (v2)

From v2, `git lfs` is fully supported — the client workflow is unchanged
(`git lfs install`, `git lfs track "*.bin"`, `git lfs push`). The backend
is chosen via `OUTO_LFS_BACKEND` (`local` default, `s3`).

### Behavior summary

| Endpoint | Method | Handler | Notes |
| --- | --- | --- | --- |
| `/{owner}/{name}.git/info/lfs/objects/batch` | `POST` | `git_smart/lfs.py` `_handle_batch` | returns upload/download action URLs; auth + quota + size-cap checks |
| `/{owner}/{name}.git/info/lfs/objects/{oid}` | `PUT` | `_handle_put` | `local` backend only; streaming upload, sha256 verify, `add_usage` |
| `/{owner}/{name}.git/info/lfs/objects/{oid}` | `GET` | `_handle_get` | `local` backend only; 64 KiB chunked streaming |
| `/{owner}/{name}.git/info/lfs/locks*` | `*` | `lfs_not_supported` | **501** — locks land in v3 |

## Without git: `omc` and the file-transfer endpoints

Whole-repo git operations are not the only way to move data. The
`omc` CLI ([docs/omc.md](omc.md)) transfers individual files over plain
HTTP using these endpoints — which are also directly usable with `curl`:

| Endpoint | Method | What it does |
| --- | --- | --- |
| `/{owner}/{name}/resolve/{revision}/{path}` | `GET` | raw file bytes; `Range` (206) resume; ETag; LFS pointers redirect 302 to the object |
| `/api/repos/{owner}/{name}/upload` | `POST` (multipart) | commit files to the default branch without git (100 MiB/file cap) |
| `/api/repos/{owner}/{name}/files` | `GET` | one directory level of the repo tree (what `omc ls` uses) |

```bash
curl -O https://models.example.com/alice/my-model/resolve/main/README.md
```

For the `local` backend, PUT/GET are handled **same-origin**, so `git-lfs`
reuses the Basic credentials from the original clone/push with no extra
headers. For the `s3` backend, the `actions.upload` / `actions.download`
in the batch response are **presigned URLs**, so the client talks
directly to the S3-compatible endpoint — the server's PUT/GET handlers
are not invoked (and return `501` if they are), and S3 carries the
traffic.

### Client usage

```bash
# 1) One-time LFS install + track patterns
git lfs install
git lfs track "*.safetensors"
git lfs track "*.bin"
git add .gitattributes

# 2) Push as usual — git-lfs automatically calls the batch API
git push -u origin main
# 3) Pull on another machine, also as usual
git clone https://models.example.com/alice/ll-7b.git
git lfs pull
```

Basic auth is identical to normal clone/push — username + PAT. See
[Authentication: Basic Auth = username + PAT](#authentication-basic-auth--username--pat)
for details.

### Error codes

`/info/lfs/objects/batch` expresses almost every error as **per-object**:
one object's failure does not fail the whole batch. Example response:

```json
{
  "transfer": "basic",
  "objects": [
    { "oid": "aaaa…", "size": 1048576,
      "actions": { "upload": { "href": "…", "expires_in": 3600 } } },
    { "oid": "bbbb…", "size": 2147483648,
      "error": { "code": 413, "message": "object exceeds per-object limit 107374182400 bytes (raise OUTO_LFS_MAX_OBJECT_BYTES ...)" } },
    { "oid": "cccc…", "size": 5242880,
      "error": { "code": 413, "message": "quota exceeded: used=… + incoming=… > max=…" } }
  ]
}
```

Status codes the batch endpoint itself may return:

| Code | Meaning | Trigger |
| --- | --- | --- |
| `200` | OK — the client iterates the entries and inspects each result |
| `406 Not Acceptable` | `Accept` header missing `application/vnd.git-lfs+json` |
| `415 Unsupported Media Type` | `Content-Type` is not LFS |
| `413 Payload Too Large` | batch body exceeds the 1 MiB cap, or PUT's `Content-Length` exceeds `OUTO_LFS_MAX_OBJECT_BYTES` |
| `422 Unprocessable Entity` | batch JSON parse failure, oid not 64-char hex, bad operation/`transfers` |
| `401 Unauthorized` | Basic credentials missing / invalid |
| `403 Forbidden` | authenticated but not authorized (private repo + non-owner) |
| `404 Not Found` | repo missing, or `GET /objects/{oid}` with a missing object |
| `500 Internal Server Error` | configuration error (e.g. `OUTO_LFS_BACKEND=s3` with `OUTO_S3_ENDPOINT` empty) |

The locks endpoints (`/info/lfs/locks/*`) always respond with:

```
HTTP/1.1 501 Not Implemented
Content-Type: application/json
Cache-Control: no-store

{"error": "Git LFS locks are not supported yet", "docs": "/docs/git-lfs"}
```

### Backend configuration (`OUTO_LFS_BACKEND`)

Default is `local`. `local` shards objects to
`OUTO_DATA_DIR/lfs/<aa>/<bb>/<oid>` — no extra setup. To use an
S3-compatible store (such as MinIO), fill in the following per the S3
backend description in [`architecture.md`](architecture.md#lfs-request-flow):

```yaml
# /etc/outo-models/config.yaml (excerpt of the relevant keys)
lfs_backend: s3
s3_endpoint: http://minio.local:9000
s3_bucket: outo-lfs
s3_region: us-east-1
# Inject OUTO_S3_ACCESS_KEY / OUTO_S3_SECRET_KEY via env vars, not YAML
s3_prefix: lfs
s3_presign_ttl_seconds: 3600
```

Migration steps:

1. Create the `outo-lfs` bucket in MinIO and mint an access key / secret
   key
2. The MinIO daemon on a separate host must be reachable as `s3_endpoint`
   from the `outo-models` container's network — the network setup is the
   host's responsibility
3. Set `lfs_backend: s3` in `config.yaml` and restart
4. If you have existing local LFS objects, copy them to MinIO with
   `mc cp --recursive` and keep the same oid layout at
   `<s3_prefix>/<aa>/<bb>/<oid>` to stay compatible

See the [MinIO documentation](https://min.io/docs/minio/linux/index.html)
and [security.md §LFS auth model](security.md#lfs-auth-model) for more.

## Raw file downloads (`/{owner}/{name}/resolve/...`)

The `resolve` endpoint serves a single file at a given revision without
the git pack-protocol overhead:

```
GET /{owner}/{name}/resolve/{revision}/{path}
```

`revision` may be a branch name, a tag, or a full 40-character commit
SHA. The server walks the tree from the named revision and streams the
matching blob back. The response is the Hugging Face-compatible shape:

| Header | Value |
| --- | --- |
| `Content-Length` | blob size in bytes |
| `Accept-Ranges` | `bytes` |
| `ETag` | the blob's git SHA-1 in double quotes |
| `Content-Type` | by extension: `.md` → `text/markdown; charset=utf-8`, `.txt` → `text/plain; charset=utf-8`, `.json` → `application/json`, etc. Default is `application/octet-stream`. |

Range requests are honoured: `Range: bytes=start-end` returns `206
Partial Content` with the exact byte window in the `Content-Range`
header. Invalid ranges (start past the end, reversed window, etc.)
return `416` with `Content-Range: bytes */<size>`.

LFS pointer files (`version https://git-lfs...` followed by
`oid sha256:<64-hex>` and `size <N>` lines) are detected on-the-fly and
redirect (302) to the existing LFS GET endpoint
(`/{owner}/{name}.git/info/lfs/objects/{oid}`), so a CLI asking for an
LFS-backed file transparently receives the actual object.

Visibility and auth match the rest of the API: anonymous callers can
resolve files in public repos; private repos require either a session
cookie or HTTP Basic auth with a Personal Access Token (the same PAT
the git smart-HTTP service uses). 404 — not 403 — for unauthorized
private-repo access, so the endpoint does not leak existence.

The endpoint streams blob bytes in 64 KiB chunks so a 500 MiB blob
does not sit in memory.

## Server-side upload (`POST /api/repos/{owner}/{name}/upload`)

The upload endpoint lands one or more files as a single commit on the
repo's default branch without going through the git smart-HTTP pack
protocol. Request:

```
POST /api/repos/{owner}/{name}/upload
Content-Type: multipart/form-data
Authorization: Bearer <PAT with write scope>     (or session cookie)

--boundary
Content-Disposition: form-data; name="message"

add weights
--boundary
Content-Disposition: form-data; name="path"

docs
--boundary
Content-Disposition: form-data; name="files"; filename="weights.bin"
Content-Type: application/octet-stream

<binary bytes>
--boundary--
```

* `message` (optional) — commit message.
* `path` (optional, default `""`) — directory prefix the files are
  written under; subdirectories inside the path are created on demand.
* `files[]` — one or more file parts; each part's `filename` may include
  `/`-separated subpaths (`docs/intro.md`, etc.).

Response (200):

```json
{
  "commit_sha": "abcdef...",
  "files": ["docs/weights.bin"],
  "message": "add weights"
}
```

Validation:

* Path traversal (`..`, absolute paths, empty segments) → **422**.
* Empty `files[]` → **422**.
* Any single file > **100 MiB** → **413** with the hint
  `use git+lfs for larger files` (matches the per-object cap policy).
* Sum of file bytes > user's remaining quota → **413** with the same
  LFS hint.

Auth: session cookie OR `Authorization: Bearer <PAT>` carrying the
`write` (or `repos:write`) scope. **401** for anonymous or read-only
PATs; **403** for an authenticated non-owner (admin always succeeds);
**404** when the repo does not exist or is private + invisible.

The endpoint writes a `Revision` row, a `repo.upload` `AuditLog` entry,
refreshes `Repo.size_bytes` and `UserUsage.used_bytes`, and serializes
against concurrent pushes via the per-repo
`RepoLockRegistry.REPO_LOCKS`.

## Concurrency

- Per-repo `asyncio.Lock` (`RepoLockRegistry.REPO_LOCKS`) serializes
  concurrent pushes against the same repo — dulwich's on-disk state and
  the DB's `Revision` / `UserUsage` stay consistent
- Pushes against different repos proceed in parallel
- The hourly `quota_reconcile_job` re-measures `disk_usage` for every user
  and corrects any `UserUsage` drift

## Next steps

- [spaces.md](spaces.md) — creating a Space repo
- [admin.md](admin.md) — quota / ban operations
- [security.md](security.md) — authentication mechanisms in detail
