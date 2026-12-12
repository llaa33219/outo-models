# Design system

The web UI is built on **FlatPlanet**, a CSS-only design system written on
the BLP colour palette. This page describes the system *as this project uses
it*: what is vendored, what the repository adds around it, and the rules that
bind anyone editing a page under
[src/outo_models/server/templates](../src/outo_models/server/templates) or
the shell stylesheet `app.css`.

## Where it comes from

FlatPlanet is vendored from
<https://github.com/llaa33219/flatplanet-design> at commit
`237ef4b9e0b81a3509bb96139e5e7c483cf025ac`. Five stylesheets are copied
byte-for-byte from the upstream `assets/css/` directory into
[src/outo_models/assets/static/flatplanet](../src/outo_models/assets/static/flatplanet):

| File | Role |
| --- | --- |
| `tokens.css` | Raw BLP palette, semantic tokens, radii, spacing, type scale, motion, and the dark-theme override |
| `base.css` | Reset, typography, layout utilities (`fp-container`, `fp-stack`, `fp-row`) |
| `elevation.css` | The hard-shadow contract: `fp-elev` (main element), `fp-sub` (sub element) |
| `components.css`, `components-2.css` | The component classes (`fp-card`, `fp-btn`, `fp-badge`, …) |

They are never edited here. The [NOTICE.md](../src/outo_models/assets/static/flatplanet/NOTICE.md)
beside them records the source URL, the commit and the sha256 of each file.

Upstream's `flatplanet.js` is **not** vendored: its theme toggle defaults
to `light` and persists the choice in `localStorage`, which is not how this
server behaves. `theme.js` (below) supplies the theme attribute instead.

## Shell assets

Every page loads the five stylesheets in the order above, then
`/static/app.css`; `<head>` also carries one blocking script,
`/static/theme.js`. Both live in
[src/outo_models/assets/static](../src/outo_models/assets/static).

`app.css` is the only project-owned stylesheet. It contains exactly:

- The **Pretendard `@font-face` declarations**: nine weights, served from
  `cdn.jsdelivr.net` with `font-display: swap`; with no outbound connectivity
  the browser falls back to the system font stack declared on `body`.
- **Page-shell layout glue**: the flex column that keeps the footer at the
  bottom of short pages, the `.page-inner` padding, the navbar alignment that
  puts the brand on the content's left edge, and the `.nav-section` /
  `.nav-spacer` helpers.
- The **profile dropdown state**: FlatPlanet opens a dropdown through a
  JavaScript-toggled `.is-open` class, but this project ships no inline
  script, so the account menu is a native `<details>` and `app.css` maps its
  `[open]` state onto `.fp-dropdown__menu` and rotates the caret.
- Four **corrections to upstream**: dark-theme contrast (the footer, inline
  and block code, and the table-row / dropdown-item hover fills, each under a
  `[data-theme="dark"]` selector and changing colour only); rendered-markdown
  rules scoped with `:where(.fp-article)` (sizes for `h1`–`h4`, a surface for
  `<pre>` and inline `<code>`); native control resets (`fieldset`, which
  upstream's reset does not cover); and the check box outline (upstream draws
  `fp-check__box` as a borderless fill, which leaves an unchecked box with no
  visible outline on this project's white cards, so `app.css` gives it a real
  border — the one place project CSS adds a border to a FlatPlanet primitive).

Every colour, radius, spacing, border width and duration in it is an
`--fp-*` token; the other values are layout, transform and font-weight
literals (`100vh`, `0`, `100%`, `1`, `180deg`, the nine `font-weight`
numbers) and the inline-code padding (`0.05em 0.35em`). It adds no
gradient and no shadow.

Two routes in [src/outo_models/server/routers/ui.py](../src/outo_models/server/routers/ui.py)
serve these files from the packaged `outo_models.assets` directory. Both
reject a filename containing `/` or `\`, answer `404` for anything that is not
a packaged file of an allowed extension, and send
`Cache-Control: public, max-age=3600`.

| Route | Serves | Allowlist |
| --- | --- | --- |
| `GET /static/{filename}` | `theme.js`, `app.css`, `clipboard.js`, `posts.js`, `logo.svg` | `.js`, `.svg`, `.css` |
| `GET /static/flatplanet/{filename}` | The five vendored stylesheets | `.css` only, so `NOTICE.md` is not reachable |

## The five rules

These bind every line of CSS written in this repository (`app.css` and the
page-local `<style>` blocks alike).

1. **One corner radius, capped at 36px.** Everything derives from
   `--fp-radius`: `-md` 36px, `-sm` 18px, `-xs` 12px, `-pill` 36px,
   `-circle` `50%`. Nothing is larger; the only square corners upstream
   allows are on emphasis marks (`fp-badge`, `fp-code`, `fp-kbd`, `mark`)
   and on the inner edges of fused groups.
2. **Zero gradients.** No `linear-gradient`, `radial-gradient` or
   `conic-gradient` anywhere.
3. **Hard shadows only.** Every shadow is `X X 0 <ink>`: both offsets
   positive and equal, zero blur, zero spread, colour
   `--fp-shadow-color-sub`, so it always falls to the bottom-right. Depth is
   either a shadow (a *main* element such as a card, which has no border) or
   a real border (a *sub* element such as a button, which has no resting
   shadow) — never both, never a blur.
4. **Three durations.** `--fp-duration-fast` (0.1s), `--fp-duration-default`
   (0.2s), `--fp-duration-slow` (0.3s), all eased with `--fp-ease`. No other
   timing value is written.
5. **BLP colours through semantic tokens.** Project CSS contains no raw hex
   value; it reads `--fp-*` tokens (`--fp-surface`, `--fp-text`,
   `--fp-text-muted`, `--fp-accent`, `--fp-line-strong`, `--fp-tint-info`,
   the status tokens). `tokens.css` is the only place the palette appears as
   literals.

## Dark mode

Dark mode is a token override: a single `[data-theme="dark"]` block at the
end of `tokens.css` re-points the semantic tokens. The vendored stylesheets
contain no `prefers-color-scheme` media query.

The attribute comes from the operating system. `base.html` renders
`<html lang="en" data-theme="light">`, and `/static/theme.js` — a blocking
script in `<head>`, so the first paint is already right — mirrors
`prefers-color-scheme` into `data-theme`, initially and again on every change.
There is no theme toggle and nothing is written to `localStorage`: dark mode
follows the OS, exactly as it did before FlatPlanet. Since `tokens.css` alone
carries the override, a hard-coded colour would not switch with the theme.

## Using it in a template

**Chrome is a FlatPlanet primitive.** Do not write a new card, button, badge
or input; compose the ones this project already uses:

| Need | Classes |
| --- | --- |
| Surface | `fp-card` (`fp-card__header` / `__body` / `__title`), `fp-card--flat` for a card nested in a card, `fp-card--outlined` for a bordered one |
| Button | `fp-btn` with `--primary` (accent fill), `--sub`, `--ghost`, `--danger`, and a size (`--sm`, `--lg`, `--icon`, `--square`) |
| Status / label | `fp-badge` with `--neutral`, `--accent`, `--info`, `--success`, `--warning`, `--danger`; `fp-badge--dot` adds the dot |
| Tabs | `fp-tabs` > `fp-tab`, the active one with `is-active` and `aria-current="page"` |
| Table | `fp-table-wrap` > `fp-table` (`fp-table__num` on a numeric cell) |
| Form | `fp-field` (with `fp-field__label`, `fp-field__hint`) wrapping `fp-input`, `fp-select`, `fp-textarea`; `fp-check` for a checkbox or radio |
| Message / empty state | `fp-alert` with `--danger`, `--success`, …; `fp-empty` (`fp-empty__title`, `fp-empty__text`) |
| Rendered markdown | `fp-article` — it restores the list markers the reset removes |
| Overlay | `fp-modal-backdrop` > `fp-modal` (`fp-modal__header`, `__title`, `__body`, `__footer`) inside a native `<details data-modal>` |
| Smaller pieces | `fp-breadcrumb`, `fp-chip`, `fp-avatar`, `fp-code`, `fp-code-block`, `fp-kv`, `fp-kpi`, `fp-list` (`fp-list__item`), `fp-user-row`, `fp-file`, `fp-disclosure`, `fp-pagination`, `fp-meter` > `fp-progress` > `fp-progress__bar` |
| Layout | `fp-container` (1200px cap), `fp-grid` (`fp-grid--auto`), `fp-stack`, `fp-row`, `fp-btn-group`, the `fp-text-*` utilities, `fp-sr-only` |

**Hook classes come first.** An app-specific class that JavaScript or a test
locates by name is kept, unstyled, in front of the FlatPlanet classes
(`class="repo-header fp-card"`): the FlatPlanet class styles, the hook class
is only a name.

**Page-local `<style>` blocks hold layout glue only** — grid, flex,
position, width, breakpoints. They use `--fp-*` tokens, and they never
restyle a FlatPlanet primitive: no colour, radius, border or shadow on an
`fp-*` class. A heading picks its size with an `fp-text-*` utility class
rather than a rule on `h1` / `h2`.

**One accent fill per view.** `fp-btn--primary` is spent on the single most
important action of a page. A second accent element takes the accent as a
border instead: `fp-btn--sub fp-btn--sub--accent` (the navbar `New` button)
or `fp-sub--accent` on a chip.

## Accessibility

- **Focus rings are never removed.** No `outline: none` and no `outline: 0`
  in project CSS; the `:focus-visible` ring from `base.css` stays.
- **Status is never signalled by colour alone.** A state chip carries text and
  the `fp-badge--dot` dot; a button's active state adds `aria-pressed`.
- **Icon-only controls carry `aria-label`**; decorative glyphs get
  `aria-hidden="true"`.

## Upstream reference

The detailed component reference — every class, its modifiers, its markup and
the reasoning behind it — is the upstream `docs/` directory of
<https://github.com/llaa33219/flatplanet-design>: foundations, components and
usage. Its content is deliberately not copied here.
