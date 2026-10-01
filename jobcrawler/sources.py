"""Job board adapters. Every adapter returns a list of normalized dicts."""
from __future__ import annotations

import hashlib
import re
import time
from typing import Any

import requests

UA = {"User-Agent": "jobcrawler/0.1 (personal job tracker)"}
TIMEOUT = 25


def _job_id(company: str, title: str, url: str) -> str:
    return hashlib.sha1(f"{company}|{title}|{url}".encode()).hexdigest()[:16]


def _norm(company, title, url, location="", posted_at=None, description="", source="",
          domain=""):
    return {
        "id": _job_id(company, title, url),
        "company": company,
        "title": (title or "").strip(),
        "url": url,
        "location": (location or "").strip(),
        "posted_at": posted_at,          # epoch seconds, or None if the board hides it
        "description": (description or "")[:6000],
        "source": source,
        "domain": domain,
    }


def _get(url: str) -> Any:
    r = requests.get(url, headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def _epoch(value) -> float | None:
    """Boards return ms ints, ISO strings, or nothing. Normalize to epoch seconds."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return value / 1000 if value > 1e11 else float(value)
    try:
        from datetime import datetime
        s = str(value).replace("Z", "+00:00")
        return datetime.fromisoformat(s).timestamp()
    except Exception:
        return None


# --------------------------------------------------------------------------
# Per-company boards
# --------------------------------------------------------------------------

def greenhouse(name: str, slug: str) -> list[dict]:
    data = _get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")
    out = []
    for j in data.get("jobs", []):
        loc = (j.get("location") or {}).get("name", "")
        out.append(_norm(name, j.get("title"), j.get("absolute_url"), loc,
                         _epoch(j.get("updated_at") or j.get("first_published")),
                         j.get("content", ""), "greenhouse"))
    return out


def lever(name: str, slug: str) -> list[dict]:
    data = _get(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    out = []
    for j in data:
        cats = j.get("categories") or {}
        out.append(_norm(name, j.get("text"), j.get("hostedUrl"),
                         cats.get("location", ""), _epoch(j.get("createdAt")),
                         j.get("descriptionPlain", ""), "lever"))
    return out


def ashby(name: str, slug: str) -> list[dict]:
    data = _get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=false")
    out = []
    for j in data.get("jobs", []):
        out.append(_norm(name, j.get("title"), j.get("jobUrl"), j.get("location", ""),
                         _epoch(j.get("publishedAt")), j.get("descriptionPlain", ""), "ashby"))
    return out


def workable(name: str, slug: str) -> list[dict]:
    data = _get(f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true")
    out = []
    for j in data.get("jobs", []):
        out.append(_norm(name, j.get("title"), j.get("url" ) or j.get("application_url"),
                         j.get("location", ""), _epoch(j.get("published_on")),
                         j.get("description", ""), "workable"))
    return out


BOARDS = {"greenhouse": greenhouse, "lever": lever, "ashby": ashby, "workable": workable}


def fetch_company(entry: dict) -> tuple[list[dict], str | None]:
    """Returns (jobs, error). Never raises - one dead board must not kill the run."""
    board = entry.get("board", "greenhouse").lower()
    fn = BOARDS.get(board)
    if not fn:
        return [], f"unknown board '{board}'"
    try:
        extra = {"search": entry["search"]} if entry.get("search") else {}
        jobs = fn(entry["name"], entry["slug"], **extra)
        for j in jobs:
            j["domain"] = entry.get("domain", "")
        return jobs, None
    except Exception as e:  # noqa: BLE001
        return [], f"{type(e).__name__}: {e}"


# --------------------------------------------------------------------------
# Aggregators (keyless, for resume-driven discovery)
# --------------------------------------------------------------------------

def remotive(query: str, limit: int = 40) -> list[dict]:
    data = _get(f"https://remotive.com/api/remote-jobs?search={requests.utils.quote(query)}&limit={limit}")
    return [
        _norm(j.get("company_name", "?"), j.get("title"), j.get("url"),
              j.get("candidate_required_location", "Remote"),
              _epoch(j.get("publication_date")), j.get("description", ""), "remotive")
        for j in data.get("jobs", [])[:limit]
    ]


def arbeitnow(query: str, limit: int = 40) -> list[dict]:
    data = _get("https://www.arbeitnow.com/api/job-board-api")
    q = query.lower()
    out = []
    for j in data.get("data", []):
        hay = f"{j.get('title','')} {' '.join(j.get('tags') or [])}".lower()
        if q in hay:
            out.append(_norm(j.get("company_name", "?"), j.get("title"), j.get("url"),
                             j.get("location", ""), _epoch(j.get("created_at")),
                             j.get("description", ""), "arbeitnow"))
        if len(out) >= limit:
            break
    return out


def discover(queries: list[str], max_per_query: int = 40) -> tuple[list[dict], list[str]]:
    jobs, errors = [], []
    for q in queries:
        for fn in (remotive, arbeitnow):
            try:
                jobs.extend(fn(q, max_per_query))
            except Exception as e:  # noqa: BLE001
                errors.append(f"{fn.__name__}({q}): {type(e).__name__}: {e}")
            time.sleep(0.6)   # be polite to free endpoints
    return jobs, errors

# --------------------------------------------------------------------------
# Enterprise boards. Large companies rarely use Greenhouse/Lever; most sit on
# Workday or Oracle Recruiting Cloud, each with a public JSON endpoint.
# --------------------------------------------------------------------------

def _post(url: str, body: dict) -> Any:
    r = requests.post(url, headers={**UA, "Content-Type": "application/json",
                                    "Accept": "application/json"},
                      json=body, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def _workday_posted(text: str) -> float | None:
    """Workday gives 'Posted Today', 'Posted Yesterday', 'Posted 3 Days Ago',
    'Posted 30+ Days Ago' - turn that into an approximate timestamp."""
    t = (text or "").lower()
    if "today" in t:
        days = 0
    elif "yesterday" in t:
        days = 1
    else:
        m = re.search(r"(\d+)\+?\s*days?", t)
        if not m:
            return None
        days = int(m.group(1))
    return time.time() - days * 86400


def workday(name: str, slug: str, search: str = "") -> list[dict]:
    """slug is 'tenant/wdN/site', e.g. 'adobe/wd5/external_experienced'.
    search (e.g. 'India') narrows a huge global board to the postings we want."""
    tenant, wd, site = slug.split("/")
    base = f"https://{tenant}.{wd}.myworkdayjobs.com"
    api = f"{base}/wday/cxs/{tenant}/{site}/jobs"
    out: list[dict] = []
    # Workday pages 20 at a time and caps hard; a few pages is plenty per run.
    for offset in range(0, 200, 20):
        data = _post(api, {"appliedFacets": {}, "limit": 20,
                           "offset": offset, "searchText": search})
        postings = data.get("jobPostings") or []
        if not postings:
            break
        for j in postings:
            path = j.get("externalPath") or ""
            out.append(_norm(
                name, j.get("title"), f"{base}/{site}{path}",
                # A board searched for 'India' sometimes leaves the location blank.
                j.get("locationsText") or search, _workday_posted(j.get("postedOn", "")),
                j.get("bulletFields") and " ".join(j["bulletFields"]) or "", "workday"))
        if len(postings) < 20:
            break
    return out


def oracle_cloud(name: str, slug: str, search: str = "") -> list[dict]:
    """slug is 'host/siteNumber', e.g. 'eeho.fa.us2.oraclecloud.com/CX_1'."""
    host, site = slug.split("/", 1)
    out: list[dict] = []
    # requisitionList is only returned when explicitly expanded.
    for offset in (0, 200, 400):
        url = (f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
               f"?onlyData=true&expand=requisitionList.secondaryLocations"
               f"&finder=findReqs;siteNumber={site},limit=200,offset={offset}"
               f",sortBy=POSTING_DATES_DESC" + (f",keyword=%22{search}%22" if search else ""))
        items = (_get(url).get("items") or [{}])[0]
        reqs = items.get("requisitionList") or []
        if not reqs:
            break
        for j in reqs:
            rid = j.get("Id") or ""
            out.append(_norm(name, j.get("Title"),
                             f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{rid}",
                             j.get("PrimaryLocation") or "", _epoch(j.get("PostedDate")),
                             j.get("ShortDescriptionStr") or "", "oracle"))
        if len(reqs) < 200:
            break
    return out


def atlassian_board(name: str, slug: str) -> list[dict]:
    """Atlassian publishes its own JSON feed rather than using a hosted board."""
    data = _get("https://www.atlassian.com/endpoint/careers/listings")
    out = []
    for j in data:
        portal = j.get("portalJobPost") or {}
        locs = j.get("locations") or []
        out.append(_norm(name, j.get("title"), portal.get("portalUrl"),
                         "; ".join(locs[:2]), _epoch(portal.get("updatedDate")),
                         re.sub(r"<[^>]+>", " ", j.get("overview") or ""), "atlassian"))
    return out


BOARDS.update({"workday": workday, "oracle": oracle_cloud, "atlassian": atlassian_board})


# --------------------------------------------------------------------------
# Big-company careers sites with their own (public, unauthenticated) APIs.
# Each fetches India postings, newest first; a few pages covers a day easily.
# --------------------------------------------------------------------------

BROWSER = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/126 Safari/537.36",
           "Accept": "application/json, text/html"}


def smartrecruiters(name: str, slug: str, search: str = "") -> list[dict]:
    """slug is the SmartRecruiters company id, e.g. 'Freshworks'. India only."""
    out = []
    for offset in (0, 100, 200):
        r = requests.get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings",
                         params={"country": "in", "limit": 100, "offset": offset},
                         headers=UA, timeout=TIMEOUT)
        r.raise_for_status()
        content = r.json().get("content") or []
        for j in content:
            loc = j.get("location") or {}
            where = ", ".join(x for x in (loc.get("city"), "India") if x)
            if loc.get("remote"):
                where = f"Remote, {where}"
            out.append(_norm(name, j.get("name"),
                             f"https://jobs.smartrecruiters.com/{slug}/{j.get('id')}",
                             where, _epoch(j.get("releasedDate")), "", "smartrecruiters"))
        if len(content) < 100:
            break
    return out


def amazon(name: str, slug: str = "", search: str = "") -> list[dict]:
    from datetime import datetime
    out = []
    for offset in (0, 100, 200):
        r = requests.get("https://www.amazon.jobs/en/search.json",
                         params={"normalized_country_code[]": "IND", "sort": "recent",
                                 "result_limit": 100, "offset": offset},
                         headers=BROWSER, timeout=TIMEOUT)
        r.raise_for_status()
        jobs = r.json().get("jobs") or []
        for j in jobs:
            try:
                posted = datetime.strptime(" ".join(j["posted_date"].split()), "%B %d, %Y").timestamp()
            except Exception:  # noqa: BLE001
                posted = None
            desc = "\n".join(j.get(k) or "" for k in
                             ("description_short", "basic_qualifications", "preferred_qualifications"))
            out.append(_norm(name, j.get("title"), "https://www.amazon.jobs" + (j.get("job_path") or ""),
                             re.sub(r"\bIND$", "India", j.get("normalized_location") or j.get("location") or ""),
                             posted,
                             desc, "amazon"))
        if len(jobs) < 100:
            break
    return out


def microsoft(name: str, slug: str = "", search: str = "") -> list[dict]:
    out = []
    for start in range(0, 60, 10):
        r = requests.get("https://apply.careers.microsoft.com/api/pcsx/search",
                         params={"domain": "microsoft.com", "query": "", "location": "India",
                                 "start": start, "sort_by": "timestamp"},
                         headers=BROWSER, timeout=TIMEOUT)
        # Microsoft throttles bursts: wait and retry, and if it is still
        # throttling part-way through, keep the newest pages already fetched.
        for wait in (5, 15):
            if r.status_code != 429:
                break
            time.sleep(wait)
            r = requests.get(r.url, headers=BROWSER, timeout=TIMEOUT)
        if r.status_code == 429 and out:
            break
        r.raise_for_status()
        time.sleep(1)
        jobs = (r.json().get("data") or {}).get("positions") or []
        for j in jobs:
            where = "; ".join(j.get("locations") or [])
            mode = j.get("workLocationOption") or ""
            out.append(_norm(name, j.get("name"),
                             "https://apply.careers.microsoft.com" + (j.get("positionUrl") or ""),
                             f"{where} ({mode})" if mode else where,
                             _epoch(j.get("postedTs")), j.get("department") or "", "microsoft"))
        if len(jobs) < 10:
            break
    return out


def ibm(name: str, slug: str = "", search: str = "") -> list[dict]:
    body = {"appId": "careers", "scopes": ["careers2"], "query": {"bool": {"must": []}},
            "post_filter": {"term": {"field_keyword_05": "India"}}, "size": 100,
            "sort": [{"dcdate": "desc"}],
            "_source": ["title", "url", "description", "dcdate", "field_keyword_17",
                        "field_keyword_19"]}
    r = requests.post("https://www-api.ibm.com/search/api/v2", json=body,
                      headers={**BROWSER, "Content-Type": "application/json"}, timeout=TIMEOUT)
    r.raise_for_status()
    out = []
    for h in r.json()["hits"]["hits"]:
        j = h["_source"]
        where = j.get("field_keyword_19") or "India"
        if "india" not in where.lower():
            where += ", India"
        if j.get("field_keyword_17"):
            where += f" ({j['field_keyword_17']})"
        out.append(_norm(name, j.get("title"), j.get("url"), where, _epoch(j.get("dcdate")),
                         j.get("description") or "", "ibm"))
    return out


def google(name: str, slug: str = "", search: str = "") -> list[dict]:
    """No API; the results page embeds its data in an AF_initDataCallback blob."""
    import json
    out = []
    for page in (1, 2, 3, 4, 5):
        r = requests.get("https://www.google.com/about/careers/applications/jobs/results/",
                         params={"location": "India", "sort_by": "date", "page": page},
                         headers=BROWSER, timeout=TIMEOUT)
        r.raise_for_status()
        m = re.search(r"AF_initDataCallback\(\{key: 'ds:1'.*?data:(\[.*?\]), sideChannel", r.text, re.S)
        jobs = (json.loads(m.group(1))[0] or []) if m else []
        for j in jobs:
            text = lambda i: (j[i][1] if len(j) > i and isinstance(j[i], list) and len(j[i]) > 1 else "") or ""
            where = "; ".join(x[0] for x in (j[9] or []))
            posted = j[13][0] if len(j) > 13 and j[13] else None
            slugged = re.sub(r"[^a-z0-9]+", "-", (j[1] or "").lower()).strip("-")
            out.append(_norm(name, j[1],
                             f"https://www.google.com/about/careers/applications/jobs/results/{j[0]}-{slugged}",
                             where, posted, re.sub(r"<[^>]+>", " ", text(4) + " " + text(10)), "google"))
        if len(jobs) < 20:
            break
    return out


def apple(name: str, slug: str = "", search: str = "") -> list[dict]:
    """No API; the search page embeds its results as hydration JSON."""
    import json
    out = []
    for page in (1, 2, 3):
        r = requests.get("https://jobs.apple.com/en-in/search",
                         params={"location": "india-INDC", "sort": "newest", "page": page},
                         headers=BROWSER, timeout=TIMEOUT)
        r.raise_for_status()
        m = re.search(r'window\.__staticRouterHydrationData = JSON\.parse\("(.*?)"\);', r.text, re.S)
        if not m:
            break
        data = json.loads(json.loads('"' + m.group(1) + '"'))
        jobs = data["loaderData"]["search"].get("searchResults") or []
        for j in jobs:
            where = "; ".join(filter(None, (", ".join(filter(None, (l.get("city"), l.get("countryName"))))
                                            for l in j.get("locations") or [])))
            out.append(_norm(name, j.get("postingTitle"),
                             f"https://jobs.apple.com/en-in/details/{j.get('positionId')}/"
                             f"{j.get('transformedPostingTitle', '')}",
                             where, _epoch(j.get("postDateInGMT")), j.get("jobSummary") or "", "apple"))
        if len(jobs) < 20:
            break
    return out


def teamtailor(name: str, slug: str, search: str = "") -> list[dict]:
    """slug is the careers host, e.g. 'careers.lyzr.ai'; Teamtailor publishes RSS."""
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime
    r = requests.get(f"https://{slug}/jobs.rss", headers=BROWSER, timeout=TIMEOUT)
    r.raise_for_status()
    ns = {"tt": "https://teamtailor.com/locations"}
    out = []
    for item in ET.fromstring(r.content).iter("item"):
        get = lambda tag: (item.findtext(tag) or "").strip()
        places = [", ".join(filter(None, (loc.findtext("tt:city", "", ns), loc.findtext("tt:country", "", ns))))
                  for loc in item.iter("{https://teamtailor.com/locations}location")]
        remote = get("remoteStatus") or item.findtext("tt:remoteStatus", "", ns)
        where = "; ".join(filter(None, places))
        if remote and remote != "none":
            where = f"{where} ({remote})" if where else remote
        try:
            posted = parsedate_to_datetime(get("pubDate")).timestamp()
        except Exception:  # noqa: BLE001
            posted = None
        out.append(_norm(name, get("title"), get("link"), where, posted,
                         re.sub(r"<[^>]+>", " ", get("description")), "teamtailor"))
    return out


BOARDS.update({"teamtailor": teamtailor, "smartrecruiters": smartrecruiters, "amazon": amazon, "microsoft": microsoft,
               "ibm": ibm, "google": google, "apple": apple})
