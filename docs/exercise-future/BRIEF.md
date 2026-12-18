# BRIEF — lane EXERCISE-FUTURE-1218 (Opus)

Written 2026-12-18 by the foreground session he asked. One lane, one deliverable.

## His words that bind this work (2026-12-18, verbatim, voice-typed)

> "Whatever I send on the Telegram computer bot, if it is a YouTube video, those among those, the ones related to
> improvement of life like exercising, They should be downloaded and summarized and listed under a new exercise, future
> section in my life dashboard. Same goes for any new likes that I do on the YouTube website itself."

Reading of it (the session's, not his words): two sources (bot messages, YouTube likes) → keep only life-improvement
videos → download + summarise → a new dashboard section named **Exercise · Future** (things to do later).

## Sources read (measured 2026-12-18, laptop `omarchy` + desktop `omarchy-desktop`)

- `~/Programs/CLAUDE.md` (binding: git discipline, uv only, no sudo without sudo-with-notify, provenance in generated
  images, LAN first, loop spend ledger, `file://` paths), `life-dashboard/CLAUDE.md`, `IDEAS.md` §3 and §4.
- The bot is `@ship_computer_bot`. Its ONE poller is `strek-wrong-tap.service` on the desktop
  (`star-trek-camera/scripts/goal/wrong_tap.py`, `TG_BUTTONS=1 TG_AGENT=1`). Every inbound text is appended verbatim to
  `~/Programs/star-trek-camera/data/tg/inbox.jsonl` on the desktop BEFORE routing. Row:
  `{"ts": <epoch>, "iso": "...", "text": "...", "message_id": N, "via": ..., ...}`. No YouTube link in it yet (25 rows).
  Never start a second getUpdates poller (409 fight).
- Bare text today goes to `tg_agent.classify` → route `agent` → an Opus `claude -p` call (`scripts/goal/tg_agent.py:66`).
  So a bare YouTube link currently costs an Opus call and gets an unrelated reply.
- Life dashboard is live on the desktop: user unit `life-dashboard.service`, port 8090, `WorkingDirectory=.../pi`,
  started with `uv run --no-project --with fastapi ...`; deploy = push `master`, then `deploy/desktop/deploy.sh` ON the
  desktop. Pages go through `render_page()` and the shared shell (`pi/templates/_shell_header.html`,
  `docs/site-shell-2026-09-24.md`). Desktop clone is clean and equal to `origin/master`.
- Likes: this works on the LAPTOP only (Chrome profile `Default`, keyring unlocked in his session):
  `uvx --with secretstorage yt-dlp --cookies-from-browser chrome+gnomekeyring --flat-playlist --playlist-end 5
  --print "%(id)s | %(title)s | %(channel)s | %(duration)s" "https://www.youtube.com/playlist?list=LL"`
  → newest first; today's top: `N1CaLhZdgnI` Gironda pull-ups, `xu0ngRdXbzk` squat mobility, `h-z252yU6ag` SI joint
  pain, then two non-exercise shorts. Without `secretstorage`: "cannot decrypt v11 cookies". On the desktop the keyring
  item is locked over ssh ("Item is locked!"), so the likes reader is a laptop unit.
- Desktop: `uvx yt-dlp` works (2026.10.26), `~/.local/bin/claude` 2.1.347 (not on the ssh PATH: use the full path),
  linger on, `~/.config/telegram-send/config` present. Pi 4 TB drive is NFS-mounted at `/mnt/pi-hdd` (2.1 T free).
  `/mnt/external` is 99 % full: do not write there. Laptop must hold no video data (his 10-31 rule).
- Spend ledger: `~/.local/share/agent-loops/spend.jsonl` on the desktop; reference code
  `~/Programs/career/reply-watch/common.py` (`ledger_week`) and star-trek-camera `scripts/tagging/loop.py` on the desktop.

## Deliverable

### A. Pipeline on the desktop (life-dashboard repo)

1. `pi/exercise_db.py`: SQLite `exercise.db` beside the other DBs (gitignored like them if they are; check). One row
   per YouTube video id: id, url, source (`telegram` | `like`), first_seen ts, the Telegram message_id or like position,
   title, channel, duration_s, status (`pending` → `kept` | `skipped` | `failed`), verdict reason, category, summary,
   key points (JSON list), video path, transcript path, error, attempts, timestamps. Nothing is ever deleted; a second
   sighting of the same id from the other source only adds the source.
2. Telegram collector: reads new rows of `star-trek-camera/data/tg/inbox.jsonl` (byte offset kept in state, survives
   rotation/truncation), extracts every YouTube URL form (`youtu.be/`, `watch?v=`, `/shorts/`, `/live/`,
   `m.youtube.com`, `music.youtube.com`) → `pending` row. Path from an env var with that default.
3. Ingest endpoint `POST /api/exercise/candidates` `{source, videos:[{id, title?, channel?, duration?}]}` for the
   laptop likes reader (LAN only like the rest of the app; idempotent).
4. Processor (one tick, run by a desktop user timer every 10 min; also triggerable `POST /api/exercise/process`):
   for each `pending` row, oldest first, max 5 per tick:
   - `yt-dlp` metadata + description + subtitles (auto captions allowed, English/Hindi) → transcript text. Reuse
     `~/Programs/utilities/watchparty/vtt_parser.py` ideas if useful; no cookies needed on the desktop.
   - ONE `claude -p --model sonnet` call (stateless, JSON out) that both judges and summarises. Keep rule, from his
     words: keep a video when it teaches or shows something he can DO to improve his life — exercise, strength,
     mobility, posture, pain/rehab, sleep, food, meditation, routines. Skip entertainment, news, comedy, product
     reviews, tech. Output: `{keep, category, reason, summary (≤ 80 words, plain), key_points[≤ 6] (the moves/steps,
     with sets/reps/cues when stated), equipment}`. No transcript → judge from title + description and say so in the row.
     The prompt lives in ONE small file (`pi/exercise_prompt.md`), ≤ 25 lines, so he can edit it.
   - `keep` → download ≤ 720p mp4 to `/mnt/pi-hdd/life-dashboard/exercise-future/<id>.mp4` plus `<id>.info.json`
     (`source`, `pipeline`, `created`, url, title) and `<id>.transcript.txt`. Fail LOUDLY (row `failed`, error text)
     if `/mnt/pi-hdd` is not a mountpoint; never fall back to the SSD or `/mnt/external`. Any thumbnail/image we
     generate carries provenance metadata (CLAUDE.md); prefer linking `i.ytimg.com` or serving yt-dlp's own thumbnail
     with the info.json beside it.
   - `skipped` rows keep title + reason (the page can show them folded).
   - Failures retry on later ticks with backoff, max 5 attempts (Pi-hole may block YouTube at night: that is a retry,
     not an alarm).
   - Telegram: for a `telegram`-source video send ONE line when it finishes, through
     `~/Programs/phone-file-transfer/telegram-send.py` (full paths): `Exercise · Future: kept "<title>" (<category>)`
     or `skipped "<title>": <reason>`. Likes get no Telegram line.
5. Spend: loop name `exercise-future` in the desktop ledger, one line per `claude -p` call (failed calls count),
   checked before each call: stop at ≥ 300 overall or ≥ 5 for this loop this week (own cap USD 5 under the 50; week
   resets Friday 10:35 IST). At the cap: start nothing, one status line, never a question.
6. Units in `deploy/desktop/`: `life-exercise-sync.service` + `.timer` (10 min, Persistent), installed by `deploy.sh`
   the same way as the finance units. Full paths in units; log to the journal.

### B. Likes reader on the laptop

`collectors/youtube_likes.py` (or similar) + `deploy/laptop/life-youtube-likes.{service,timer}` (every 30 min while
the laptop is awake, user unit, full paths, `uvx --with secretstorage yt-dlp ...` as measured). It lists the newest 30
likes, diffs against a small seen-id state file (`~/.local/state/life-dashboard/youtube-likes-seen.json`), and POSTs
new ids to the desktop: LAN `http://192.168.0.103:8090` first, then `ssh desktop-auto` + curl on localhost as the
away-from-home path. Posted ids are marked seen only after a 2xx. No video, transcript or thumbnail is stored on the
laptop. **Baseline:** on first run everything already liked is marked seen WITHOUT processing, except the newest 5,
which go through the pipeline as the first proof (his ask is "new likes"; the 5 are the demonstration, say so in the
report). Record the two laptop unit files in `~/Programs/local-bootstrapping` (System Modifications Sync Tracker:
doc + `LB_USER_UNITS` if that is how the other user units are tracked; run the cross-machine git check first).

### C. The section

- Page `GET /exercise` through `render_page()`, nav entry **Exercise** after `Content` in `_shell_header.html`
  (`data-section="exercise"`), page heading **Exercise · Future**. `GET /api/exercise?status=kept` feeds it.
- One card per kept video, newest first: thumbnail, title, channel, length, source chip (Telegram / Liked), date,
  category, the summary, the key points as a short list, **Play** (the downloaded file, `GET /exercise/media/<id>`
  with HTTP Range so seeking works on the wall and phone) and **YouTube ↗**. Category filter chips when > 1 category.
  A folded "Skipped (n)" list at the bottom with title + reason. Empty state says what to do (send the bot a link, or
  like a video).
- Use the shell tokens (`pi/static/shell.css`), light + dark, phone 390 px and desktop 1440 px, everything reachable
  by finger (no hover-only, no keyboard-only). No new framework. Typed text: none on this page.
- Tests in `tests/` (URL extraction, inbox offset/rotation, db idempotence, verdict parsing with a faked `claude`,
  ledger cap, mount guard, page + API smoke); short named tests, one at a time on the laptop.

### D. Bot router (star-trek-camera, small, LAST, separate commit)

Only after A–C are live. In `scripts/goal/tg_agent.py::classify` a message whose text is only YouTube link(s) (plus
optional words) gets a new route (e.g. `youtube`) that does NOT call the Opus agent and sends nothing itself (the
pipeline's one line in A.4 is the reply). Read `docs/LANE-RULES.md` and `docs/design/telegram-agent.md` first, own
clone + branch (never a worktree), tests, then the repo's normal deploy for `strek-wrong-tap` on the desktop. The
untracked files on the desktop clone (`.env.bak-20260904-rotation`, `config/entry_pose.candidate.json`) are not yours.
If this cannot be done cleanly inside the time-box, leave it and say so in the report; A–C do not depend on it.

## Rules for this lane

- Own clone + branch: `git clone ~/Programs/life-dashboard ~/Programs/life-dashboard-exercise-future-1218`, branch
  `exercise-future-1218`, remote set to GitHub. Commit as each part works. Merge to `master`, push, deploy with
  `deploy/desktop/deploy.sh` on the desktop (`ssh desktop-lan`), verify there.
- **No sudo.** Nothing here needs root; if you find you do, stop and report the full list.
- No Fable anywhere; the per-video call is Sonnet. Python via `uv` only.
- Never delete data. Never touch the laptop power profile, Tailscale, Pi-hole settings, or the getUpdates poller.
- Waits > 2 min are ONE blocking shell call. Reading > a few hundred lines goes to a reader worker.
- Time-box: nothing shipped after 45 min → failure report. Otherwise finish A, then B, then C, then D.
- **Done = ON and seen:** the timer units active on both machines, the newest-5 likes processed on the desktop
  (expect the three exercise ones kept and downloaded to the Pi drive, the two shorts skipped), one YouTube link
  pushed through the Telegram path end-to-end WITHOUT a second poller (append a clearly marked test row to a COPY of
  the inbox via the env var, or use the collector's `--fake` entry; do not write fake rows into his real inbox),
  `curl` proof of `/exercise`, `/api/exercise`, and a Range request on one media file, plus headless screenshots
  (Playwright) at 390 px and 1440 px, light and dark, saved under `docs/exercise-future/` with provenance metadata.
- Report: `docs/exercise-future/REPORT.md`, ≤ 30 lines: what is on, the exact URLs, the proof commands with their
  output lines, spend so far, what is NOT done. Commit it.
