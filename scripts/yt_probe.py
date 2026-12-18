"""Probe anonymous YouTube access from this machine (no cookies, no account).

For each video id: the best video height yt-dlp is offered, and whether an English caption
file actually downloads. Prints ids and numbers only (the repo is public: no titles).

    python3 scripts/yt_probe.py [--plain] [--gap=SECONDS] ID [ID ...]
--plain = without the PO-token plugin (to compare).
"""
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pi"))
import exercise_pipeline as ep  # noqa: E402

args = sys.argv[1:]
plain = "--plain" in args
gap = next((int(a.split("=")[1]) for a in args if a.startswith("--gap=")), 0)   # seconds between requests
ids = [a for a in args if not a.startswith("--")]
base = ep.YTDLP_PLAIN if plain else ep.YTDLP
print("yt-dlp:", " ".join(base))
for vid in ids:
    url = f"https://www.youtube.com/watch?v={vid}"
    t0 = time.time()
    r = subprocess.run([*base, "-J", "--skip-download", "--ignore-no-formats-error", url],
                       capture_output=True, text=True, timeout=300)
    try:
        info = json.loads(r.stdout)
    except ValueError:
        print(vid, "metadata FAILED:", (r.stderr or "").strip().splitlines()[-1:])
        continue
    vf = [f for f in info.get("formats") or [] if f.get("vcodec") not in (None, "none")]
    best = max((min(f.get("height") or 0, f.get("width") or 0) or (f.get("height") or 0) for f in vf), default=0)
    langs = sorted(set(info.get("subtitles") or {}) | set(info.get("automatic_captions") or {}))
    want = next((x for x in ("en", "en-orig", "en-US", "hi-orig", "hi") if x in langs), None)
    caption = "none offered"
    time.sleep(gap)
    if want:
        with tempfile.TemporaryDirectory() as tmp:
            r2 = subprocess.run([*base, "--skip-download", "--write-subs", "--write-auto-subs", "--sub-langs", want,
                                 "--sub-format", "vtt", "-o", f"{tmp}/%(id)s.%(ext)s", url],
                                capture_output=True, text=True, timeout=300)
            files = list(Path(tmp).glob("*.vtt"))
            caption = (f"{want} OK {len(ep.vtt_to_text(files[0].read_text(errors='replace')))} chars" if files
                       else f"{want} FAILED: {(r2.stderr or '').strip().splitlines()[-1:]}")
    warn = [ln for ln in (r.stderr or "").splitlines() if "bot" in ln.lower() or "po token" in ln.lower()][:1]
    print(f"{vid}: {len(vf)} video formats, best short side {best}p, captions: {caption}, "
          f"{time.time() - t0:.0f}s {warn}", flush=True)
    time.sleep(gap)
