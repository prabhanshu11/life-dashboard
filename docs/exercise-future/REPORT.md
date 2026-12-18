# REPORT — lane EXERCISE-FUTURE-1218 (2026-12-18, rounds 1-3; this repo is public: ids and counts only)

**ON (desktop `omarchy-desktop`):** page http://192.168.0.103:8090/exercise, API `/api/exercise` (fields: API.md).
Units: `life-dashboard.service`; `life-exercise-sync.timer` (10 min; 15 rows a tick while > 20 pending);
`life-exercise-backfill.timer` (Thu 18:00 Asia/Kolkata, + 10 min after boot) -> `life-exercise-backfill.service`.
Laptop `omarchy`: `life-youtube-likes.timer` (30 min). Media: `/mnt/pi-hdd/life-dashboard/exercise-future/`.

**YouTube without his account (round 2):** bgutil PO-token provider 2.0.2 (script mode, node; built by deploy.sh in
~/.local/share/bgutil-ytdlp-pot-provider) + player clients `web_embedded,android_vr`. Plain yt-dlp 2026.12.12: 0 formats
("Sign in to confirm you're not a bot"). 6 clients x 2 videos: only web_embedded passed on both (1080p offered).
3 test videos: 1080p offered on 3/3; captions 1/3 (caption endpoint answers HTTP 429 even with the token).
Files: short side <= 720 (`-S res:720`), h264/m4a mp4, ffprobe-checked in `.partial/` before the rename.
First backlog tick 15:39-15:55: 15 rows, 9 files so far all 720p; caption 429s wait 2 attempts, then judge blind.

**Cost (ledger, Sonnet on the desktop):** with transcript mean USD 0.0123 (0.0072-0.0256, n=6), without 0.0058 (n=8).
Transcript cap 12000 characters. ~66 s per row incl. 20 s pacing -> 300 videos ~ 5.5-6 h, ~USD 3.
Loop cap USD 20/week (50 inside the window), overall 300; week resets Fri 10:35 IST.

**Sources:** `telegram` (bot; one line back), `like`, `saved` (Saved Messages: 92 videos ingested 15:31, playlists
listed not posted, no bot lines), `test` (hidden; the round-1 test card), `like-backfill` (older likes, `queued`).
Ingest: `uv run --no-project collectors/saved_messages_ingest.py [--file F] [--dry-run]` on the laptop.

**Backfill window (round 3):** Thu 18:00 -> Fri 10:30 IST; today's rows first, then queued newest like first; resumes
each Thursday; one bot line when it closes. 4969 rows queued from the 5000-like list (31 already known, untouched).
Dry run: `.venv/bin/python pi/exercise_pipeline.py --window-dry-run` (no Claude, no YouTube).
Pi-hole: desktop resolves via 192.168.0.2 (then .1); client .103 is in group Default only; the YouTube deny rules
sit in `bedtime-feeds` (night) and `always-video-phone`, neither on .103; 7 days of desktop YouTube queries: none blocked.

**Not done / limits:** captions still 429 for ~2 in 3 videos (no anonymous fix found); part D (bot router) not done;
the round-1 laptop `laptop-lan` alias (.104 vs .105) is no longer used (claude runs locally).
