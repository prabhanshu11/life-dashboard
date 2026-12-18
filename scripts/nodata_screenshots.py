# /// script
# requires-python = ">=3.12"
# dependencies = ["playwright", "pillow"]
# ///
"""Headless screenshots of /day at 390 px and 1440 px, light and dark, to look at the second (no data) bar.
Each PNG carries provenance (tEXt: source, fed_by, pipeline, created). Saved under docs/shots/nodata-bar-1218/.

    uv run scripts/nodata_screenshots.py BASE_URL TAG "what fed it"
    e.g. uv run scripts/nodata_screenshots.py http://127.0.0.1:8137 planner "stub planner :8141 + camera :8100"
"""
import datetime as dt
import glob
import os
import sys
from pathlib import Path

from PIL import Image
from PIL.PngImagePlugin import PngInfo
from playwright.sync_api import sync_playwright

BASE = sys.argv[1].rstrip("/")
TAG = sys.argv[2] if len(sys.argv) > 2 else "run"
FED = sys.argv[3] if len(sys.argv) > 3 else ""
OUT = Path(__file__).resolve().parents[1] / "docs/shots/nodata-bar-1218"
PIPELINE = "life-dashboard/scripts/nodata_screenshots.py"
OUT.mkdir(parents=True, exist_ok=True)

with sync_playwright() as p:
    exe = os.environ.get("PW_CHROMIUM") or next(iter(sorted(glob.glob(os.path.expanduser(
        "~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell")),
        reverse=True)), None)
    try:
        b = p.chromium.launch()
    except Exception:
        b = p.chromium.launch(executable_path=exe)
    for width, height in ((390, 844), (1440, 900)):
        for theme in ("light", "dark"):
            ctx = b.new_context(viewport={"width": width, "height": height}, color_scheme=theme,
                                device_scale_factor=2 if width == 390 else 1)
            ctx.add_init_script(f"localStorage.setItem('lifeos-theme', '{theme}')")
            page = ctx.new_page()
            url = f"{BASE}/day"
            page.goto(url, wait_until="domcontentloaded")
            page.wait_for_selector("#days .day[data-date]", timeout=120_000)
            try:
                page.wait_for_selector("#days .day.nd", timeout=15_000)
            except Exception:
                pass
            page.wait_for_timeout(600)
            marks = page.locator(".nd-mark")
            if marks.count():   # show one mark's times, as a hover would
                marks.first.hover() if width > 719 else marks.first.click()
                page.wait_for_timeout(200)
            info = page.evaluate("""() => ({nd: document.querySelectorAll('.day.nd').length,
              marks: document.querySelectorAll('.nd-mark').length,
              tip: document.getElementById('tip').hidden ? '' : document.getElementById('tip').innerText,
              ndH: (document.querySelector('.day.nd .band') || {}).offsetHeight,
              bandW: (document.querySelector('.day[data-date] .band') || {}).offsetWidth,
              ndW: (document.querySelector('.day.nd .band') || {}).offsetWidth})""")
            path = OUT / f"day-{TAG}-{width}-{theme}.png"
            page.screenshot(path=str(path), full_page=False)
            meta = PngInfo()
            meta.add_text("source", f"{url} fed by {FED}" if FED else url)
            meta.add_text("pipeline", PIPELINE)
            meta.add_text("created", dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"))
            meta.add_text("viewport", f"{width}x{height} {theme}")
            img = Image.open(path)
            img.load()
            img.save(path, pnginfo=meta)
            print(path.name, img.size, info)
            ctx.close()
    b.close()
