# REPORT — lane EXERCISE-FUTURE-1218 (2026-12-18, 10:56–11:40 IST)

**ON:** page http://192.168.0.103:8090/exercise ("Exercise · Future", nav entry "Exercise" after Content), API `/api/exercise`.
Desktop `omarchy-desktop`: `life-exercise-sync.timer` (10 min) → `life-exercise-sync.service`; `life-dashboard.service` serves page + media.
Laptop `omarchy`: `life-youtube-likes.timer` (30 min) → `life-youtube-likes.service`; tracked in local-bootstrapping `97d25e6` (`LB_USER_UNITS`).
Media: `/mnt/pi-hdd/life-dashboard/exercise-future/<id>.mp4` + `<id>.info.json` (source, pipeline, created) [+ `.transcript.txt`].

**First run (the newest 5 likes, as the demonstration; older 25 likes marked seen unprocessed):**
| id | title | verdict | file |
|---|---|---|---|
| N1CaLhZdgnI | Stop Doing Rows: Try Gironda Pull-Ups Instead | kept, strength | N1CaLhZdgnI.mp4 7.7 MB |
| xu0ngRdXbzk | Her Squat Mobility Warm-Up Is GOLD! | kept, mobility | xu0ngRdXbzk.mp4 2.8 MB |
| h-z252yU6ag | SI Joint Pain & Training | kept, pain/rehab | h-z252yU6ag.mp4 1.9 MB |
| pPM90CBudZg | Fisherman Shows How To Escape Great White | skipped (shark encounter) | — |
| 5aISmfuHYuw | average pop the balloon video | skipped (comedy) | — |
Telegram path: a marked test row with `OwLD_KWG7Xw` (socks/balance mobility short) appended to a COPY of the bot inbox, collected → kept, 1.6 MB, one bot line sent (`notified=1`). His real inbox untouched; no second poller.

**Proofs:** `curl /exercise` → 200, 11835 B, `<h1>Exercise · Future</h1>`; `curl /api/exercise?status=kept` → 4 kept, counts {kept 4, skipped 2};
`curl -H 'Range: bytes=0-1023' /exercise/media/N1CaLhZdgnI` → `206 Partial Content`, `content-range: bytes 0-1023/7684386`;
laptop journal: `LAN 200: {"new":[5 ids],"seen":[]}`; tests `tests/test_exercise.py` 10 passed, `tests/test_site_shell.py` 10 passed.
Screenshots (PNG tEXt source/pipeline/created): `screenshot-{390,1440}-{light,dark}.png` here.

**Spend:** loop `exercise-future`, 10 ledger lines, 6 ok, USD 0.074 this week (cap USD 5).

**Not done / different from the brief:**
- The desktop's claude login has ENDED (`loginEnded=time_limit`, "cannot be renewed"): needs him to run `claude auth login` on the desktop.
  Until then the Sonnet call runs on the laptop over ssh (`laptop-lan`, then `laptop` = Tailscale); while the laptop is away rows wait 30 min, no attempt spent. Each tick logs one USD-0 failed local line.
- The desktop's `laptop-lan` ssh alias points at 192.168.0.104; the laptop is .105 now, so the calls went over Tailscale. Alias not changed (local-bootstrapping, his).
- YouTube bot-checks the desktop ("Sign in to confirm you're not a bot") and 429s caption requests: downloads fall back to the mweb client (format 18, 360p);
  4 of 6 verdicts were from title + description (no captions). Cookies on the desktop would fix both; that is his decision (his Google session on another disk).
- `phone-file-transfer/telegram-send.py` does not exist on the desktop: the pipeline sends its one line with the same `~/.config/telegram-send/config` (sendMessage only).
- Part D (bot router `youtube` route in star-trek-camera) NOT done: strek rules need a flag, `scripts/ship.sh`, and a restart-ledger entry for `strek-wrong-tap`; not clean in the time-box.
  A-C do not need it: the collector reads every inbox row. With the desktop login ended, the Opus route should fail at sign-in (inferred, not tested), so a link costs nothing today but gets no sensible reply.
