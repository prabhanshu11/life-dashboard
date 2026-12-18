"""Exercise · Future pipeline, one tick (docs/exercise-future/BRIEF.md part A).

  1. Telegram collector: new rows of the bot inbox (star-trek-camera data/tg/inbox.jsonl,
     $EXERCISE_TG_INBOX) -> YouTube ids -> pending rows. Byte offset per inbox path in the
     state file, reset on rotation (new inode) or truncation (size < offset).
  2. Processor: up to 5 pending rows, oldest first: yt-dlp metadata + captions -> ONE
     `claude -p --model sonnet` call (judge + summarise, prompt in pi/exercise_prompt.md)
     -> keep: download <= 720p mp4 to /mnt/pi-hdd/life-dashboard/exercise-future/.
  3. Telegram-sourced videos get ONE line back on @ship_computer_bot (sendMessage only,
     never getUpdates).

Run:  .venv/bin/python -m pi.exercise_pipeline [--fake URL] [--no-process] [--no-collect]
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

HOME = Path.home()
PIPELINE = "life-dashboard/pi/exercise_pipeline.py"
LOOP = "exercise-future"
LOOP_CAP_USD = float(os.environ.get("EXERCISE_LOOP_CAP_USD", "5"))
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
YTDLP = ["/usr/bin/uvx", "--from", "yt-dlp[default]", "yt-dlp", "--js-runtimes", "node", "--no-progress"]
FORMAT = "bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[height<=720][ext=mp4]/bv*[height<=720]+ba/b[height<=720]/b"
PER_TICK = 5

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


def may_spend() -> tuple[bool, str]:
    total, mine = ledger_week()
    if total >= OVERALL_CAP_USD:
        return False, f"overall weekly cap reached (USD {total:.2f} >= {OVERALL_CAP_USD:.0f})"
    if mine >= LOOP_CAP_USD:
        return False, f"{LOOP} weekly cap reached (USD {mine:.2f} >= {LOOP_CAP_USD:.0f})"
    return True, f"week so far: overall USD {total:.2f}, {LOOP} USD {mine:.2f}"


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
    text = ""
    if want:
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


def download(vid: str, info_json: Path | None = None) -> Path:
    """<= 720p mp4 into MEDIA_DIR. With the info JSON fetched seconds earlier in this tick the
    stream URLs are reused (--load-info-json), so YouTube sees no second extraction: its "Sign in to
    confirm you're not a bot" answer hit the second extraction on 2 of 3 videos on 2026-12-18.
    Then the URL with the default clients, then the mweb client."""
    if not os.path.ismount(MOUNT):
        raise RuntimeError(f"{MOUNT} is not a mountpoint: refusing to download (never the SSD or /mnt/external)")
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    common = [*YTDLP, "-f", FORMAT, "--merge-output-format", "mp4", "--no-playlist",
              "-o", str(MEDIA_DIR / "%(id)s.%(ext)s")]
    url = f"https://www.youtube.com/watch?v={vid}"
    # Last resort: the mweb player client still offered format 18 (360p progressive mp4) while the
    # default clients were bot-checked down to storyboards only (measured 2026-12-18 11:3x).
    tries = ([["--load-info-json", str(info_json)]] if info_json and info_json.exists() else []) + \
        [[url], ["--extractor-args", "youtube:player_client=mweb", url]]
    errs = []
    for t in tries:
        r = _run([*common, *t], timeout=1800)
        out = MEDIA_DIR / f"{vid}.mp4"
        if out.exists():
            return out
        cands = [p for p in MEDIA_DIR.glob(f"{vid}.*") if p.suffix in (".mp4", ".webm", ".mkv")]
        if cands:
            return cands[0]
        errs.append(f"rc {r.returncode}: {(r.stderr or r.stdout)[-300:]}")
    raise RuntimeError("download failed: " + " | ".join(errs))


# ---------- the one claude call ----------
def build_prompt(info: dict, transcript: str) -> str:
    desc = (info.get("description") or "")[:2500]
    parts = [PROMPT_FILE.read_text().rstrip(), "",
             f"Title: {info.get('title')}", f"Channel: {info.get('channel') or info.get('uploader')}",
             f"Length: {info.get('duration')} s", f"Description:\n{desc}", ""]
    parts.append(f"Transcript:\n{transcript[:14000]}" if transcript else "Transcript: none available.")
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
# Where the call may run, in order. "local" = this machine. The desktop's own claude login ended
# (loginEnded=time_limit, seen 2026-12-18), so the laptop is the fallback until he signs in again
# there; laptop-lan first, Tailscale `laptop` last (his channel order).
CLAUDE_HOSTS = [h for h in os.environ.get("EXERCISE_CLAUDE_HOSTS", "local,laptop-lan,laptop").split(",") if h]
_dead_hosts: set[str] = set()        # hosts that failed this tick are not retried until the next tick
_AUTH_MARKERS = ("Failed to authenticate", "auth login", "Not logged in", "Invalid API key", "setup-token")


def _claude_cmd(host: str) -> list[str]:
    if host == "local":
        return [CLAUDE, *CLAUDE_ARGS]
    remote = "cd /tmp && ~/.local/bin/claude " + " ".join("''" if a == "" else a for a in CLAUDE_ARGS)
    return ["/usr/bin/ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", host, remote]


def judge(prompt: str, vid: str) -> dict:
    """ONE stateless Sonnet call per video (on the first host that can run it). A ledger line per call."""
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
            v = parse_verdict(out.get("result") or "")
            ok = True
            v["host"] = host
            return v
        finally:
            if called:                                            # failed calls count too
                ledger_add(usd, "sonnet", ok, f"judge {vid} on {host}")
    raise ClaudeUnavailable("; ".join(problems) or "no claude host left this tick")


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


def _process_one(conn, row, work: Path) -> str:
    vid = row["id"]
    if not row["judged"]:
        if not [h for h in CLAUDE_HOSTS if h not in _dead_hosts]:
            raise ClaudeUnavailable("every claude host failed earlier this tick")
        ok, why = may_spend()
        if not ok:
            return "cap:" + why
        info, transcript = fetch_meta(vid, work)
        fields = {"title": info.get("title"), "channel": info.get("channel") or info.get("uploader"),
                  "duration_s": exercise_db._int(info.get("duration")),
                  "description": (info.get("description") or "")[:5000]}
        exercise_db.update(conn, vid, **fields)
        v = judge(build_prompt(info, transcript), vid)
        log(f"{vid}: judged on {v['host']}")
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
        row = exercise_db.get(conn, vid)
        log(f"{vid}: judged keep={bool(row['keep'])} category={row['category']!r} ({row['judged_from']})")
    if not row["keep"]:
        exercise_db.update(conn, vid, status="skipped", done_at=time.time(), error=None)
        return "skipped"
    out = download(vid, work / f"{vid}.yt.json")
    meta = {"source": f"https://www.youtube.com/watch?v={vid}", "pipeline": PIPELINE,
            "created": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "url": f"https://www.youtube.com/watch?v={vid}", "id": vid, "title": row["title"],
            "channel": row["channel"], "sources": json.loads(row["sources"]), "category": row["category"],
            "video_file": out.name}
    (MEDIA_DIR / f"{vid}.info.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False) + "\n")
    exercise_db.update(conn, vid, status="kept", video_path=str(out), video_bytes=out.stat().st_size,
                       done_at=time.time(), error=None)
    log(f"{vid}: kept, {out} ({out.stat().st_size / 1e6:.1f} MB)")
    return "kept"


def process(conn, limit: int = PER_TICK) -> dict:
    res = {}
    _dead_hosts.clear()
    for row in exercise_db.due(conn, limit):
        try:
            r = process_one(conn, row)
        except ClaudeUnavailable as e:
            exercise_db.update(conn, row["id"], error=f"claude unavailable: {e}"[:1000], next_try=time.time() + 1800)
            log(f"{row['id']}: claude unavailable ({e}); retry in 30 min, attempt not counted; stopping this tick")
            res[row["id"]] = "waiting-claude"
            continue
        except Exception as e:  # noqa: BLE001 - one bad video must not stop the tick
            _fail(conn, row, f"{type(e).__name__}: {e}")
            r = "error"
        if r.startswith("cap:"):
            log(f"spend cap: {r[4:]}; starting nothing more this tick")
            res[row["id"]] = r
            break
        res[row["id"]] = r
        notify(conn, row["id"])
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--fake", action="append", default=[], help="add a telegram-source candidate by URL (test path)")
    ap.add_argument("--inbox", help="inbox path (default $EXERCISE_TG_INBOX or the star-trek-camera one)")
    ap.add_argument("--no-collect", action="store_true")
    ap.add_argument("--no-process", action="store_true")
    a = ap.parse_args(argv)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock = open(STATE_DIR / "exercise-sync.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("another tick is running; exiting")
        return 0
    conn = exercise_db.connect()
    for url in a.fake:
        for vid in extract_ids(url):
            log(f"--fake {vid}: {exercise_db.add_candidate(conn, vid, 'telegram', ref=None)}")
    if not a.no_collect:
        collect_inbox(conn, Path(a.inbox) if a.inbox else None)
    if not a.no_process:
        res = process(conn)
        log(f"tick: {json.dumps(res)}; {may_spend()[1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
