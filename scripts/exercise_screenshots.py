# /// script
# requires-python = ">=3.12"
# dependencies = ["playwright", "pillow"]
# ///
"""Headless screenshots of /exercise at 390 px and 1440 px, light and dark, with provenance
metadata in each PNG (tEXt: source, pipeline, created, viewport).

The page shows the owner's own list, so the pictures are PRIVATE: they are written OUTSIDE every git
repo (default ~/Programs/screenshots/exercise-future/), never under this repo.

    uv run scripts/exercise_screenshots.py [BASE_URL] [--out DIR] [--view HASH ...] [--open]
        BASE_URL  default http://192.168.0.103:8090
        --view    a lens key as used in the page's #hash ("all" = the flat list); default: the page's first view
        --open    also tap the first row open before the picture
"""
import argparse
import datetime as dt
import glob
import os
from pathlib import Path

from PIL import Image
from PIL.PngImagePlugin import PngInfo
from playwright.sync_api import sync_playwright

ap = argparse.ArgumentParser()
ap.add_argument("base", nargs="?", default="http://192.168.0.103:8090")
ap.add_argument("--out", default=str(Path.home() / "Programs/screenshots/exercise-future"))
ap.add_argument("--view", action="append", default=[])
ap.add_argument("--open", action="store_true")
a = ap.parse_args()
BASE = a.base.rstrip("/")
OUT = Path(a.out).expanduser().resolve()
REPO = Path(__file__).resolve().parents[1]
if REPO == OUT or REPO in OUT.parents:
    raise SystemExit("refusing to write screenshots inside the repo (it is public)")
OUT.mkdir(parents=True, exist_ok=True)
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
    for view in (a.view or [""]):
        for width, height in ((390, 844), (1440, 900)):
            for theme in ("light", "dark"):
                ctx = b.new_context(viewport={"width": width, "height": height}, color_scheme=theme,
                                    device_scale_factor=2 if width == 390 else 1,
                                    has_touch=width == 390, is_mobile=width == 390)
                ctx.add_init_script(f"localStorage.setItem('lifeos-theme', '{theme}')")
                page = ctx.new_page()
                url = f"{BASE}/exercise" + (f"#{view}" if view else "")
                page.goto(url, wait_until="networkidle")
                page.wait_for_selector("#status:not(:text('Loading…'))")
                if a.open and page.locator(".ex-row-head").count():
                    page.locator(".ex-row-head").first.click()
                page.wait_for_timeout(800)
                name = f"shape-{width}-{theme}" + (f"-{view}" if view else "") + ("-open" if a.open else "") + ".png"
                path = OUT / name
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
