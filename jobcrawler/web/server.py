"""Web UI for JobCrawler.

Serves a single-page job board: every tracked opening with filters for role
family, city, work mode and recency, a detail drawer per job, and a live crawl
streamed over Server-Sent Events.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import queue
import re
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from fastapi.staticfiles import StaticFiles

from .. import contacts as contacts_mod
from .. import outreach as outreach_mod
from .. import settings as settings_mod
from .. import sources  # noqa: F401 - tests patch sources.fetch_company through here
from ..main import ROOT, crawl, get_scorer, load_config, role_family
from ..resume import build_details, extract_text, parse_details
from ..store import Store

STATIC = Path(__file__).parent / "static"
app = FastAPI(title="JobCrawler")
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")

_state = {"scanning": False, "started": 0.0}
_lock = threading.Lock()


def cfg():
    return load_config(ROOT / "config.yaml")


def store():
    return Store(ROOT / "jobcrawler.db")


@app.get("/")
def index():
    """Serve the page with asset URLs versioned by file time, so a browser
    never keeps running an old app.js after an update."""
    from fastapi.responses import HTMLResponse
    html = (STATIC / "index.html").read_text()
    for name in ("app.js", "styles.css"):
        v = int((STATIC / name).stat().st_mtime)
        html = html.replace(f"/static/{name}\"", f"/static/{name}?v={v}\"")
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


@app.get("/api/profile")
def profile():
    c = cfg()
    cache = ROOT / ".resume_details.json"
    if cache.exists():
        cached = json.loads(cache.read_text())
        if cached.get("name"):          # only a real parse is worth keeping
            return cached
    try:
        text = extract_text(ROOT / c["resume_path"])
    except Exception as e:  # noqa: BLE001 - no resume at all
        return {"name": "", "headline": "", "location": "", "experience": [],
                "error": f"{type(e).__name__}: {e}"[:200]}

    # Reading a name off a resume does not need a model. Parse locally first so
    # the panel is populated with scoring off, then let a model refine it.
    details = parse_details(text)
    try:
        scorer = get_scorer(c)
        if scorer is not None and hasattr(scorer, "complete"):
            better = build_details(text, scorer)
            if better.get("name"):
                details = better
    except Exception as e:  # noqa: BLE001 - keep the local parse, note why
        details["error"] = f"{type(e).__name__}: {e}"[:200]
    if details.get("name"):
        cache.write_text(json.dumps(details))
    return details


CITIES = [
    ("Bengaluru", ("bengaluru", "bangalore")),
    ("Hyderabad", ("hyderabad",)),
    ("Pune", ("pune",)),
    ("Delhi NCR", ("delhi", "gurgaon", "gurugram", "noida")),
    ("Mumbai", ("mumbai", "thane")),
    ("Chennai", ("chennai",)),
    ("Kolkata", ("kolkata",)),
    ("Ahmedabad", ("ahmedabad",)),
]


def _city(location: str) -> str:
    loc = (location or "").lower()
    for name, keys in CITIES:
        if any(k in loc for k in keys):
            return name
    return "Other India"


def _mode(location: str) -> str:
    loc = (location or "").lower()
    if "remote" in loc:
        return "Remote"
    if "hybrid" in loc or "flexible" in loc:
        return "Hybrid"
    return "On-site"


def _next_run(now: dt.datetime) -> float:
    """The schedule fires at 09:00 and 21:00 local time."""
    for day in (0, 1):
        for hour in (9, 21):
            t = (now + dt.timedelta(days=day)).replace(hour=hour, minute=0, second=0, microsecond=0)
            if t > now:
                return t.timestamp()
    return now.timestamp()


@app.get("/api/state")
def state():
    c, s = cfg(), store()
    roles = c.get("filters", {}).get("roles") or {}
    rows = s.db.execute(
        """SELECT id, company, title, url, location, score, reason, domain, source,
                  posted_at, first_seen, notified
           FROM jobs
           WHERE closed_at IS NULL          -- an expired posting is not a job
           ORDER BY COALESCE(posted_at, first_seen) DESC"""
    ).fetchall()
    jobs = []
    for r in rows:
        j = dict(r)
        j["posted"] = j["posted_at"] or j["first_seen"]
        j["family"] = role_family(j["title"], roles) if roles else None
        j["city"] = _city(j["location"])
        j["mode"] = _mode(j["location"])
        j["via"] = "LinkedIn" if j["source"] == "linkedin" else "Company site"
        jobs.append(j)
    day_ago = time.time() - 86400
    last_rows = s.recent_crawls(1)
    last = last_rows[0] if last_rows else None
    to = c.get("email", {}).get("to") or []
    threshold = c.get("llm", {}).get("min_score", 0)
    return {
        "jobs": jobs,
        "roles": roles if isinstance(roles, dict) else {"Preferred": roles},
        "stats": {
            "total": len(jobs),
            "fresh": sum(1 for j in jobs if j["posted"] >= day_ago),
            "companies": len({j["company"] for j in jobs}),
            "watched": len(c.get("companies", [])),
            "closed": s.db.execute(
                "SELECT COUNT(*) FROM jobs WHERE closed_at IS NOT NULL").fetchone()[0],
            "threshold": threshold,
        },
        "schedule": {
            "last_run": last["started"] if last else None,
            "last_status": last["status"] if last else None,
            "next_run": _next_run(dt.datetime.now()),
            "recipients": len(to) if isinstance(to, list) else 1,
        },
        "scanning": _state["scanning"],
        "scoring": c.get("llm", {}).get("provider", "none") not in ("none", None, ""),
        "provider": c.get("llm", {}).get("provider", "none"),
    }


@app.get("/api/job/{job_id}")
def job(job_id: str):
    r = store().db.execute(
        "SELECT id, description, reason, breakdown FROM jobs WHERE id = ?", (job_id,)
    ).fetchone()
    if not r:
        return {"error": "not found"}
    d = dict(r)
    text = re.sub(r"<[^>]+>", " ", d.get("description") or "")
    text = re.sub(r"&nbsp;|&#160;", " ", text)
    text = re.sub(r"&amp;", "&", text)
    d["description"] = re.sub(r"[ \t]+", " ", text).strip()
    try:
        d["breakdown"] = json.loads(d["breakdown"]) if d["breakdown"] else {}
    except (TypeError, ValueError):
        d["breakdown"] = {}
    return d


def _scan_events(limit: int, email: bool = False):
    """Generator of SSE events for a crawl started from the dashboard."""
    c = cfg()
    started = time.time()
    q: queue.Queue = queue.Queue()

    def emit(kind, **data):
        q.put(f"data: {json.dumps({'type': kind, **data})}\n\n")

    def work():
        # sqlite3 connections are bound to the thread that created them, so the
        # worker opens its own rather than borrowing the request thread's.
        s = store()
        try:
            def on_fetch(entry, jobs, err, done, of):
                emit("fetch", company=entry["name"], count=len(jobs), error=err or "",
                     done=done, of=of)

            res = crawl(c, s, "manual", email=email, on_fetch=on_fetch, quiet=True)
            emit("fetched", new=res["new"], closed=res["closed"],
                 total=s.db.execute("SELECT COUNT(*) FROM jobs WHERE closed_at IS NULL").fetchone()[0])
            emit("done", status=res["status"], failed=len(res["errors"]),
                 emailed=res["emailed"], elapsed=round(time.time() - started, 1))
        except Exception as e:  # noqa: BLE001 - always close the stream cleanly
            emit("error", message=f"{type(e).__name__}: {e}"[:300])
        finally:
            with _lock:
                _state["scanning"] = False
            q.put(None)

    with _lock:
        if _state["scanning"]:
            yield f"data: {json.dumps({'type': 'error', 'message': 'a scan is already running'})}\n\n"
            return
        _state["scanning"] = True
        _state["started"] = started

    threading.Thread(target=work, daemon=True).start()
    while True:
        item = q.get()
        if item is None:
            break
        yield item


def _missed_slots(crawls: list[dict], now: dt.datetime) -> list[dict]:
    """Scheduled slots (09:00 / 21:00) in the last 3 days with no crawl at all
    before the next slot - the Mac was off, or launchd never fired. Only slots
    after the first logged crawl count, so a fresh install shows no misses."""
    if not crawls:
        return []
    first = min(r["started"] for r in crawls)
    starts = sorted(r["started"] for r in crawls)
    out = []
    for day in range(3, -1, -1):
        for hour in (9, 21):
            slot = (now - dt.timedelta(days=day)).replace(hour=hour, minute=0, second=0, microsecond=0)
            nxt = slot + dt.timedelta(hours=12)
            t0, t1 = slot.timestamp(), min(nxt.timestamp(), now.timestamp())
            # Give a slot 15 minutes to start before calling it missed.
            if t0 < first or now.timestamp() < t0 + 900:
                continue
            if not any(t0 - 60 <= x < t1 for x in starts):
                out.append({"started": t0, "trigger": "scheduled", "status": "missed",
                            "message": "no crawl ran - the Mac was probably off or asleep"})
    return out


@app.get("/api/crawls")
def crawls():
    s = store()
    rows = s.recent_crawls(20)
    for r in rows:
        r["failed"] = [x for x in (r.get("failed") or "").split("\n") if x]
    rows += _missed_slots(rows, dt.datetime.now())
    rows.sort(key=lambda r: r["started"], reverse=True)
    return {"crawls": rows[:20], "running": _state["scanning"],
            "next_run": _next_run(dt.datetime.now())}


# --- settings: recipients and companies, saved to config.yaml -------------------
CONFIG = ROOT / "config.yaml"


@app.middleware("http")
async def same_origin_writes(request: Request, call_next):
    """Only this page may change settings. Without this, any website open in
    the browser could POST to localhost and, say, add its own email address
    as a recipient. Browsers always send Origin on cross-site POSTs."""
    if request.method in ("POST", "PUT", "DELETE"):
        origin = request.headers.get("origin", "")
        host = request.headers.get("host", "")
        if origin and origin not in (f"http://{host}", f"https://{host}"):
            from fastapi.responses import JSONResponse
            return JSONResponse({"detail": "cross-site request refused"}, status_code=403)
        if request.headers.get("x-jobcrawler") != "1":
            from fastapi.responses import JSONResponse
            return JSONResponse({"detail": "missing X-JobCrawler header"}, status_code=403)
    return await call_next(request)


def _bad(e: Exception):
    raise HTTPException(status_code=400, detail=str(e))


class Recipients(BaseModel):
    recipients: list[str]


class Company(BaseModel):
    name: str
    board: str
    slug: str
    search: str = ""
    domain: str = ""


class Url(BaseModel):
    url: str


@app.get("/api/settings")
def get_settings():
    c = cfg()
    to = c.get("email", {}).get("to") or []
    in_db = {r[0]: r[1] for r in store().db.execute(
        "SELECT company, COUNT(*) FROM jobs WHERE closed_at IS NULL GROUP BY company")}
    return {
        "recipients": to if isinstance(to, list) else [to],
        "sender": c.get("email", {}).get("from", ""),
        "companies": [{**e, "open": in_db.get(e["name"], 0)} for e in c.get("companies", [])],
        "boards": sorted(sources.BOARDS),
    }


@app.post("/api/settings/recipients")
def save_recipients(body: Recipients):
    try:
        return {"recipients": settings_mod.set_recipients(CONFIG, body.recipients)}
    except ValueError as e:
        _bad(e)


@app.post("/api/companies/detect")
def detect_company(body: Url):
    try:
        found = settings_mod.detect(body.url)
        found["preview"] = settings_mod.preview(found, cfg().get("filters", {}))
        return found
    except ValueError as e:
        _bad(e)


@app.post("/api/companies")
def add_company(body: Company):
    entry = body.model_dump()
    try:
        settings_mod.preview(entry, cfg().get("filters", {}))   # refuse a board that doesn't load
        return settings_mod.add_company(CONFIG, entry)
    except ValueError as e:
        _bad(e)


@app.delete("/api/companies/{name}")
def delete_company(name: str):
    try:
        settings_mod.remove_company(CONFIG, name)
        return {"removed": name}
    except ValueError as e:
        _bad(e)


# --- recruiter outreach ---------------------------------------------------------------
DB_PATH = ROOT / "jobcrawler.db"


def _odb():
    s = store()
    outreach_mod.init(s.db)
    return s.db


def _me(c: dict) -> str:
    """Name to sign with: config outreach.my_name, else the resume's."""
    name = (c.get("outreach") or {}).get("my_name")
    if name:
        return name
    cache = ROOT / ".resume_details.json"
    try:
        return json.loads(cache.read_text()).get("name", "") if cache.exists() else ""
    except ValueError:
        return ""


def _outreach_email(c: dict) -> dict:
    """The digest's SMTP settings, sent from outreach.from when it's set."""
    e = c.get("email", {})
    return {**e, "from": (c.get("outreach") or {}).get("from") or e.get("from", "")}


def _limits(c: dict) -> dict:
    o = c.get("outreach") or {}
    return {"daily_limit": int(o.get("daily_limit", 40)), "delay_seconds": float(o.get("delay_seconds", 4))}


class Template(BaseModel):
    id: int | None = None
    name: str
    subject: str
    body: str


class Paste(BaseModel):
    text: str


class Row(BaseModel):
    email: str
    name: str = ""
    company: str = ""
    role: str = ""
    recent: bool = False


class Preview(BaseModel):
    template: Template
    row: Row
    attach_resume: bool = True


class Send(BaseModel):
    template: Template
    recipients: list[Row]
    attach_resume: bool = True
    allow_recent: bool = False


@app.get("/api/outreach")
def outreach_state():
    c, db = cfg(), _odb()
    lim = _limits(c)
    run = outreach_mod.running()
    return {
        "templates": outreach_mod.list_templates(db),
        "history": outreach_mod.history(db),
        "sent_today": outreach_mod.sent_today(db),
        **lim,
        "me": _me(c),
        "sender": _outreach_email(c)["from"],
        "resume": (ROOT / c.get("resume_path", "resume.pdf")).exists(),
        "resume_name": Path(c.get("resume_path", "resume.pdf")).name,
        "placeholders": list(outreach_mod.PLACEHOLDERS),
        "running": run["id"] if run else None,
    }


@app.post("/api/outreach/templates")
def save_template(body: Template):
    try:
        return outreach_mod.save_template(_odb(), body.name, body.subject, body.body, body.id)
    except ValueError as e:
        _bad(e)


@app.delete("/api/outreach/templates/{tid}")
def delete_template(tid: int):
    try:
        outreach_mod.delete_template(_odb(), tid)
        return {"deleted": tid}
    except ValueError as e:
        _bad(e)


@app.post("/api/outreach/parse")
def parse_recipients(body: Paste):
    return outreach_mod.parse(body.text, _odb())


@app.post("/api/outreach/preview")
def preview_email(body: Preview):
    c = cfg()
    me, sender = _me(c), _outreach_email(c)["from"]
    row = body.row.model_dump()
    att = body.attach_resume
    return {"subject": outreach_mod.render(body.template.subject, row, me, sender, att),
            "body": outreach_mod.render(body.template.body, row, me, sender, att)}


@app.post("/api/outreach/send")
def send_outreach(body: Send):
    c = cfg()
    sender = _outreach_email(c)["from"]
    if sender != c["email"]["from"] and not os.environ.get("JOBCRAWLER_OUTREACH_SMTP_PASSWORD"):
        _bad(ValueError(f"add the App Password for {sender} to run.sh as "
                        "JOBCRAWLER_OUTREACH_SMTP_PASSWORD, then restart ./run-web.sh"))
    try:
        batch = outreach_mod.start(
            DB_PATH, _outreach_email(c), _me(c), [r.model_dump() for r in body.recipients],
            body.template.model_dump(),
            (ROOT / c.get("resume_path", "resume.pdf")) if body.attach_resume else None,
            _limits(c), body.allow_recent)
    except ValueError as e:
        _bad(e)
    return {"id": batch["id"], "total": batch["total"], "skipped": batch["skipped"]}


@app.get("/api/outreach/batch/{bid}")
def batch_status(bid: str):
    b = outreach_mod.BATCHES.get(bid)
    if not b:
        raise HTTPException(status_code=404, detail="unknown batch")
    return b


@app.post("/api/outreach/batch/{bid}/cancel")
def cancel_batch(bid: str):
    b = outreach_mod.BATCHES.get(bid)
    if not b:
        raise HTTPException(status_code=404, detail="unknown batch")
    b["cancel"] = True
    return {"cancelling": bid}


# --- contact finder ---------------------------------------------------------------------
class Find(BaseModel):
    text: str
    refresh: bool = False


def _contact_opts(c: dict) -> dict:
    o = dict(c.get("contacts") or {})
    for k in ("brave_api_key", "hunter_api_key"):        # env wins, so keys can stay out of config.yaml
        env = os.environ.get("JOBCRAWLER_" + k.upper())
        if env:
            o[k] = env
    return o


@app.post("/api/contacts/find")
def find_contacts(body: Find):
    c = cfg()
    try:
        job = contacts_mod.start(DB_PATH, contacts_mod.parse_request(body.text), _contact_opts(c),
                                 c.get("companies", []), body.refresh)
    except ValueError as e:
        _bad(e)
    return {"id": job["id"], "total": job["total"]}


@app.get("/api/contacts/find/{jid}")
def find_status(jid: str):
    j = contacts_mod.JOBS.get(jid)
    if not j:
        raise HTTPException(status_code=404, detail="unknown search")
    return j


@app.get("/api/contacts/sources")
def contact_sources():
    o = _contact_opts(cfg())
    return {"website": True, "search": bool(o.get("brave_api_key")), "hunter": bool(o.get("hunter_api_key"))}


@app.get("/api/search")
def search(q: str = "", limit: int = 4000):
    """Full-text search across title, company, location and description.

    Descriptions are far too large to ship to the browser (thousands of jobs
    x several KB), so matching happens in SQLite and only the ids come back.
    Every word must match somewhere, so extra words narrow the result.
    """
    words = [w for w in q.lower().split() if w][:6]
    if not words:
        return {"ids": None}          # null means "no query", not "no matches"
    s = store()
    clauses = " AND ".join(
        "(LOWER(title) LIKE ? OR LOWER(company) LIKE ? OR LOWER(location) LIKE ?"
        " OR LOWER(COALESCE(description,'')) LIKE ?)" for _ in words)
    params: list[str] = []
    for w in words:
        params.extend([f"%{w}%"] * 4)
    rows = s.db.execute(
        f"SELECT id FROM jobs WHERE closed_at IS NULL AND {clauses} LIMIT ?",
        (*params, limit),
    ).fetchall()
    return {"ids": [r["id"] for r in rows]}


@app.get("/api/scan")
def scan(limit: int = 120, email: bool = False):
    return StreamingResponse(
        _scan_events(limit, email),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
