# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""YouTube likes reader, LAPTOP only (docs/exercise-future/BRIEF.md part B).

Lists the newest 30 likes (playlist LL) with his Chrome cookies (keyring unlocked in his
session; the desktop cannot read it over ssh), diffs against a seen-id state file and POSTs
new ids to the desktop's POST /api/exercise/candidates: LAN first, then `ssh desktop-auto`
+ curl on localhost. Ids are marked seen only after a 2xx. Stores no video, transcript or
thumbnail on the laptop: only the seen-id list.

First run (no state file): every listed like is marked seen WITHOUT processing, except the
newest 5, which are posted as the demonstration (his ask is "new likes").

Run: uv run --no-project collectors/youtube_likes.py [--dry-run]
Backfill (round 3, once): uv run --no-project collectors/youtube_likes.py --backfill
  lists the WHOLE liked list (YouTube returns at most 5000) and posts it as source "like-backfill":
  held as `queued` on the desktop for the Thursday 18:00 -> Friday 10:30 IST window. Ids the desktop
  already has are left as they are. Does not touch the seen-id state. Prints counts only.
Unit: deploy/laptop/life-youtube-likes.{service,timer} (every 30 min while awake).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

STATE = Path(os.environ.get("YT_LIKES_STATE", str(Path.home() / ".local/state/life-dashboard/youtube-likes-seen.json")))
LAN_URL = os.environ.get("LIFE_DASHBOARD_LAN", "http://192.168.0.103:8090")
SSH_HOST = os.environ.get("LIFE_DASHBOARD_SSH", "desktop-auto")
N = 30
FIRST_RUN_PROCESS = 5
def ytdlp_cmd(limit: int | None) -> list[str]:
    return (["/usr/bin/uvx", "--with", "secretstorage", "yt-dlp", "--cookies-from-browser", "chrome+gnomekeyring",
             "--flat-playlist"] + (["--playlist-end", str(limit)] if limit else []) +
            ["--print", "%(id)s\t%(title)s\t%(channel)s\t%(duration)s", "https://www.youtube.com/playlist?list=LL"])


def log(msg: str) -> None:
    print(f"{dt.datetime.now().astimezone():%Y-%m-%d %H:%M:%S%z} {msg}", flush=True)


def list_likes(limit: int | None = N) -> list[dict]:
    r = subprocess.run(ytdlp_cmd(limit), capture_output=True, text=True, timeout=1800)
    out = []
    for i, ln in enumerate(x for x in r.stdout.splitlines() if x.strip()):
        parts = (ln.split("\t") + ["", "", "", ""])[:4]
        if len(parts[0]) != 11:
            continue
        dur = None
        try:
            dur = float(parts[3])
        except ValueError:
            pass
        out.append({"id": parts[0], "title": parts[1] or None, "channel": parts[2] if parts[2] != "NA" else None,
                    "duration": dur, "position": i})
    if not out:
        raise RuntimeError(f"no likes listed (rc {r.returncode}): {r.stderr[-400:]}")
    return out


def post(videos: list[dict], source: str = "like") -> str:
    body = json.dumps({"source": source, "videos": videos})
    try:
        req = urllib.request.Request(f"{LAN_URL}/api/exercise/candidates", data=body.encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            if 200 <= resp.status < 300:
                return f"LAN {resp.status}: {resp.read().decode()}"
    except (urllib.error.URLError, OSError) as e:
        log(f"LAN post failed ({e}); trying ssh {SSH_HOST}")
    r = subprocess.run(["/usr/bin/ssh", "-o", "ConnectTimeout=8", "-o", "BatchMode=yes", SSH_HOST,
                        "curl -fsS -X POST -H 'Content-Type: application/json' --data-binary @- "
                        "http://127.0.0.1:8090/api/exercise/candidates"],
                       input=body, capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(f"ssh {SSH_HOST} post failed (rc {r.returncode}): {r.stderr[-300:]}")
    return f"ssh {SSH_HOST}: {r.stdout}"


def save(seen: list[str]) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"seen": seen, "updated": dt.datetime.now().astimezone().isoformat()}, indent=1))
    tmp.replace(STATE)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="list and diff only; post nothing, save nothing")
    ap.add_argument("--backfill", action="store_true", help="post the whole liked list as held like-backfill rows")
    a = ap.parse_args(argv)
    if a.backfill:
        likes = list_likes(None)
        log(f"backfill: {len(likes)} likes listed")
        if a.dry_run:
            return 0
        new = seen = 0
        for i in range(0, len(likes), 250):
            out = post(likes[i:i + 250], source="like-backfill")
            body = json.loads(out.split(": ", 1)[1])
            new, seen = new + len(body["new"]), seen + len(body["seen"])
        log(f"backfill: {new} queued on the desktop, {seen} already known (left as they are)")
        return 0
    likes = list_likes()
    first = not STATE.exists()
    seen = [] if first else json.loads(STATE.read_text()).get("seen", [])
    if first:
        new = likes[:FIRST_RUN_PROCESS]
        baseline = [v["id"] for v in likes[FIRST_RUN_PROCESS:]]
        log(f"first run: {len(baseline)} existing likes marked seen without processing; newest {len(new)} posted")
    else:
        new = [v for v in likes if v["id"] not in seen]
        baseline = []
    for v in new:
        log(f"new like: {v['id']} | {v['title']}")
    if a.dry_run:
        log(f"dry run: {len(likes)} listed, {len(new)} new; nothing posted or saved")
        return 0
    if baseline:
        seen = baseline + seen
        save(seen)
    if new:
        log(post(new)[:300])
        seen = [v["id"] for v in new] + [s for s in seen if s not in {v["id"] for v in new}]
        save(seen[:2000])
    elif first:
        save(seen)
    log(f"done: {len(likes)} listed, {len(new)} posted")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        log(f"ERROR: {e}")
        sys.exit(1)
