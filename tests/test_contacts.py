"""Contact finder: reading company names, pulling addresses out of pages,
crawling a site politely, inferring the address format, and the optional
Brave / Hunter sources. The network is faked - nothing leaves the machine."""
import os
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests

from jobcrawler import contacts as C


class Resp:
    def __init__(self, url, status=200, text="", data=None, ctype="text/html"):
        self.url, self.status_code, self.text, self._data = url, status, text, data
        self.headers = {"content-type": ctype}

    def json(self):
        return self._data


def fake(pages: dict, calls: list | None = None):
    """pages: url -> html, or -> Resp, or -> Exception."""
    def get(url, params=None, **kw):
        if calls is not None:
            calls.append(url)
        hit = pages.get(url)
        if isinstance(hit, Exception):
            raise hit
        if callable(hit):
            return hit(url, params or {})
        if isinstance(hit, Resp):
            return hit
        return Resp(url, 200, hit) if hit is not None else Resp(url, 404, "not found")
    return get


def fresh_db():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    C.init(db)
    return db


# --- reading the request -------------------------------------------------------------
reqs = C.parse_request("Razorpay\nZoho zoho.com\nFreshworks: Priya Sharma, Rahul Mehta\nhttps://www.cred.club/")
assert reqs == [
    {"company": "Razorpay", "domain": "", "names": []},
    {"company": "Zoho", "domain": "zoho.com", "names": []},
    {"company": "Freshworks", "domain": "", "names": ["Priya Sharma", "Rahul Mehta"]},
    {"company": "Cred", "domain": "cred.club", "names": []},
], reqs
assert [r["company"] for r in C.parse_request("Razorpay, Zoho,  Freshworks")] == ["Razorpay", "Zoho", "Freshworks"]
assert len(C.parse_request("Acme\nacme\n")) == 1                     # duplicates dropped

# --- pulling addresses out of a page ------------------------------------------------------
page = """<a href="mailto:Careers@Acme.com?subject=CV">Mail us</a> logo@2x.png
  write to jobs [at] acme [dot] co [dot] in or hr&#64;acme.com
  <script>{"mail":"\\u003einfo\\u0040acme.com"}</script> sales%40acme.com"""
assert C.extract_emails(page) == {"careers@acme.com", "jobs@acme.co.in", "hr@acme.com",
                                  "info@acme.com", "sales@acme.com"}, C.extract_emails(page)

assert C.kind_of("careers@x.com") == "recruiting"
assert C.kind_of("india-hiring@x.com") == "recruiting"
assert C.kind_of("talent.acquisition@x.com") == "recruiting"
assert C.kind_of("info@x.com") == "general"
# Outlook safe-link debris and placeholders.
assert C.extract_emails("05%7c02%7cjane.doe@acme.com __info@acme.com example@acme.com") == \
    {"jane.doe@acme.com", "info@acme.com"}
assert C.kind_of("accommodations@x.com") == "other"                 # a word, not a person
# Function words inside an address, seen on real sites (Wipro, Sasken, Thoughtworks, Ola).
assert C.kind_of("helpdesk.recruitment@x.com") == "recruiting"
for e in ("data.privacy@x.com", "ombuds.person@x.com", "saskenbgv@x.com", "peoplesupport-apac@x.com",
          "backgroundverification-india@x.com", "olacorporate.support@x.com", "enterprise@x.com"):
    assert C.kind_of(e) == "other", e
assert C.kind_of("contact.chennai@x.com") == "general"
assert C.kind_of("ruchie.khanna@x.com") == "person"
assert C.kind_of("support@x.com") == "other"
assert C.kind_of("priya.sharma@x.com") == "person"
assert C.name_from_local("priya.sharma@x.com") == ("priya", "sharma")
assert C.name_from_local("india.office@x.com") is None
assert C.name_from_local("prsharma@x.com") is None                  # ambiguous, no guess

assert C.belongs("hr@razorpay.com", "razorpay.com")
assert C.belongs("hr@in.razorpay.com", "razorpay.com")
assert C.belongs("hr@razorpay.co.in", "razorpay.com")               # same organisation
assert not C.belongs("someone@gmail.com", "razorpay.com")

# --- domain -------------------------------------------------------------------------------
known = [{"name": "Acme Technologies Pvt Ltd", "domain": "acme.com"}]
assert C.resolve_domain("Acme", known, fake({})) == "acme.com"        # config.yaml wins, no network
clearbit = "https://autocomplete.clearbit.com/v1/companies/suggest"
get = fake({clearbit: Resp(clearbit, data=[{"name": "Zoho Mail", "domain": "zohomail.com"},
                                           {"name": "Zoho", "domain": "zoho.com"}])})
assert C.resolve_domain("Zoho", [], get) == "zoho.com"                # exact name beats first hit
get = fake({clearbit: Resp(clearbit, data=[{"name": "HCLTech", "domain": "hclisd.com"},
                                           {"name": "HCLTech", "domain": "hcltech.com"}])})
assert C.resolve_domain("HCLTech", [], get) == "hcltech.com"          # the domain that spells the name
# Not in Clearbit at all: name.com, if its title names the company (redirects followed).
miss = {clearbit: Resp(clearbit, data=[{"name": "HCLTech", "domain": "hclisd.com"}])}
get = fake({**miss, "https://hcltech.com": Resp("https://www.hcltech.com/", text="<title>HCLTech | Progress</title>")})
assert C.resolve_domain("HCLTech", [], get) == "hcltech.com"
get = fake({**miss, "https://hcltech.com": Resp("https://hcltech.com/", text="<title>Domain for sale</title>")})
assert C.resolve_domain("HCLTech", [], get) == "hclisd.com"           # a parked page isn't trusted
assert C.resolve_domain("Nobody", [], fake({clearbit: requests.ConnectionError()})) == ""

# --- crawling the site ----------------------------------------------------------------------
B = "https://acme.com"
site = {
    B + "/robots.txt": Resp(B + "/robots.txt", text="User-agent: *\nDisallow: /team\n", ctype="text/plain"),
    B: '<a href="/life-at-acme">Life</a> <a href="/pricing">Pricing</a> <a href="https://other.com/careers">x</a>'
       ' <a href="/brochure.pdf">pdf</a>',
    B + "/careers": "Send your CV to <a href='mailto:careers@acme.com'>careers</a>. Ask priya.sharma@acme.com",
    B + "/contact": "support@acme.com · partner@agency.com",
    B + "/life-at-acme": "rahul.mehta@acme.com leads hiring",
    B + "/team": "secret.person@acme.com",                               # robots.txt says no
    B + "/pricing": "billing@acme.com",                                  # not a page we follow
}
calls = []
found, notes = C.Site("acme.com", fake(site, calls)).crawl()
assert set(found) == {"careers@acme.com", "priya.sharma@acme.com", "support@acme.com",
                      "partner@agency.com", "rahul.mehta@acme.com"}, found
assert found["careers@acme.com"] == B + "/careers"
assert B + "/team" not in calls and B + "/pricing" not in calls and "https://other.com/careers" not in calls
assert any("robots.txt disallows /team" in n for n in notes), notes

capped = []
C.Site("acme.com", fake(site, capped), max_pages=3).crawl()
assert len([u for u in capped if not u.endswith("robots.txt")]) == 3

# --- one company, end to end ----------------------------------------------------------------
db = fresh_db()
res = C.find_company(db, {"company": "Acme", "domain": "", "names": ["Anita Rao"]}, {}, known, fake(site))
by = {c["email"]: c for c in res["contacts"]}
assert "partner@agency.com" not in by                                  # other domains dropped
assert res["pattern"] == "{first}.{last}"                              # from priya.sharma + rahul.mehta
assert by["anita.rao@acme.com"]["confidence"] == "pattern"             # backed by two real addresses
assert by["priya.sharma@acme.com"]["name"] == "Priya Sharma"
assert by["careers@acme.com"]["confidence"] == "found"
assert res["contacts"][0]["email"] == "careers@acme.com"               # careers inbox listed first
assert res["contacts"][-1]["confidence"] == "pattern"                  # guesses after real addresses

# cached: a second lookup makes no requests and still builds new guesses
again = []
res2 = C.find_company(db, {"company": "Acme", "domain": "", "names": ["Vikram Shah"]}, {}, known, fake(site, again))
assert res2["cached"] and not again
assert "vikram.shah@acme.com" in {c["email"] for c in res2["contacts"]}
assert "anita.rao@acme.com" not in {c["email"] for c in res2["contacts"]}   # guesses aren't stored
# ...unless asked, or once the cache is stale
C.find_company(db, {"company": "Acme", "domain": "", "names": []}, {}, known, fake(site, again), refresh=True)
assert again
db.execute("UPDATE contact_lookups SET searched_at=?", (time.time() - 40 * 86400,))
stale = []
C.find_company(db, {"company": "Acme", "domain": "", "names": []}, {}, known, fake(site, stale))
assert stale

# No examples of the format: guesses are labelled as guesses.
bare = {B: "nothing here"}
res = C.find_company(fresh_db(), {"company": "Acme", "domain": "", "names": ["Anita Rao"]}, {}, known, fake(bare))
assert {c["email"]: c["confidence"] for c in res["contacts"]} == {"anita.rao@acme.com": "guessed", "anita@acme.com": "guessed"}
assert any("Brave or Hunter" in n for n in res["notes"])

# Unknown company: a clear note, no crash.
res = C.find_company(fresh_db(), {"company": "Zzqx", "domain": "", "names": []}, {}, [], fake({clearbit: Resp(clearbit, data=[])}))
assert res["contacts"] == [] and "couldn't work out" in res["notes"][0]

# --- optional sources ---------------------------------------------------------------------------
brave = "https://api.search.brave.com/res/v1/web/search"
hunter = "https://api.hunter.io/v2/domain-search"
seen_params = {}


def brave_hit(url, params):
    seen_params["brave"] = params
    return Resp(url, data={"web": {"results": [
        {"url": "https://blog.example/post", "title": "Hiring at Acme",
         "description": "Talent Acquisition: reach <strong>neha.k@acme.com</strong>"}]}})


def hunter_hit(url, params):
    seen_params["hunter"] = params
    return Resp(url, data={"data": {"pattern": "{f}{last}", "emails": [
        {"value": "skapoor@acme.com", "first_name": "Sana", "last_name": "Kapoor",
         "position": "Senior Recruiter", "sources": [{"uri": "https://acme.com/news"}]}]}})


res = C.find_company(fresh_db(), {"company": "Acme", "domain": "acme.com", "names": ["Anita Rao"]},
                     {"website": False, "brave_api_key": "b", "hunter_api_key": "h"}, [],
                     fake({brave: brave_hit, hunter: hunter_hit}))
by = {c["email"]: c for c in res["contacts"]}
assert by["neha.k@acme.com"]["source"] == "search" and by["neha.k@acme.com"]["title"] == "Talent Acquisition"
assert by["skapoor@acme.com"]["name"] == "Sana Kapoor" and by["skapoor@acme.com"]["title"] == "Senior Recruiter"
assert res["pattern"] == "{f}{last}" and by["arao@acme.com"]["confidence"] == "pattern"   # Hunter's format
assert seen_params["hunter"]["department"] == "hr"

# --- background job -------------------------------------------------------------------------------
import tempfile
from pathlib import Path
dbp = Path(tempfile.mkdtemp()) / "t.db"
job = C.start(dbp, C.parse_request("Acme\nZzqx"), {}, known, get=fake({**site, clearbit: Resp(clearbit, data=[])}))
for _ in range(100):
    if job["state"] == "done":
        break
    time.sleep(0.05)
assert job["state"] == "done" and job["done"] == 2
assert job["results"][0]["contacts"] and not job["results"][1]["contacts"]
try:
    C.start(dbp, [], {}, [])
    raise AssertionError("empty request accepted")
except ValueError:
    pass

print("contacts ok")
