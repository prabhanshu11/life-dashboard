# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Post YouTube links from his Telegram Saved Messages to the desktop's Exercise · Future queue (LAPTOP).

Reads the jsonl another lane writes (one row per link: {"id", "url", "kind": watch|short|live|music|playlist,
"shared_at", "message_id", "source": "telegram-saved", ...}) and POSTs them as source "saved" to
POST /api/exercise/candidates in batches: LAN http://192.168.0.103:8090 first, then `ssh desktop-auto` + curl
on localhost. Idempotent (the desktop dedupes by video id). `playlist` rows are not videos: listed, not posted.
The desktop judges them on its timer, newest shared first, after today's bot links and likes; no bot lines.

    uv run --no-project collectors/saved_messages_ingest.py [--file PATH] [--dry-run] [--batch 100]
Prints counts and ids only (no titles).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from youtube_likes import log, post  # noqa: E402  (same LAN-then-ssh POST)

DEFAULT_FILE = Path.home() / ".local/state/life-dashboard/saved-messages-youtube.jsonl"
ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def read_rows(path: Path) -> tuple[list[dict], list[dict], list[str]]:
    """-> (videos to post, playlist rows, bad lines). One entry per video id (its earliest share kept)."""
    vids: dict[str, dict] = {}
    playlists, bad = [], []
    for n, ln in enumerate(path.read_text().splitlines(), 1):
        if not ln.strip():
            continue
        try:
            r = json.loads(ln)
        except ValueError:
            bad.append(f"line {n}: not JSON")
            continue
        if r.get("kind") == "playlist":
            playlists.append(r)
            continue
        vid = str(r.get("id") or "")
        if not ID_RE.match(vid):
            bad.append(f"line {n}: no video id ({str(r.get('url'))[:80]})")
            continue
        v = {"id": vid, "shared_at": r.get("shared_at"), "message_id": r.get("message_id")}
        old = vids.get(vid)
        if old is None or (v["shared_at"] and old["shared_at"] and str(v["shared_at"]) < str(old["shared_at"])):
            vids[vid] = v
    return list(vids.values()), playlists, bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--file", type=Path, default=DEFAULT_FILE)
    ap.add_argument("--batch", type=int, default=100)
    ap.add_argument("--dry-run", action="store_true", help="read and count only; post nothing")
    a = ap.parse_args(argv)
    videos, playlists, bad = read_rows(a.file)
    log(f"{a.file}: {len(videos)} videos, {len(playlists)} playlists (not posted), {len(bad)} unusable lines")
    for p in playlists:
        log(f"  playlist not posted: {p.get('url')} (message_id {p.get('message_id')})")
    for b in bad[:20]:
        log(f"  unusable: {b}")
    if a.dry_run:
        return 0
    new = seen = 0
    for i in range(0, len(videos), a.batch):
        chunk = videos[i:i + a.batch]
        out = post(chunk, source="saved")
        try:
            body = json.loads(out.split(": ", 1)[1])
            new, seen = new + len(body.get("new", [])), seen + len(body.get("seen", []))
        except (IndexError, ValueError):
            pass
        log(f"batch {i // a.batch + 1}: {len(chunk)} posted ({out.split(':', 1)[0]})")
    log(f"done: {new} new in the queue, {seen} already known")
    return 0


if __name__ == "__main__":
    sys.exit(main())
