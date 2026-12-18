"""Exercise · Future (docs/exercise-future/BRIEF.md): URL extraction, inbox offset/rotation,
db idempotence, verdict parsing with a faked claude, ledger cap, mount guard, page + API smoke.

    uv run --no-project --with fastapi --with httpx --with pytest pytest tests/test_exercise.py
"""
import json
import os
import sys
import time
from pathlib import Path

import pytest

PI = Path(__file__).resolve().parents[1] / "pi"
sys.path.insert(0, str(PI))
os.environ.setdefault("CAMERA_API", "http://127.0.0.1:9")

import exercise_db  # noqa: E402
import exercise_pipeline as ep  # noqa: E402
import exercise_shape  # noqa: E402


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(exercise_db, "DB_PATH", tmp_path / "exercise.db")
    monkeypatch.setattr(ep, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(ep, "LEDGER", tmp_path / "spend.jsonl")
    monkeypatch.setattr(ep, "MOUNT", tmp_path / "not-a-mount")
    monkeypatch.setattr(ep, "MEDIA_DIR", tmp_path / "not-a-mount/media")
    monkeypatch.setattr(ep, "tg_send", lambda text: True)
    monkeypatch.setattr(ep, "GAP_S", 0)
    monkeypatch.setattr(exercise_shape, "VOCAB_PATH", tmp_path / "no-vocab.json")   # never the real vocabulary
    return tmp_path


def test_extract_ids_all_url_forms():
    text = ("look https://youtu.be/N1CaLhZdgnI?si=x and https://www.youtube.com/watch?v=xu0ngRdXbzk&t=3 "
            "m.youtube.com/watch?feature=share&v=h-z252yU6ag https://youtube.com/shorts/AAAAAAAAAAA "
            "https://www.youtube.com/live/BBBBBBBBBBB?x=1 https://music.youtube.com/watch?v=CCCCCCCCCCC "
            "dup https://youtu.be/N1CaLhZdgnI  not https://example.com/watch?v=DDDDDDDDDDD")
    assert ep.extract_ids(text) == ["N1CaLhZdgnI", "xu0ngRdXbzk", "h-z252yU6ag", "AAAAAAAAAAA",
                                    "BBBBBBBBBBB", "CCCCCCCCCCC"]
    assert ep.extract_ids("youtu.be/tooshort") == []


def _row(text, mid):
    return json.dumps({"ts": time.time(), "text": text, "message_id": mid}) + "\n"


def test_inbox_offset_partial_line_and_rotation(env):
    inbox = env / "inbox.jsonl"
    conn = exercise_db.connect()
    inbox.write_text(_row("hi", 1) + _row("https://youtu.be/N1CaLhZdgnI", 2))
    assert ep.collect_inbox(conn, inbox) == 1
    assert ep.collect_inbox(conn, inbox) == 0                      # offset kept
    with open(inbox, "a") as f:
        f.write('{"ts": 1, "text": "https://youtu.be/xu0ngRdXbzk", "mess')   # half-written row waits
    assert ep.collect_inbox(conn, inbox) == 0
    with open(inbox, "a") as f:
        f.write('age_id": 3}\n')
    assert ep.collect_inbox(conn, inbox) == 1
    inbox.unlink()                                                  # rotation: new file, new inode
    inbox.write_text(_row("https://www.youtube.com/shorts/AAAAAAAAAAA", 4))
    assert ep.collect_inbox(conn, inbox) == 1
    inbox.write_text("")                                            # truncation
    inbox.write_text(_row("https://youtu.be/BBBBBBBBBBB", 5))
    assert ep.collect_inbox(conn, inbox) == 1
    assert exercise_db.get(conn, "N1CaLhZdgnI")["tg_message_id"] == 2


def test_db_idempotent_and_second_source_only_adds(env):
    conn = exercise_db.connect()
    assert exercise_db.add_candidate(conn, "N1CaLhZdgnI", "like", ref=0, title="T") == "new"
    assert exercise_db.add_candidate(conn, "N1CaLhZdgnI", "like", ref=0) == "seen"
    exercise_db.update(conn, "N1CaLhZdgnI", status="kept")
    assert exercise_db.add_candidate(conn, "N1CaLhZdgnI", "telegram", ref=9) == "seen"
    r = exercise_db.get(conn, "N1CaLhZdgnI")
    assert json.loads(r["sources"]) == ["like", "telegram"] and r["status"] == "kept" and r["tg_message_id"] == 9
    assert conn.execute("SELECT COUNT(*) FROM videos").fetchone()[0] == 1


def test_parse_verdict_variants():
    v = ep.parse_verdict('```json\n{"keep": true, "category": "Mobility", "reason": "r", "summary": "s",'
                         ' "key_points": ["a","b","c","d","e","f","g"], "equipment": "bar"}\n```')
    assert v["keep"] is True and v["category"] == "mobility" and len(v["key_points"]) == 6 and v["equipment"] == ["bar"]
    with pytest.raises(ValueError):
        ep.parse_verdict("I think you should keep it")
    with pytest.raises(ValueError):
        ep.parse_verdict('{"keep": "yes"}')


def _fake_claude(tmp, result, cost=0.03):
    p = tmp / "claude"
    p.write_text("#!/bin/sh\ncat >/dev/null\n"
                 f"cat <<'EOF'\n{json.dumps({'result': result, 'total_cost_usd': cost, 'is_error': False})}\nEOF\n")
    p.chmod(0o755)
    return str(p)


def test_skip_path_with_faked_claude_logs_ledger(env, monkeypatch):
    monkeypatch.setattr(ep, "CLAUDE", _fake_claude(env, '{"keep": false, "category": "comedy", "reason": "a sketch",'
                                                          ' "summary": "x", "key_points": [], "equipment": []}'))
    monkeypatch.setattr(ep, "fetch_meta", lambda vid, work: ({"title": "Funny", "duration": 30}, ""))
    conn = exercise_db.connect()
    exercise_db.add_candidate(conn, "AAAAAAAAAAA", "telegram", ref=1)
    assert ep.process(conn) == {"AAAAAAAAAAA": "skipped"}
    r = exercise_db.get(conn, "AAAAAAAAAAA")
    assert r["status"] == "skipped" and r["reason"] == "a sketch" and r["judged_from"] == "title+description"
    assert r["notified"] == 1
    line = json.loads(ep.LEDGER.read_text().splitlines()[-1])
    assert line["loop"] == "exercise-future" and line["usd"] == 0.03 and line["ok"] is True


def test_keep_refuses_without_mount_and_retries(env, monkeypatch):
    monkeypatch.setattr(ep, "CLAUDE", _fake_claude(env, '{"keep": true, "category": "strength", "reason": "r",'
                                                          ' "summary": "s", "key_points": ["pull"], "equipment": []}'))
    monkeypatch.setattr(ep, "fetch_meta", lambda vid, work: ({"title": "Pull-ups", "duration": 146}, ""))
    conn = exercise_db.connect()
    exercise_db.add_candidate(conn, "N1CaLhZdgnI", "like", ref=0)
    assert ep.process(conn) == {"N1CaLhZdgnI": "error"}
    r = exercise_db.get(conn, "N1CaLhZdgnI")
    assert r["status"] == "pending" and r["judged"] == 1 and "not a mountpoint" in r["error"] and r["attempts"] == 1
    assert not (env / "not-a-mount").exists()                       # nothing written anywhere
    assert r["next_try"] > time.time()
    exercise_db.update(conn, "N1CaLhZdgnI", next_try=0, attempts=4)
    ep.process(conn)                                                # 5th attempt -> failed, no new claude call
    assert exercise_db.get(conn, "N1CaLhZdgnI")["status"] == "failed"
    assert len(ep.LEDGER.read_text().splitlines()) == 1


def test_ledger_cap_stops_before_the_call(env, monkeypatch):
    now = time.time()
    ep.LEDGER.write_text(json.dumps({"ts": now, "loop": "exercise-future", "usd": 20.01}) + "\n"
                         + json.dumps({"ts": ep.week_start(now) - 10, "loop": "x", "usd": 999}) + "\n")
    assert ep.ledger_week(now) == pytest.approx((20.01, 20.01))
    ok, why = ep.may_spend()
    assert not ok and "exercise-future weekly cap" in why
    monkeypatch.setattr(ep, "fetch_meta", lambda *a: pytest.fail("must not fetch at the cap"))
    conn = exercise_db.connect()
    exercise_db.add_candidate(conn, "N1CaLhZdgnI", "like", ref=0)
    assert ep.process(conn)["N1CaLhZdgnI"].startswith("cap:")
    assert exercise_db.get(conn, "N1CaLhZdgnI")["status"] == "pending"


def test_week_start_is_friday_1035_ist():
    import datetime as dt
    t = dt.datetime(2026, 12, 18, 10, 34, tzinfo=ep.IST).timestamp()     # Friday, a minute before reset
    assert dt.datetime.fromtimestamp(ep.week_start(t), ep.IST) == dt.datetime(2026, 12, 11, 10, 35, tzinfo=ep.IST)
    t = dt.datetime(2026, 12, 18, 10, 36, tzinfo=ep.IST).timestamp()
    assert dt.datetime.fromtimestamp(ep.week_start(t), ep.IST) == dt.datetime(2026, 12, 18, 10, 35, tzinfo=ep.IST)


def test_page_api_and_range(env, monkeypatch):
    from fastapi.testclient import TestClient
    import calendar_api
    media = env / "media"
    media.mkdir()
    f = media / "N1CaLhZdgnI.mp4"
    f.write_bytes(bytes(range(256)) * 40)
    monkeypatch.setattr(ep, "MEDIA_DIR", media)
    conn = exercise_db.connect()
    exercise_db.add_candidate(conn, "N1CaLhZdgnI", "like", ref=0, title="Pull-ups")
    exercise_db.update(conn, "N1CaLhZdgnI", status="kept", category="strength", key_points='["a"]',
                       video_path=str(f), done_at=time.time())
    c = TestClient(calendar_api.app)
    html = c.get("/exercise").text
    assert "Exercise · Future" in html and 'data-section="exercise"' in html and "<!--shell:" not in html
    d = c.get("/api/exercise?status=kept").json()
    assert d["videos"][0]["id"] == "N1CaLhZdgnI" and d["videos"][0]["has_video"] and "video_path" not in d["videos"][0]
    assert c.get("/api/exercise?status=nope").status_code == 400
    r = c.get("/exercise/media/N1CaLhZdgnI", headers={"Range": "bytes=100-199"})
    assert r.status_code == 206 and len(r.content) == 100 and r.headers["content-range"] == f"bytes 100-199/{f.stat().st_size}"
    assert c.get("/exercise/media/..%2F..%2Fetc").status_code == 404
    r = c.post("/api/exercise/candidates", json={"source": "like", "videos": [{"id": "xu0ngRdXbzk", "title": "Squat"},
                                                                              {"id": "N1CaLhZdgnI"}]})
    assert r.json() == {"new": ["xu0ngRdXbzk"], "seen": ["N1CaLhZdgnI"]}
    assert c.post("/api/exercise/candidates", json={"source": "like", "videos": [{"id": "bad"}]}).status_code == 400


def test_claude_login_ended_waits_without_spending_attempts(env, monkeypatch):
    monkeypatch.setattr(ep, "CLAUDE", _fake_claude(env, "Failed to authenticate: this login reached its time limit"))
    monkeypatch.setattr(ep, "CLAUDE_HOSTS", ["local"])
    calls = []
    monkeypatch.setattr(ep, "fetch_meta", lambda vid, work: calls.append(vid) or ({"title": "T"}, ""))
    real = ep.subprocess.run

    def fake_run(cmd, **kw):                      # mark the reply as an error, like the real CLI does
        r = real(cmd, **kw)
        r.stdout = r.stdout.replace('"is_error": false', '"is_error": true')
        return r
    monkeypatch.setattr(ep.subprocess, "run", fake_run)
    conn = exercise_db.connect()
    exercise_db.add_candidate(conn, "AAAAAAAAAAA", "like", ref=0, now=1)
    exercise_db.add_candidate(conn, "BBBBBBBBBBB", "like", ref=1, now=2)
    assert ep.process(conn) == {"AAAAAAAAAAA": "waiting-claude", "BBBBBBBBBBB": "waiting-claude"}
    assert calls == ["AAAAAAAAAAA"]               # no metadata fetch once every host is down
    r = exercise_db.get(conn, "AAAAAAAAAAA")
    assert r["status"] == "pending" and r["attempts"] == 0 and "login ended" in r["error"]
    assert len(ep.LEDGER.read_text().splitlines()) == 1   # the one failed call is on the ledger


def test_saved_source_order_and_no_bot_line(env, monkeypatch):
    conn = exercise_db.connect()
    exercise_db.add_candidate(conn, "SAVEDOLD000", "saved", ref=11, shared_at=1_600_000_000, now=10)
    exercise_db.add_candidate(conn, "SAVEDNEW000", "saved", ref=12, shared_at=1_700_000_000, now=11)
    exercise_db.add_candidate(conn, "LIKE0000000", "like", ref=0, now=50)
    exercise_db.add_candidate(conn, "TGLINK00000", "telegram", ref=5, now=40)
    # today's shares first (oldest first), then the backlog newest shared first
    assert [r["id"] for r in exercise_db.due(conn, 10)] == ["TGLINK00000", "LIKE0000000", "SAVEDNEW000", "SAVEDOLD000"]
    assert exercise_db.get(conn, "SAVEDNEW000")["saved_message_id"] == 12
    sent = []
    monkeypatch.setattr(ep, "tg_send", lambda text: sent.append(text) or True)
    monkeypatch.setattr(ep, "CLAUDE", _fake_claude(env, '{"keep": false, "category": "comedy", "reason": "r"}'))
    monkeypatch.setattr(ep, "fetch_meta", lambda vid, work: ({"title": "x"}, ""))
    ep.process(conn, limit=10)
    assert len(sent) == 1 and "skipped" in sent[0]        # only the telegram row speaks


def test_backlog_tick_size(env, monkeypatch):
    conn = exercise_db.connect()
    for i in range(25):
        exercise_db.add_candidate(conn, f"SAVED{i:06d}", "saved", ref=i, shared_at=i)
    seen = []
    monkeypatch.setattr(ep, "process_one", lambda c, row: seen.append(row["id"]) or "skipped")
    monkeypatch.setattr(ep, "notify", lambda c, vid: None)
    ep.process(conn)
    assert len(seen) == ep.BACKLOG_PER_TICK == 15 and seen[0] == "SAVED000024"


def test_test_rows_hidden_from_the_page_api(env):
    from fastapi.testclient import TestClient
    import calendar_api
    conn = exercise_db.connect()
    exercise_db.add_candidate(conn, "OwLD_KWG7Xw", "telegram", ref=None)
    exercise_db.update(conn, "OwLD_KWG7Xw", status="kept")
    ep.mark_test(conn, "OwLD_KWG7Xw")
    r = exercise_db.get(conn, "OwLD_KWG7Xw")
    assert json.loads(r["sources"]) == ["test"] and r["status"] == "kept"
    c = TestClient(calendar_api.app)
    assert c.get("/api/exercise").json()["videos"] == []
    assert c.get("/api/exercise?include_test=1").json()["videos"][0]["id"] == "OwLD_KWG7Xw"
    r = c.post("/api/exercise/candidates", json={"source": "saved", "videos": [
        {"id": "N1CaLhZdgnI", "shared_at": "2024-03-01T10:00:00+00:00", "message_id": 77}]})
    assert r.json()["new"] == ["N1CaLhZdgnI"]
    row = exercise_db.get(conn, "N1CaLhZdgnI")
    assert row["saved_message_id"] == 77 and row["shared_at"] == 1709287200.0
    assert c.post("/api/exercise/candidates", json={"source": "test", "videos": [{"id": "N1CaLhZdgnI"}]}).status_code == 400


def test_download_keeps_nothing_half_written(env, monkeypatch):
    media = env / "media"
    monkeypatch.setattr(ep, "MEDIA_DIR", media)
    monkeypatch.setattr(ep.os.path, "ismount", lambda p: True)
    (media).mkdir()
    (media / "AAAAAAAAAAA.mp4").write_bytes(b"old 360p")

    def fake_run(cmd, timeout):
        if cmd[0].endswith("ffprobe"):
            return type("R", (), {"stdout": "1280,720\n" if b"good" in Path(cmd[-1]).read_bytes() else "", "returncode": 0})()
        out = Path(cmd[cmd.index("-o") + 1].replace("%(id)s.%(ext)s", "AAAAAAAAAAA.mp4"))
        out.write_bytes(b"broken" if "--load-info-json" in cmd else b"good 720p")
        return type("R", (), {"stdout": "", "stderr": "x", "returncode": 0})()
    monkeypatch.setattr(ep, "_run", fake_run)
    info = env / "i.json"
    info.write_text("{}")
    path, side = ep.download("AAAAAAAAAAA", info)          # first try unplayable -> dropped; second good
    assert side == 720 and path.read_bytes() == b"good 720p"
    assert not (media / ".partial" / "AAAAAAAAAAA").exists()


# ---------- round 3: the Thursday-evening backfill window ----------
import datetime as _dt  # noqa: E402


def _ist(y, mo, d, h, mi):
    return _dt.datetime(y, mo, d, h, mi, tzinfo=ep.IST).timestamp()


def test_window_edges_and_cap_switch():
    # 2026-12-24 is a Thursday, 2026-12-25 a Friday
    assert not ep.in_window(_ist(2026, 12, 24, 17, 59)) and ep.in_window(_ist(2026, 12, 24, 18, 0))
    assert ep.in_window(_ist(2026, 12, 25, 10, 29)) and not ep.in_window(_ist(2026, 12, 25, 10, 30))
    assert not ep.in_window(_ist(2026, 12, 23, 23, 0)) and ep.in_window(_ist(2026, 12, 25, 2, 0))
    assert ep.loop_cap(_ist(2026, 12, 24, 17, 59)) == 20 and ep.loop_cap(_ist(2026, 12, 24, 18, 0)) == 50
    assert ep.loop_cap(_ist(2026, 12, 25, 10, 30)) == 20
    s, e = ep.window_bounds(_ist(2026, 12, 18, 15, 0))           # a Friday afternoon -> next Thursday
    assert (s, e) == (_ist(2026, 12, 24, 18, 0), _ist(2026, 12, 25, 10, 30))
    assert ep.window_bounds(_ist(2026, 12, 25, 9, 0)) == (s, e)  # inside it -> the current one
    assert ep.window_bounds(_ist(2026, 12, 25, 10, 30))[0] == _ist(2026, 12, 31, 18, 0)


def _queue(conn, n):
    for i in range(n):
        assert exercise_db.add_candidate(conn, f"BACKFILL{i:03d}", "like-backfill", ref=i) == "new"


def test_backfill_rows_are_held_and_known_ids_untouched(env):
    conn = exercise_db.connect()
    exercise_db.add_candidate(conn, "N1CaLhZdgnI", "like", ref=0)
    exercise_db.update(conn, "N1CaLhZdgnI", status="kept")
    assert exercise_db.add_candidate(conn, "N1CaLhZdgnI", "like-backfill", ref=7) == "seen"
    r = exercise_db.get(conn, "N1CaLhZdgnI")
    assert json.loads(r["sources"]) == ["like"] and r["like_position"] == 0 and r["status"] == "kept"
    _queue(conn, 3)
    assert exercise_db.get(conn, "BACKFILL000")["status"] == "queued"
    assert exercise_db.due(conn, 50) == []                       # normal ticks never take them
    assert exercise_db.listing(conn)["videos"][0]["id"] == "N1CaLhZdgnI"
    assert exercise_db.listing(conn)["counts"]["queued"] == 3


def test_window_outside_touches_nothing(env, monkeypatch):
    conn = exercise_db.connect()
    _queue(conn, 3)
    monkeypatch.setattr(ep, "process_one", lambda c, row: pytest.fail("must not process outside the window"))
    assert ep.run_window(conn, now=lambda: _ist(2026, 12, 24, 17, 59), sleep=lambda s: None, lock=False)["ran"] is False
    assert exercise_db.queued_count(conn) == 3


def test_window_order_cap_resume_and_one_line(env, monkeypatch):
    conn = exercise_db.connect()
    _queue(conn, 4)
    exercise_db.add_candidate(conn, "TODAYLIKE00", "like", ref=0)
    clock = {"t": _ist(2026, 12, 25, 10, 0)}
    order, sent = [], []

    def fake_process_one(c, row):
        order.append(row["id"])
        exercise_db.update(c, row["id"], status="skipped", judged=1)
        clock["t"] += 600                                        # 10 min per video
        return "skipped"
    monkeypatch.setattr(ep, "process_one", fake_process_one)
    monkeypatch.setattr(ep, "tg_send", lambda text: sent.append(text) or True)
    monkeypatch.setattr(ep, "notify", lambda c, vid: None)
    now = lambda: clock["t"]                                     # noqa: E731
    res = ep.run_window(conn, now=now, sleep=lambda s: None, lock=False)
    # 10:00 -> today's like, 10:10 BACKFILL000, 10:20 BACKFILL001, 10:30 = window end
    assert order == ["TODAYLIKE00", "BACKFILL000", "BACKFILL001"]
    assert res["stop"] == "window end" and res["queued_left"] == 2
    assert len(sent) == 1 and "2 still queued" in sent[0] and "?" not in sent[0]
    clock["t"] = _ist(2026, 12, 26, 12, 0)                       # Saturday: untouched
    assert ep.run_window(conn, now=now, sleep=lambda s: None, lock=False)["ran"] is False
    clock["t"] = _ist(2026, 12, 31, 18, 0)                       # next Thursday: resumes, then queue empty
    res = ep.run_window(conn, now=now, sleep=lambda s: None, lock=False)
    assert order[3:] == ["BACKFILL002", "BACKFILL003"] and res["stop"] == "queue empty"


def test_window_cap_is_50_inside(env, monkeypatch):
    conn = exercise_db.connect()
    _queue(conn, 2)
    t = _ist(2026, 12, 24, 20, 0)
    ep.LEDGER.write_text(json.dumps({"ts": t - 3600, "loop": "exercise-future", "usd": 30.0}) + "\n")
    assert ep.may_spend(t)[0] is True                            # 30 < 50 inside the window
    assert ep.may_spend(t - 3 * 3600)[0] is False                # 30 >= 20 at 17:00, outside it
    ep.LEDGER.write_text(json.dumps({"ts": t - 3600, "loop": "exercise-future", "usd": 50.0}) + "\n")
    monkeypatch.setattr(ep, "process_one", lambda c, row: pytest.fail("must stop at the cap"))
    res = ep.run_window(conn, now=lambda: t, sleep=lambda s: None, lock=False)
    assert "cap reached" in res["stop"] and res["queued_left"] == 2


def test_window_dry_run_prints_counts_only(env):
    conn = exercise_db.connect()
    _queue(conn, 5)
    out = ep.window_dry_run(conn, now=_ist(2026, 12, 18, 15, 0))
    assert "Thu 24 Dec 2026 18:00" in out and "queued (like-backfill): 5" in out and "usable USD 50.00" in out
