"""/api/nodata and the second bar on /day (lane nodata-bar-1218, build 3, 2026-12-18).

His words: "there should be 2 bars from now on life dashboard, the current website we are working on, and the star
trek kiosk, one less narrow bar which just shows the times when the system had no data of my activity or location"
(2026-12-18 15:1x IST, five-minute-planner docs/BRIEF.md). Contract: five-minute-planner docs/prompts/build-3.md.

    uv run --no-project --with fastapi --with httpx --with pytest pytest tests/test_nodata_bar.py
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

PI = Path(__file__).resolve().parents[1] / "pi"
sys.path.insert(0, str(PI))
os.environ.setdefault("CAMERA_API", "http://127.0.0.1:9")

from fastapi.testclient import TestClient  # noqa: E402

import calendar_api  # noqa: E402

client = TestClient(calendar_api.app)
HTML = (PI / "templates" / "day.html").read_text()
NODE = shutil.which("node")


@pytest.fixture(autouse=True)
def _fresh_caches():
    calendar_api._nodata_cache.clear()
    calendar_api._day_cache.clear()
    yield
    calendar_api._nodata_cache.clear()
    calendar_api._day_cache.clear()


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _timeline(now: datetime) -> dict:
    """A made-up camera timeline for today, local time: desk, a 1-minute unknown (dropped), desk, unknown + offline +
    a gap-flagged away run that touch (merged), a hole nobody covered, then desk up to 5 minutes before now
    (the last 5 minutes are missing and cut at now)."""
    t0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    m = lambda x: t0 + timedelta(minutes=x)  # noqa: E731
    segs = [
        ("desk", 0, 60, False), ("unknown", 60, 61, True), ("desk", 61, 120, False),
        ("unknown", 120, 150, True), ("offline", 150, 170, True), ("away", 170, 180, True),
        ("away", 180, 200, False),
        # 200..210: no segment at all (missing)
        ("desk", 210, None, False),
    ]
    end_last = now - timedelta(minutes=5)
    out = []
    for state, a, b, gap in segs:
        out.append({"start": _iso(m(a)), "end": _iso(m(b) if b is not None else end_last), "state": state,
                    "gap": gap, "minutes": 0, "confidence": 0.9})
    return {"online": True, "tz": "Asia/Kolkata", "segments": out, "days": []}


def _now_after(minutes: int) -> datetime:
    now = datetime.now().astimezone()
    if now.hour * 60 + now.minute < minutes:
        pytest.skip("too early in the local day for the made-up timeline")
    return now


def test_planner_spans_are_passed_through(monkeypatch):
    calls = []
    answer = {"now_t": 1797590400, "tz": "Asia/Kolkata", "from_t": 1797531000, "to_t": 1797590400,
              "spans": [{"start_t": 1797540000, "end_t": 1797543300, "minutes": 55}],
              "sources": {"camera": {"ok": True, "last_t": 1797590000}}, "line": "No camera state."}
    monkeypatch.setattr(calendar_api, "_fetch_planner_nodata", lambda days: calls.append(days) or answer)
    monkeypatch.setattr(calendar_api, "_fetch_timeline", lambda h: pytest.fail("camera read while the planner answered"))
    r = client.get("/api/nodata?days=3")
    assert r.status_code == 200
    d = r.json()
    assert d["from"] == "planner" and calls == [3]
    assert d["spans"] == answer["spans"] and d["now_t"] == answer["now_t"] and d["tz"] == "Asia/Kolkata"


def test_default_is_four_days_and_range_is_one_to_seven(monkeypatch):
    calls = []
    monkeypatch.setattr(calendar_api, "_fetch_planner_nodata",
                        lambda days: calls.append(days) or {"spans": [], "now_t": 1, "tz": "Asia/Kolkata"})
    assert client.get("/api/nodata").json()["from"] == "planner" and calls == [4]
    assert client.get("/api/nodata?days=0").status_code == 422
    assert client.get("/api/nodata?days=8").status_code == 422


def test_planner_down_falls_back_to_the_camera(monkeypatch):
    now = _now_after(215)
    t0 = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

    def down(days):
        raise OSError("connection refused")
    monkeypatch.setattr(calendar_api, "_fetch_planner_nodata", down)
    monkeypatch.setattr(calendar_api, "_fetch_timeline", lambda h: _timeline(now))
    d = client.get("/api/nodata?days=1").json()
    assert d["from"] == "camera" and "connection refused" in d["planner_error"]
    assert d["from_t"] == int(t0)
    spans = d["spans"]
    # 60..61 unknown is 1 minute: under the 2-minute floor, dropped
    assert spans[0] == {"start_t": int(t0 + 120 * 60), "end_t": int(t0 + 180 * 60), "minutes": 60}   # merged
    assert spans[1] == {"start_t": int(t0 + 200 * 60), "end_t": int(t0 + 210 * 60), "minutes": 10}   # missing
    # the tail: last 5 minutes have no segment; cut at now, never past it
    tail = spans[2]
    assert tail["end_t"] == d["now_t"] and tail["end_t"] <= time.time() + 1
    assert 4 <= tail["minutes"] <= 6
    assert len(spans) == 3


def test_badly_formed_planner_answer_falls_back(monkeypatch):
    now = _now_after(215)
    monkeypatch.setattr(calendar_api, "_fetch_planner_nodata",
                        lambda days: {"spans": [{"start_t": "x", "end_t": 5}]})
    monkeypatch.setattr(calendar_api, "_fetch_timeline", lambda h: _timeline(now))
    d = client.get("/api/nodata?days=1").json()
    assert d["from"] == "camera" and "well-formed" in d["planner_error"]


def test_neither_source_answers_draws_nothing(monkeypatch):
    def down(*a):
        raise OSError("down")
    monkeypatch.setattr(calendar_api, "_fetch_planner_nodata", down)
    monkeypatch.setattr(calendar_api, "_fetch_timeline", down)
    d = client.get("/api/nodata?days=2").json()
    assert d["from"] == "none" and d["spans"] == []


def test_merge_floor_and_cut_directly():
    t0 = 1_800_000_000
    iso = lambda s: datetime.fromtimestamp(t0 + s).astimezone().isoformat()  # noqa: E731
    tl = {"segments": [
        {"start": iso(0), "end": iso(90), "state": "unknown", "gap": True},       # 1.5 min: dropped
        {"start": iso(90), "end": iso(600), "state": "desk", "gap": False},
        {"start": iso(600), "end": iso(900), "state": "offline", "gap": True},
        {"start": iso(900), "end": iso(1200), "state": "unknown", "gap": True},   # touches: merged with offline
        {"start": iso(1200), "end": iso(5000), "state": "unknown", "gap": True},  # runs past now: cut
    ]}
    out = calendar_api.nodata_from_timeline(tl, t0, t0 + 3000)
    assert out == [{"start_t": t0 + 600, "end_t": t0 + 3000, "minutes": 40}]


def test_answer_is_cached_for_60_seconds(monkeypatch):
    calls = []
    monkeypatch.setattr(calendar_api, "_fetch_planner_nodata",
                        lambda days: calls.append(days) or {"spans": [], "now_t": 1, "tz": "Asia/Kolkata"})
    client.get("/api/nodata?days=2"); client.get("/api/nodata?days=2")
    assert calls == [2]
    real = time.time
    monkeypatch.setattr(calendar_api.time, "time", lambda: real() + 61)
    client.get("/api/nodata?days=2")
    assert calls == [2, 2]


def test_api_day_never_calls_the_planner(monkeypatch):
    import urllib.request
    urls = []

    class Resp:
        def __init__(self, body): self.body = body
        def read(self): return self.body
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_urlopen(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        urls.append(url)
        return Resp(json.dumps({"segments": [], "days": [], "tz": "Asia/Kolkata"}).encode())
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(calendar_api, "_fetch_planner_nodata", lambda d: pytest.fail("/api/day called the planner"))
    d = client.get("/api/day?days=4").json()
    assert d["online"] is True
    assert urls and all(u.startswith(calendar_api.CAMERA_API + "/timeline") for u in urls)
    assert not any(calendar_api.PLANNER in u for u in urls)


def test_day_page_fetches_nodata_and_says_no_data_once():
    html = client.get("/day").text
    assert 'fetch("/api/nodata?days=4"' in html and 'fetch("/api/day?days=4"' in html
    body = re.search(r"function renderNodata.*?\n  \}\n", HTML, re.S).group(0)
    assert body.count('lab.textContent = "No data"') == 1 and "if (i === 0)" in body   # once per page
    assert "–" not in body and "—" not in body                                 # no en or em dashes
    assert ".band .nd-mark" in html                                                       # touch and hover show times


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_spans_split_by_local_day_in_the_answers_tz():
    m = re.search(r"(  function nodataByDay\(nd\) \{.*?\n  \}\n)", HTML, re.S)
    assert m, "nodataByDay not found"
    js = """
      const pad = (n) => String(n).padStart(2, "0");
    """ + m.group(1) + """
      // 2026-12-17 23:30 to 2026-12-18 01:15 IST, and a 10-minute span on the 18th at 14:00
      const a = Date.UTC(2026, 11, 17, 18, 0) / 1000, b = Date.UTC(2026, 11, 17, 19, 45) / 1000;
      const c = Date.UTC(2026, 11, 18, 8, 30) / 1000;
      const out = nodataByDay({tz: "Asia/Kolkata", spans: [{start_t: a, end_t: b, minutes: 105},
                                                           {start_t: c, end_t: c + 600, minutes: 10}]});
      console.log(JSON.stringify(out));
    """
    out = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert got["2026-12-17"] == [{"a": 1410, "b": 1440, "s": 1410, "e": 75, "sd": "2026-12-17", "ed": "2026-12-18"}]
    assert got["2026-12-18"][0] == {"a": 0, "b": 75, "s": 1410, "e": 75, "sd": "2026-12-17", "ed": "2026-12-18"}
    assert got["2026-12-18"][1]["a"] == 840 and got["2026-12-18"][1]["b"] == 850
