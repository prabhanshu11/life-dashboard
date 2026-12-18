# Exercise · Future API (life-dashboard, desktop :8090)

Field names and meaning only. Stable for the page; a design lane may reshape the page, not these fields.

## GET /api/exercise

Query: `status` = `pending` | `kept` | `skipped` | `failed` | `queued` (optional; when absent: every status
except `queued`, the thousands of held backfill rows);
`include_test=1` also returns rows whose only source is `test` (hidden by default).

Answer: `{"videos": [...], "counts": {status: n}, "categories": [category of kept rows, sorted]}`.
`videos` is ordered by `done_at` (else `first_seen`), newest first. Each video:

| field | meaning |
|---|---|
| `id` | YouTube video id (11 characters) |
| `url` | `https://www.youtube.com/watch?v=<id>` |
| `sources` | list, in order of first sighting: `telegram` (sent to the bot), `like` (YouTube like), `saved` (from his Telegram Saved Messages backlog), `test` (a lane's test row), `like-backfill` (an older like, held for the Thursday window) |
| `first_source`, `first_seen` | the first source and when the pipeline first saw the id (epoch seconds) |
| `shared_at` | when he shared it (Saved Messages), epoch seconds, else null |
| `tg_message_id`, `like_position`, `saved_message_id` | where it came from in each source (bot message id, position in the likes list with 0 = newest, Saved Messages message id) |
| `title`, `channel`, `duration_s` | from YouTube |
| `status` | `pending` (not judged/downloaded yet), `queued` (older like held for the Thu 18:00 -> Fri 10:30 IST window), `kept`, `skipped`, `failed` (gave up after 5 attempts) |
| `judged`, `keep` | 1 once the Sonnet verdict is stored; the verdict (1 keep, 0 skip) |
| `category` | short lowercase label (for skips: what it is) |
| `reason` | one sentence: why kept or skipped |
| `summary` | at most ~80 words: what the video says to do |
| `key_points` | list (≤ 6): the moves or steps, with sets/reps/cues when stated |
| `equipment` | list of what is needed |
| `judged_from` | `transcript` or `title+description` (no captions came) |
| `has_video` | true when a file is on the Pi drive: play it at `GET /exercise/media/<id>` (HTTP Range supported) |
| `video_bytes`, `video_height` | file size; short side of the file in pixels (720 for 1280x720 or 720x1280) |
| `error`, `attempts`, `next_try` | last error, failed attempts so far, earliest next try (epoch) |
| `notified` | 1 when the one bot line was sent (only `telegram` rows get one) |
| `refreshed_at` | when captions / a better file were last re-fetched for an older row |
| `created_at`, `updated_at`, `done_at` | row times (epoch seconds) |
| `tags` | object: facet key -> list of slugs from the run-time vocabulary file; null until tagged |
| `tags_version` | the vocabulary `version` the tags were made with (a different version = due for `--retag`) |
| `tagged_at` | when the tags were stored (epoch seconds) |
| `tag_tries`, `tag_next` | failed tag calls so far (null = 0); earliest next tag try (epoch, null = now) |

Thumbnails: `https://i.ytimg.com/vi/<id>/hqdefault.jpg` (not stored by us).

## Other endpoints
- `POST /api/exercise/candidates` `{source: like|telegram|saved|like-backfill, videos: [{id, title?, channel?, duration?, position?, shared_at? (epoch or ISO 8601), message_id?}]}` → `{"new": [ids], "seen": [ids]}`. Idempotent; a second source only adds itself to `sources`.
- `POST /api/exercise/process` → starts one pipeline tick (`life-exercise-sync.service`).
- `GET /exercise/media/<id>` → the mp4, Range supported.
- `GET /api/exercise/shape` → `{"vocab": {...} | null, "state": {...}}`. `vocab` is the run-time vocabulary file
  (outside the repo, `$EXERCISE_VOCAB`) as the page should draw it: `version`, `facets: [{key, label, lens?,
  stateful?, max?, states?, items: [{slug, label, ...}], ...}]`, any other keys passed through untouched; the
  tagger-only `context` and every `hint` are removed. `null` when there is no vocabulary file (the page then
  shows the plain list). `state` = `{facet key: {slug: {"value": "on"|"off", "set_at": epoch}}}`: the current
  state of the items of `stateful` facets; a pair absent from it is at its default.
- `POST /api/exercise/state` `{facet, slug, value: "on"|"off"|null}` → `{"state": {...}}` (same shape as above).
  `null` = back to the default. 400 when there is no vocabulary, the facet is unknown or not `stateful`, the slug
  is not an item of that facet, or the value is anything else. Every change is appended to a history table;
  nothing is updated or deleted.
