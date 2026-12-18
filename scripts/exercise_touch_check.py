# /// script
# requires-python = ">=3.12"
# dependencies = ["playwright"]
# ///
"""Finger-only check of /exercise at 390 px (Playwright touch emulation: has_touch, is_mobile, .tap()).

    uv run scripts/exercise_touch_check.py [BASE_URL] [--state]
        --state   also tap one state button and tap it again (undo). This appends two rows to the
                  owner's state history and leaves the effective state as it was.
Prints one PASS/FAIL line per check, counts only (never a title or a label); exit code 1 on any FAIL.
"""
import glob
import json
import os
import sys
import urllib.request

from playwright.sync_api import sync_playwright

args = [x for x in sys.argv[1:] if not x.startswith("--")]
BASE = (args[0] if args else "http://192.168.0.103:8090").rstrip("/")
DO_STATE = "--state" in sys.argv
fails = 0


def check(name, ok, detail=""):
    global fails
    fails += 0 if ok else 1
    print(("PASS " if ok else "FAIL ") + name + (f" ({detail})" if detail else ""))


def api(path):
    with urllib.request.urlopen(BASE + path, timeout=15) as r:
        return json.load(r)


with sync_playwright() as p:
    exe = os.environ.get("PW_CHROMIUM") or next(iter(sorted(glob.glob(os.path.expanduser(
        "~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell")),
        reverse=True)), None)
    try:
        b = p.chromium.launch()
    except Exception:
        b = p.chromium.launch(executable_path=exe)
    ctx = b.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, device_scale_factor=2)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "ytimg" not in m.text else None)
    page.goto(f"{BASE}/exercise", wait_until="networkidle")
    page.wait_for_selector("#status:not(:text('Loading…'))")
    kept = len(api("/api/exercise?status=kept")["videos"])
    shape = api("/api/exercise/shape")
    lenses = [f["key"] for f in (shape.get("vocab") or {}).get("facets", []) if f.get("lens")]
    check("page loads with the shaped views", bool(lenses) and page.locator("#lens [data-lens]").count() == len(lenses) + 1,
          f"{len(lenses)} lenses + all, {kept} kept")
    check("no sideways scroll at 390 px", page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))

    for key in lenses + ["all"]:
        page.locator(f'#lens [data-lens="{key}"]').tap()
        sel = page.locator(f'#lens [data-lens="{key}"]').get_attribute("aria-selected") == "true"
        vis = page.locator("#flat" if key == "all" else "#shape").is_visible()
        n = page.locator(".ex-card" if key == "all" else ".ex-sec").count()
        check(f"tap view {lenses.index(key) + 1 if key in lenses else 'all'}", sel and vis and n > 0, f"{n} {'cards' if key == 'all' else 'sections'}")
    check("the flat list is one view and has every kept video", page.locator(".ex-card").count() == kept, f"{page.locator('.ex-card').count()} of {kept}")

    page.locator(f'#lens [data-lens="{lenses[0]}"]').tap()
    small = page.evaluate("""() => [...document.querySelectorAll('main button, main a.ex-btn, main summary')]
        .filter(e => e.offsetParent !== null).map(e => Math.round(e.getBoundingClientRect().height)).filter(h => h < 44).length""")
    total = page.evaluate("[...document.querySelectorAll('main button, main a.ex-btn, main summary')].filter(e => e.offsetParent !== null).length")
    check("every visible control is at least 44 px tall", small == 0, f"{total} controls, {small} under 44")

    more = page.locator("[data-more][data-to='1']")
    before = page.locator(".ex-row").count()
    if more.count():
        more.first.tap()
        check("tap 'Show …' unfolds a section", page.locator(".ex-row").count() > before, f"{before} -> {page.locator('.ex-row').count()} rows")
    row = page.locator(".ex-row-head").first
    row.tap()
    check("tap a row opens its sheet", page.locator(".ex-row-head[aria-expanded='true']").count() == 1 and page.locator(".ex-sheet").is_visible(),
          f"{page.locator('.ex-sheet .ex-points li').count()} steps shown")
    play = page.locator(".ex-sheet [data-play]")
    if play.count():
        play.first.tap()
        src = page.locator(".ex-sheet video").get_attribute("src")
        status = page.evaluate("async (s) => (await fetch(s, {headers: {Range: 'bytes=0-1023'}})).status", src)
        check("tap Play puts the downloaded file in a player (Range request)", status == 206, f"HTTP {status}")
    jump = page.locator(".ex-sheet .ex-tags button")
    if jump.count():
        jump.first.tap()
        check("tap a tag jumps to its section", page.locator(".ex-sec.flash").count() == 1)
    page.locator(".ex-row-head[aria-expanded='true']").first.tap() if page.locator(".ex-row-head[aria-expanded='true']").count() else None

    if page.locator("#narrow").is_visible():
        page.locator("#narrow-sum").tap()
        chip = page.locator("#narrow-body [data-narrow]").first
        chip.tap()
        txt = page.inner_text("#narrow-sum")
        check("tap Narrow and one chip narrows the list", "Narrowed" in txt)
        page.locator('#narrow-body [data-narrow="clear"]').tap()
        check("tap Clear widens it again", page.inner_text("#narrow-sum").strip().startswith("Narrow") and "Narrowed" not in page.inner_text("#narrow-sum"))

    if DO_STATE:
        stateful = [f["key"] for f in shape["vocab"]["facets"] if f.get("lens") and f.get("stateful")]
        page.locator(f'#lens [data-lens="{stateful[-1]}"]').tap()
        btn = page.locator(".ex-state button[data-state='off']:not([aria-pressed='true'])").first
        fk, slug = btn.get_attribute("data-facet"), btn.get_attribute("data-slug")
        was = (api("/api/exercise/shape")["state"].get(fk) or {}).get(slug)
        with page.expect_response(lambda r: r.url.endswith("/api/exercise/state")):
            btn.tap()
        now = (api("/api/exercise/shape")["state"].get(fk) or {}).get(slug)
        pressed = page.locator(f".ex-state button[data-state='off'][data-slug='{slug}']").get_attribute("aria-pressed")
        check("tap a state button: saved on the server, shown pressed", bool(now) and now["value"] == "off" and pressed == "true")
        with page.expect_response(lambda r: r.url.endswith("/api/exercise/state")):
            page.locator(f".ex-state button[data-state='off'][data-slug='{slug}']").tap()
        after = (api("/api/exercise/shape")["state"].get(fk) or {}).get(slug)
        check("tap it again: back to the default, state as before", after == was and was is None)
        page.reload(wait_until="networkidle")
        page.locator(f'#lens [data-lens="{fk}"]').tap()
        check("after a reload the page shows the stored state", page.locator(".ex-state button[aria-pressed='true']").count() ==
              len(api("/api/exercise/shape")["state"].get(fk) or {}))

    check("no page errors", not errors, f"{len(errors)} errors" + (": " + errors[0][:120] if errors else ""))
    ctx.close()
    b.close()
sys.exit(1 if fails else 0)
