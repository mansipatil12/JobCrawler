"""Every crawl attempt is logged - success, partial, failure, interruption -
and missed scheduled slots are detected, so the dashboard can offer a retry."""
import datetime as dt
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import jobcrawler.main as M
from jobcrawler.store import Store
import jobcrawler.web.server as srv

tmp = Path(tempfile.mkdtemp())
CFG = {"companies": [{"name": "A", "board": "greenhouse", "slug": "a"},
                     {"name": "B", "board": "greenhouse", "slug": "b"}],
       "discovery": {"enabled": False}, "filters": {}, "llm": {"provider": "none"},
       "email": {"to": "x@example.com"}, "digest": {}}
JOB = {"id": "j1", "company": "A", "title": "Engineer", "url": "u", "location": "Pune",
       "posted_at": time.time(), "source": "greenhouse", "description": "", "domain": ""}

# --- success, with the email step counted ----------------------------------
s = Store(tmp / "a.db")
M.sources.fetch_company = lambda e: ([JOB] if e["name"] == "A" else [], None)
M.cmd_digest = lambda cfg, store, days, dry: 1
res = M.crawl(CFG, s, "manual", email=True, quiet=True)
r = s.recent_crawls()[0]
assert (r["status"], r["trigger"], r["new_count"], r["emailed"]) == ("ok", "manual", 1, 1), r

# --- some boards fail: partial, with the failures listed --------------------
M.sources.fetch_company = lambda e: ([], "Timeout") if e["name"] == "B" else ([JOB], None)
M.crawl(CFG, s, "scheduled", email=False, quiet=True)
r = s.recent_crawls()[0]
assert r["status"] == "partial" and "B: Timeout" in r["failed"] and r["emailed"] is None, r

# --- every board fails: that is a failed crawl (no network) -----------------
M.sources.fetch_company = lambda e: ([], "ConnectionError")
M.crawl(CFG, s, "scheduled", email=False, quiet=True)
assert s.recent_crawls()[0]["status"] == "failed"

# --- an exception is logged as failed and still raised ----------------------
M.sources.fetch_company = lambda e: ([JOB], None)
M.cmd_digest = lambda *a: (_ for _ in ()).throw(RuntimeError("smtp down"))
try:
    M.crawl(CFG, s, "terminal", email=True, quiet=True)
    raise AssertionError("should have raised")
except RuntimeError:
    pass
r = s.recent_crawls()[0]
assert r["status"] == "failed" and "smtp down" in r["message"], r

# --- a crawl stuck 'running' for ages reads as interrupted -------------------
cid = s.start_crawl("scheduled")
s.db.execute("UPDATE crawls SET started = ? WHERE id = ?", (time.time() - 4000, cid))
s.db.commit()
stuck = [x for x in s.recent_crawls() if x["id"] == cid][0]
assert stuck["status"] == "failed" and "interrupted" in stuck["message"], stuck

# --- missed slots: a 9 AM with no crawl before 9 PM is missed ----------------
now = dt.datetime(2026, 10, 2, 22, 0)
day_start = dt.datetime(2026, 10, 1, 8, 0).timestamp()          # first crawl ever
evening = dt.datetime(2026, 10, 1, 21, 1).timestamp()
next_eve = dt.datetime(2026, 10, 2, 21, 2).timestamp()
missed = srv._missed_slots([{"started": day_start}, {"started": evening}, {"started": next_eve}], now)
hours = sorted(dt.datetime.fromtimestamp(m["started"]).strftime("%d %H") for m in missed)
assert hours == ["01 09", "02 09"], hours          # 1 Oct 9 AM and 2 Oct 9 AM had no run
assert srv._missed_slots([], now) == []            # fresh install: nothing is "missed"

print("crawl log tests PASS")
