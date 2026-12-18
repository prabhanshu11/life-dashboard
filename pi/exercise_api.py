"""Exercise · Future API (docs/exercise-future/BRIEF.md A.3, A.4, C).

GET  /api/exercise[?status=kept][&include_test=1]   the rows + counts (fields: docs/exercise-future/API.md)
POST /api/exercise/candidates        {source: like|telegram|saved, videos:[{id, title?, channel?, duration?,
                                      position?, shared_at?, message_id?}]} (likes reader, Saved Messages ingest)
POST /api/exercise/process           start one pipeline tick now (detached; the tick holds a lock)
GET  /exercise/media/{id}            the downloaded mp4, HTTP Range supported (FileResponse)
GET  /api/exercise/shape             {vocab: the run-time vocabulary without context/hints, or null, state}
POST /api/exercise/state             {facet, slug, value: "on"|"off"|null} -> {state} (append-only history)
The page itself (/exercise) is served from calendar_api.py through render_page().
"""
from __future__ import annotations

import datetime as dt
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional, Union

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

import exercise_db
import exercise_pipeline
import exercise_shape

router = APIRouter()
ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


class Candidate(BaseModel):
    id: str
    title: Optional[str] = None
    channel: Optional[str] = None
    duration: Optional[float] = None
    position: Optional[int] = None
    shared_at: Optional[Union[float, str]] = None   # epoch seconds or ISO 8601
    message_id: Optional[int] = None


def _epoch(v) -> Optional[float]:
    if v in (None, ""):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        pass
    try:
        t = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(400, f"bad shared_at {v!r}")
    return (t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)).timestamp()


class CandidateBatch(BaseModel):
    source: str
    videos: list[Candidate]


@router.get("/api/exercise")
def exercise_list(status: Optional[str] = None, include_test: bool = False) -> dict:
    if status and status not in ("pending", "kept", "skipped", "failed", "queued"):
        raise HTTPException(400, "status must be pending, kept, skipped, failed or queued")
    conn = exercise_db.connect()
    try:
        out = exercise_db.listing(conn, status, include_test=include_test)
    finally:
        conn.close()
    out["categories"] = sorted({v["category"] for v in out["videos"] if v["status"] == "kept" and v["category"]})
    return out


class StateSet(BaseModel):
    facet: str
    slug: str
    value: Any = None                     # "on" | "off" | null (back to the default)


@router.get("/api/exercise/shape")
def exercise_shape_get() -> dict:
    conn = exercise_db.connect()
    try:
        state = exercise_db.current_state(conn)
    finally:
        conn.close()
    return {"vocab": exercise_shape.public_vocab(exercise_shape.load_vocab()), "state": state}


@router.post("/api/exercise/state")
def exercise_state_set(body: StateSet) -> dict:
    vocab = exercise_shape.load_vocab()
    if vocab is None:
        raise HTTPException(400, "no vocabulary")
    facet = exercise_shape.find_facet(vocab, body.facet)
    if facet is None or not facet.get("stateful"):
        raise HTTPException(400, "facet unknown or not stateful")
    if body.slug not in {it["slug"] for it in facet.get("items") or []}:
        raise HTTPException(400, "slug is not an item of that facet")
    if body.value is not None and body.value not in exercise_shape.STATE_VALUES:
        raise HTTPException(400, "value must be on, off or null")
    conn = exercise_db.connect()
    try:
        exercise_db.set_state(conn, body.facet, body.slug, body.value)
        return {"state": exercise_db.current_state(conn)}
    finally:
        conn.close()


@router.post("/api/exercise/candidates")
def exercise_candidates(batch: CandidateBatch) -> dict:
    if batch.source not in ("telegram", "like", "saved", "like-backfill"):
        raise HTTPException(400, "source must be telegram, like, saved or like-backfill")
    conn = exercise_db.connect()
    new, seen = [], []
    try:
        for i, v in enumerate(batch.videos):
            if not ID_RE.match(v.id):
                raise HTTPException(400, f"bad video id {v.id!r}")
            if batch.source in ("like", "like-backfill"):
                ref = v.position if v.position is not None else i
            else:
                ref = v.message_id
            r = exercise_db.add_candidate(conn, v.id, batch.source, ref=ref, title=v.title, channel=v.channel,
                                          duration_s=v.duration, shared_at=_epoch(v.shared_at), commit=False)
            (new if r == "new" else seen).append(v.id)
        conn.commit()                       # one transaction per batch (250 single commits timed out)
    finally:
        conn.close()
    return {"new": new, "seen": seen}


@router.post("/api/exercise/process")
def exercise_process() -> dict:
    # Same unit as the timer, so the tick logs to the journal with the unit's environment.
    r = subprocess.run(["/usr/bin/systemctl", "--user", "start", "--no-block", "life-exercise-sync.service"],
                       capture_output=True, text=True, timeout=15)
    if r.returncode == 0:
        return {"started": True, "via": "life-exercise-sync.service"}
    p = subprocess.Popen([sys.executable, str(Path(exercise_pipeline.__file__).resolve())],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return {"started": True, "via": "subprocess", "pid": p.pid, "systemctl": r.stderr.strip()[:200]}


@router.get("/exercise/media/{vid}")
def exercise_media(vid: str):
    if not ID_RE.match(vid):
        raise HTTPException(404, "no such video")
    conn = exercise_db.connect()
    try:
        row = exercise_db.get(conn, vid)
    finally:
        conn.close()
    if not row or not row["video_path"]:
        raise HTTPException(404, "not downloaded")
    path = Path(row["video_path"]).resolve()
    if exercise_pipeline.MEDIA_DIR.resolve() not in path.parents or not path.is_file():
        raise HTTPException(404, "file missing")
    return FileResponse(path, media_type="video/mp4", headers={"Cache-Control": "max-age=86400"})
