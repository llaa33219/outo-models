"""Integration tests for the bundled static-asset routes and the
page chrome they back: the navbar logo, OS dark mode, and the vendored
FlatPlanet design system.

The `/static/{filename}` and `/static/flatplanet/{filename}` routes live
in `server/routers/ui.py` and only serve an allowlist of extensions from
the packaged `outo_models.assets.static` directory. Every assertion below
pins a behavior that has already shipped — none of these tests mock what
they verify.

Coverage:

* `TestStaticAssetSvg` — `/static/logo.svg` returns 200 with the right
  media type and SVG body. The same traversal/ext guards from the
  existing `TestStaticAssetsAndClipboardJs` class apply.
* `TestStaticAssetClipboardJs` — re-asserts the JS path still works
  (regression guard: extending the allowlist must not break the
  previous asset).
* `TestShellAssets` — the FlatPlanet shell loads: `/static/app.css`
  (the shell glue), `/static/theme.js` (mirrors the OS colour scheme
  into `data-theme`), and the vendored `/static/flatplanet/*.css`. The
  dark theme is a `[data-theme="dark"]` token override inside the token
  stylesheet — the page itself embeds no `:root` blocks any more.
* `TestFlatplanetRouteGuards` — only `.css` is served under
  `/static/flatplanet/`; other extensions and traversal attempts fail.
* `TestNavbarLogoAndThemeChrome` — every rendered page exposes the logo
  image, the `color-scheme` meta, and the theme script + token stylesheet
  that make dark mode work. These markers pin the wire-level surface of
  the shell without asserting rendered colors (which would require a
  headless browser).
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

# `app` fixture (tests/integration/conftest.py) — yields
# (TestClient, FastAPI, Settings).

FLATPLANET_CSS: tuple[str, ...] = (
    "tokens.css",
    "base.css",
    "elevation.css",
    "components.css",
    "components-2.css",
)


class TestStaticAssetSvg:
    """`/static/logo.svg` is served with `image/svg+xml` and a body
    that starts with `<svg`. The route uses an explicit extension
    allowlist (`js`, `svg`, `css`); anything else 404s."""

    def test_logo_svg_returns_200_with_svg_content_type(
        self, app: tuple[TestClient, FastAPI, object]
    ) -> None:
        client, _, _ = app
        response = client.get("/static/logo.svg")
        assert response.status_code == 200
        # Cache-Control kept the same as /static/clipboard.js.
        assert response.headers["content-type"].startswith("image/svg+xml")
        # Body is the actual packaged SVG — first non-whitespace token is `<svg`.
        body = response.text.lstrip()
        assert body.startswith("<svg")

    def test_logo_svg_body_matches_packaged_asset(
        self, app: tuple[TestClient, FastAPI, object]
    ) -> None:
        """The bytes served via `/static/logo.svg` are byte-identical
        to the asset packaged under `src/outo_models/assets/static/`.
        Catches drift between the root `logo.svg` copy and the bundled
        copy (the route reads from the package, never from the repo
        root)."""
        from importlib.resources import files

        client, _, _ = app
        response = client.get("/static/logo.svg")
        assert response.status_code == 200
        # Both bodies are bytes; equality is exact, no normalization.
        packaged = (files("outo_models.assets") / "static" / "logo.svg").read_bytes()
        assert response.content == packaged


class TestStaticAssetClipboardJs:
    """Regression guard: extending the route's allowlist to also serve
    SVG must not break the existing JS asset (still 200, same content
    type)."""

    def test_clipboard_js_still_served(self, app: tuple[TestClient, FastAPI, object]) -> None:
        client, _, _ = app
        response = client.get("/static/clipboard.js")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/javascript")
        assert "execCommand" in response.text
        assert "navigator.clipboard" in response.text

    def test_posts_js_served(self, app: tuple[TestClient, FastAPI, object]) -> None:
        client, _, _ = app
        response = client.get("/static/posts.js")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/javascript")
        assert "data-modal-close" in response.text
        assert "Escape" in response.text


class TestStaticAssetAllowlist:
    """Extension allowlist + path traversal guards must hold for any
    asset request, not just for the two well-known paths."""

    def test_unknown_extension_returns_404(self, app: tuple[TestClient, FastAPI, object]) -> None:
        client, _, _ = app
        # logo.png is NOT packaged — even if it were, .png is not in
        # the allowlist.
        assert client.get("/static/logo.png").status_code == 404

    def test_traversal_attempt_is_rejected(self, app: tuple[TestClient, FastAPI, object]) -> None:
        client, _, _ = app
        # Same guard as the JS path — the route rejects any filename
        # containing `/` or `\`, including the URL-encoded traversal
        # attempt below.
        assert client.get("/static/..%2F..%2Flogo.svg").status_code in (400, 404)
        assert client.get("/static/..%5C..%5Clogo.svg").status_code in (400, 404)


class TestShellAssets:
    """The FlatPlanet shell ships as static assets: the glue stylesheet,
    the theme script, and the vendored design-token stylesheets."""

    def _assert_css(self, response, path: str) -> None:
        assert response.status_code == 200, path
        assert response.headers["content-type"].startswith("text/css"), path
        assert response.headers["cache-control"] == "public, max-age=3600", path

    def test_app_css_served(self, app: tuple[TestClient, FastAPI, object]) -> None:
        client, _, _ = app
        response = client.get("/static/app.css")
        self._assert_css(response, "/static/app.css")
        # The shell glue is real CSS, not an empty 200.
        assert ".page-shell" in response.text
        assert "font-family: 'Pretendard'" in response.text

    def test_theme_js_served(self, app: tuple[TestClient, FastAPI, object]) -> None:
        client, _, _ = app
        response = client.get("/static/theme.js")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/javascript")
        assert response.headers["cache-control"] == "public, max-age=3600"
        # The script mirrors the OS scheme into `data-theme` — initially
        # and on change — with no toggle / localStorage (the theme
        # follows `prefers-color-scheme` only).
        assert "prefers-color-scheme: dark" in response.text
        assert 'setAttribute("data-theme"' in response.text
        assert 'addEventListener("change"' in response.text
        assert "localStorage" not in response.text

    def test_flatplanet_tokens_css_served(self, app: tuple[TestClient, FastAPI, object]) -> None:
        client, _, _ = app
        response = client.get("/static/flatplanet/tokens.css")
        self._assert_css(response, "/static/flatplanet/tokens.css")
        # Dark mode is a token override keyed on `data-theme="dark"`;
        # there is no `prefers-color-scheme` media query in the
        # stylesheets (which is why `theme.js` is required).
        assert '[data-theme="dark"]' in response.text
        assert "prefers-color-scheme" not in response.text

    def test_every_flatplanet_stylesheet_is_served(
        self, app: tuple[TestClient, FastAPI, object]
    ) -> None:
        client, _, _ = app
        for name in FLATPLANET_CSS:
            response = client.get(f"/static/flatplanet/{name}")
            self._assert_css(response, name)

    def test_flatplanet_bodies_match_packaged_assets(
        self, app: tuple[TestClient, FastAPI, object]
    ) -> None:
        """The bytes served are the vendored copies, read from the
        package (the route never reads the repo root or a CDN)."""
        from importlib.resources import files

        client, _, _ = app
        for name in FLATPLANET_CSS:
            packaged = (files("outo_models.assets") / "static" / "flatplanet" / name).read_bytes()
            assert client.get(f"/static/flatplanet/{name}").content == packaged, name


class TestFlatplanetRouteGuards:
    """Only `.css` is served under `/static/flatplanet/`, and the same
    traversal guards as `/static/{filename}` apply."""

    def test_non_css_file_under_flatplanet_returns_404(
        self, app: tuple[TestClient, FastAPI, object]
    ) -> None:
        client, _, _ = app
        # NOTICE.md IS packaged beside the stylesheets, but it is not a
        # stylesheet — the route must not serve it.
        assert client.get("/static/flatplanet/NOTICE.md").status_code == 404
        assert client.get("/static/flatplanet/flatplanet.js").status_code == 404
        assert client.get("/static/flatplanet/logo.svg").status_code == 404

    def test_missing_css_under_flatplanet_returns_404(
        self, app: tuple[TestClient, FastAPI, object]
    ) -> None:
        client, _, _ = app
        assert client.get("/static/flatplanet/no-such-sheet.css").status_code == 404

    def test_traversal_attempt_under_flatplanet_is_rejected(
        self, app: tuple[TestClient, FastAPI, object]
    ) -> None:
        client, _, _ = app
        # A filename containing `/` or `\` is rejected before any
        # filesystem access, URL-encoded or not.
        assert client.get("/static/flatplanet/..%2F..%2Flogo.svg").status_code in (400, 404)
        assert client.get("/static/flatplanet/..%2Fapp.css").status_code in (400, 404)
        # A traversal that ends in `.css` must not escape either.
        assert client.get("/static/flatplanet/..%2Fclipboard.css").status_code in (400, 404)
        assert client.get("/static/flatplanet/..%5C..%5Ctokens.css").status_code in (400, 404)


class TestNavbarLogoAndThemeChrome:
    """Every rendered page must carry the wire-level markers that make
    the navbar + OS dark mode work:

      1. The navbar `<img>` pointing at `/static/logo.svg` (so the
         wordmark renders everywhere).
      2. The `<meta name="color-scheme" content="light dark">` meta
         tag (so native controls and scrollbars adapt).
      3. The blocking `/static/theme.js` script in `<head>` plus the
         vendored token stylesheet it switches. Dark mode is a
         `[data-theme="dark"]` token override in `tokens.css`; the page
         no longer embeds `:root` blocks of its own.

    Picking a representative sample of pages keeps the test < 1s and
    still catches routing or template regressions across the page
    tree (home, catalog, forms, repo detail, profile)."""

    PAGES: tuple[str, ...] = (
        "/",
        "/login",
        "/signup",
        "/models",
        "/datasets",
        "/spaces",
    )

    def _check(self, client: TestClient, path: str) -> None:
        response = client.get(path)
        assert response.status_code == 200, path
        body = response.text
        # (1) Navbar logo image, with a stable intrinsic size so we
        # don't get layout shift on load. Both `height` and `width`
        # attrs are required by the design prompt to lock the ratio
        # before the SVG decodes.
        assert 'src="/static/logo.svg"' in body, path
        # (2) color-scheme meta — same origin navigations and native
        # controls (date pickers, scrollbars) read this.
        assert '<meta name="color-scheme" content="light dark">' in body, path
        # (3) The theme is applied before first paint by a blocking
        # script in <head>, and the token sheet it flips is loaded.
        # `<html>` carries a light default so there is never an
        # un-themed paint when scripting is unavailable.
        assert '<html lang="en" data-theme="light">' in body, path
        assert '<script src="/static/theme.js"></script>' in body, path
        assert '<link rel="stylesheet" href="/static/flatplanet/tokens.css">' in body, path
        # The page must not carry its own theme blocks any more — the
        # tokens live in the stylesheet served above.
        assert ":root {" not in body, path
        assert "prefers-color-scheme" not in body, path

    async def test_logo_image_present_on_every_page(
        self, app: tuple[TestClient, FastAPI, object]
    ) -> None:
        client, _, _ = app
        for path in self.PAGES:
            self._check(client, path)

    async def test_logo_and_dark_chrome_present_on_repo_and_profile(
        self,
        app: tuple[TestClient, FastAPI, object],
        seed_approved_user,
    ) -> None:
        client, _, _ = app
        await seed_approved_user(username="alice")
        client.post(
            "/api/auth/login",
            json={"username": "alice", "password": "correct horse battery staple"},
        )
        client.post(
            "/api/repos",
            json={"name": "shown", "kind": "model", "visibility": "public"},
        )
        client.post("/api/auth/logout")
        # The repo detail page and the profile page both render the
        # full layout (navbar + footer) — their `style` blocks must
        # not shadow the vendored tokens with a `:root` of their own.
        for path in ("/alice", "/alice/shown"):
            self._check(client, path)
