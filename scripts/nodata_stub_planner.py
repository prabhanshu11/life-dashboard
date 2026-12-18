"""A stand-in for the five-minute planner's GET /api/nodata, for proving the /day second bar locally.

Serves made-up spans (today and the three days before it, local time) in the planner's shape
(five-minute-planner docs/prompts/build-3.md, Contract 2). Nothing else; it is not the planner.

    python3 scripts/nodata_stub_planner.py 8141
    PLANNER=http://127.0.0.1:8141 uvicorn calendar_api:app --port 8137     (from pi/)
"""
import json
import sys
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

# (days back, start HH:MM, end HH:MM); a span may run past midnight
MADE_UP = [(0, "02:10", "03:05"), (0, "09:40", "10:20"), (0, "13:02", "13:06"), (0, "23:00", "23:59"),
           (1, "00:00", "06:30"), (1, "11:15", "11:45"), (1, "22:50", "24:40"),
           (2, "14:00", "16:30"), (3, "07:05", "07:09"), (3, "18:00", "21:20")]


def answer(days: int) -> dict:
    now = datetime.now().astimezone()
    mid = now.replace(hour=0, minute=0, second=0, microsecond=0)
    spans = []
    for back, a, b in MADE_UP:
        if back >= days:
            continue
        d0 = mid - timedelta(days=back)
        s = d0 + timedelta(hours=int(a[:2]), minutes=int(a[3:]))
        e = min(d0 + timedelta(hours=int(b[:2]), minutes=int(b[3:])), now)
        if e - s >= timedelta(minutes=2):
            spans.append({"start_t": int(s.timestamp()), "end_t": int(e.timestamp()),
                          "minutes": round((e - s).total_seconds() / 60)})
    spans.sort(key=lambda x: x["start_t"])
    return {"now_t": int(now.timestamp()), "tz": "Asia/Kolkata",
            "from_t": int((mid - timedelta(days=days - 1)).timestamp()), "to_t": int(now.timestamp()),
            "spans": spans, "sources": {"camera": {"ok": True, "last_t": int(time.time())},
                                        "laptop": {"ok": True, "last_t": int(time.time())}},
            "line": "Made up by scripts/nodata_stub_planner.py (not the planner)."}


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        u = urlparse(self.path)
        if u.path != "/api/nodata":
            self.send_error(404)
            return
        days = int(parse_qs(u.query).get("days", ["1"])[0])
        body = json.dumps(answer(days)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 8141), H).serve_forever()
