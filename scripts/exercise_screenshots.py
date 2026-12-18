# /// script
# requires-python = ">=3.12"
# dependencies = ["playwright", "pillow"]
# ///
"""Headless screenshots of /exercise at 390 px and 1440 px, light and dark, with provenance
metadata in each PNG (tEXt: source, pipeline, created). Saved under docs/exercise-future/.

    uv run scripts/exercise_screenshots.py [BASE_URL]      (default http://192.168.0.103:8090)
"""
import datetime as dt
import glob
import os
import sys
from pathlib import Path

from PIL import Image
from PIL.PngImagePlugin import PngInfo
from playwright.sync_api import sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://192.168.0.103:8090").rstrip("/")
OUT = Path(__file__).resolve().parents[1] / "docs/exercise-future"
PIPELINE = "life-dashboard/scripts/exercise_screenshots.py"

with sync_playwright() as p:
    # Use a cached Playwright browser when the pip package's own build is not downloaded.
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
            url = f"{BASE}/exercise"
            page.goto(url, wait_until="networkidle")
            page.wait_for_selector("#status:not(:text('Loading…'))")
            page.wait_for_timeout(800)
            path = OUT / f"screenshot-{width}-{theme}.png"
            page.screenshot(path=str(path), full_page=True)
            meta = PngInfo()
            meta.add_text("source", url)
            meta.add_text("pipeline", PIPELINE)
            meta.add_text("created", dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"))
            meta.add_text("viewport", f"{width}x{height} {theme}")
            img = Image.open(path)
            img.load()
            img.save(path, pnginfo=meta)
            print(path, img.size, page.inner_text("#status"))
            ctx.close()
    b.close()
