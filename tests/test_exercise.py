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


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(exercise_db, "DB_PATH", tmp_path / "exercise.db")
    monkeypatch.setattr(ep, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(ep, "LEDGER", tmp_path / "spend.jsonl")
    monkeypatch.setattr(ep, "MOUNT", tmp_path / "not-a-mount")
    monkeypatch.setattr(ep, "MEDIA_DIR", tmp_path / "not-a-mount/media")
    monkeypatch.setattr(ep, "tg_send", lambda text: True)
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
    ep.LEDGER.write_text(json.dumps({"ts": now, "loop": "exercise-future", "usd": 5.01}) + "\n"
                         + json.dumps({"ts": ep.week_start(now) - 10, "loop": "x", "usd": 999}) + "\n")
    assert ep.ledger_week(now) == pytest.approx((5.01, 5.01))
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
