# Changelog

Every public-interface change to `outo-models` is recorded here. Per
AGENTS.md §2.8, CLI flags / REST endpoints / environment variables stay
backwards-compatible, and breaking changes ship with a migration guide.

## v0.8.1 — file transfer performance (dev build)

`v0.8.0-dev` was tagged on a commit whose `tests/unit/test_resolve_streaming.py`
read `refs/heads/main` directly; on a runner whose git `init.defaultBranch` is
`master` all 15 cases failed, so the image was never built. The test now
resolves the tip through `HEAD`. Same content as v0.8.0 plus that fix.

## v0.8.0 — file transfer performance

No public interface was removed or renamed. One flag was added
(`omc upload --max-workers`); everything else is internal.

### Changed

- **`git clone` / `git fetch` stream their response.** The git smart-HTTP
  bridge runs dulwich in a worker thread and forwards pack bytes through a
  bounded hand-off instead of buffering the whole pack, and the side-band
  writer no longer re-copies the remaining payload for every frame. A
  256 MiB clone went from 333 s to 24.8 s; a 64 MiB clone from 25.3 s to
  6.1 s. See [git-repos.md](git-repos.md).
- **`/{owner}/{name}/resolve/...` inflates a blob once, not four times.**
  The size comes from the object header, the LFS pointer sniff is skipped
  for blobs above 4 KiB, and the window iterator no longer re-copies its
  buffer per chunk. Time to first byte on a 256 MiB blob: 12.4 s to 3.0 s;
  throughput 18.5 to 65.7 MiB/s.
- **Uploading a file no longer clones the whole repository.** The temp
  worktree borrows the bare repository's objects through alternates and
  materializes only the paths the upload writes; the clone → write → add →
  commit → push shape is unchanged. A 1 MiB upload into a 200 MiB
  repository: 12.65 s to 0.06 s.
- **The local LFS backend writes and hashes off the event loop** and its
  GET read-ahead is bounded, so a slow client can no longer make the server
  buffer a whole object (374 MiB peak to 189 MiB on a 256 MiB GET consumed
  at ~8 MiB/s). 4 concurrent 128 MiB PUTs: 3.79 s to 2.84 s. The LFS GET
  response now carries `ETag` and an immutable `Cache-Control`. See
  [git-repos.md](git-repos.md).
- **`omc` uploads LFS objects in parallel** (default 4, new
  `--max-workers`), hashes large files in parallel, skips files that are
  already complete on disk, and writes download chunks off the event loop.
  4 x 150 MiB shards: 10.8 s to 1.7 s; a repeated download 0.44 s. See
  [omc.md](omc.md).

## v0.7.0 — FlatPlanet web UI

### Changed

- **The server-rendered web UI now uses the FlatPlanet design system.** The
  five upstream stylesheets are vendored verbatim under
  `assets/static/flatplanet/`, a small shell stylesheet (`app.css`) carries
  the page-shell glue and the Pretendard font faces, and the dark theme
  follows the operating system through a `data-theme` attribute set by a
  blocking `theme.js` in `<head>` (no toggle, nothing stored in
  `localStorage`). Every page was migrated: shell, home, catalogs, repo,
  profile, forms, Posts, admin. Visible copy, routes, form fields, element
  ids, CSRF handling and the JavaScript hooks (`copy-btn`,
  `data-copy-target`, `data-modal`, `data-modal-close`) are unchanged. No
  public interface was removed or renamed. See
  [design.md](design.md).

### Added

- `GET /static/flatplanet/{filename}` serves the vendored FlatPlanet
  stylesheets — `.css` only, with the same traversal guards and
  `Cache-Control: public, max-age=3600` as `/static/{filename}`.
- `GET /static/{filename}` now also accepts `.css`, for the shell
  stylesheet `app.css` (packaged asset only; the `.js` / `.svg` allowlist
  and traversal guards are unchanged).

### Removed

- The retired `디자인.md` design spec (BLP Minimal Tile) is deleted. Nothing
  in the code, the tests or the documentation referenced it any more, and
  [design.md](design.md) is the reference for the design system the UI now
  uses.

## v0.6.21 — the translated GPU fallback carries the hook effects too

### Fixed

- **`nvidia-smi` now works in a Space delivered through the translated GPU
  fallback, with no manual step.** A rootless podman 4.x drops the host's
  `cdiVersion: 0.7.0` NVIDIA spec out of its CDI registry, so the GPU is
  delivered through the server's own translation of `containerEdits`. That
  translation covered `deviceNodes` / `mounts` / `env` / `additionalGids` and
  dropped the spec's OCI hooks — which is why `nvidia-smi` still failed with
  exit 12, `NVIDIA-SMI couldn't find libnvidia-ml.so library`: only the
  versioned library file was mounted, the SONAME symlink
  (`libnvidia-ml.so.1` → `libnvidia-ml.so.580.178.04`) the loader resolves by
  name did not exist, and nothing registered the injected library folders with
  the dynamic linker. Those two effects are exactly what the spec's
  `create-symlinks` and `update-ldcache` hooks do, so the translation now
  reproduces them:
  - each `create-symlinks --link <target>::<link>` pair (target first, link
    second) becomes a read-only bind mount of `<target>` **at** `<link>`, with
    a relative `<target>` resolved against the link's directory and a mounted
    path re-pointed at that mount's real host `hostPath`;
  - every `update-ldcache --folder` is prepended (deduplicated, order
    preserved) to `LD_LIBRARY_PATH`, keeping any value the spec itself set.

  Both the `nvidia-cdi-hook <cmd>` and the legacy `nvidia-ctk hook <cmd>`
  argument spellings are accepted. `disable-device-node-modification` is a
  documented no-op and is skipped silently. The delivery note is now precise:
  it names the hook **command** (`enable-cuda-compat`, `chmod`,
  `update-application-profile`, an unknown or malformed hook) instead of only
  the lifecycle stage, and only names the hooks whose effects were really not
  delivered — a spec whose hooks are fully translated leaves no note at all.
  Hooks still never fail the delivery: anything untranslatable costs fidelity
  and is reported, not raised. No public interface changed.

## v0.6.20 — the translated GPU fallback carries `additionalGids`

### Fixed

- **A CDI spec that requests `additionalGids` no longer blocks GPU delivery.**
  The live `nvidia-ctk cdi generate` output asks for the video/render
  supplementary GIDs, and the translated fallback refused the spec outright
  (`CDI device '0' requests 'additionalGids', which the resolver cannot
  account for`, code `space_gpu_cdi_unresolved`) even though a container
  create body *can* express them: the spec's `additionalGids` are now
  translated into the body's `groups` field
  (`specgen.SpecGenerator.Groups` → `libpod.WithGroups`), merged across the
  spec-wide and per-device edits with duplicates dropped. On podman 4.x this
  is strictly more faithful than Podman's own CDI path, whose vendored parser
  does not know the key and drops it silently. Integers and numeric strings
  are both accepted; a malformed entry still fails loudly, as does any
  genuinely unknown edit key.

## v0.6.19 — the GPU ladder covers the start stage too

### Fixed

- **GPU delivery now falls back when Podman refuses the START, not only
  when it refuses the create.** Podman does not resolve CDI at create time:
  `libpod.WithCDI` only stores the qualified device names, and the registry
  lookup happens in `generateSpec()` when the container starts. On a host
  whose older `containers/common` dropped the newer `cdiVersion` spec out of
  its CDI registry, the create therefore succeeded and the start answered
  `setting up CDI devices: unresolvable CDI devices nvidia.com/gpu=0` — the
  server's create-only retry never ran. The delivery ladder now wraps
  create *and* start as one unit, so such a host gets the same single retry
  with the spec's `containerEdits` translated into `devices` / `mounts` /
  `env` (the half-created container is removed first, since its name would
  block the retry). Dropped OCI hooks still surface as a note in the Space
  runtime message, and a second refusal still ends in the rich
  `space_gpu_cdi_unresolved` diagnosis.

## v0.6.18 — the GPU delivery never gives up

### Fixed

- **The GPU delivery now works on hosts whose podman drops the CDI
  spec.** Older podman CDI parsers can reject a newer `cdiVersion`
  spec (a 0.7.0 spec on podman 4.x), and the registry then answers
  `unresolvable CDI devices` for a device the file plainly defines.
  Delivery is a ladder now: podman's own CDI resolution first (hooks
  included), then — on any create refusal — one retry with the spec
  edits translated into `devices` / `mounts` / `env`, then the rich
  diagnostic. Where the OCI hooks could not be translated they are
  dropped with a visible note in the Space runtime message instead of
  silently.

## v0.6.17 — the CDI names the specs define

### Fixed

- **The GPU delivery now sends the exact device names the CDI specs
  define.** Podman's registry matches names exactly, while our lookup
  accepted `gpu-0` / `0` aliases — so a `gpu-0`-shaped spec satisfied
  our resolver but podman refused `nvidia.com/gpu=0` with "unresolvable
  CDI devices". The delivery now looks up the spec's own `name` and
  sends `nvidia.com/gpu=<that>` (and `gpus: [<that>]` on podman >= 6),
  so every spelling (`0`, `gpu-0`, `GPU-<uuid>`, `all`) resolves. An
  assignment no spec defines fails before the create with the
  resolver's report of the defined names.

## v0.6.16 — podman resolves the CDI names

### Fixed

- **The GPU fallback no longer translates CDI specs itself.** On podman
  < 6.0 the create body carried the server's own translation of the host
  specs (`devices` / `mounts` / `env` merged field by field), which
  silently dropped every edit the translation had no field for — OCI
  hooks included — so a real `nvidia-ctk` spec failed with `CDI device
  '0' requests 'hooks', which cannot be translated into a podman create
  body`. The body now carries CDI qualified names
  (`devices: [{"path": "nvidia.com/gpu=0"}]`), which is podman's own CDI
  path: `specgen.ExtractCDIDevices` → `libpod.WithCDI` →
  `registry.InjectDevices` applies the complete `containerEdits`, hooks
  included, server-side. Podman >= 6.0 keeps the `gpus` field.

### Changed

- **The spec reader became a failure diagnostic.** Since podman resolves
  the names itself, the local-then-host ladder runs only after podman
  refused the create, and its result only decides what the error says: a
  failed resolution raises `space_gpu_cdi_unresolved` with the resolver's
  report (kinds, defined devices, per-directory probe) *and* podman's own
  message appended; a successful one re-raises podman's error unchanged,
  because then podman is the authority. Error codes, the assignment-name
  normalization, and the helper-container mechanics are unchanged.

## v0.6.15 — real CDI specs resolve

### Fixed

- **The GPU fallback now reads real CDI spec files.** The parser
  assumed `devices` was a name-keyed map, but the canonical CDI schema
  (what `nvidia-ctk cdi generate` writes) declares a list of `{name,
  containerEdits}` entries — so the self-healing host read found the
  specs, matched the kind, and still reported every device as
  undefined. Both shapes are accepted now, device names match
  bidirectionally (`gpu-0` resolves `0` and vice versa), exact names
  win over normalized aliases, and the missing-device error lists the
  defined names.

## v0.6.14 — the GPU fallback self-heals

### Added

- **The GPU CDI resolution self-heals without the mount plumbing.**
  The podman < 6.0 GPU fallback read the CDI specs from the server
  container's own filesystem, so a deployment where the spec mounts were
  never forwarded — an older CLI shim, a dropped mount on recreate, a
  hand-rolled quadlet unit — failed with
  `space_gpu_cdi_unresolved` even though the host had valid specs and the
  user had a GPU assigned. Resolution now has two steps: the local read
  first (unchanged, free, and still the fast path), then, only if that
  finds nothing, the same **host** directories are read through the
  Podman socket with a throwaway `outo-cdi-probe-<random>` container of
  the Space's own image that bind mounts them read-only and cats the
  specs out through the logs endpoint. No new flag, no new environment
  variable, no image pull, and the helper is removed right after. When
  both steps fail, the `space_gpu_cdi_unresolved` error now states that
  both resolution paths were attempted, which rules the mount plumbing
  out and leaves only "no specs on the host" or "unknown GPU id".

### Fixed

- **The unresolved-CDI-spec error now diagnoses itself.** "No spec of
  kind `nvidia.com/gpu`" named the searched directories but not what the
  resolver found in them, so specs that were never mounted, specs that
  were mounted but unparseable, and specs of a foreign kind produced the
  same message. The error code is unchanged; the message now appends one
  line per searched directory with the observed state
  (`present, N readable specs, kinds: …`, plus an `(N unreadable)` count
  when spec files failed to parse, or `missing` / `unreadable` /
  `not a directory`).

## v0.6.13 — the server container can read the CDI specs

### Fixed

- **The GPU fallback now actually reaches the CDI specs when the CLI
  runs through the shim.** `outo-models start` always runs inside the
  shim's container, where host paths like `/etc/cdi` are invisible, so
  the server container never received the spec mounts and every
  podman<6 host failed with `space_gpu_cdi_unresolved` even with valid
  specs installed. The shim now probes the host directories and
  forwards them as `OUTO_CDI_DIRS` (the same host-truth channel as
  `OUTO_PODMAN_SOCK`), `outo-models update` carries the value into the
  container recreation, and `start` uses the entries verbatim as
  read-only mounts. The unresolved-spec error now names the full
  recovery: generate the specs, refresh `install-cli.sh`, then
  `outo-models update`.

## v0.6.12 — GPUs work on every Podman version

### Fixed

- **GPU assignments now reach the container on Podman 4.x and 5.x.**
  The create body's `gpus` field only exists in Podman 6.0+; older
  versions silently ignored it, so assigned GPUs never injected
  anything. Older hosts now get a server-side CDI fallback: the runtime
  resolves the device specs from `/etc/cdi` and `/var/run/cdi` (mounted
  into the server container by `outo-models start`) and injects the
  equivalent devices, mounts and environment. Podman 6.0+ keeps the
  `gpus` path unchanged, and a missing CDI spec fails loudly with
  `space_gpu_cdi_unresolved` instead of silently starting without a
  GPU.

## v0.6.11 — starting a Space replaces its container

### Fixed

- **`start` is idempotent for container-backed Spaces.** Starting a
  Space whose container already existed (after a stop, or after a
  redeploy) used to fail with Podman's "container name ... is already
  in use". The runtime now removes the existing container and
  recreates it — after the image build, so a failed build keeps the old
  container serving — and reclaims the same host port.

## v0.6.10 — the Space run proxy can reach Space containers

### Fixed

- **The server container now runs host-networked (`--network=host`).**
  The run proxy targets `http://127.0.0.1:<host_port>`, where rootless
  portmappings bind each Space, but the server container used to run in
  its own network namespace — a different loopback — so every
  non-static Space answered `proxy_unreachable` ("All connection
  attempts failed"). The `-p` port mappings are gone with it: under
  host networking Caddy binds :80/:443 directly on the host, and the
  `ports` config still drives the low-port preflight.

## v0.6.9 — Space containers actually start on Podman

### Fixed

- **The Space container-create request now matches the libpod
  `SpecGenerator` schema.** It used to mix Docker-API field names into
  the libpod endpoint: `env` arrived as a list, failing every start with
  `decode(): json: cannot unmarshal array into Go struct field
  SpecGenerator.env of type map[string]string`, and `hostConfig` /
  `exposedPorts` were silently ignored — so port bindings, the restart
  policy and GPU devices never applied. The body now sends `env` as a
  map, numeric `portmappings` bound to `127.0.0.1`, `restart_policy`
  as a string, and GPU assignments through the `gpus` CDI identifier
  field.

## v0.6.8 — update fails loudly on a stale CLI shim

### Fixed

- **`outo-models update` no longer crashes with
  `statfs /run/podman/podman.sock: permission denied` on a stale host
  shim.** When the installed CLI shim predates `OUTO_PODMAN_SOCK`
  forwarding, the update script used to hand the container-side
  `/run/podman/podman.sock` mount point to the host engine as a bind
  source. It now aborts before the container swap with an actionable
  message (re-run `install-cli.sh`, then `outo-models update`), and the
  running server container is left untouched. Host-shell socket probing
  and the pull/migrate steps are unchanged.

## v0.6.7 — Admin web dashboard, update recreates the container

### Added

- **A full admin web dashboard at `/admin`.** It is no longer the
  pending-signups page: it has three tabs, `signups` (rendered by
  default), `users`, and `audit`, reachable through `GET /admin` and
  `GET /admin/{tab}`. An unknown tab returns
  `404 {"error":"not_found"}`. Every admin feature the CLI and the REST
  API already exposed is now on the page: approve / deny-with-reason,
  per-user quota editing (human sizes such as `500GiB`), per-user GPU
  assignment (comma- or whitespace-separated ids; an empty field clears
  the assignment), and ban / unban with a reason, including the rails
  that forbid self-bans and banning another admin (disabled controls plus
  a `forbidden` flash). The users tab filters by status
  (`?status=approved|pending|denied|banned`) and pages with `?page=` (50
  rows per page); the audit tab filters by `?action=` and `?limit=`
  (1..500). All writes go through
  `POST /admin/users/{username}/{action}` (CSRF double-submit) into the
  same domain services the REST API uses, and answer with a `303` and a
  flash: `?<noun>_saved=1`, or `?<noun>_error=<code>&message=…` carrying
  the `OutoError` `.code` (`validation_failed`, `conflict`, `forbidden`,
  …) with `internal_error` reserved for unexpected failures. A role-gated
  "Admin" entry now appears in the profile dropdown. The `/api/admin/*`
  REST API is unchanged and remains the CLI's transport.
  Docs: [admin.md §0](admin.md#0-web-dashboard).

### Changed

- **`outo-models update` now RECREATES the server container instead of
  restarting it.** The script pulls the image, runs `server migrate` in a
  throwaway container of the new image, and then runs `start` **from the
  new image** through the host podman, mirroring the host CLI shim's
  mount set (`--network=host --userns=keep-id`, `/etc/outo-models`, the
  data volume, and the host Podman socket with `OUTO_PODMAN_SOCK` /
  `OUTO_PODMAN_SOCKET` forwarded). `podman restart` reuses the old
  container spec, so an update-only upgrade kept a container without the
  socket mount and container-SDK Spaces stayed broken
  (`Cannot connect to the Podman socket`); the recreate is what makes the
  socket mount survive an upgrade. `start` creates or replaces the
  container, so the old "container missing → run it manually" branch is
  gone. Docs: [cli.md §update](cli.md#update).

- **GPU CDI device names are normalized when the runtime consumes them.**
  Stored assignments stay verbatim (`list[str]`, e.g. `gpu-0`), but
  `_cdi_device_name` maps `gpu-0`, `gpu-01`, and `0` to the device
  `nvidia.com/gpu=0`, while `GPU-<uuid>` and every other form pass
  through unchanged. Docs: [admin.md §5](admin.md#5-gpu-assignment).

### Internal

- **`parse_human_bytes` moved to `outo_models.utils.humanbytes`** and is
  re-exported from `outo_models.cli`, so existing imports and the CLI /
  REST contract are unchanged.

## v0.6.6 — Spaces Runtime tab, automatic Podman socket mount

### Added

- **The Space Runtime tab is now the default Space view.** Opening
  `/{owner}/{name}` for a `kind=space` repo lands on a Hugging Face
  Spaces-style **Runtime** tab: a full-viewport iframe of the
  path-relative `/spaces/{owner}/{name}/run/`, a big Start / Stop button,
  and a large error panel that takes over the run area when the state is
  `failed`. The old right-sidebar runtime tile is gone from that tab; a
  compact status tile stays on the card / files / community tabs.
- **Two new routes.** `GET /{owner}/{name}/runtime` (Spaces only; a model
  or dataset repo gets `404`) and `GET /{owner}/{name}/card` (the README
  card tab for a Space). Tab order for a Space is
  `Runtime | Space card | Files | Community | Settings`; non-space repos
  keep `Model card | Files | Community | Settings`.
- **Start / stop form outcomes are no longer swallowed.** Both forms
  redirect back with query parameters instead: `?started=1` / `?stopped=1`
  on success, and `?runtime_error=<code>&message=<url-quoted>` on failure.
  `<code>` is the `OutoError` `.code` (e.g. `podman_unreachable`,
  `space_build_failed`, `runtime_disabled`) or `internal_error`.
- **`outo-models start` now mounts the host Podman socket into the server
  container automatically** — `-v <host-socket>:/run/podman/podman.sock:ro`
  and `-e OUTO_PODMAN_SOCKET=/run/podman/podman.sock`. The host path comes
  from the new `OUTO_PODMAN_SOCK` (forwarded by the `install-cli.sh` shim)
  or a rootless-first probe. This fixes
  `Podman API call failed: [Errno 2] No such file or directory` on default
  installs and makes the container SDKs (`docker` / `gradio` /
  `streamlit`) work out of the box. When nothing is found, `start` prints
  `[note] no Podman socket found — Spaces container SDKs (docker/gradio/streamlit) stay unavailable until a Podman socket is mounted.`
  and the shim warns when only a rootful socket exists. Deployments that
  launch the container themselves (quadlet, bare `podman run`) must mount
  the socket themselves.
- **A scoped framing relaxation for the Space run proxy.** The whole site
  keeps `X-Frame-Options: DENY` and `frame-ancestors 'none'`; only
  `/spaces/{owner}/{name}/run/**` is exempt, sending
  `X-Frame-Options: SAMEORIGIN` and a CSP of `frame-ancestors 'self'` with
  no script directives. The framed document is user-supplied app content
  whose scripts must run, and its container code is already trusted at
  that level. Upstream framing headers are stripped from proxied
  responses. See [security.md](security.md).

### Fixed

- **`sdk: static` Spaces no longer report a bogus `failed` state.** They
  never consult Podman: the site is exported → `running`, otherwise
  `stopped`. `POST /api/spaces/{owner}/{name}/stop` on a static Space
  returns `stopped` without touching Podman and without re-exporting.
- **A directory-style run URL falls back to `index.html`.** An empty
  trailing-slash `path` on the `static` SDK proxy now serves the exported
  `index.html` instead of erroring.

## v0.6.5 — Rootless low ports actually work

### Fixed

- **Rootless port-80 publication is now handled in all three places it
  can fail.** Previously `--cap-add NET_BIND_SERVICE` was documented as
  the fix, but it only covers Caddy's bind *inside* the container
  namespace — publishing the host port is done by the HOST-side
  `rootlessport` helper, which the capability cannot help.
  - `scripts/install-cli.sh` now reads
    `/proc/sys/net/ipv4/ip_unprivileged_port_start` after installing the
    helper scripts and, **only when the value is exactly the kernel
    default `1024`**, runs
    `/usr/local/share/outo-models/enable-low-ports.sh 80`. It reports
    which path it took; an empty read (no procfs) stays silent.
  - `outo-models start` preflights the condition before it touches any
    container and aborts with exit 1 and the error code
    `low_ports_blocked`, printing the exact host command. Detection
    **fails open**: a `podman info` error or timeout never blocks the
    start. No new flags or environment variables.
  - When `podman run` fails anyway, `start` echoes podman's captured
    output verbatim before the diagnosis block, so the
    `rootlessport cannot expose privileged port` signature now matches a
    first diagnosis rule pointing at the host sysctl.
- The container entrypoint advice and the quadlet example comments were
  corrected to describe the two layers explicitly (in-container bind vs.
  host publication). They previously implied `--cap-add
  NET_BIND_SERVICE` solved both. Quadlet deployments bypass
  `install-cli.sh` entirely and need the one-time host command themselves.

### Notes

- The entrypoint's container-side low-port warning is a heuristic about
  the container namespace and can still fire spuriously on a fresh netns.
  Known false positive; behavior unchanged. Judge by whether the server
  actually comes up.

## v0.6.4 — Posts modals actually close

### Fixed

- The comments / picker / new-post modals could not be closed: the ✕
  was a same-page fragment link, which performs no navigation, so the
  `<details>` stayed open. A tiny self-hosted `posts.js` (same CSP
  budget as clipboard.js) now closes any `details[data-modal]` via
  the ✕ button, a click on the backdrop, or Escape.

## v0.6.3 — Posts overflow fixes, long-form feed excerpts

### Fixed

- Long unbroken tokens (URLs, hashes) no longer escape their tile or
  modal: post bodies, titles, repo chips, and comment bodies use
  `overflow-wrap: anywhere`; `pre`/`code` wrap with `pre-wrap`; the
  reaction picker grid uses `minmax(0, 1fr)` cells and every modal
  overlay clips overflow — no horizontal page scrolling from popups.
- The feed shows an EXCERPT for long-form posts (whole paragraphs up
  to 400 chars + ellipsis + "Read more"); the full sanitized body
  renders only on the detail page.

## v0.6.2 — Posts UX overhaul: chips + picker, modals, markdown editor

### Changed

- **900px feed/detail**: the posts feed and post detail cap their
  content at 900px.
- **GitHub/Discord-style reactions**: the 26-glyph palette is no
  longer a button row. Posts show only APPLIED reactions as
  `emoji count` chips (click = toggle); a `+` capsule opens the
  picker popover with the full palette. Home tiles show the chip
  summary only.
- **Click-to-open posts**: post title/body areas link to the detail
  page.
- **Comments modal**: each post's Comments button opens a pure-CSS
  `<details>` overlay showing the comments immediately (eager-loaded
  in one query) plus the composer; submitting returns to the feed
  with the modal re-opened.
- **New post modal**: short-form composition happens in a modal on
  the feed (validation errors re-render the feed with the modal
  open); long-form writing navigates to a dedicated markdown editor
  page with a server-side sanitized Preview action
  (`POST /posts/preview`).

## v0.6.1 — Reaction palette expanded to 26 emoji

### Changed

- 18 glyphs added to the reaction palette: 🫪 🤓 🧐 😎 ‼️ ⁉️ ❓ ❗
  ✅ ❌ 👏 🍄 🐞 ⭐ 🌟 🔥 💧 🌝 (8 → 26 total). Migration 0006
  rebuilds the `ck_post_reactions_emoji` CHECK constraint on
  `post_reactions` so the database accepts the new glyphs; existing
  reactions are preserved.

## v0.6.0 — Posts, mixed-tile home, omc hyper-detailed help

### Added

- **Posts** — a global thread/X-style feed, separate from per-repo
  community tabs: short-form by default, optional long-form (title +
  sanitized markdown) for blogs/papers/reports, optional repository
  link chip (model/dataset/space; private-repo chips render only for
  viewers who can see the repo), 8-emoji reactions with per-user
  toggle, comments, author/admin deletion. Posts appear on the
  author's profile. Routes under `/posts`, new `Posts` nav link.
- **Mixed-tile home** — the home page no longer lists "Public
  repositories"; it interleaves trending posts (reaction count, 7-day
  window, recent fallback), top-downloaded models and datasets, and
  recently-updated running Spaces as BLP tiles with kind pills.
- **omc help overhaul** — bare `omc` and every `--help` now print a
  structured, AI-readable reference (PURPOSE / USAGE / EXAMPLES /
  EXIT CODES / NOTES, plus GETTING STARTED, CONCEPTS, COMMAND INDEX,
  CONFIG with the full env-var inventory). Bare `omc` exits 0.

### Changed

- Database schema: new `posts`, `post_reactions`, `post_comments`
  tables (migration 0005).

## v0.5.11 — Logo in README and navbar, dark mode

### Added

- **Logo**: `logo.svg` (wordmark) embedded in the README at 1000px and
  rendered in the navbar brand (image replaces the text link;
  intrinsic-ratio locked at 26px height). Served from
  `/static/logo.svg` — the static-asset allowlist now permits `.svg`
  with `image/svg+xml` (packaged asset only, traversal guards intact).
- **Dark mode**: automatic via `prefers-color-scheme: dark`. A full
  dark BLP palette overrides every color token (`--tile-bg #0E1420`,
  near-white text, brighter `--color-main` for contrast, dark `--blp-*`
  tints); `color-scheme: light dark` adapts native controls. Light
  theme values are byte-identical; repo accent `color-mix` tints adapt
  automatically. Dark palette documented in 디자인.md §3.3.1.

## v0.5.10 — File editor Cancel button

### Added

- The file editor now has a Cancel link next to Save changes: it
  abandons the edit and returns to the read-only viewer of the same
  file (view URL without `edit=1`), carrying the upload toggle state.

## v0.5.9 — Files tab: click-to-view, wide viewer, row actions removed

### Changed

- **Click a file name to open the viewer** — names are now links
  (carrying `upload=1` / `dir` context); no separate View button.
- **Per-row View / Edit / Raw URL buttons removed** (whole Actions
  column). The viewer header remains the single place for Edit
  (`?edit=1`), Open raw, and Copy raw URL — no functionality lost.
- **Wide view mode**: opening a file widens the page container to
  `min(1560px, 96vw)` via a `main--files-view` class hook, and the
  split tree column widens to `minmax(360px, 480px)` — the viewer and
  file list are no longer squeezed inside the 1000px cap.

## v0.5.8 — Files tab: one listing UI in both modes

### Changed

- The split-view left column (open when viewing a file) now renders the
  SAME `files-table` as the default Files tab — one shared Jinja macro
  (`files_listing`) instead of two divergent markups. Name / Size /
  Actions columns, LFS pills, View / Edit / Raw URL actions are
  identical in both modes; the column just compacts via scoped CSS.
  The viewed file's row gets a `files-row--active` accent highlight.
  The old compact `files-tree-list` markup and CSS are removed.

## v0.5.7 — Files tab overhaul: read-only view, split viewer, rename, media preview

### Changed

- **View is read-only for everyone** (owner included). Editing requires
  the explicit Edit action (`?edit=1`), owner/admin only; the dead
  `data-edit-target` button is gone.
- **Upload form hidden by default**; an Upload button reveals it via
  `?upload=1` (server-rendered, no JS).
- **Split viewer layout**: opening a file moves the tree into a narrow
  left column and renders the content in a large center panel
  (BLP square tiles).
- **Editor supports renaming**: a visible path input; a rename commits
  delete-old + add-new as a SINGLE git commit, rejects existing targets
  and traversal paths, and audit detail gains `rename_from`/`rename_to`.
- **Inline media preview**: `image/*` renders `<img>`, `video/*` renders
  `<video controls>` (caps: image 10 MiB, video 25 MiB; above cap →
  Download link). LFS-backed files preview through the raw URL.

### Fixed

- Latent commit bug: the upload worktree was built with
  init+fetch+checkout, which left the index empty — every commit after
  the first silently dropped prior files. Now the worktree is a
  `porcelain.clone` of the bare repo; regression tests assert prior
  files survive subsequent commits.

## v0.5.6 — Profile README, Files tab actions, clone-command copy, Spaces runtime default-on

### Added

- **Profile README**: a `<username>/<username>` repo's README.md renders
  as a tile above the repos section on the profile page (sanitized
  through the same renderer as model cards). Absent repo/README renders
  nothing.
- **Files tab actions**: per-file View (inline text viewer with raw URL
  + copy button), Edit (textarea → commit through the git backend,
  owner/admin only), Upload (file picker → commit, owner/admin only),
  and Raw URL copy via the shared clipboard module.
- **Clone command copy**: the repo header button copies the full
  `git clone https://…/<owner>/<name>.git` command, not just the URL.

### Changed

- `spaces_runtime_enabled` now defaults to **True**; installs without a
  reachable Podman socket fall back to a `failed` state with the
  operator hint on the Space page. Opt out with
  `OUTO_SPACES_RUNTIME_ENABLED=false`.

## v0.5.5 — Settings tab unified into the repo page renderer

### Changed

- The Settings tab now renders through the SAME `_render_repo_page`
  path as Model card / Files / Community — identical header, tab
  strip, panel, and sidebar chrome. The separate `settings.html`
  template is deleted. Form errors surface as redirect query params
  (`settings_error=…`) instead of a detached re-render.

## v0.5.4 — Settings fixes, HTML in model cards, picker cleanup

### Fixed

- Settings accent color always showed "None": palette entries were
  uppercase hex but the validator stored lowercase — the select
  comparison never matched. Palette values are now lowercase
  end-to-end.
- Settings page CSS was missing the shared repo-page layout rules,
  making the header/tabs/panel render broken — now embedded.
- The duplicate accent-color picker on the repo header is removed;
  color editing lives only in the Settings tab.

### Changed

- **Model card markdown now renders raw HTML** (HF parity): tables,
  images, links all work. Dangerous constructs are sanitized
  server-side: `<script>/<style>/<iframe>/<object>/<embed>/<form>/
  <link>/<meta>` tags (with content), `on*` event-handler attributes,
  `javascript:`/`vbscript:`/`data:` URLs, and `style` attributes are
  all stripped. The CSP (`script-src 'self'`) remains the second line
  of defense.

## v0.5.3 — Settings tab matches the repo page; colors render as true tints

### Fixed

- Repo accent colors render as a **14% tint** (`color-mix` over the tile
  background) on the repo header and catalog/profile cards — they
  previously painted the full-strength hex, which garished deeper
  palette entries.
- The Settings tab now renders with the same header + tab strip +
  panel layout as the other repo tabs instead of a detached form page.

## v0.5.2 — Wider profile tile, LFS-aware usage, card badges

### Fixed

- Profile tile no longer collapses — repos column widened to 2.5fr.
- Quota reconcile now counts the LFS object store (`data/lfs`), so a
  300 GiB LFS upload no longer reports as ~10 MiB used. Single-user
  servers are exact; multi-user servers get a fair upper bound until a
  per-owner object index lands.

### Added

- Catalog cards show downloads / likes / size badges (like counts
  batched in one query, no N+1).

## v0.5.1 — Settings tab, likes roster, comment replies, profile dropdown

### Added

- **Repo Settings tab** (`/{owner}/{name}/settings`, owner/admin):
  visibility, description, and accent color editing in one place.
- **Likes roster**: the community tab shows who liked the repo
  (avatar-initial chips linking to profiles).
- **Comment replies**: threaded comments (one nesting level) with a
  per-comment reply form (migration 0004, `parent_id`).
- **Profile dropdown menu** (CSS-only, CSP-safe): Profile · Usage ·
  Access tokens · Profile settings · Support · Log out.
- **Usage page** (`/{username}/usage`, self-only): quota max/used/free
  with a usage bar.
- **Support page** (`/support`): operator contact info.

### Changed

- Profile page: the repositories tile is wider (the profile tile no
  longer dominates the row).

## v0.5.0 — Profiles, activity, repo colors

### Added

- **Profile page rework**: two-tile layout — left profile tile (avatar,
  display name, @username, bio, AI/ML interest chips, external links,
  recent activity timeline) beside the repositories tile.
- **Profile editing** (`/{username}/edit`, owner-only): display name,
  bio, up to 12 interest tags, up to 8 http(s) links. Backed by
  `POST /api/users/me/profile` (migration 0003).
- **Repo accent colors**: owners pick a palette color at creation or
  from the repo page; cards and the repo header render a soft tint.
  `PATCH /api/repos/{owner}/{name}` accepts `color` (#RRGGBB or "").
- `recent_activity` helper (repo creations + pushes, newest first).

## v0.4.7 — Fix repeated-upload DivergedBranches + real LFS sizes in listings

### Fixed

- **Uploads after the first commit failed with HTTP 500** (`DivergedBranches`):
  the server-side commit worktree never pointed its local branch at the
  previous tip, so every second upload was a non-fast-forward root commit.
  The worktree now parents on the bare tip, so repeated uploads
  fast-forward.
- **LFS files listed at ~135 B** in the Files tab, the files API, and
  `omc ls`: listings now sniff LFS pointer blobs and show the declared
  real object size, with an `LFS` marker in the Files tab.
- Fractional sizes render with one decimal (`2.8 GB`, `150.0 MiB`)
  instead of integer division.

## v0.4.6 — Default user quota 500 GiB

### Changed

- `default_quota_bytes` 10 GiB → 500 GiB: modern model artifacts are
  hundreds of GiB; the old default rejected real uploads on day one.

## v0.4.5 — LFS per-object cap raised to 100 GiB

### Fixed

- The default `lfs_max_object_bytes` was 5 GiB — small enough that real
  model shards (5+ GiB safetensors) died mid-PUT with an opaque 413.
  LFS exists exactly for those files: the default is now 100 GiB
  (still configurable via `OUTO_LFS_MAX_OBJECT_BYTES`).
- The 413 body now names the configured limit and the env var; `omc`
  (0.2.2) surfaces that reason instead of a generic "too large" line.

## v0.4.4 — Footer seam is the spec'd 4px

### Fixed

- Catalog pages no longer stack the inner wrapper's bottom padding on the
  4px tile gap — the seam between the catalog tiles and the footer tile is
  exactly 4px now.

## v0.4.3 — Catalog tiles fill the page vertically

### Changed

- The catalog filter tile and results tile now stretch to fill the page
  down to the 4px gap above the footer (previously they ended at the
  content's natural height).

## v0.4.2 — Design polish: flat navbar, flush edges, catalog split tiles

### Changed

- Navbar no longer renders as a boxed tile inside the header background
  tile — its content sits directly on the header tile.
- Header/footer inner width now matches the 1000px content cap so every
  page shares one left edge (no perceived edge gaps).
- Catalog pages split into exactly two large element tiles: the filter
  tile and the results tile.

## v0.4.1 — Viewport-filling tile shell + Spaces runtime UI + clipboard fix

Release date: (unreleased — dev builds only)

### Added

- **Space runtime surface**: the repo page of a Space now shows a RUNTIME
  tile (state chip + operator guidance), owner-only Start/Stop buttons,
  and an "Open the Space" link while running.
- **Catalog search & filters**: `/models`, `/datasets`, `/spaces` gain a
  left filter panel — name/description search, owner filter, and sort by
  recent / downloads / likes.
- **Viewport-filling tile shell**: background tiles reach the viewport
  edges with 4px gaps per the BLP tiling model.

### Fixed

- Copy buttons were dead: the CSP (`script-src 'self'`) blocked the inline
  scripts. Handlers now ship as `assets/static/clipboard.js`, served by a
  dedicated route — with the `execCommand` fallback for plain-http
  internal installs.
- Textareas render square instead of capsule (BLP element rule).
- Deterministic default branch: repos created on hosts whose git config
  defaults to `master` now work consistently (HEAD pinned to `main`;
  resolve falls back for the recorded default branch).

## v0.4.0 — omc (user CLI) + file transfer endpoints

Release date: (unreleased — dev builds only)

### Added

- **`omc` / `outo-models-cli`** — the user-facing CLI (own package in
  `omc/`, PyPI `outo-models-cli`). `auth login --server` with multi-server
  credentials, `repo create/delete/list`, `ls`, resumable parallel
  `download` (`.part` + Range + ETag revalidation), folder `upload`.
- **`GET /{owner}/{name}/resolve/{revision}/{path}`** — raw file download
  with Range (206) resume support, ETag, and LFS pointer redirection.
- **`POST /api/repos/{owner}/{name}/upload`** — server-side commit of
  uploaded files (100 MiB/file cap; larger → git + LFS).
- **`GET /api/repos/{owner}/{name}/files`** — repo tree listing for
  `omc ls`.
- **release-cli.yml** — tag `vX.Y.Z-cli` publishes the CLI to PyPI via
  trusted publishing (OIDC). One-time setup: register the repo +
  workflow as a trusted publisher on the PyPI project.

### Fixed

- PAT Bearer auth on API endpoints silently rejected every token that had
  an expiry date (`expires_at IS NULL` pre-filter) — the field failure
  behind "Server rejected the token".

## v0.3.0 — Social layer + HF-style repo pages + PAT web UI

Release date: (unreleased — dev builds only)

### Added

- **Repository social layer**: likes (`RepoLike`), user follows
  (`UserFollow`), per-repo comments (`RepoComment`), and a clone/fetch
  counter (`Repo.downloads_count`) — migration `0002_social`.
- **HF-style repository page**: header (owner/name, copy-clone-URL button,
  like + follow capsules), tabs as shareable URLs (Model/Dataset card ·
  Files · Community), and a right sidebar (downloads, card metadata,
  collections placeholder, owner tile).
- **Model/Dataset card rendering**: `README.md` rendered from the bare repo
  via dulwich (markdown → sanitized HTML via mistune) with YAML
  front-matter metadata (task, license, tags, datasets, base_model,
  language) surfaced in the sidebar.
- **Files tab**: dulwich tree listing (dirs first, traversal-safe).
- **Access tokens page** (`/settings/tokens`): create/list/revoke PATs,
  token shown once with a copy button, git username+PAT usage guidance.
  This is the supported way to get git push credentials — account
  passwords are NOT accepted on git endpoints.
- **Logout**: `Log out` navbar link → confirm tile → CSRF-protected POST
  clears the session cookie.
- **UI redesign** to the BLP Minimal Tile language (`디자인.md`):
  square 2px tiles, capsule elements, BLP palette, Pretendard
  (CSP gained `font-src` for the font CDN).

### Fixed

- `start` verifies the server actually answers `/healthz` (with a
  plain-language diagnosis on failure) instead of trusting
  `podman run -d`.
- CSRF token consistency on form pages (first-visit empty token /
  reload mismatch both fixed).

## v0.2.0 — LFS · S3 · Spaces runtime

Release date: 2026-09-01

The v2 release lifts v1's metadata-only scope into something operationally
useful. All v0.1.0 public interfaces continue to work as before.

### Added features

#### Full Git LFS support

The previous version returned a 501 stub for LFS; this release replaces
it with a complete implementation.

- Four endpoints are live:
  - `POST /{owner}/{name}.git/info/lfs/objects/batch` — issues
    upload / download action URLs
  - `PUT /{owner}/{name}.git/info/lfs/objects/{oid}` — streaming upload
  - `GET /{owner}/{name}.git/info/lfs/objects/{oid}` — 64 KiB chunked
    streaming
- Authentication: reuses the Basic PAT from regular clone/push (handled
  by `git-lfs` automatically)
- Per-object errors: a single object's failure (size / quota / 404)
  does not fail the whole batch — per the LFS spec
- sha256 + size verification, then atomic rename via `os.replace`
- Symlink guard: if any segment of `_object_path` is a symlink, both
  reads and writes are rejected (cuts off path traversal at the entry
  point)
- Only `/info/lfs/locks*` remains a 501 — coming in v3
- Full flow: [git-repos.md §LFS usage](git-repos.md#lfs-usage-v2)

#### LFS backend: `local` / `s3`

[`OUTO_LFS_BACKEND`](cli.md#environment-variables) selects between two
backends.

- `local` (default): shards objects to `OUTO_DATA_DIR/lfs/<aa>/<bb>/<oid>`.
  No additional infrastructure required.
- `s3`: AWS S3 / MinIO / R2 / other S3-compatible stores. Direct upload /
  download through presigned URLs. In-house SigV4 implementation
  (path-style, MinIO compatible) — no `boto3` / `aioboto3` dependency.
  Configuration details:
  [git-repos.md §Backend configuration](git-repos.md#backend-configuration-outo_lfs_backend),
  [security.md §`s3` backend presigned URLs](security.md#s3-backend-presigned-urls).

New environment variables:

- `OUTO_LFS_MAX_OBJECT_BYTES` (default 5 GiB)
- `OUTO_S3_ENDPOINT`, `OUTO_S3_BUCKET`, `OUTO_S3_REGION` (default
  `us-east-1`)
- `OUTO_S3_ACCESS_KEY`, `OUTO_S3_SECRET_KEY`
- `OUTO_S3_PREFIX` (default `lfs`)
- `OUTO_S3_PRESIGN_TTL_SECONDS` (default 3600)

#### Spaces runtime (Podman)

The v2 runtime in [`src/outo_models/spaces/`](../src/outo_models/spaces):

- Disabled by default. Enable explicitly with
  `OUTO_SPACES_RUNTIME_ENABLED=true`.
- `OUTO_PODMAN_SOCKET` (default `/run/podman/podman.sock`) connects to
  the Podman REST API. Inside the container the socket is reached over a
  Unix domain socket (`httpx.AsyncHTTPTransport(uds=...)`).
- Lifecycle: `start` / `stop` / `restart` / `status`, with audit logs
  (`space.start` / `space.stop` / `space.restart`).
- Container naming `outo-space-<owner>-<name>`, image tag
  `localhost/outo-space-<owner>-<name>:latest`, labels
  `outo.managed=true` + `outo.space=<owner>/<name>`.
- Host ports allocated sequentially from
  `OUTO_SPACES_RUNTIME_PORT_RANGE_START..END` (default 20000..21000).
  The in-container port is fixed at `8000/tcp` and bound to `127.0.0.1`
  (no external exposure).
- GPUs: the JSON array under `web_settings(key="gpu:<username>")` is
  attached as `nvidia.com/gpu=<id>` CDI devices.
- Per-SDK behavior:
  - `static` — no container; the dulwich tree is unpacked into
    `spaces/<owner>/<name>/site/` and served through `FileResponse`.
  - `gradio` / `streamlit` — the user supplies the base image inside the
    container; the code side mirrors the `docker` SDK.
  - `docker` — rejected with `ValidationFailedError` if the repo root is
    missing a `Dockerfile` or `Containerfile`.
- Proxy `/spaces/<owner>/<name>/run/{path}` — supports all five methods
  (GET/POST/PUT/PATCH/DELETE). Only proxies when the container is
  running, to `http://127.0.0.1:<port>/<path>`. Hop-by-hop headers are
  stripped.

#### License

[LICENSE](../LICENSE) (Apache-2.0) added. v0.1.0 had no license file,
which made redistribution ambiguous; v0.2.0 makes the terms explicit
under Apache-2.0.

#### CI / image-release workflows

Two GitHub Actions are added.

- `.github/workflows/ci.yml` — main / PR trigger. Enforces ruff + mypy
  + pytest + `scripts/check-docs.sh`.
- `.github/workflows/release-image.yml` — `vX.Y.Z-stable` /
  `vX.Y.Z-dev` tag trigger. After tests pass, builds **natively per
  architecture** (amd64 on `ubuntu-24.04`, arm64 on `ubuntu-24.04-arm` —
  no QEMU), pushes per-arch tags `:X.Y.Z-<flavor>-amd64` / `-arm64`, then
  combines them into manifest lists: `:X.Y.Z-<flavor>`, `:stable` /
  `:dev`, and (for stable only) `:latest`. A plain `podman pull` on an
  ARM server resolves to arm64 automatically. Tag convention:
  [architecture.md §CI/CD](architecture.md#cicd).

### New environment variables summary

`OUTO_LFS_BACKEND`, `OUTO_LFS_MAX_OBJECT_BYTES`, `OUTO_S3_ENDPOINT`,
`OUTO_S3_BUCKET`, `OUTO_S3_REGION`, `OUTO_S3_ACCESS_KEY`,
`OUTO_S3_SECRET_KEY`, `OUTO_S3_PREFIX`, `OUTO_S3_PRESIGN_TTL_SECONDS`,
`OUTO_SPACES_RUNTIME_ENABLED`, `OUTO_PODMAN_SOCKET`,
`OUTO_SPACES_RUNTIME_PORT_RANGE_START`,
`OUTO_SPACES_RUNTIME_PORT_RANGE_END`. All have defaults, so upgrading
requires no migration.

### Migration guide

Upgrading to v0.2.0 **requires no migration steps**. The defaults for
every new environment variable preserve the v0.1.0 behavior (and LFS no
longer returns the v0.1.0 501 + roadmap message — it actually works in
v0.2.0; this is a **feature addition**, not a behavior change).

> **Note**: any client that depended on v0.1.0's LFS 501 response (e.g.
> custom download scripts) will start receiving real LFS responses in
> v0.2.0. Operators that need LFS disabled should leave
> `OUTO_LFS_BACKEND` set to `local` and block it at the proxy. There is
> no flag to disable LFS itself.

When you launch a new container without enabling the Spaces runtime (the
default), every Space behaves like v0.1.0 — `runtime.state = "disabled"`,
`/run/` returns `503 runtime_disabled`.

## v0.1.0 — Initial release

Release date: 2026-08-31

The first release of v1. Contains every core feature needed to
self-host a Hugging Face / ModelScope-style, git-based model hub.

### Install / operations

- Single `outo-models` Typer console script entry point (`console_scripts`
  in `pyproject.toml`)
- Interactive / non-interactive setup wizard (`outo-models setup`)
- Container lifecycle: `start` / `stop` / `restart` / `status`
- Image refresh + DB migration + restart (`outo-models update`)
- Three-`yes` gate on `outo-models reset` (dry-run by default, requires
  `OUTO_DESTRUCTIVE=1`)
- Podman single image (`outo-models:stable`, `outo-models:dev`) — runs
  non-root
- AGENTS.md §4 enforcement: rejects the `dev + production` combination
- Quadlet systemd unit example + opt-in host-side firewall auto-open
  unit
- Host-side scripts (`firewall-open.sh`, `update.sh`, `reset.sh`)

### DNS / TLS

- DNS provider abstraction + Cloudflare / Manual implementations
- Cloudflare mode: automatic DNS A record creation + DNS-01 ACME
  challenge
- Manual mode: English instructions + operator confirmation prompt
- Caddy (in-container, 80/443) + automatic ACME issuance / renewal
- Staging switch supported via
  `acme-staging-v02.api.letsencrypt.org/directory` (`TlsConfig.staging = True`)
- Daily `cert_renewal_job` (00:00 UTC) checks certs and nudges Caddy

### Data / DB

- SQLAlchemy 2.x async + aiosqlite (default) / Postgres-compatible
  (only swap the DB URL)
- Alembic migrations (`alembic upgrade head`)
- 9 tables: `users`, `repos`, `revisions`, `personal_access_tokens`,
  `approvals`, `user_quotas`, `user_usages`, `audit_logs`,
  `web_settings`
- Per-repo `asyncio.Lock` serializes concurrent pushes
- Hourly `quota_reconcile_job` corrects per-user usage
- Daily `audit_prune_job` (02:00 UTC) deletes audit logs older than 90
  days

### Authentication / authorization

- argon2id password hash (`time_cost=3`, `memory_cost=64 MiB`)
- PASETO v4 local PAT (plaintext never stored, only argon2id
  fingerprint)
- itsdangerous `URLSafeTimedSerializer` session cookie (`outo_session`)
- 7-day session, rotated on every login
- CSRF double-submit cookie (UI forms)
- slowapi rate limits: login `5/minute`, signup `3/minute`, git push /
  pull, API — all per-IP / per-user buckets
- Security headers auto-applied: HSTS, CSP, X-Frame-Options,
  Permissions-Policy, etc.

### git / REST

- FastAPI + REST routers: `auth`, `users`, `repos`, `spaces`, `admin`,
  `webhooks`, UI
- dulwich-backed git smart-HTTP — URL:
  `https://<domain>/<owner>/<name>.git`
- HTTP Basic auth = username + PAT
- Authorization matrix: PUSH is owner / admin only; PULL allows anonymous
  for public, owner / admin for private
- Quota overflow → `413`, LFS → `501` (stub + roadmap link)
- After push: record `Revision`, refresh `Repo.size_bytes`, reconcile
  `UserUsage`, log `AuditLog(action="repo.push")`

### Models / datasets / Spaces

- `RepoKind`: `model` / `dataset` / `space`
- `Visibility`: `public` / `private`
- Spaces v1: metadata + static pages + `SUPPORTED_SDKS = {static, gradio,
  streamlit, docker}`. Runtime reports `preview_unavailable` (v2 roadmap)

### Admin features

- Signup flow: `pending` → `approved` / `denied` (+ `unban` to take
  `banned` back to `approved`)
- `admin list` / `pending` / `approve` / `deny` / `ban` / `unban` /
  `reset-password`
- Per-user storage quota (`quota show` / `set`; accepts `10GiB`-style
  input)
- Free-form GPU ID labels (`gpu show` / `assign` / `clear`)
- Remote delegation via `--api-url` + `--token` against
  `/api/admin/*` (except `reset-password`, which is local-only)

### Docs / automation

- English docs under `docs/` (including this changelog)
- `scripts/check-docs.sh` automatically verifies CLI commands /
  environment variables / docs consistency (usable as a CI gate like
  `make lint`)
- 750+ pytest cases (unit + integration, no containers required)
- ruff + mypy strict + bandit static analysis

### Known limitations

- LFS (`git lfs`) is a 501 stub only — split large objects manually for
  now
- Spaces container runtime not supported — `runtime.state` always
  reports `preview_unavailable`
- Webhook endpoints only expose `/api/webhooks/test` — formal integrations
  land in v2
- `debugpy` / `ipython` exposure on the `dev` image is intentional
  (development image only)
- Auto-updates rely on the quadlet `AutoUpdate=registry` policy — the
  host's `podman-auto-update.timer` must be active

### Migration guide

This is the first release, so there is no prior version to migrate from.
v0.0.x does not exist.

## Next-version roadmap

- Full LFS support (`git lfs` API + chunked object store)
- Spaces v2 runtime (container isolation + build queue + resource
  limits)
- Formal webhook integration (push / repo.created / user.signup events)
- Metrics / Prometheus exporter
- Auto-update stabilization (in-place migration)

Each item bumps the minor / major version here when it ships.
