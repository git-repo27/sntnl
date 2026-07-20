"""Source contracts for Chunk 7 browser-lifecycle hardening.

These invariants depend on browser service-worker and pointer-event lifetime
semantics that the Python suite cannot drive directly. Keeping the assertions
at the small registration/handler seams makes the source checks deliberate.
"""

from pathlib import Path
import re


ROOT = Path(__file__).resolve().parent.parent


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def _between(source: str, start: str, end: str) -> str:
    return source.split(start, 1)[1].split(end, 1)[0]


def test_service_worker_has_root_scope_and_lifetime_owned_cache_writes():
    """The worker must control `/`, and no cache.put may be fire-and-forget."""
    app = _read("app.py")
    worker = _read("static/sw.js")

    registration = "navigator.serviceWorker.register('/sw.js', { scope: '/' })"
    for relative in ("static/index.html", "static/sntnl/sntnl.html"):
        shell = _read(relative)
        registration_at = shell.index(registration)
        script_at = shell.rfind("<script", 0, registration_at)
        script_tag = shell[script_at : shell.index(">", script_at) + 1]
        assert 'nonce="{{CSP_NONCE}}"' in script_tag, relative

    route = _between(app, '@app.get("/sw.js"', "# ========= GENERATED IMAGES")
    assert 'abs_join(STATIC_DIR, "sw.js")' in route
    assert '"Service-Worker-Allowed": "/"' in route
    assert '"Cache-Control": "no-cache"' in route
    auth_exempt = _between(app, "AUTH_EXEMPT_EXACT = {", "}")
    assert '"/sw.js",' in auth_exempt

    # All writes go through one awaited primitive. The cache-first asset
    # background refresh is attached to the FetchEvent lifetime; navigation
    # and JS/CSS are network-first and await the same primitive inside
    # respondWith's promise (2026-07-20: navigation switched from
    # stale-while-revalidate — it served one-build-old HTML under fresh JS).
    assert worker.count("cache.put(") == 1
    assert "await cache.put(key, response.clone())" in worker
    assert worker.count("e.waitUntil(refreshPromise.catch(() => undefined));") == 1
    nav_branch = _between(worker, "mode === 'navigate'", "// JS/CSS")
    assert "stale" not in nav_branch.lower()
    assert "fetch(e.request)" in nav_branch
    network_first = _between(
        worker,
        "// JS/CSS: network-first",
        "// Other static assets",
    )
    assert "return _cacheOk(cache, e.request, res);" in network_first

    precache_source = _between(worker, "const PRECACHE = [", "];")
    precached = set(re.findall(r"'([^']+)'", precache_source))
    hud_assets = {
        "/static/manifest.json",
        "/static/icons/icon-192.png",
        "/static/icons/icon-512.png",
        "/static/icons/icon-maskable-512.png",
        "/static/fonts/FiraCode-Regular.woff2",
        "/static/fonts/FiraCode-SemiBold.woff2",
        "/static/lib/xterm/xterm.css",
        "/static/lib/xterm/xterm.mjs",
        "/static/lib/xterm/addon-fit.mjs",
        "/static/lib/codemirror/codemirror.css",
        "/static/lib/codemirror/codemirror.js",
        "/static/lib/codemirror/mode/python/python.js",
        "/static/lib/codemirror/mode/javascript/javascript.js",
        "/static/lib/codemirror/mode/markdown/markdown.js",
        "/static/lib/codemirror/mode/shell/shell.js",
        "/static/lib/codemirror/mode/xml/xml.js",
        "/static/lib/codemirror/mode/css/css.js",
        "/static/lib/codemirror/mode/htmlmixed/htmlmixed.js",
        "/static/lib/codemirror/mode/clike/clike.js",
        "/static/lib/codemirror/mode/yaml/yaml.js",
        "/static/lib/codemirror/addon/edit/matchbrackets.js",
        "/static/lib/codemirror/addon/selection/active-line.js",
        "/static/sntnl/sntnl.css",
    }
    hud_assets.update(
        f"/{path.relative_to(ROOT).as_posix()}"
        for path in (ROOT / "static" / "sntnl" / "js").glob("*.js")
    )
    assert hud_assets <= precached, f"HUD assets missing from PRECACHE: {sorted(hud_assets - precached)}"
    assert all((ROOT / asset.removeprefix("/")).is_file() for asset in hud_assets)


def test_modal_close_uses_the_complete_unregister_cleanup_primitive():
    """Dynamic modal close must not bypass label/order/observer cleanup."""
    source = _read("static/js/modalManager.js")
    unregister = _between(
        source,
        "export function unregister(",
        "export function isRegistered",
    )
    close = _between(
        source,
        "export function close(id)",
        "/** Inject a minimize",
    )

    assert "autoStackObs.disconnect()" in unregister
    assert "s?.autoStackObs" in unregister
    assert "delete modal._mmAutoStackObs" in unregister
    assert "_state.delete(id)" in unregister
    assert "_chipPositions.delete(id)" in unregister
    assert "_customLabelIds.delete(id)" in unregister
    assert "delete _LABELS[id]" in unregister
    assert "_dockOrder.splice" in unregister

    assert "unregister(id);" in close
    assert "_state.delete(id)" not in close
    assert "_chipPositions.delete(id)" not in close


def test_tile_drag_end_conditions_share_pointer_capture_cleanup():
    """Every abnormal drag ending must clear the same tracked drag state."""
    source = _read("static/js/tileManager.js")
    finish = _between(
        source,
        "function _finishTracking(e)",
        "// Re-clamp every currently-snapped window",
    )

    assert "setPointerCapture(e.pointerId)" in source
    assert "releasePointerCapture(t.pointerId)" in finish
    assert "_tracking = null" in finish
    assert "_activeZone = null" in finish
    assert "e?.type === 'pointerup'" in finish

    for event in ("pointerup", "pointercancel", "lostpointercapture"):
        assert f"document.addEventListener('{event}', _finishTracking, true);" in finish
    assert "window.addEventListener('blur', _finishTracking);" in finish


def test_static_javascript_contains_no_concrete_cgnat_host_literal():
    """Concrete tailnet hosts are private; CIDR range documentation is allowed."""
    octet = r"(?:25[0-5]|2[0-4]\d|1?\d?\d)"
    concrete_cgnat = re.compile(
        rf"\b100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.{octet}\.{octet}"
        rf"(?![\d.]|/\d)"
    )
    findings = []
    for path in (ROOT / "static" / "js").rglob("*.js"):
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if concrete_cgnat.search(line):
                findings.append(f"{path.relative_to(ROOT)}:{line_no}")

    assert not findings, f"concrete CGNAT host literal(s): {findings}"
    assert "http://100.x.x.x:7011" in _read("static/js/cookbook-diagnosis.js")
