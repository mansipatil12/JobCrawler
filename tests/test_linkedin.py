"""LinkedIn jobs from job-alert emails: card parsing (with LinkedIn's badge
lines), de-duplication against company boards, and that a LinkedIn copy is
never 'closed' just because it isn't on the company's own board."""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jobcrawler import linkedin as L
import jobcrawler.main as M
from jobcrawler.store import Store

ALERT = """Your job alert for software engineer posted in the past 24 hours
3 new jobs match your preferences.
Manage alerts: https://www.linkedin.com/comm/jobs/alerts?x=1

Backend Engineer
Acme Labs
Bengaluru, Karnataka, India
This company is actively hiring
View job: https://www.linkedin.com/comm/jobs/view/1111111111/?trackingId=abc

---------------------------------------------------------

Data Analyst
Widget Co
Pune Division
Fast growing
1 school alum
Apply with resume & profile
View job: https://www.linkedin.com/comm/jobs/view/2222222222/?trk=x

---------------------------------------------------------

AI Engineer (Fresher)
Example AI
Noida
₹6L - ₹9L / year
3 connections
Easy Apply
View job: https://www.linkedin.com/comm/jobs/view/3333333333?trk=y
"""

cards = L.parse(ALERT)
assert [(c["id"], c["title"], c["company"], c["location"]) for c in cards] == [
    ("1111111111", "Backend Engineer", "Acme Labs", "Bengaluru, Karnataka, India"),
    ("2222222222", "Data Analyst", "Widget Co", "Pune Division"),
    ("3333333333", "AI Engineer (Fresher)", "Example AI", "Noida"),
], cards

# --- a repost of a job already on the company's own board is dropped -----------
li = [{"company": "Cisco Systems India Pvt Ltd", "title": "Software Engineer"},
      {"company": "Example AI", "title": "AI Engineer"}]
board = [{"company": "Cisco", "title": "Software Engineer"}]
assert L.drop_duplicates(li, board) == [li[1]]

# --- end to end through a scan, with the mailbox faked -------------------------
tmp = Path(tempfile.mkdtemp())
store = Store(tmp / "t.db")
cfg = {"companies": [{"name": "Acme Labs", "board": "greenhouse", "slug": "acme"}],
       "discovery": {"enabled": False}, "llm": {"provider": "none"},
       "filters": {"locations": ["india", "bengaluru", "pune", "noida"]},
       "email": {"from": "me@example.com"}, "linkedin_alerts": {"enabled": True}}
sent = time.time() - 3600
L.fetch = lambda email_cfg, opts: [
    L._norm(c["company"], c["title"], f"https://www.linkedin.com/jobs/view/{c['id']}/",
            c["location"], sent, "", "linkedin") for c in cards]
board_job = {"id": "b1", "company": "Acme Labs", "title": "Platform Engineer", "url": "u",
             "location": "Bengaluru, India", "posted_at": None, "source": "greenhouse",
             "description": "", "domain": ""}
M.sources.fetch_company = lambda e: ([board_job], None)
M.cmd_scan(cfg, store, quiet=True)
rows = {r["title"]: dict(r) for r in store.db.execute("SELECT * FROM jobs WHERE closed_at IS NULL")}
assert {"Backend Engineer", "Data Analyst", "AI Engineer (Fresher)", "Platform Engineer"} <= set(rows), rows.keys()
assert rows["Data Analyst"]["source"] == "linkedin" and rows["Data Analyst"]["posted_at"] == sent

# Next crawl: Acme's board no longer lists "Backend Engineer" (it never did -
# that came from LinkedIn), so the LinkedIn copy must stay open.
time.sleep(0.02)
M.cmd_scan(cfg, store, quiet=True)
still = {r["title"] for r in store.db.execute("SELECT title FROM jobs WHERE closed_at IS NULL")}
assert "Backend Engineer" in still, still

# A mailbox failure is reported, not fatal.
L.fetch = lambda *a: (_ for _ in ()).throw(OSError("imap down"))
res = M.cmd_scan(cfg, store, quiet=True)
assert any("LinkedIn alerts" in e for e in res["errors"]), res["errors"]

print("linkedin tests PASS")
