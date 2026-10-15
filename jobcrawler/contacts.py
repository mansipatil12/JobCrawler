"""Contact finder: given company names, find email addresses worth a cold
email - careers inboxes and individual recruiters.

Sources, cheapest and most trustworthy first:
  1. the company's own website - careers/contact/about pages, `mailto:` links
     and addresses written out in the text (robots.txt is honoured)
  2. web search snippets mentioning "@domain" (Brave Search API, optional key)
  3. Hunter.io domain search (optional key) - named people plus the company's
     address format
  4. the address format, applied to recruiter names you supply (e.g. copied
     from LinkedIn) - labelled `pattern` when backed by evidence, `guessed`
     otherwise, so a likely bounce is never mistaken for a found address

Nothing here sends mail and nothing probes mailboxes over SMTP: that is
unreliable (catch-all Google Workspace domains, blocked port 25) and gets an
IP flagged. Results are cached per company for `cache_days`.
"""
from __future__ import annotations

import html
import re
import sqlite3
import threading
import time
import unicodedata
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests

SCHEMA = """
CREATE TABLE IF NOT EXISTS contacts (
    domain     TEXT NOT NULL,
    email      TEXT NOT NULL,
    company    TEXT,
    name       TEXT, title TEXT,
    kind       TEXT NOT NULL,      -- recruiting | general | other | person
    confidence TEXT NOT NULL,      -- found | pattern | guessed
    source     TEXT NOT NULL,      -- website | search | hunter
    source_url TEXT,
    found_at   REAL NOT NULL,
    PRIMARY KEY (domain, email)
);
CREATE TABLE IF NOT EXISTS contact_lookups (
    company_key TEXT PRIMARY KEY,
    company     TEXT NOT NULL,
    domain      TEXT,
    pattern     TEXT,              -- e.g. {first}.{last}
    pattern_n   INTEGER,           -- addresses backing the pattern (99 = Hunter's)
    sources     TEXT,
    notes       TEXT,
    searched_at REAL NOT NULL
);
"""

UA = {"User-Agent": "Mozilla/5.0 (compatible; jobcrawler/0.1; personal job search)"}
TIMEOUT = 12
WORKERS = 6
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# "priya [at] acme [dot] com", "jobs(at)acme.com"
OBFUSCATED_RE = re.compile(
    r"([A-Za-z0-9._%+-]+)\s*[\[\(\{<]\s*at\s*[\]\)\}>]\s*([A-Za-z0-9-]+(?:\s*(?:[\[\(\{<]\s*dot\s*[\]\)\}>]|\.)\s*[A-Za-z0-9-]+)+)",
    re.I)
DOMAIN_RE = re.compile(r"(?:https?://)?(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}/?", re.I)
HREF_RE = re.compile(r"""href\s*=\s*["']([^"'#]+)""", re.I)
NOT_TLD = {"png", "jpg", "jpeg", "gif", "svg", "webp", "css", "js", "ico", "pdf", "woff", "woff2"}

# Pages worth opening, tried directly and followed when linked from the homepage.
SEED_PATHS = ["/careers", "/jobs", "/contact", "/contact-us", "/about", "/about-us", "/team", "/press"]
LINK_HINT = re.compile(r"career|job|join|hiring|recruit|talent|people|contact|about|team|press|media|life-at", re.I)

RECRUITING = re.compile(r"^(careers?|jobs?|hr|hrd|recruit\w*|talent\w*|hiring|people|joinus|join|ta|"
                        r"campus\w*|internships?|resumes?|cv|humanresources|work\w*)$", re.I)
GENERAL = re.compile(r"^(hello|hi|info|contact\w*|enquir\w*|inquir\w*|team|office|admin|connect)$", re.I)
# Inboxes no recruiter reads. Kept, but listed last and unticked.
OTHER = re.compile(r"^(support|help|sales|press|media|pr|privacy|legal|abuse|security|dpo|grievance\w*|"
                   r"compliance|billing|accounts?|finance|invest\w*|ir|partners?|marketing|noreply|"
                   r"no-reply|donotreply|webmaster|postmaster|feedback|care|customer\w*|nodal\w*)$", re.I)
# Most specific first: a snippet saying "Hiring at X ... Talent Acquisition" is the latter.
# Words inside an address that give away a function, not a person:
# helpdesk.recruitment is a hiring inbox, data.privacy and saskenbgv are not.
RECRUITING_WORD = re.compile(r"career|recruit|talent|hiring|jobs|campus|fresher|resume")
OTHER_WORD = re.compile(r"privacy|ombuds|support|bgv|verification|accom+odat|investor|legal|complian|security|"
                        r"grievance|billing|invoic|payable|vendor|procure|sales|marketing|media|press|partner|"
                        r"enterprise|shared|services|noreply|abuse|alliance|esg|csr|tender")
GENERAL_WORD = re.compile(r"^(info|contact|hello|enquir|inquir|office|admin|corporate|build|team)|"
                          r"info|contact|office|desk|global|india|apac|emea")
# Placeholder addresses written into forms and examples.
PLACEHOLDER = re.compile(r"^(example|test|sample|name|email|your\w*|user(name)?|abc|xyz|john\.?doe|firstname\.?lastname)$")
TITLES = [re.compile(p, re.I) for p in (r"talent acquisition", r"recruit\w*", r"human resources",
                                         r"people (?:partner|operations)", r"\bHR\b", r"hiring")]

PATTERNS = ["{first}.{last}", "{first}_{last}", "{first}-{last}", "{first}{last}", "{f}{last}",
            "{f}.{last}", "{first}{l}", "{last}.{first}", "{first}"]
FALLBACK_GUESSES = ["{first}.{last}", "{first}"]   # most common at Indian companies


def init(db: sqlite3.Connection) -> None:
    db.executescript(SCHEMA)
    db.commit()


# --- parsing the request -----------------------------------------------------------
def parse_request(text: str) -> list[dict]:
    """One company per line: `Company`, optionally a domain, optionally names
    after a colon to build addresses for:
        Razorpay
        Zoho zoho.com
        Freshworks: Priya Sharma, Rahul Mehta
    A single line of commas with no colon is a list of companies."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if len(lines) == 1 and not re.search(r":(?!//)", lines[0]):
        lines = [p.strip() for p in lines[0].split(",") if p.strip()]
    out, seen = [], set()
    for line in lines:
        head, _, tail = re.sub(r"://", "\0", line).partition(":")
        head = head.replace("\0", "://")
        names = [n.strip() for n in re.split(r"[,;]", tail) if n.strip()]
        words, domain = head.split(), ""
        if words and DOMAIN_RE.fullmatch(words[-1]):
            domain = re.sub(r"^(https?://)?(www\.)?", "", words.pop().lower()).rstrip("/")
        head = " ".join(words) or domain.split(".")[0].capitalize()
        name = head.strip().strip(",")
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        out.append({"company": name, "domain": domain, "names": names})
    return out


def _key(company: str) -> str:
    k = re.sub(r"[^a-z0-9 ]", "", company.lower())
    k = re.sub(r"\b(private|pvt|limited|ltd|inc|llc|technologies|technology|india|software)\b", "", k)
    return re.sub(r"\s+", " ", k).strip() or company.lower()


# --- domain -----------------------------------------------------------------------------
def resolve_domain(company: str, known: list[dict], get=requests.get) -> str:
    """config.yaml first (those domains were checked by hand), then Clearbit's
    free autocomplete."""
    k = _key(company)
    for e in known:
        if e.get("domain") and _key(e.get("name", "")) == k:
            return e["domain"].lower()
    try:
        r = get("https://autocomplete.clearbit.com/v1/companies/suggest",
                params={"query": company}, headers=UA, timeout=TIMEOUT)
        hits = r.json() if r.status_code == 200 else []
    except (requests.RequestException, ValueError):
        hits = []
    # A domain spelling the name (hcltech.com for HCLTech) beats a same-named
    # subsidiary (hclisd.com) or parent (zohocorp.com).
    spelled = [h for h in hits if _org(h.get("domain", "")) == k.replace(" ", "")]
    if spelled:
        return spelled[0]["domain"].lower()
    # Clearbit doesn't know every company (zoho.com, hcltech.com): try the
    # name as a .com, trusted only if that site's title names the company.
    guess = _site_named(company, k.replace(" ", "") + ".com", get)
    if guess:
        return guess
    exact = [h for h in hits if _key(h.get("name", "")) == k]
    pick = (exact or hits or [None])[0]
    return (pick or {}).get("domain", "").lower()


def _site_named(company: str, domain: str, get) -> str:
    try:
        r = get(f"https://{domain}", headers=UA, timeout=TIMEOUT, allow_redirects=True)
    except requests.RequestException:
        return ""
    title = re.search(r"<title[^>]*>(.*?)</title>", r.text or "", re.I | re.S) if r.status_code == 200 else None
    words = _key(company).split()
    if not title or not words or not all(w in _key(html.unescape(title.group(1))).replace(" ", "")
                                         for w in words):
        return ""
    host = urlparse(r.url or f"https://{domain}").netloc.lower().split(":")[0]
    return host.removeprefix("www.")


def _org(domain: str) -> str:
    """The label that names the organisation: razorpay.com, razorpay.co.in -> razorpay."""
    parts = domain.lower().removeprefix("www.").split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "ac", "gov") and len(parts[-1]) == 2:
        return parts[-3]
    return parts[-2] if len(parts) >= 2 else parts[0]


def belongs(email: str, domain: str) -> bool:
    d = email.rsplit("@", 1)[-1].lower()
    return d == domain or d.endswith("." + domain) or _org(d) == _org(domain)


def kind_of(email: str) -> str:
    local = email.split("@")[0].lower()
    base = re.split(r"[._+-]", local)[0]
    for k, rx in (("recruiting", RECRUITING), ("general", GENERAL), ("other", OTHER)):
        if rx.match(local) or rx.match(base):
            return k
    if RECRUITING_WORD.search(local):
        return "recruiting"
    if OTHER_WORD.search(local):
        return "other"
    if GENERAL_WORD.search(local):
        return "general"
    return "person" if re.fullmatch(r"[a-z]+[._-][a-z]+|[a-z]{2,}", local) and _looks_personal(local) else "general"


def _looks_personal(local: str) -> bool:
    """priya.sharma, rmehta, priya - not accommodations, india-office, info2."""
    if re.search(r"[._-]", local):
        return True
    return len(local) <= 12 and not re.search(r"(tion|ment|ship|ness|ance|ence|ing|ops|desk|office|team)s?$", local)


# --- extracting addresses ------------------------------------------------------------------
def extract_emails(page: str) -> set[str]:
    text = html.unescape(page)
    text = re.sub(r"\\u00([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), text)
    text = re.sub(r"%40", "@", text)
    found = set(EMAIL_RE.findall(text))
    for user, dom in OBFUSCATED_RE.findall(text):
        dom = re.sub(r"\s*[\[\(\{<]\s*dot\s*[\]\)\}>]\s*|\s*\.\s*", ".", dom, flags=re.I)
        found.add(f"{user}@{dom}")
    out = set()
    for e in found:
        e = e.strip(".").lower()
        local, _, dom = e.partition("@")
        # Junk glued on front: "05%7c02%7cjane.doe" (Outlook safe-links), "__info".
        local = re.split(r"%[0-9a-f]{2}", local)[-1].lstrip("._-+")
        e = f"{local}@{dom}"
        if not local or PLACEHOLDER.match(local):
            continue
        if dom.rsplit(".", 1)[-1] in NOT_TLD or re.search(r"@\d+x\b|^\d+x@", e) or len(local) > 40:
            continue
        out.add(e)
    return out


def name_from_local(email: str) -> tuple[str, str] | None:
    """priya.sharma@ -> (priya, sharma). Only separated parts count: firstlast
    is ambiguous."""
    parts = re.split(r"[._-]", email.split("@")[0].lower())
    if len(parts) == 2 and all(p.isalpha() and len(p) > 1 for p in parts) and kind_of(email) == "person" \
            and not any(OTHER.match(p) or GENERAL.match(p) or RECRUITING.match(p) or p in ("india", "global", "in") for p in parts):
        return parts[0], parts[1]
    return None


# --- the company's website ----------------------------------------------------------------
class Site:
    def __init__(self, domain: str, get=requests.get, max_pages: int = 15):
        self.domain, self.get, self.max_pages = domain, get, max_pages
        self.robots: dict[str, RobotFileParser | None] = {}

    def allowed(self, url: str) -> bool:
        host = urlparse(url).netloc
        if host not in self.robots:
            rp = None
            try:
                r = self.get(f"https://{host}/robots.txt", headers=UA, timeout=TIMEOUT)
                if r.status_code == 200:
                    rp = RobotFileParser()
                    rp.parse(r.text.splitlines())
            except requests.RequestException:
                pass
            self.robots[host] = rp
        rp = self.robots[host]
        return rp is None or rp.can_fetch(UA["User-Agent"], url)

    def _same_site(self, url: str) -> bool:
        host = urlparse(url).netloc.lower().split(":")[0]
        return host == self.domain or host.endswith("." + self.domain)

    def _fetch(self, url: str):
        if not self.allowed(url):
            return url, None, f"robots.txt disallows {urlparse(url).path or '/'}"
        try:
            r = self.get(url, headers=UA, timeout=TIMEOUT, allow_redirects=True)
        except requests.RequestException as e:
            return url, None, f"couldn't reach {urlparse(url).netloc}: {type(e).__name__}"
        if r.status_code != 200 or "html" not in r.headers.get("content-type", "html"):
            return url, None, ""
        return url, r, ""

    def crawl(self) -> tuple[dict[str, str], list[str]]:
        """Returns ({email: first page it was seen on}, notes). Fetches in two
        parallel rounds: the usual pages, then promising links found on them."""
        base = f"https://{self.domain}"
        self.allowed(base + "/")                    # robots.txt once, before the threads
        wave = [base] + [base + p for p in SEED_PATHS] + [f"https://careers.{self.domain}"]
        seen, found, notes, fetched = set(wave), {}, [], 0
        with ThreadPoolExecutor(WORKERS) as pool:
            while wave and fetched < self.max_pages:
                wave = wave[:self.max_pages - fetched]
                fetched += len(wave)
                nxt = []
                for url, r, note in pool.map(self._fetch, wave):
                    if note and (url == base or note.startswith("robots")):
                        notes.append(note)
                    if r is None:
                        continue
                    body, page = r.text[:2_000_000], r.url or url
                    for e in extract_emails(body):
                        found.setdefault(e, page)
                    for href in HREF_RE.findall(body):
                        link = urljoin(page, href).split("#")[0].split("?")[0].rstrip("/")
                        if link.startswith("http") and link not in seen and self._same_site(link) \
                                and LINK_HINT.search(urlparse(link).path) \
                                and not re.search(r"\.(pdf|png|jpe?g|svg|zip|mp4)$", link, re.I):
                            seen.add(link)
                            nxt.append(link)
                wave = nxt
        return found, notes


# --- optional APIs -------------------------------------------------------------------------
def brave_search(domain: str, key: str, get=requests.get) -> list[dict]:
    rows = []
    for q in (f'"@{domain}" (recruiter OR "talent acquisition" OR HR OR hiring)',
              f'"@{domain}" careers OR jobs'):
        try:
            r = get("https://api.search.brave.com/res/v1/web/search",
                    params={"q": q, "count": 20},
                    headers={"Accept": "application/json", "X-Subscription-Token": key}, timeout=TIMEOUT)
            results = r.json().get("web", {}).get("results", []) if r.status_code == 200 else []
        except (requests.RequestException, ValueError):
            continue
        for res in results:
            text = " ".join([res.get("title", ""), res.get("description", "")]
                            + list(res.get("extra_snippets") or []))
            text = re.sub(r"</?strong>", "", text)
            title = next((m for rx in TITLES if (m := rx.search(text))), None)
            for e in extract_emails(text):
                rows.append({"email": e, "source_url": res.get("url", ""),
                             "title": title.group(0) if title else ""})
    return rows


def hunter_search(domain: str, key: str, get=requests.get) -> tuple[list[dict], str]:
    """Named people (HR department first) and the company's address format."""
    try:
        r = get("https://api.hunter.io/v2/domain-search",
                params={"domain": domain, "api_key": key, "department": "hr", "limit": 10},
                headers=UA, timeout=TIMEOUT)
        d = (r.json().get("data") or {}) if r.status_code == 200 else {}
    except (requests.RequestException, ValueError):
        return [], ""
    rows = []
    for e in d.get("emails") or []:
        name = " ".join(x for x in (e.get("first_name"), e.get("last_name")) if x)
        src = (e.get("sources") or [{}])[0].get("uri", "")
        rows.append({"email": (e.get("value") or "").lower(), "name": name,
                     "title": e.get("position") or e.get("department") or "", "source_url": src,
                     "first": (e.get("first_name") or "").lower(), "last": (e.get("last_name") or "").lower()})
    return [r for r in rows if r["email"]], d.get("pattern") or ""


# --- address patterns ----------------------------------------------------------------------
def _ascii(s: str) -> str:
    return re.sub(r"[^a-z]", "", unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower())


def apply_pattern(pattern: str, first: str, last: str) -> str:
    f, l = _ascii(first), _ascii(last)
    if not f or ("{last}" in pattern or "{l}" in pattern) and not l:
        return ""
    return (pattern.replace("{first}", f).replace("{last}", l)
            .replace("{f}", f[:1]).replace("{l}", l[:1]))


def infer_pattern(people: list[tuple[str, str, str]]) -> tuple[str, int]:
    """people: (email, first, last). Returns the format most addresses fit."""
    votes = Counter()
    for email, first, last in people:
        local = email.split("@")[0].lower()
        for p in PATTERNS:
            if apply_pattern(p, first, last) == local:
                votes[p] += 1
                break
    if not votes:
        return "", 0
    p, n = votes.most_common(1)[0]
    return p, n


def split_name(full: str) -> tuple[str, str]:
    parts = [p for p in re.split(r"\s+", full.strip()) if p and not p.endswith(".")] or [full.strip()]
    return parts[0], (parts[-1] if len(parts) > 1 else "")


def guesses(names: list[str], domain: str, pattern: str, evidence: int) -> list[dict]:
    out = []
    for full in names:
        first, last = split_name(full)
        if pattern:
            pats, conf = [pattern], ("pattern" if evidence >= 2 else "guessed")
        else:
            pats, conf = FALLBACK_GUESSES, "guessed"
        for p in pats:
            local = apply_pattern(p, first, last)
            if local:
                out.append({"email": f"{local}@{domain}", "name": full.strip(), "title": "",
                            "kind": "person", "confidence": conf, "source": "pattern",
                            "source_url": "", "note": f"format {p}" + (f", seen {evidence}x" if evidence and evidence < 99 else
                                                                         " (from Hunter)" if evidence >= 99 else " - no examples found")})
    return out


# --- one company ---------------------------------------------------------------------------
ORDER = {"recruiting": 0, "person": 1, "general": 2, "other": 3}
CONF_ORDER = {"found": 0, "pattern": 1, "guessed": 2}


def find_company(db, req: dict, opts: dict, known: list[dict], get=requests.get,
                 refresh: bool = False) -> dict:
    company, names = req["company"], req.get("names") or []
    key = _key(company)
    cache_days = float(opts.get("cache_days", 30))
    row = db.execute("SELECT * FROM contact_lookups WHERE company_key=?", (key,)).fetchone()
    fresh = row and time.time() - row["searched_at"] < cache_days * 86400 \
        and (not req.get("domain") or req["domain"] == row["domain"])
    notes: list[str] = []
    if fresh and not refresh:
        domain, pattern, evidence = row["domain"], row["pattern"] or "", row["pattern_n"] or 0
        notes = [n for n in (row["notes"] or "").split("\n") if n]
        cached = True
    else:
        cached = False
        domain = req.get("domain") or resolve_domain(company, known, get)
        if not domain:
            return {"company": company, "domain": "", "contacts": [], "cached": False,
                    "notes": ["couldn't work out the company's website - add it after the name, e.g. "
                              f"\"{company} {key.replace(' ', '')}.com\""]}
        found: dict[str, dict] = {}

        def keep(email, source, url="", name="", title="", first="", last=""):
            if not belongs(email, domain) or email in found:
                return
            if not name and (nm := name_from_local(email)):
                name = " ".join(x.capitalize() for x in nm)
            found[email] = {"email": email, "name": name, "title": title, "kind": kind_of(email),
                            "source": source, "source_url": url, "first": first, "last": last}

        used = []
        if opts.get("website", True):
            used.append("website")
            site_found, site_notes = Site(domain, get, int(opts.get("max_pages", 15))).crawl()
            notes += site_notes
            for e, url in site_found.items():
                keep(e, "website", url)
        if opts.get("brave_api_key"):
            used.append("search")
            for r in brave_search(domain, opts["brave_api_key"], get):
                keep(r["email"], "search", r["source_url"], title=r["title"])
        hunter_pattern = ""
        if opts.get("hunter_api_key"):
            used.append("hunter")
            rows, hunter_pattern = hunter_search(domain, opts["hunter_api_key"], get)
            for r in rows:
                keep(r["email"], "hunter", r["source_url"], r["name"], r["title"], r["first"], r["last"])

        people = []
        for c in found.values():
            first, last = c["first"], c["last"]
            if not first and (nm := name_from_local(c["email"])):
                first, last = nm
            if first:
                people.append((c["email"], first, last))
        pattern, evidence = infer_pattern(people)
        if hunter_pattern:
            pattern, evidence = hunter_pattern, 99
        if not found:
            notes.append("no addresses published on the site" + ("" if used != ["website"] else
                         " - add a Brave or Hunter key under contacts: in config.yaml to search further"))

        now = time.time()
        db.execute("DELETE FROM contacts WHERE domain=?", (domain,))
        db.executemany(
            "INSERT OR REPLACE INTO contacts (domain,email,company,name,title,kind,confidence,source,source_url,found_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            [(domain, c["email"], company, c["name"], c["title"], c["kind"], "found", c["source"],
              c["source_url"], now) for c in found.values()])
        db.execute("INSERT OR REPLACE INTO contact_lookups VALUES (?,?,?,?,?,?,?,?)",
                   (key, company, domain, pattern, evidence, ",".join(used), "\n".join(notes), now))
        db.commit()

    contacts = [dict(r) for r in db.execute(
        "SELECT email,name,title,kind,confidence,source,source_url FROM contacts WHERE domain=?", (domain,))]
    have = {c["email"] for c in contacts}
    contacts += [g for g in guesses(names, domain, pattern, evidence) if g["email"] not in have]
    contacts.sort(key=lambda c: (CONF_ORDER[c["confidence"]], ORDER.get(c["kind"], 9), c["email"]))
    return {"company": company, "domain": domain, "pattern": pattern, "cached": cached,
            "contacts": contacts, "notes": notes}


# --- background jobs, polled by the dashboard -----------------------------------------------------
JOBS: dict[str, dict] = {}
_lock = threading.Lock()


def start(db_path: Path, reqs: list[dict], opts: dict, known: list[dict], refresh: bool = False,
          get=requests.get) -> dict:
    if not reqs:
        raise ValueError("add at least one company")
    if len(reqs) > 25:
        raise ValueError("at most 25 companies at a time")
    job = {"id": uuid.uuid4().hex[:12], "state": "running", "total": len(reqs), "done": 0,
           "current": "", "results": []}
    with _lock:
        JOBS[job["id"]] = job
    threading.Thread(target=_run, daemon=True, args=(job, db_path, reqs, opts, known, refresh, get)).start()
    return job


def _run(job, db_path, reqs, opts, known, refresh, get) -> None:
    db = sqlite3.connect(str(db_path))
    db.row_factory = sqlite3.Row
    init(db)
    try:
        for req in reqs:
            job["current"] = req["company"]
            try:
                res = find_company(db, req, opts, known, get, refresh)
            except Exception as e:  # noqa: BLE001 - one bad site mustn't stop the rest
                res = {"company": req["company"], "domain": req.get("domain", ""), "contacts": [],
                       "notes": [f"{type(e).__name__}: {e}"[:200]]}
            job["results"].append(res)
            job["done"] += 1
    finally:
        db.close()
        job["current"] = ""
        job["state"] = "done"
