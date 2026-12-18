"""Exercise · Future shape: run-time vocabulary, tagging with a faked claude, state history, API.
Neutral invented names only.

    uv run --no-project --with fastapi --with httpx --with pytest pytest tests/test_exercise_shape.py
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

VOCAB = {
    "version": "v1",
    "context": "CONTEXT-TEXT for the tagger",
    "extra": {"kept": True},
    "facets": [
        {"key": "for", "label": "For what", "lens": True, "stateful": True, "max": 2, "hint": "FACET-HINT",
         "states": {"on": "Current", "off": "Not now"},
         "items": [{"slug": "topic-a", "label": "Topic A", "hint": "ITEM-HINT-A", "quote": "QUOTE-A",
                    "status": "active"},
                   {"slug": "topic-b", "label": "Topic B"},
                   {"slug": "topic-c", "label": "Topic C"},
                   {"slug": "Bad Slug", "label": "dropped"}]},
        {"key": "plan", "label": "Plan", "items": [{"slug": "plan-x", "label": "Plan X"}]},
        {"key": "ask", "label": "Ask", "max": 1, "items": [{"slug": "q-1", "label": "Q 1"}]},
        {"key": "Bad-Key", "items": []},
    ]}
TAGS_REPLY = '{"for": ["topic-a"], "plan": ["plan-x"], "ask": []}'


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(exercise_db, "DB_PATH", tmp_path / "exercise.db")
    monkeypatch.setattr(ep, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(ep, "LEDGER", tmp_path / "spend.jsonl")
    monkeypatch.setattr(ep, "MOUNT", tmp_path / "not-a-mount")
    monkeypatch.setattr(ep, "MEDIA_DIR", tmp_path / "not-a-mount/media")
    monkeypatch.setattr(ep, "tg_send", lambda text: True)
    monkeypatch.setattr(ep, "GAP_S", 0)
    monkeypatch.setattr(ep, "TAG_GAP_S", 0)
    monkeypatch.setattr(ep, "CLAUDE_HOSTS", ["local"])
    monkeypatch.setattr(ep, "fetch_meta", lambda *a: pytest.fail("no YouTube in these tests"))
    vocab = tmp_path / "vocab.json"
    vocab.write_text(json.dumps(VOCAB))
    monkeypatch.setattr(exercise_shape, "VOCAB_PATH", vocab)
    return tmp_path


def _fake_claude(tmp, result, cost=0.02, name="claude"):
    p = tmp / name
    p.write_text("#!/bin/sh\ncat >/dev/null\n"
                 f"cat <<'EOF'\n{json.dumps({'result': result, 'total_cost_usd': cost, 'is_error': False})}\nEOF\n")
    p.chmod(0o755)
    return str(p)


def _kept(conn, vid, done_at=None):
    exercise_db.add_candidate(conn, vid, "like", ref=0, title="Video " + vid)
    exercise_db.update(conn, vid, status="kept", judged=1, keep=1, category="cat", summary="s",
                       key_points='["p1"]', equipment='["e1"]', done_at=done_at or time.time())


def _ledger():
    return [json.loads(ln) for ln in ep.LEDGER.read_text().splitlines()] if ep.LEDGER.exists() else []


# ---------- vocabulary ----------
def test_vocab_loader_and_public(env):
    v = exercise_shape.load_vocab()
    assert [f["key"] for f in v["facets"]] == ["for", "plan", "ask"]             # bad key dropped
    assert [i["slug"] for i in v["facets"][0]["items"]] == ["topic-a", "topic-b", "topic-c"]
    assert v["extra"] == {"kept": True}
    pub = exercise_shape.public_vocab(v)
    s = json.dumps(pub)
    assert "context" not in pub and "hint" not in s and "CONTEXT-TEXT" not in s
    assert pub["facets"][0]["items"][0]["quote"] == "QUOTE-A" and pub["facets"][0]["states"]["on"] == "Current"
    assert v["facets"][0]["hint"] == "FACET-HINT"                                 # the original is untouched
    assert exercise_shape.load_vocab(env / "missing.json") is None
    (env / "bad.json").write_text("{not json")
    assert exercise_shape.load_vocab(env / "bad.json") is None
    (env / "nofacets.json").write_text('{"version": "v1"}')
    assert exercise_shape.load_vocab(env / "nofacets.json") is None
    # mtime change -> re-read
    p = exercise_shape.VOCAB_PATH
    p.write_text(json.dumps({**VOCAB, "version": "v2"}))
    os.utime(p, (time.time() + 5, time.time() + 5))
    assert exercise_shape.load_vocab()["version"] == "v2"


def test_parse_tags_variants(env):
    v = exercise_shape.load_vocab()
    assert ep.parse_tags('```json\n{"for": ["topic-a", "nope", "topic-a", "topic-b", "topic-c"], '
                         '"ask": "q-1", "other": ["x"]}\n```', v) == \
        {"for": ["topic-a", "topic-b"], "plan": [], "ask": ["q-1"]}
    assert ep.parse_tags("{}", v) == {"for": [], "plan": [], "ask": []}
    # a sentence or a second object after the first one is ignored (seen live: "Extra data")
    assert ep.parse_tags('{"for": ["topic-a"]}\n\nNote: {"x": 1} and more words', v) == \
        {"for": ["topic-a"], "plan": [], "ask": []}
    with pytest.raises(ValueError):
        ep.parse_tags("nothing fits", v)


def test_build_tag_prompt(env):
    conn = exercise_db.connect()
    _kept(conn, "AAAAAAAAAAA")
    p = ep.build_tag_prompt(exercise_shape.load_vocab(), exercise_db.get(conn, "AAAAAAAAAAA"))
    assert "CONTEXT-TEXT" in p and "- topic-a: Topic A — ITEM-HINT-A" in p and "Facet for (For what), max 2" in p
    assert "QUOTE-A" not in p and "Bad Slug" not in p
    assert "Title: Video AAAAAAAAAAA" in p and "Key points: p1" in p and "Equipment: e1" in p


# ---------- tagging ----------
def test_tag_one_stores_and_logs(env, monkeypatch):
    monkeypatch.setattr(ep, "CLAUDE", _fake_claude(env, TAGS_REPLY))
    conn = exercise_db.connect()
    _kept(conn, "AAAAAAAAAAA")
    assert ep.tag_one(conn, exercise_db.get(conn, "AAAAAAAAAAA")) == "tagged"
    r = exercise_db.get(conn, "AAAAAAAAAAA")
    assert json.loads(r["tags"]) == {"for": ["topic-a"], "plan": ["plan-x"], "ask": []}
    assert r["tags_version"] == "v1" and r["tagged_at"] and r["status"] == "kept"
    led = _ledger()
    assert len(led) == 1 and led[0]["what"].startswith("tag AAAAAAAAAAA on local") and led[0]["ok"] is True


def test_tag_cap_stops_before_the_call(env, monkeypatch):
    ep.LEDGER.write_text(json.dumps({"ts": time.time(), "loop": "exercise-future", "usd": 999}) + "\n")
    monkeypatch.setattr(ep, "_claude", lambda *a: pytest.fail("no call at the cap"))
    conn = exercise_db.connect()
    _kept(conn, "AAAAAAAAAAA")
    assert ep.tag_one(conn, exercise_db.get(conn, "AAAAAAAAAAA")).startswith("cap:")
    assert exercise_db.get(conn, "AAAAAAAAAAA")["tags"] is None


def test_tag_failure_backs_off_row_stays_kept(env, monkeypatch):
    monkeypatch.setattr(ep, "CLAUDE", _fake_claude(env, "no json here"))
    conn = exercise_db.connect()
    _kept(conn, "AAAAAAAAAAA")
    assert ep.tag_one(conn, exercise_db.get(conn, "AAAAAAAAAAA")) == "tag-failed"
    r = exercise_db.get(conn, "AAAAAAAAAAA")
    assert r["status"] == "kept" and r["tags"] is None and r["tag_tries"] == 1 and r["tag_next"] > time.time() + 3000
    assert len(_ledger()) == 1 and _ledger()[0]["ok"] is False                   # failed call counted
    assert exercise_db.need_tags(conn, 10) == []                                 # backing off


def test_no_vocab_tick_makes_no_tag_call(env, monkeypatch):
    monkeypatch.setattr(exercise_shape, "VOCAB_PATH", env / "missing.json")
    monkeypatch.setattr(ep, "_claude", lambda *a: pytest.fail("no tag call without a vocabulary"))
    conn = exercise_db.connect()
    _kept(conn, "AAAAAAAAAAA")
    assert ep.process(conn, refresh=0) == {}
    assert ep.tag_one(conn, exercise_db.get(conn, "AAAAAAAAAAA")) == "no-vocab"
    assert exercise_db.get(conn, "AAAAAAAAAAA")["tag_next"] is None


def test_kept_path_tags_automatically(env, monkeypatch):
    monkeypatch.setattr(ep, "CLAUDE", _fake_claude(env, TAGS_REPLY))
    monkeypatch.setattr(ep, "fetch_meta", lambda vid, work: ({"title": "T", "duration": 60}, ""))
    monkeypatch.setattr(ep, "judge", lambda prompt, vid: {"keep": True, "category": "cat", "reason": "r",
                                                         "summary": "s", "key_points": [], "equipment": [],
                                                         "host": "local"})
    monkeypatch.setattr(ep, "_store_file", lambda conn, vid, work: "x")
    conn = exercise_db.connect()
    exercise_db.add_candidate(conn, "AAAAAAAAAAA", "like", ref=0)
    assert ep.process(conn) == {"AAAAAAAAAAA": "kept"}
    r = exercise_db.get(conn, "AAAAAAAAAAA")
    assert r["status"] == "kept" and json.loads(r["tags"])["for"] == ["topic-a"]
    assert [x["what"].split()[0] for x in _ledger()] == ["tag"]


def test_kept_path_tag_error_does_not_fail_the_video(env, monkeypatch):
    monkeypatch.setattr(ep, "fetch_meta", lambda vid, work: ({"title": "T"}, ""))
    monkeypatch.setattr(ep, "judge", lambda prompt, vid: {"keep": True, "category": "c", "reason": "r",
                                                         "summary": "s", "key_points": [], "equipment": [],
                                                         "host": "local"})
    monkeypatch.setattr(ep, "_store_file", lambda conn, vid, work: "x")
    monkeypatch.setattr(ep, "tag_one", lambda conn, row: 1 / 0)
    conn = exercise_db.connect()
    exercise_db.add_candidate(conn, "AAAAAAAAAAA", "like", ref=0)
    assert ep.process(conn)["AAAAAAAAAAA"] == "kept"


def test_catch_up_tags_older_kept_rows(env, monkeypatch):
    monkeypatch.setattr(ep, "CLAUDE", _fake_claude(env, TAGS_REPLY))
    conn = exercise_db.connect()
    _kept(conn, "OLDKEPT0001", done_at=100)
    _kept(conn, "OLDKEPT0002", done_at=200)
    assert [r["id"] for r in exercise_db.need_tags(conn, 10)] == ["OLDKEPT0002", "OLDKEPT0001"]
    res = ep.process(conn, refresh=0)
    assert res == {"OLDKEPT0002:tag": "tagged", "OLDKEPT0001:tag": "tagged"}
    assert exercise_db.need_tags(conn, 10) == []
    assert ep.process(conn, refresh=0) == {}                                     # nothing left, no call
    assert len(_ledger()) == 2


def test_tag_all_and_retag_cli(env, monkeypatch, capsys):
    monkeypatch.setattr(ep, "CLAUDE", _fake_claude(env, TAGS_REPLY))
    conn = exercise_db.connect()
    _kept(conn, "AAAAAAAAAAA")
    _kept(conn, "BBBBBBBBBBB")
    exercise_db.update(conn, "BBBBBBBBBBB", tag_tries=5, tag_next=time.time() + 9999)   # ignored by --tag-all
    assert ep.main(["--tag-all"]) == 0
    out = capsys.readouterr().out
    assert "AAAAAAAAAAA tagged" in out and "BBBBBBBBBBB tagged" in out and "Video" not in out
    assert ep.main(["--retag"]) == 0 and "tagged" not in capsys.readouterr().out   # same version: nothing
    exercise_db.update(conn, "AAAAAAAAAAA", tags_version="v0")
    ep.main(["--retag"])
    out = capsys.readouterr().out
    assert "AAAAAAAAAAA tagged" in out and "BBBBBBBBBBB" not in out
    ep.main(["--retag", "--all"])
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.endswith(" tagged")]   # CLI lines, not logs
    assert sorted(lines) == ["AAAAAAAAAAA tagged", "BBBBBBBBBBB tagged"] and len(_ledger()) == 5


# ---------- state + API ----------
def test_state_history_and_api(env):
    from fastapi.testclient import TestClient
    import calendar_api
    c = TestClient(calendar_api.app)
    conn = exercise_db.connect()
    r = c.post("/api/exercise/state", json={"facet": "for", "slug": "topic-a", "value": "on"})
    assert r.status_code == 200 and r.json()["state"]["for"]["topic-a"]["value"] == "on"
    c.post("/api/exercise/state", json={"facet": "for", "slug": "topic-b", "value": "off"})
    r = c.post("/api/exercise/state", json={"facet": "for", "slug": "topic-a", "value": None})
    assert r.json()["state"] == {"for": {"topic-b": {"value": "off", "set_at": pytest.approx(time.time(), abs=60)}}}
    assert conn.execute("SELECT COUNT(*) FROM shape_state").fetchone()[0] == 3      # history only grows
    for bad in ({"facet": "plan", "slug": "plan-x", "value": "on"},      # not stateful
                {"facet": "nope", "slug": "topic-a", "value": "on"},
                {"facet": "for", "slug": "plan-x", "value": "on"},       # not an item of that facet
                {"facet": "for", "slug": "topic-a", "value": "maybe"},
                {"facet": "for", "slug": "topic-a", "value": 1}):
        assert c.post("/api/exercise/state", json=bad).status_code == 400, bad
    assert conn.execute("SELECT COUNT(*) FROM shape_state").fetchone()[0] == 3
    shape = c.get("/api/exercise/shape").json()
    s = json.dumps(shape["vocab"])
    assert "hint" not in s and "CONTEXT-TEXT" not in s and shape["vocab"]["facets"][0]["key"] == "for"
    assert shape["state"]["for"]["topic-b"]["value"] == "off"


def test_api_without_vocab(env, monkeypatch):
    from fastapi.testclient import TestClient
    import calendar_api
    monkeypatch.setattr(exercise_shape, "VOCAB_PATH", env / "missing.json")
    c = TestClient(calendar_api.app)
    assert c.get("/api/exercise/shape").json() == {"vocab": None, "state": {}}
    assert c.post("/api/exercise/state", json={"facet": "for", "slug": "topic-a", "value": "on"}).status_code == 400


def test_listing_rows_carry_tags(env):
    from fastapi.testclient import TestClient
    import calendar_api
    conn = exercise_db.connect()
    _kept(conn, "AAAAAAAAAAA")
    _kept(conn, "BBBBBBBBBBB")
    exercise_db.update(conn, "AAAAAAAAAAA", tags=json.dumps({"for": ["topic-a"]}), tags_version="v1")
    vids = {v["id"]: v for v in TestClient(calendar_api.app).get("/api/exercise").json()["videos"]}
    assert vids["AAAAAAAAAAA"]["tags"] == {"for": ["topic-a"]} and vids["AAAAAAAAAAA"]["tags_version"] == "v1"
    assert vids["BBBBBBBBBBB"]["tags"] is None


def test_page_is_data_driven_and_keeps_the_flat_list(env):
    """The template holds no vocabulary of its own: lenses come from /api/exercise/shape; the flat list stays."""
    html = (PI / "templates" / "exercise.html").read_text()
    for needle in ('id="lens"', 'id="flat"', 'id="list"', 'id="skipped-fold"', "/api/exercise/shape", "/api/exercise/state"):
        assert needle in html
    for slug in ("topic-a", "plan-x", "q-1"):
        assert slug not in html
