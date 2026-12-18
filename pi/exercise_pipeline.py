"""Exercise · Future pipeline, one tick (docs/exercise-future/BRIEF.md part A).

  1. Telegram collector: new rows of the bot inbox (star-trek-camera data/tg/inbox.jsonl,
     $EXERCISE_TG_INBOX) -> YouTube ids -> pending rows. Byte offset per inbox path in the
     state file, reset on rotation (new inode) or truncation (size < offset).
  2. Processor: up to 5 pending rows, oldest first: yt-dlp metadata + captions -> ONE
     `claude -p --model sonnet` call (judge + summarise, prompt in pi/exercise_prompt.md)
     -> keep: download <= 720p mp4 to /mnt/pi-hdd/life-dashboard/exercise-future/.
  3. Telegram-sourced videos get ONE line back on @ship_computer_bot (sendMessage only,
     never getUpdates).

  4. Shape: each kept video gets ONE more Sonnet call that tags it against the run-time vocabulary
     file (exercise_shape.py; prompt in pi/exercise_tag_prompt.md); a tick also catches up older
     untagged kept rows. No vocabulary file = no tag calls at all.

Run:  .venv/bin/python -m pi.exercise_pipeline [--fake URL] [--no-process] [--no-collect]
      [--tag-all | --retag [--all]]
Spend: every claude call -> ~/.local/share/agent-loops/spend.jsonl, loop "exercise-future";
own cap USD 5/week, overall cap 300, week from Friday 10:35 IST.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import exercise_db  # noqa: E402
import exercise_shape  # noqa: E402

HOME = Path.home()
PIPELINE = "life-dashboard/pi/exercise_pipeline.py"
LOOP = "exercise-future"
LOOP_CAP_USD = float(os.environ.get("EXERCISE_LOOP_CAP_USD", "20"))   # round 2: 5 -> 20 for the Saved Messages backlog
OVERALL_CAP_USD = 300.0
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))

TG_INBOX = Path(os.environ.get("EXERCISE_TG_INBOX", str(HOME / "Programs/star-trek-camera/data/tg/inbox.jsonl")))
STATE_DIR = Path(os.environ.get("EXERCISE_STATE_DIR", str(HOME / ".local/state/life-dashboard")))
LEDGER = Path(os.environ.get("EXERCISE_LEDGER", str(HOME / ".local/share/agent-loops/spend.jsonl")))
MOUNT = Path(os.environ.get("EXERCISE_MOUNT", "/mnt/pi-hdd"))
MEDIA_DIR = Path(os.environ.get("EXERCISE_MEDIA_DIR", str(MOUNT / "life-dashboard/exercise-future")))
CLAUDE = os.environ.get("EXERCISE_CLAUDE", str(HOME / ".local/bin/claude"))
TG_CONFIG = HOME / ".config/telegram-send/config"
PROMPT_FILE = Path(__file__).parent / "exercise_prompt.md"
TAG_PROMPT_FILE = Path(__file__).parent / "exercise_tag_prompt.md"
YTDLP_PLAIN = ["/usr/bin/uvx", "--from", "yt-dlp[default]", "yt-dlp", "--js-runtimes", "node", "--no-progress"]
# Anonymous access (no cookies, no account): the bgutil PO-token provider in script mode, run by node.
# Built once on the desktop: ~/.local/share/bgutil-ytdlp-pot-provider (tag 2.0.2, server: npm ci && npx tsc).
# Measured 2026-12-18: without it YouTube's bot check left 360p and refused captions (HTTP 429).
BGUTIL_HOME = os.environ.get("EXERCISE_BGUTIL_HOME", str(HOME / ".local/share/bgutil-ytdlp-pot-provider/server"))
BGUTIL_VERSION = "2.0.2"
# Measured 2026-12-18 15:1x on the desktop, 2 videos x 6 clients, 20 s apart: only web_embedded (with a
# bgutil PO token) got past the bot check on both, with 1080p offered and captions; android_vr passed
# with 360p only; tv_simply, mweb, web_safari were bot-checked at least once. android_vr = fallback
# for videos whose owner turned embedding off.
PLAYER_CLIENTS = os.environ.get("EXERCISE_PLAYER_CLIENTS", "web_embedded,android_vr")
YTDLP = (["/usr/bin/uvx", "--from", "yt-dlp[default]", "--with", f"bgutil-ytdlp-pot-provider=={BGUTIL_VERSION}",
          "yt-dlp", "--js-runtimes", "node", "--no-progress",
          "--extractor-args", f"youtubepot-bgutilscript:server_home={BGUTIL_HOME}",
          "--extractor-args", f"youtube:player_client={PLAYER_CLIENTS}"]
         if Path(BGUTIL_HOME, "build/generate_once.js").exists() else YTDLP_PLAIN)
# <= 720 on the SHORT side (yt-dlp's "res" is the smallest dimension, so a portrait short gets 720x1280),
# h264 + m4a in mp4 so the wall browser and the phone play it.
FORMAT = "bv*+ba/b"
FORMAT_SORT = "res:720,vcodec:h264,acodec:m4a,ext:mp4:m4a"
PER_TICK = 5
BACKLOG_PER_TICK = 15          # while more than BACKLOG_AT rows are pending
BACKLOG_AT = 20
GAP_S = float(os.environ.get("EXERCISE_GAP_S", "20"))   # pause between YouTube requests (pacing)
TRANSCRIPT_CAP = 12000         # characters of transcript sent to Sonnet (about 3k tokens)
DESCRIPTION_CAP = 2500
CAPTION_WAITS = 2              # attempts spent waiting for blocked captions before judging without them
TAG_PER_TICK = 10             # catch-up: older untagged kept rows per tick
TAG_GAP_S = float(os.environ.get("EXERCISE_TAG_GAP_S", "2"))   # pause between tag calls (no YouTube involved)
REFRESH_PER_TICK = 3           # re-fetch captions / a better file for older rows when the queue is empty

YT_RE = re.compile(
    r"(?:https?://)?(?:www\.|m\.|music\.)?"
    r"(?:youtube\.com/(?:watch\?(?:[^\s#]*?&)?v=|shorts/|live/|embed/)|youtu\.be/)"
    r"([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])")


def log(msg: str) -> None:
    print(f"{dt.datetime.now().astimezone():%Y-%m-%d %H:%M:%S%z} {msg}", flush=True)


def extract_ids(text: str) -> list[str]:
    out = []
    for m in YT_RE.finditer(text or ""):
        if m.group(1) not in out:
            out.append(m.group(1))
    return out


# ---------- 1. Telegram inbox collector ----------
def _load_state() -> dict:
    try:
        return json.loads((STATE_DIR / "exercise-inbox-offset.json").read_text())
    except (OSError, ValueError):
        return {}


def _save_state(st: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    p = STATE_DIR / "exercise-inbox-offset.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1))
    tmp.replace(p)


def collect_inbox(conn, inbox: Path = None) -> int:
    """Read complete new lines of the inbox; returns the number of new video rows."""
    inbox = Path(inbox or TG_INBOX)
    if not inbox.exists():
        log(f"inbox {inbox} missing: nothing to collect")
        return 0
    st = _load_state()
    key = str(inbox)
    s = os.stat(inbox)
    rec = st.get(key) or {}
    off = int(rec.get("offset", 0))
    if rec.get("inode") != s.st_ino or s.st_size < off:
        if rec:
            log(f"inbox rotated/truncated (inode {rec.get('inode')}->{s.st_ino}, size {s.st_size} < {off}?): from 0")
        off = 0
    new = 0
    with open(inbox, "rb") as f:
        f.seek(off)
        data = f.read()
    end = data.rfind(b"\n") + 1          # only complete lines; a half-written row waits
    for raw in data[:end].splitlines():
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        ref = row.get("message_id")
        for vid in extract_ids(str(row.get("text") or "")):
            if exercise_db.add_candidate(conn, vid, "telegram", ref=ref, now=row.get("ts")) == "new":
                new += 1
                log(f"telegram: new candidate {vid} (message_id {ref})")
    st[key] = {"inode": s.st_ino, "offset": off + end, "at": time.time()}
    _save_state(st)
    return new


# ---------- spend ledger ----------
def week_start(now: float | None = None) -> float:
    """The last Friday 10:35 IST at or before now (the caps reset then)."""
    t = dt.datetime.fromtimestamp(now or time.time(), IST)
    s = (t - dt.timedelta(days=(t.weekday() - 4) % 7)).replace(hour=10, minute=35, second=0, microsecond=0)
    if s > t:
        s -= dt.timedelta(days=7)
    return s.timestamp()


def ledger_week(now: float | None = None) -> tuple[float, float]:
    ws0, total, mine = week_start(now), 0.0, 0.0
    try:
        lines = LEDGER.read_text().splitlines()
    except OSError:
        lines = []
    for ln in lines:
        try:
            r = json.loads(ln)
            if float(r.get("ts", 0)) >= ws0:
                u = float(r.get("usd") or 0)
                total += u
                if r.get("loop") == LOOP:
                    mine += u
        except (ValueError, TypeError, AttributeError):
            pass
    return total, mine


# ---------- the backfill window (his 2026-12-18: "schedule backfilring to be done on thrusday evening, as
# friday 1030 hrs is wehn the limit resets") ----------
WINDOW_START = (3, 18, 0)     # Thursday 18:00 IST
WINDOW_END = (4, 10, 30)      # Friday 10:30 IST: 5 min before the 10:35 reset, so no call straddles it
WINDOW_LOOP_CAP_USD = float(os.environ.get("EXERCISE_WINDOW_CAP_USD", "50"))   # his per-loop cap


def in_window(now: float | None = None) -> bool:
    t = dt.datetime.fromtimestamp(now or time.time(), IST)
    hm = (t.hour, t.minute)
    return ((t.weekday() == WINDOW_START[0] and hm >= WINDOW_START[1:]) or
            (t.weekday() == WINDOW_END[0] and hm < WINDOW_END[1:]))


def window_bounds(now: float | None = None) -> tuple[float, float]:
    """(start, end) of the window containing now, else of the next one."""
    t = dt.datetime.fromtimestamp(now or time.time(), IST)
    start = (t - dt.timedelta(days=(t.weekday() - 3) % 7)).replace(hour=18, minute=0, second=0, microsecond=0)
    end = start + dt.timedelta(days=1, hours=-7, minutes=-30)        # Fri 10:30
    if t >= end:
        start += dt.timedelta(days=7)
        end += dt.timedelta(days=7)
    return start.timestamp(), end.timestamp()


def loop_cap(now: float | None = None) -> float:
    return WINDOW_LOOP_CAP_USD if in_window(now) else LOOP_CAP_USD


def may_spend(now: float | None = None) -> tuple[bool, str]:
    total, mine = ledger_week(now)
    cap = loop_cap(now)
    if total >= OVERALL_CAP_USD:
        return False, f"overall weekly cap reached (USD {total:.2f} >= {OVERALL_CAP_USD:.0f})"
    if mine >= cap:
        return False, f"{LOOP} weekly cap reached (USD {mine:.2f} >= {cap:.0f})"
    return True, f"week so far: overall USD {total:.2f}, {LOOP} USD {mine:.2f} (cap {cap:.0f})"


def ledger_add(usd: float, model: str, ok: bool, what: str) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with open(LEDGER, "a") as f:
        f.write(json.dumps({"ts": round(time.time(), 1), "loop": LOOP, "usd": round(float(usd or 0), 5),
                            "model": model, "ok": bool(ok), "what": what}) + "\n")


# ---------- yt-dlp ----------
def _run(cmd, timeout):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def vtt_to_text(vtt: str) -> str:
    """Caption file -> plain text; auto captions repeat lines, keep each once in order."""
    out, last = [], None
    for ln in vtt.splitlines():
        ln = ln.strip()
        if (not ln or "-->" in ln or ln.startswith(("WEBVTT", "Kind:", "Language:", "NOTE"))
                or ln.isdigit()):
            continue
        ln = re.sub(r"<[^>]+>", "", ln).replace("&nbsp;", " ").replace("&amp;", "&").strip()
        if ln and ln != last and (not out or ln not in out[-3:]):
            out.append(ln)
        last = ln
    return " ".join(out)


def fetch_meta(vid: str, work: Path) -> tuple[dict, str]:
    """yt-dlp info + English/Hindi captions (manual or auto) into work/. Returns (info, transcript)."""
    url = f"https://www.youtube.com/watch?v={vid}"
    r = _run([*YTDLP, "-J", "--skip-download", "--ignore-no-formats-error", url], timeout=240)
    try:
        info = json.loads(r.stdout)
    except ValueError:
        raise RuntimeError(f"yt-dlp metadata failed (rc {r.returncode}): {(r.stderr or r.stdout)[-400:]}")
    (work / f"{vid}.yt.json").write_text(r.stdout)     # reused by download() in the same tick
    # Captions are a second, optional call: YouTube answers caption requests with 429 often
    # (seen 2026-12-18); then the verdict is made from title + description and says so.
    langs = set(info.get("subtitles") or {}) | set(info.get("automatic_captions") or {})
    want = next((lang for lang in ("en", "en-orig", "en-US", "en-GB", "en-IN", "hi-orig", "hi") if lang in langs), None)
    info["_caption_lang"] = want
    text = ""
    if want:
        time.sleep(min(GAP_S, 10))
        r2 = _run([*YTDLP, "--skip-download", "--write-subs", "--write-auto-subs", "--sub-langs", want,
                   "--sub-format", "vtt", "--ignore-no-formats-error", "-o", str(work / "%(id)s.%(ext)s"), url],
                  timeout=180)
        for p in sorted(work.glob(f"{vid}*.vtt")):
            text = vtt_to_text(p.read_text(errors="replace"))
            if len(text) > 40:
                break
        if not text:
            log(f"{vid}: no captions ({want}): {(r2.stderr or '').strip().splitlines()[-1:] }")
    return info, text


def video_short_side(path: Path) -> int:
    """Short side of the first video stream (720 for 1280x720 and for 720x1280); 0 = not a playable video."""
    r = _run(["/usr/bin/ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
              "-of", "csv=p=0", str(path)], timeout=60)
    try:
        w, h = (int(x) for x in r.stdout.strip().split(",")[:2])
        return min(w, h)
    except ValueError:
        return 0


def download(vid: str, info_json: Path | None = None) -> tuple[Path, int]:
    """Short side <= 720 mp4 into MEDIA_DIR/<id>.mp4 -> (path, short side).

    Written under MEDIA_DIR/.partial/<id>/ first, checked with ffprobe, then renamed over the final
    name: nothing half-written is ever left under the final name. The info JSON fetched seconds earlier
    in the same tick is tried first (--load-info-json: no second extraction), then the URL, then the
    mweb client (which still offered 360p while the default clients were bot-checked, 2026-12-18)."""
    if not os.path.ismount(MOUNT):
        raise RuntimeError(f"{MOUNT} is not a mountpoint: refusing to download (never the SSD or /mnt/external)")
    part = MEDIA_DIR / ".partial" / vid
    part.mkdir(parents=True, exist_ok=True)
    common = [*YTDLP, "-f", FORMAT, "-S", FORMAT_SORT, "--merge-output-format", "mp4", "--no-playlist",
              "-o", str(part / "%(id)s.%(ext)s")]
    url = f"https://www.youtube.com/watch?v={vid}"
    tries = ([["--load-info-json", str(info_json)]] if info_json and info_json.exists() else []) + \
        [[url], ["--extractor-args", "youtube:player_client=mweb", url]]
    errs = []
    try:
        for i, t in enumerate(tries):
            if i:
                time.sleep(GAP_S)
            r = _run([*common, *t], timeout=1800)
            got = [p for p in part.glob(f"{vid}.*") if p.suffix in (".mp4", ".mkv", ".webm")]
            side = video_short_side(got[0]) if got else 0
            if got and side:
                final = MEDIA_DIR / f"{vid}.mp4"
                os.replace(got[0], final)
                return final, side
            errs.append(f"rc {r.returncode}: {(r.stderr or r.stdout)[-300:]}")
            for p in part.iterdir():          # a half-written or unplayable try is not kept
                p.unlink()
        raise RuntimeError("download failed: " + " | ".join(errs))
    finally:
        for p in part.iterdir():
            p.unlink()
        part.rmdir()


# ---------- the one claude call ----------
def build_prompt(info: dict, transcript: str) -> str:
    desc = (info.get("description") or "")[:DESCRIPTION_CAP]
    parts = [PROMPT_FILE.read_text().rstrip(), "",
             f"Title: {info.get('title')}", f"Channel: {info.get('channel') or info.get('uploader')}",
             f"Length: {info.get('duration')} s", f"Description:\n{desc}", ""]
    parts.append(f"Transcript:\n{transcript[:TRANSCRIPT_CAP]}" if transcript else "Transcript: none available.")
    return "\n".join(parts)


def parse_verdict(text: str) -> dict:
    """The model's reply -> a clean verdict dict; raises ValueError when it is not usable."""
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    a, b = t.find("{"), t.rfind("}")
    if a < 0 or b < a:
        raise ValueError(f"no JSON object in reply: {t[:200]!r}")
    v = json.loads(t[a:b + 1])
    if not isinstance(v.get("keep"), bool):
        raise ValueError(f"verdict has no boolean keep: {v!r}"[:300])
    kp = v.get("key_points") or []
    eq = v.get("equipment") or []
    return {"keep": v["keep"], "category": str(v.get("category") or "other").strip().lower()[:40],
            "reason": str(v.get("reason") or "").strip()[:400],
            "summary": " ".join(str(v.get("summary") or "").split()[:90]),
            "key_points": [str(x) for x in (kp if isinstance(kp, list) else [kp])][:6],
            "equipment": [str(x) for x in (eq if isinstance(eq, list) else [eq])][:8]}


class ClaudeUnavailable(RuntimeError):
    """No host could run claude (login ended, host unreachable): retry later, attempts not spent."""


CLAUDE_ARGS = ["-p", "--model", "sonnet", "--output-format", "json", "--no-session-persistence",
               "--tools", "", "--strict-mcp-config"]
# Where the call may run, in order. "local" = this machine (the desktop). He signed in again on the
# desktop 2026-12-18 afternoon, so the default is local only; while its login was ended the calls went to
# the laptop over ssh (EXERCISE_CLAUDE_HOSTS=local,laptop-lan,laptop brings that back if ever needed).
CLAUDE_HOSTS = [h for h in os.environ.get("EXERCISE_CLAUDE_HOSTS", "local").split(",") if h]
_dead_hosts: set[str] = set()        # hosts that failed this tick are not retried until the next tick
_AUTH_MARKERS = ("Failed to authenticate", "auth login", "Not logged in", "Invalid API key", "setup-token")


def _claude_cmd(host: str) -> list[str]:
    if host == "local":
        return [CLAUDE, *CLAUDE_ARGS]
    remote = "cd /tmp && ~/.local/bin/claude " + " ".join("''" if a == "" else a for a in CLAUDE_ARGS)
    return ["/usr/bin/ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", host, remote]


def _claude(prompt: str, what: str, parse):
    """ONE stateless Sonnet call on the first host that can run it -> (parse(result), host).
    Exactly one ledger line per call made ("<what> on <host>"); failed calls count too."""
    problems = []
    for host in [h for h in CLAUDE_HOSTS if h not in _dead_hosts]:
        usd, ok, called = 0.0, False, True
        try:
            r = subprocess.run(_claude_cmd(host), input=prompt, capture_output=True, text=True, timeout=300,
                               cwd=tempfile.gettempdir())
            try:
                out = json.loads(r.stdout)
            except ValueError:
                msg = (r.stderr or r.stdout).strip()[-300:]
                if host != "local" and r.returncode == 255:      # ssh could not reach the host: no call made
                    called = False
                    _dead_hosts.add(host)
                    problems.append(f"{host}: unreachable")
                    continue
                raise RuntimeError(f"claude on {host} rc {r.returncode}: {msg}")
            usd = float(out.get("total_cost_usd") or 0)
            if out.get("is_error"):
                res = str(out.get("result"))
                if any(m in res for m in _AUTH_MARKERS):
                    _dead_hosts.add(host)
                    problems.append(f"{host}: login ended")
                    continue
                raise RuntimeError(f"claude error on {host}: {res[:300]}")
            v = parse(out.get("result") or "")
            ok = True
            return v, host
        finally:
            if called:                                            # failed calls count too
                ledger_add(usd, "sonnet", ok, f"{what} on {host}")
    raise ClaudeUnavailable("; ".join(problems) or "no claude host left this tick")


def judge(prompt: str, vid: str) -> dict:
    """ONE stateless Sonnet call per video (on the first host that can run it). A ledger line per call."""
    v, host = _claude(prompt, f"judge {vid}", parse_verdict)
    v["host"] = host
    return v


# ---------- 4. shape: tags against the run-time vocabulary ----------
def _jlist(v) -> list:
    if isinstance(v, list):
        return v
    try:
        x = json.loads(v) if v else []
    except (TypeError, ValueError):
        return [v]
    return x if isinstance(x, list) else [x]


def build_tag_prompt(vocab: dict, row) -> str:
    """Prompt file + the vocabulary's context + the vocabulary (built now) + the video's stored fields."""
    parts = [TAG_PROMPT_FILE.read_text().rstrip(), ""]
    if vocab.get("context"):
        parts += ["Context:", str(vocab["context"]).strip(), ""]
    parts.append("Vocabulary:")
    for f in vocab.get("facets") or []:
        parts.append(f"\nFacet {f['key']} ({f.get('label') or f['key']}), max {exercise_shape.facet_max(f)}"
                     + (f": {f['hint']}" if f.get("hint") else ""))
        for it in f.get("items") or []:
            parts.append(f"- {it['slug']}: {it.get('label') or it['slug']}"
                         + (f" — {it['hint']}" if it.get("hint") else ""))
    d = dict(row)
    parts += ["", "The video:", f"Title: {d.get('title')}", f"Channel: {d.get('channel')}",
              f"Length: {d.get('duration_s')} s", f"Category: {d.get('category')}",
              f"Summary: {d.get('summary') or ''}",
              "Key points: " + "; ".join(str(x) for x in _jlist(d.get("key_points"))),
              "Equipment: " + ", ".join(str(x) for x in _jlist(d.get("equipment")))]
    return "\n".join(parts)


def parse_tags(text: str, vocab: dict) -> dict:
    """The model's reply -> {facet key: [slug, ...]} for EVERY facet; unknown slugs and duplicates dropped,
    capped at the facet's max. Raises ValueError when there is no JSON object."""
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    a = t.find("{")
    if a < 0:
        raise ValueError(f"no JSON object in reply: {t[:200]!r}")
    # The FIRST object only: the model sometimes adds a sentence (or a second object) after it.
    v, _end = json.JSONDecoder().raw_decode(t[a:])
    if not isinstance(v, dict):
        raise ValueError("reply is not a JSON object")
    out = {}
    for f in vocab.get("facets") or []:
        known = {it["slug"] for it in f.get("items") or []}
        got = v.get(f["key"])
        if got is None:
            got = []
        elif not isinstance(got, list):
            got = [got]
        keep = []
        for x in got:
            if isinstance(x, str) and x in known and x not in keep:
                keep.append(x)
        out[f["key"]] = keep[:exercise_shape.facet_max(f)]
    return out


def tag(prompt: str, vid: str, vocab: dict | None = None) -> dict:
    """ONE Sonnet tag call (same runner, ledger line "tag <vid> on <host>") -> parsed tags."""
    vocab = vocab if vocab is not None else exercise_shape.load_vocab()
    if vocab is None:
        raise ValueError("no vocabulary file")
    tags, _host = _claude(prompt, f"tag {vid}", lambda text: parse_tags(text, vocab))
    return tags


def tag_one(conn, row) -> str:
    """Tag one row: 'tagged' | 'no-vocab' | 'cap:<why>' | 'tag-failed' | 'waiting-claude'. Never touches status."""
    vocab = exercise_shape.load_vocab()
    if vocab is None:
        return "no-vocab"
    ok, why = may_spend()
    if not ok:
        return "cap:" + why
    vid = row["id"]
    row = exercise_db.get(conn, vid) or row
    try:
        tags = tag(build_tag_prompt(vocab, row), vid, vocab)
    except ClaudeUnavailable as e:
        exercise_db.update(conn, vid, tag_next=time.time() + 1800)
        log(f"{vid}: tag: claude unavailable ({e}); retry in 30 min, try not counted")
        return "waiting-claude"
    except Exception as e:  # noqa: BLE001 - a failed tag backs off, never fails the video
        tries = (row["tag_tries"] or 0) + 1
        wait = 1800 * 2 ** tries
        exercise_db.update(conn, vid, tag_tries=tries, tag_next=time.time() + wait)
        log(f"{vid}: tag try {tries} failed, next in {wait // 60} min: {type(e).__name__}: {e}"[:400])
        return "tag-failed"
    exercise_db.update(conn, vid, tags=json.dumps(tags), tags_version=str(vocab.get("version") or ""),
                       tagged_at=time.time())
    log(f"{vid}: tagged ({sum(len(x) for x in tags.values())} tags, vocab {vocab.get('version')!r})")
    return "tagged"


TAG_STOP = ("cap:", "waiting-claude", "no-vocab")


def tag_rows(conn, rows, keep_going=lambda: True, out=None) -> dict:
    """tag_one per row, TAG_GAP_S apart; stops at the first cap / waiting-claude / no-vocab."""
    res = {}
    for i, row in enumerate(rows):
        if not keep_going():
            break
        if i:
            time.sleep(TAG_GAP_S)
        r = tag_one(conn, row)
        res[row["id"]] = r
        if out:
            out(f"{row['id']} {r}")
        if r.startswith(TAG_STOP):
            break
    return res


def tag_all(conn, retag: bool = False, all_rows: bool = False, out=print) -> dict:
    """CLI: kept rows with no tags (--tag-all), + other vocab versions (--retag), every kept row (--retag --all).
    Ignores tag_next / tag_tries; respects the cap. Prints `<id> <result>` per video (never titles)."""
    vocab = exercise_shape.load_vocab()
    if vocab is None:
        out(f"no vocabulary file ({exercise_shape.VOCAB_PATH}): nothing to tag")
        return {}
    q, args = "SELECT * FROM videos WHERE status='kept'", []
    if retag and not all_rows:
        q += " AND (tags IS NULL OR COALESCE(tags_version,'') != ?)"
        args.append(str(vocab.get("version") or ""))
    elif not retag:
        q += " AND tags IS NULL"
    rows = conn.execute(q + " ORDER BY COALESCE(done_at,0) DESC, id", args).fetchall()
    _dead_hosts.clear()
    return tag_rows(conn, rows, out=out)


# ---------- telegram (one line per telegram-sourced video) ----------
def tg_send(text: str) -> bool:
    try:
        cfg = dict(ln.split("=", 1) for ln in TG_CONFIG.read_text().split("\n") if "=" in ln)
        data = urllib.parse.urlencode({"chat_id": cfg["CHAT_ID"].strip(), "text": text}).encode()
        with urllib.request.urlopen(f"https://api.telegram.org/bot{cfg['BOT_TOKEN'].strip()}/sendMessage",
                                    data=data, timeout=20) as resp:
            return resp.status == 200
    except Exception as e:  # noqa: BLE001 - a lost notice is not worth failing the tick
        log(f"telegram send failed: {e}")
        return False


def notify(conn, vid: str) -> None:
    row = exercise_db.get(conn, vid)
    if "telegram" not in json.loads(row["sources"]) or row["notified"] or row["status"] == "pending":
        return
    title = row["title"] or vid
    if row["status"] == "kept":
        msg = f'Exercise · Future: kept "{title}" ({row["category"]})'
    elif row["status"] == "skipped":
        msg = f'Exercise · Future: skipped "{title}": {row["reason"]}'
    else:
        msg = f'Exercise · Future: failed "{title}": {(row["error"] or "")[:200]}'
    if tg_send(msg):
        exercise_db.update(conn, vid, notified=1)


# ---------- 2. processor ----------
def _fail(conn, row, err: str) -> None:
    attempts = row["attempts"] + 1
    if attempts >= exercise_db.MAX_ATTEMPTS:
        exercise_db.update(conn, row["id"], attempts=attempts, error=err[:1000], status="failed", done_at=time.time())
        log(f"{row['id']}: FAILED for good after {attempts} attempts: {err[:200]}")
    else:
        wait = 600 * 2 ** (attempts - 1)
        exercise_db.update(conn, row["id"], attempts=attempts, error=err[:1000], next_try=time.time() + wait)
        log(f"{row['id']}: attempt {attempts} failed, retry in {wait // 60} min: {err[:200]}")


def process_one(conn, row) -> str:
    with tempfile.TemporaryDirectory(prefix=f"exf-{row['id']}-") as tmp:
        return _process_one(conn, row, Path(tmp))


def _judge_and_store(conn, vid: str, work: Path) -> dict:
    """yt-dlp metadata + captions -> ONE Sonnet call -> verdict fields on the row (+ transcript file if kept)."""
    if not [h for h in CLAUDE_HOSTS if h not in _dead_hosts]:
        raise ClaudeUnavailable("every claude host failed earlier this tick")
    info, transcript = fetch_meta(vid, work)
    row = exercise_db.get(conn, vid)
    if info.get("_caption_lang") and not transcript and row["attempts"] < CAPTION_WAITS:
        # YouTube's caption endpoint answered 429 (2 of 3 on 2026-12-18 even with the PO token): wait for it
        # (10, then 20 min) rather than judge blind and pay a second call later.
        exercise_db.update(conn, vid, title=info.get("title"), channel=info.get("channel") or info.get("uploader"),
                           duration_s=exercise_db._int(info.get("duration")))
        raise RuntimeError(f"captions ({info['_caption_lang']}) offered but not delivered (429?); waiting for them")
    exercise_db.update(conn, vid, title=info.get("title"), channel=info.get("channel") or info.get("uploader"),
                       duration_s=exercise_db._int(info.get("duration")),
                       description=(info.get("description") or "")[:5000])
    v = judge(build_prompt(info, transcript), vid)
    exercise_db.update(conn, vid, judged=1, keep=int(v["keep"]), category=v["category"],
                       reason=v["reason"], summary=v["summary"], key_points=json.dumps(v["key_points"]),
                       equipment=json.dumps(v["equipment"]),
                       judged_from="transcript" if transcript else "title+description", error=None)
    if v["keep"] and transcript:
        if not os.path.ismount(MOUNT):
            raise RuntimeError(f"{MOUNT} is not a mountpoint: transcript not stored")
        MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        (MEDIA_DIR / f"{vid}.transcript.txt").write_text(transcript + "\n")
        exercise_db.update(conn, vid, transcript_path=str(MEDIA_DIR / f"{vid}.transcript.txt"))
    log(f"{vid}: judged on {v['host']} keep={v['keep']} category={v['category']!r} "
        f"({'transcript' if transcript else 'title+description'})")
    return v


def _store_file(conn, vid: str, work: Path) -> str:
    row = exercise_db.get(conn, vid)
    out, side = download(vid, work / f"{vid}.yt.json")
    meta = {"source": f"https://www.youtube.com/watch?v={vid}", "pipeline": PIPELINE,
            "created": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "url": f"https://www.youtube.com/watch?v={vid}", "id": vid, "title": row["title"],
            "channel": row["channel"], "sources": json.loads(row["sources"]), "category": row["category"],
            "video_file": out.name, "short_side": side}
    (MEDIA_DIR / f"{vid}.info.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False) + "\n")
    exercise_db.update(conn, vid, video_path=str(out), video_bytes=out.stat().st_size, video_height=side)
    log(f"{vid}: file {out} ({out.stat().st_size / 1e6:.1f} MB, {side}p)")
    return str(out)


def _process_one(conn, row, work: Path) -> str:
    vid = row["id"]
    if not row["judged"]:
        ok, why = may_spend()
        if not ok:
            return "cap:" + why
        _judge_and_store(conn, vid, work)
        row = exercise_db.get(conn, vid)
        time.sleep(GAP_S)
    if not row["keep"]:
        exercise_db.update(conn, vid, status="skipped", done_at=time.time(), error=None)
        return "skipped"
    _store_file(conn, vid, work)
    exercise_db.update(conn, vid, status="kept", done_at=time.time(), error=None)
    try:                                   # tagging never changes the kept result
        tag_one(conn, exercise_db.get(conn, vid))
    except Exception as e:  # noqa: BLE001
        log(f"{vid}: tag after keep failed: {type(e).__name__}: {e}"[:400])
    return "kept"


def refresh_candidates(conn, limit: int):
    """Done rows judged without a transcript, or kept with a file under 720p, not refreshed yet."""
    return conn.execute(
        "SELECT * FROM videos WHERE status IN ('kept','skipped') AND refreshed_at IS NULL AND ("
        " judged_from='title+description' OR (status='kept' AND COALESCE(video_height,0) < 720))"
        f" ORDER BY {exercise_db.DUE_ORDER} LIMIT ?", (limit,)).fetchall()


def refresh_one(conn, row) -> str:
    """Re-fetch captions; with a transcript now, re-judge (one Sonnet call). Kept -> a better file if offered.
    The old file is replaced only by a verified new one (download() renames a checked file)."""
    vid = row["id"]
    ok, why = may_spend()
    if not ok:
        return "cap:" + why
    with tempfile.TemporaryDirectory(prefix=f"exf-r-{vid}-") as tmp:
        work = Path(tmp)
        info, transcript = fetch_meta(vid, work)
        note = []
        if row["judged_from"] != "transcript" and transcript:
            time.sleep(GAP_S)
            v = judge(build_prompt(info, transcript), vid)
            exercise_db.update(conn, vid, keep=int(v["keep"]), category=v["category"], reason=v["reason"],
                               summary=v["summary"], key_points=json.dumps(v["key_points"]),
                               equipment=json.dumps(v["equipment"]), judged_from="transcript")
            if v["keep"]:
                (MEDIA_DIR / f"{vid}.transcript.txt").write_text(transcript + "\n")
                exercise_db.update(conn, vid, transcript_path=str(MEDIA_DIR / f"{vid}.transcript.txt"))
            note.append(f"re-judged keep={v['keep']} {v['category']!r}")
        row = exercise_db.get(conn, vid)
        offered = max((min(f.get("width") or 0, f.get("height") or 0) for f in info.get("formats") or []
                       if f.get("vcodec") not in (None, "none")), default=0)
        if row["keep"] and offered > (row["video_height"] or 0):
            time.sleep(GAP_S)
            _store_file(conn, vid, work)
            note.append(f"file {row['video_height']}p -> {exercise_db.get(conn, vid)['video_height']}p")
            if row["status"] != "kept":
                exercise_db.update(conn, vid, status="kept", done_at=time.time())
        elif not row["keep"] and row["status"] == "kept":
            exercise_db.update(conn, vid, status="skipped")      # the file stays on disk; nothing deleted
            note.append("now skipped (file kept on disk)")
        if (info.get("_caption_lang") and not transcript) or not offered:
            raise RuntimeError("refresh: captions offered but not delivered, or no formats (bot check?); "
                               "tried again on a later tick")
        exercise_db.update(conn, vid, refreshed_at=time.time())
    log(f"{vid}: refreshed: {', '.join(note) or 'nothing better offered'}")
    return "refreshed"


def process(conn, limit: int | None = None, refresh: int = REFRESH_PER_TICK, rows=None,
            keep_going=lambda: True) -> dict:
    res = {}
    _dead_hosts.clear()
    catch_up = rows is None                # the window passes rows: the per-row hook is enough there
    if rows is None:
        if limit is None:
            limit = BACKLOG_PER_TICK if exercise_db.pending_count(conn) > BACKLOG_AT else PER_TICK
        rows = exercise_db.due(conn, limit)
    for i, row in enumerate(rows):
        if not keep_going():
            break
        if i:
            time.sleep(GAP_S)
        try:
            r = process_one(conn, row)
        except ClaudeUnavailable as e:
            exercise_db.update(conn, row["id"], error=f"claude unavailable: {e}"[:1000], next_try=time.time() + 1800)
            log(f"{row['id']}: claude unavailable ({e}); retry in 30 min, attempt not counted")
            res[row["id"]] = "waiting-claude"
            continue
        except Exception as e:  # noqa: BLE001 - one bad video must not stop the tick
            _fail(conn, row, f"{type(e).__name__}: {e}")
            r = "error"
        if r.startswith("cap:"):
            log(f"spend cap: {r[4:]}; starting nothing more this tick")
            res[row["id"]] = r
            return res
        res[row["id"]] = r
        notify(conn, row["id"])
    if not rows and refresh:
        for row in refresh_candidates(conn, refresh):
            try:
                r = refresh_one(conn, row)
            except Exception as e:  # noqa: BLE001 - try again on a later tick
                log(f"{row['id']}: refresh failed: {type(e).__name__}: {e}"[:400])
                r = "refresh-error"
            res[row["id"]] = r
            if r.startswith("cap:"):
                break
            time.sleep(GAP_S)
    if catch_up and keep_going() and exercise_shape.load_vocab() is not None:
        try:
            for vid, r in tag_rows(conn, exercise_db.need_tags(conn, TAG_PER_TICK), keep_going).items():
                res[f"{vid}:tag"] = r
        except Exception as e:  # noqa: BLE001 - the catch-up never fails the tick
            log(f"tag catch-up failed: {type(e).__name__}: {e}"[:400])
    return res


def _take_lock(block: bool):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock = open(STATE_DIR / "exercise-sync.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | (0 if block else fcntl.LOCK_NB))
    except BlockingIOError:
        lock.close()
        return None
    return lock


def run_window(conn, now=time.time, sleep=time.sleep, lock=True) -> dict:
    """The Thursday-evening backfill. Inside the window only: today's rows first (process()), then held
    `queued` rows newest like first, paced, until Fri 10:30 IST, the cap (USD 50 loop / 300 overall,
    read from the ledger before every call), or an empty queue. One bot line when it closes."""
    if not in_window(now()):
        s0, e0 = window_bounds(now())
        log(f"window: outside it (next {dt.datetime.fromtimestamp(s0, IST):%a %d %b %H:%M} IST); queued rows untouched")
        return {"ran": False}
    start, end = window_bounds(now())
    queued0 = exercise_db.queued_count(conn)
    if not queued0:
        log("window: nothing queued; nothing to do")
        return {"ran": False, "queued": 0}
    usd0 = ledger_week(now())[1]
    tally = {"judged": 0, "kept": 0, "skipped": 0, "failed": 0, "errors": 0}
    stop = ""
    keep_going = lambda: in_window(now()) and now() < end   # noqa: E731
    while not stop:
        if not keep_going():
            stop = "window end"
            break
        ok, why = may_spend(now())
        if not ok:
            stop = why
            break
        lk = _take_lock(block=True) if lock else None
        try:
            today = exercise_db.due(conn, BACKLOG_PER_TICK, now=now())
            rows = today or exercise_db.due_queued(conn, BACKLOG_PER_TICK, now=now())
            if not rows:
                if not exercise_db.queued_count(conn):
                    stop = "queue empty"
                    break
                nxt = conn.execute("SELECT MIN(next_try) FROM videos WHERE status='queued'").fetchone()[0] or 0
                wait = max(60, min(nxt - now(), 600, end - now()))
            else:
                res = process(conn, rows=rows, refresh=0, keep_going=keep_going)
                for vid, r in res.items():
                    if r.startswith("cap:"):
                        stop = r[4:]
                        continue
                    if r in ("kept", "skipped"):
                        tally["judged"] += 1
                        tally[r] += 1
                    elif exercise_db.get(conn, vid)["status"] == "failed":
                        tally["failed"] += 1
                    else:
                        tally["errors"] += 1
                wait = GAP_S
        finally:
            if lk:
                lk.close()
        if not stop:
            sleep(max(0, min(wait, end - now())))
    spent = ledger_week(now())[1] - usd0
    left = exercise_db.queued_count(conn)
    line = (f"Exercise · Future backlog window closed ({stop}): {tally['judged']} judged, {tally['kept']} kept, "
            f"{tally['skipped']} skipped, {tally['failed']} failed, USD {spent:.2f} this window, {left} still queued.")
    log(line)
    tg_send(line)
    return {"ran": True, "stop": stop, "usd": spent, "queued_left": left, **tally}


def window_dry_run(conn, now: float | None = None) -> str:
    """What the next (or current) window would take and the budget it would have. No Claude, no YouTube."""
    now = now or time.time()
    start, end = window_bounds(now)
    ref = max(now, start)
    total, mine = ledger_week(ref) if week_start(ref) <= now else (0.0, 0.0)
    budget = max(0.0, min(WINDOW_LOOP_CAP_USD - mine, OVERALL_CAP_USD - total))
    calls = []
    try:
        for ln in LEDGER.read_text().splitlines():
            r = json.loads(ln)
            if r.get("loop") == LOOP and r.get("ok") and float(r.get("usd") or 0) > 0:
                calls.append(float(r["usd"]))
    except (OSError, ValueError):
        pass
    per = sum(calls) / len(calls) if calls else 0.03
    per_video_s = 90.0
    hours = (end - max(now, start)) / 3600
    by_money = int(budget / per) if per else 0
    by_time = int(hours * 3600 / per_video_s)
    queued = exercise_db.queued_count(conn)
    first = [r["id"] for r in exercise_db.due_queued(conn, 3, now=start)]
    return "\n".join([
        f"window: {dt.datetime.fromtimestamp(start, IST):%a %d %b %Y %H:%M} -> "
        f"{dt.datetime.fromtimestamp(end, IST):%a %d %b %H:%M} IST ({'NOW' if in_window(now) else 'next'}), {hours:.1f} h",
        f"ahead of the backlog: {exercise_db.pending_count(conn)} pending (telegram/like/saved)",
        f"queued (like-backfill): {queued}; first ids: {', '.join(first)}",
        f"budget: loop cap {WINDOW_LOOP_CAP_USD:.0f} - spent this week {mine:.2f} = {WINDOW_LOOP_CAP_USD - mine:.2f}; "
        f"overall {OVERALL_CAP_USD:.0f} - {total:.2f}; usable USD {budget:.2f}",
        f"USD per call (mean of {len(calls)} ok calls): {per:.4f} -> about {by_money} videos by money, "
        f"{by_time} by time ({per_video_s:.0f} s per video) -> would take about {min(by_money, by_time, queued)}",
    ])


def mark_test(conn, vid: str) -> None:
    """A lane's test row: source becomes "test" (hidden from the page by default). Nothing deleted."""
    row = exercise_db.get(conn, vid)
    if not row:
        raise SystemExit(f"{vid}: no such row")
    exercise_db.update(conn, vid, sources=json.dumps(["test"]), first_source="test")
    log(f"{vid}: marked as a test row (was {row['sources']})")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--fake", action="append", default=[], help="add a test-source candidate by URL (test path)")
    ap.add_argument("--inbox", help="inbox path (default $EXERCISE_TG_INBOX or the star-trek-camera one)")
    ap.add_argument("--no-collect", action="store_true")
    ap.add_argument("--no-process", action="store_true")
    ap.add_argument("--refresh", type=int, default=REFRESH_PER_TICK,
                    help="max older rows to re-fetch (captions / better file) when nothing is pending")
    ap.add_argument("--mark-test", action="append", default=[], metavar="ID", help="mark a row as a test row")
    ap.add_argument("--window", action="store_true", help="run the Thursday-evening backfill window (if inside it)")
    ap.add_argument("--window-dry-run", action="store_true", help="print what the next window would take; no calls")
    ap.add_argument("--tag-all", action="store_true", help="tag every kept row that has no tags (cap respected)")
    ap.add_argument("--retag", action="store_true",
                    help="like --tag-all, plus kept rows tagged with another vocabulary version")
    ap.add_argument("--all", action="store_true", help="with --retag: every kept row")
    a = ap.parse_args(argv)
    if a.all and not a.retag:
        ap.error("--all goes with --retag")
    if a.tag_all or a.retag:
        lock = _take_lock(block=True)       # the tick's lock: never alongside a tick
        try:
            tag_all(exercise_db.connect(), retag=a.retag, all_rows=a.all)
        finally:
            lock.close()
        return 0
    if a.window_dry_run:
        print(window_dry_run(exercise_db.connect()))
        return 0
    if a.window:
        run_window(exercise_db.connect())
        return 0
    lock = _take_lock(block=False)
    if lock is None:
        log("another tick is running; exiting")
        return 0
    conn = exercise_db.connect()
    for vid in a.mark_test:
        mark_test(conn, vid)
    for url in a.fake:
        for vid in extract_ids(url):
            log(f"--fake {vid}: {exercise_db.add_candidate(conn, vid, 'test', ref=None)}")
    if not a.no_collect:
        collect_inbox(conn, Path(a.inbox) if a.inbox else None)
    if not a.no_process:
        res = process(conn, refresh=a.refresh)
        log(f"tick: {json.dumps(res)}; {may_spend()[1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
