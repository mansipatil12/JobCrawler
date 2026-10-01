"""Recipients and companies edited from the dashboard land in config.yaml,
touch only the lines they must, reject bad input, and can't be changed by
another website open in the same browser."""
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import jobcrawler.web.server as srv
from jobcrawler import settings as st
from jobcrawler.store import Store

tmp = Path(tempfile.mkdtemp())
cfg_path = tmp / "config.yaml"
shutil.copy(ROOT / "config.example.yaml", cfg_path)
original = cfg_path.read_text()

srv.CONFIG = cfg_path
srv.cfg = lambda: yaml.safe_load(cfg_path.read_text())
srv.store = lambda: Store(tmp / "t.db")
# No network: every board "loads" with one matching job.
st.sources.fetch_company = lambda e: ([{"id": "x", "company": e["name"], "title": "Backend Engineer",
                                         "url": "u", "location": "Pune, India", "posted_at": None,
                                         "source": "greenhouse", "description": "", "domain": ""}], None)

import uvicorn
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
server = uvicorn.Server(uvicorn.Config(srv.app, host="127.0.0.1", port=port, log_level="error"))
threading.Thread(target=server.run, daemon=True).start()
for _ in range(50):
    if server.started:
        break
    time.sleep(0.1)
BASE = f"http://127.0.0.1:{port}"
OK = {"X-JobCrawler": "1", "Origin": BASE}

# --- recipients ---------------------------------------------------------------
r = requests.post(f"{BASE}/api/settings/recipients", json={"recipients": ["a@x.com", "b@y.org"]}, headers=OK)
assert r.ok, r.text
assert yaml.safe_load(cfg_path.read_text())["email"]["to"] == ["a@x.com", "b@y.org"]
assert requests.post(f"{BASE}/api/settings/recipients", json={"recipients": ["nope"]}, headers=OK).status_code == 400
assert requests.post(f"{BASE}/api/settings/recipients", json={"recipients": []}, headers=OK).status_code == 400

# --- cross-site writes are refused ------------------------------------------------
evil = requests.post(f"{BASE}/api/settings/recipients", json={"recipients": ["thief@evil.com"]},
                     headers={"X-JobCrawler": "1", "Origin": "https://evil.example"})
assert evil.status_code == 403, evil.status_code
no_header = requests.post(f"{BASE}/api/settings/recipients", json={"recipients": ["thief@evil.com"]})
assert no_header.status_code == 403
assert "thief" not in cfg_path.read_text()

# --- companies: add, duplicate, remove ------------------------------------------------
before = yaml.safe_load(cfg_path.read_text())["companies"]
r = requests.post(f"{BASE}/api/companies", headers=OK,
                  json={"name": "Postman", "board": "greenhouse", "slug": "postman", "domain": "postman.com"})
assert r.ok, r.text
after = yaml.safe_load(cfg_path.read_text())["companies"]
assert len(after) == len(before) + 1 and after[-1]["name"] == "Postman", after[-1]
assert requests.post(f"{BASE}/api/companies", headers=OK,
                     json={"name": "postman", "board": "greenhouse", "slug": "p"}).status_code == 400
assert requests.post(f"{BASE}/api/companies", headers=OK,
                     json={"name": "Bad", "board": "myspace", "slug": "p"}).status_code == 400
listed = requests.get(f"{BASE}/api/settings").json()
assert any(c["name"] == "Postman" for c in listed["companies"])
assert requests.delete(f"{BASE}/api/companies/Postman", headers=OK).ok
assert requests.delete(f"{BASE}/api/companies/Postman", headers=OK).status_code == 400

# --- only the touched lines changed; comments survive -----------------------------------
now = cfg_path.read_text()
changed = [l for l in set(now.splitlines()) ^ set(original.splitlines()) if l.strip()]
assert all("to:" in l or "Added from the dashboard" in l for l in changed), changed
assert now.count("#") >= original.count("#") - 1

# --- board detection from URLs ----------------------------------------------------------
assert st._match("https://job-boards.greenhouse.io/figma/jobs/123") == {"board": "greenhouse", "slug": "figma"}
assert st._match("https://jobs.lever.co/meesho") == {"board": "lever", "slug": "meesho"}
assert st._match("https://cisco.wd5.myworkdayjobs.com/en-US/Cisco_Careers/job/x")["slug"] == "cisco/wd5/Cisco_Careers"
assert st._match("https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/jobs")["slug"] == \
    "jpmc.fa.oraclecloud.com/CX_1001"

server.should_exit = True
print("settings tests PASS")
