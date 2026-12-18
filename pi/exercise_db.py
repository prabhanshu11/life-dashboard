"""Exercise · Future store: one row per YouTube video id (docs/exercise-future/BRIEF.md A.1).

Status: pending -> kept | skipped | failed. Nothing is ever deleted; a second
sighting of the same id from another source only adds that source.
Sources: "telegram" (sent to the bot today), "like" (YouTube likes), "saved" (the backlog from his
Telegram Saved Messages, no bot line), "test" (a lane's test row, hidden from the page),
"like-backfill" (his older likes: status "queued", held for the Thursday-evening window; an id already
in the db is left as it is).
DB path: $EXERCISE_DB, default pi/exercise.db (gitignored by *.db).
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path

DB_PATH = Path(os.environ.get("EXERCISE_DB", str(Path(__file__).parent / "exercise.db")))
MAX_ATTEMPTS = 5

SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    sources TEXT NOT NULL DEFAULT '[]',      -- JSON list: "telegram", "like", "saved", "test"
    first_source TEXT NOT NULL,
    first_seen REAL NOT NULL,
    tg_message_id INTEGER,
    like_position INTEGER,
    title TEXT, channel TEXT, duration_s INTEGER, description TEXT,
    status TEXT NOT NULL DEFAULT 'pending',  -- pending | kept | skipped | failed
    judged INTEGER NOT NULL DEFAULT 0,       -- 1 once the claude verdict is stored
    keep INTEGER, category TEXT, reason TEXT, summary TEXT,
    key_points TEXT, equipment TEXT,
    judged_from TEXT,                         -- "transcript" | "title+description"
    video_path TEXT, video_bytes INTEGER, transcript_path TEXT,
    error TEXT, attempts INTEGER NOT NULL DEFAULT 0, next_try REAL NOT NULL DEFAULT 0,
    notified INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL, updated_at REAL NOT NULL, done_at REAL
);
CREATE INDEX IF NOT EXISTS videos_status ON videos(status, first_seen);
-- Append-only (nothing updated or deleted): the latest row per (facet, slug) wins; value NULL = default.
CREATE TABLE IF NOT EXISTS shape_state (
    n INTEGER PRIMARY KEY AUTOINCREMENT,
    facet TEXT NOT NULL,
    slug TEXT NOT NULL,
    value TEXT,
    set_at REAL NOT NULL
);
"""
# Added in round 2 (2026-12-18): ALTER TABLE on an existing db, nothing rewritten.
MIGRATIONS = {
    "shared_at": "REAL",            # when he shared it (Saved Messages), epoch seconds
    "saved_message_id": "INTEGER",  # its message id in Saved Messages
    "video_height": "INTEGER",      # short side of the downloaded file (720 for a 720x1280 short)
    "refreshed_at": "REAL",         # when refresh() last re-fetched captions / a better file
    # shape (exercise_shape.py): tags against the run-time vocabulary file
    "tags": "TEXT",                 # JSON object: facet key -> list of slugs; NULL until tagged
    "tags_version": "TEXT",         # the vocabulary version the tags were made with
    "tagged_at": "REAL",
    "tag_tries": "INTEGER",         # failed tag calls (NULL = 0)
    "tag_next": "REAL",             # earliest next tag try (NULL = 0)
}
SOURCES = ("telegram", "like", "saved", "test", "like-backfill")
# Today's shares (bot, likes, tests) before the backlog; the backlog newest shared first.
TODAY = "(sources LIKE '%\"telegram\"%' OR sources LIKE '%\"like\"%' OR sources LIKE '%\"test\"%')"
DUE_ORDER = f"CASE WHEN {TODAY} THEN 0 ELSE 1 END, CASE WHEN {TODAY} THEN first_seen ELSE -COALESCE(shared_at, first_seen) END, id"

FIELDS = {"title", "channel", "duration_s", "description", "status", "judged", "keep",
          "category", "reason", "summary", "key_points", "equipment", "judged_from",
          "video_path", "video_bytes", "transcript_path", "error", "attempts", "next_try",
          "notified", "done_at", "shared_at", "saved_message_id", "video_height", "refreshed_at",
          "sources", "first_source", "tags", "tags_version", "tagged_at", "tag_tries", "tag_next"}


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    p = Path(path or DB_PATH)
    conn = sqlite3.connect(str(p), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    have = {r[1] for r in conn.execute("PRAGMA table_info(videos)")}
    for col, typ in MIGRATIONS.items():
        if col not in have:
            conn.execute(f"ALTER TABLE videos ADD COLUMN {col} {typ}")
    conn.commit()
    return conn


REF_COLUMN = {"telegram": "tg_message_id", "like": "like_position", "saved": "saved_message_id", "test": None,
              "like-backfill": "like_position"}


def add_candidate(conn, vid: str, source: str, *, ref: int | None = None, title=None,
                  channel=None, duration_s=None, shared_at: float | None = None, now: float | None = None,
                  commit: bool = True) -> str:
    """Insert a pending row, or add the source to an existing one. Returns 'new' | 'seen'."""
    if source not in SOURCES:
        raise ValueError(f"bad source {source!r}")
    now = now or time.time()
    refcol = REF_COLUMN[source]
    row = conn.execute("SELECT sources, title, channel, duration_s, shared_at FROM videos WHERE id=?", (vid,)).fetchone()
    if row is not None and source == "like-backfill":
        return "seen"                       # already known from another source: left exactly as it is
    if row is None:
        cols = {"id": vid, "url": f"https://www.youtube.com/watch?v={vid}", "sources": json.dumps([source]),
                "first_source": source, "first_seen": now, "title": title, "channel": channel,
                "duration_s": _int(duration_s), "shared_at": shared_at, "created_at": now, "updated_at": now,
                "status": "queued" if source == "like-backfill" else "pending"}
        if refcol:
            cols[refcol] = ref
        conn.execute(f"INSERT INTO videos ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                     tuple(cols.values()))
        if commit:
            conn.commit()
        return "new"
    sources = json.loads(row["sources"] or "[]")
    changed = {}
    if source not in sources:
        sources.append(source)
        changed["sources"] = json.dumps(sources)
        if refcol:
            changed[refcol] = ref
    for k, v in (("title", title), ("channel", channel), ("duration_s", _int(duration_s)), ("shared_at", shared_at)):
        if v and not row[k]:
            changed[k] = v
    if changed:
        changed["updated_at"] = now
        conn.execute(f"UPDATE videos SET {', '.join(k + '=?' for k in changed)} WHERE id=?",
                     (*changed.values(), vid))
        if commit:
            conn.commit()
    return "seen"


def update(conn, vid: str, **kw) -> None:
    bad = set(kw) - FIELDS
    if bad:
        raise ValueError(f"unknown fields {bad}")
    kw["updated_at"] = time.time()
    conn.execute(f"UPDATE videos SET {', '.join(k + '=?' for k in kw)} WHERE id=?", (*kw.values(), vid))
    conn.commit()


def due(conn, limit: int = 5, now: float | None = None) -> list[sqlite3.Row]:
    """Pending rows (never `queued` ones), today's shares first, then the Saved Messages backlog."""
    now = now or time.time()
    return conn.execute(f"SELECT * FROM videos WHERE status='pending' AND next_try<=? "
                        f"ORDER BY {DUE_ORDER} LIMIT ?", (now, limit)).fetchall()


def pending_count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM videos WHERE status='pending'").fetchone()[0]


def queued_count(conn, due_only: bool = False, now: float | None = None) -> int:
    if due_only:
        return conn.execute("SELECT COUNT(*) FROM videos WHERE status='queued' AND next_try<=?",
                            (now or time.time(),)).fetchone()[0]
    return conn.execute("SELECT COUNT(*) FROM videos WHERE status='queued'").fetchone()[0]


def due_queued(conn, limit: int, now: float | None = None) -> list[sqlite3.Row]:
    """Held backfill rows, newest like first (position 0 = his newest like)."""
    return conn.execute("SELECT * FROM videos WHERE status='queued' AND next_try<=? "
                        "ORDER BY COALESCE(like_position, 1e9), first_seen, id LIMIT ?",
                        (now or time.time(), limit)).fetchall()


def get(conn, vid: str):
    return conn.execute("SELECT * FROM videos WHERE id=?", (vid,)).fetchone()


def as_dict(row) -> dict:
    d = dict(row)
    d["sources"] = json.loads(d.get("sources") or "[]")
    for k in ("key_points", "equipment"):
        try:
            d[k] = json.loads(d[k]) if d.get(k) else []
        except ValueError:
            d[k] = [d[k]]
    try:
        t = json.loads(d["tags"]) if d.get("tags") else None
        d["tags"] = t if isinstance(t, dict) else None
    except ValueError:
        d["tags"] = None
    d.pop("description", None)
    d["has_video"] = bool(d.get("video_path"))
    d.pop("video_path", None)
    d.pop("transcript_path", None)
    return d


def need_tags(conn, limit: int, now: float | None = None) -> list[sqlite3.Row]:
    """Kept rows never tagged, due (tag_next) and not given up (< MAX_ATTEMPTS tries), newest done first."""
    return conn.execute("SELECT * FROM videos WHERE status='kept' AND tags IS NULL AND COALESCE(tag_next,0)<=? "
                        "AND COALESCE(tag_tries,0)<? ORDER BY COALESCE(done_at,0) DESC, id LIMIT ?",
                        (now or time.time(), MAX_ATTEMPTS, limit)).fetchall()


def set_state(conn, facet: str, slug: str, value: str | None, now: float | None = None) -> None:
    """Append one state row ("on" | "off" | None = back to the default). Never updates or deletes."""
    if value not in ("on", "off", None):
        raise ValueError(f"bad state value {value!r}")
    conn.execute("INSERT INTO shape_state (facet, slug, value, set_at) VALUES (?,?,?,?)",
                 (facet, slug, value, now or time.time()))
    conn.commit()


def current_state(conn) -> dict:
    """{facet: {slug: {"value": v, "set_at": t}}}: the latest row per pair; a latest NULL drops the pair."""
    out: dict = {}
    for r in conn.execute("SELECT s.facet, s.slug, s.value, s.set_at FROM shape_state s JOIN "
                          "(SELECT MAX(n) n FROM shape_state GROUP BY facet, slug) m ON s.n = m.n ORDER BY s.n"):
        if r["value"] is not None:
            out.setdefault(r["facet"], {})[r["slug"]] = {"value": r["value"], "set_at": r["set_at"]}
    return out


TEST_ONLY = "sources = '[\"test\"]'"


def listing(conn, status: str | None = None, include_test: bool = False) -> dict:
    where, args = [], []
    if status:
        where.append("status=?")
        args.append(status)
    else:
        where.append("status != 'queued'")      # thousands of held backfill rows: ask with status=queued
    if not include_test:
        where.append(f"NOT ({TEST_ONLY})")
    w = (" WHERE " + " AND ".join(where)) if where else ""
    rows = conn.execute(f"SELECT * FROM videos{w} ORDER BY COALESCE(done_at, first_seen) DESC", args).fetchall()
    tw = "" if include_test else f" WHERE NOT ({TEST_ONLY})"
    counts = {r["status"]: r["n"] for r in conn.execute(f"SELECT status, COUNT(*) n FROM videos{tw} GROUP BY status")}
    return {"videos": [as_dict(r) for r in rows], "counts": counts}


def _int(v):
    try:
        return int(float(v)) if v not in (None, "", "NA") else None
    except (TypeError, ValueError):
        return None
