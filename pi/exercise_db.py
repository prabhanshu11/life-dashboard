"""Exercise · Future store: one row per YouTube video id (docs/exercise-future/BRIEF.md A.1).

Status: pending -> kept | skipped | failed. Nothing is ever deleted; a second
sighting of the same id from the other source only adds that source.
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
    sources TEXT NOT NULL DEFAULT '[]',      -- JSON list: "telegram", "like"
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
"""

FIELDS = {"title", "channel", "duration_s", "description", "status", "judged", "keep",
          "category", "reason", "summary", "key_points", "equipment", "judged_from",
          "video_path", "video_bytes", "transcript_path", "error", "attempts", "next_try",
          "notified", "done_at"}


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    p = Path(path or DB_PATH)
    conn = sqlite3.connect(str(p), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def add_candidate(conn, vid: str, source: str, *, ref: int | None = None, title=None,
                  channel=None, duration_s=None, now: float | None = None) -> str:
    """Insert a pending row, or add the source to an existing one. Returns 'new' | 'seen'."""
    if source not in ("telegram", "like"):
        raise ValueError(f"bad source {source!r}")
    now = now or time.time()
    row = conn.execute("SELECT sources, title, channel, duration_s FROM videos WHERE id=?", (vid,)).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO videos (id, url, sources, first_source, first_seen, tg_message_id, like_position,"
            " title, channel, duration_s, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (vid, f"https://www.youtube.com/watch?v={vid}", json.dumps([source]), source, now,
             ref if source == "telegram" else None, ref if source == "like" else None,
             title, channel, _int(duration_s), now, now))
        conn.commit()
        return "new"
    sources = json.loads(row["sources"] or "[]")
    changed = {}
    if source not in sources:
        sources.append(source)
        changed["sources"] = json.dumps(sources)
        changed["tg_message_id" if source == "telegram" else "like_position"] = ref
    for k, v in (("title", title), ("channel", channel), ("duration_s", _int(duration_s))):
        if v and not row[k]:
            changed[k] = v
    if changed:
        changed["updated_at"] = now
        conn.execute(f"UPDATE videos SET {', '.join(k + '=?' for k in changed)} WHERE id=?",
                     (*changed.values(), vid))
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
    now = now or time.time()
    return conn.execute("SELECT * FROM videos WHERE status='pending' AND next_try<=? "
                        "ORDER BY first_seen, id LIMIT ?", (now, limit)).fetchall()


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
    d.pop("description", None)
    d["has_video"] = bool(d.get("video_path"))
    d.pop("video_path", None)
    d.pop("transcript_path", None)
    return d


def listing(conn, status: str | None = None) -> dict:
    q, args = "SELECT * FROM videos", ()
    if status:
        q, args = q + " WHERE status=?", (status,)
    rows = conn.execute(q + " ORDER BY COALESCE(done_at, first_seen) DESC", args).fetchall()
    counts = {r["status"]: r["n"] for r in conn.execute("SELECT status, COUNT(*) n FROM videos GROUP BY status")}
    return {"videos": [as_dict(r) for r in rows], "counts": counts}


def _int(v):
    try:
        return int(float(v)) if v not in (None, "", "NA") else None
    except (TypeError, ValueError):
        return None
