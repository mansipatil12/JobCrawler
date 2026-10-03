"""LinkedIn jobs, read from your own LinkedIn job-alert emails.

LinkedIn has no jobs API and forbids scraping, but it emails job alerts to
you. This reads those emails from Gmail over IMAP - read-only, nothing is
marked read or changed - and turns each job card into a normal job.

The plain-text part of every alert is a list of blocks:

    Analyst - Full Stack Developer      <- title
    TIAA                                <- company
    Mumbai Metropolitan Region          <- location
    This company is actively hiring     <- optional extras
    View job: https://www.linkedin.com/comm/jobs/view/4472574112/?...
"""
from __future__ import annotations

import email
import imaplib
import os
import re
from email.utils import parsedate_to_datetime

from .sources import _norm

SENDERS = ("jobalerts-noreply@linkedin.com", "jobs-noreply@linkedin.com")
VIEW = re.compile(r"View job:\s*https?://\S*?/jobs/view/(\d+)")
# Lines inside a job card that aren't title/company/location.
NOISE = re.compile(
    r"actively (hiring|recruiting)|connections?$|\balum|easy apply|apply with|promoted|early applicant|"
    r"fast growing|top applicant|in your network|verified|^new$|"
    r"applicants?|be among|viewed|applied|reposted|ago$|^\W*$|[₹$€£]|/\s*(yr|year|month|hr)|"
    r"^-{5,}|https?://", re.I)
HEADER = re.compile(r"your job alert|new jobs? match|manage alerts|jobs? you may be interested|"
                    r"is hiring for|your saved job|still available", re.I)


def _plain_text(msg) -> str:
    for part in msg.walk():
        if part.get_content_type() == "text/plain":
            return part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
    return ""


def parse(text: str) -> list[dict]:
    """Job cards from one alert's plain text: [{id, title, company, location}]."""
    lines = [l.strip() for l in text.splitlines()]
    jobs = []
    for i, line in enumerate(lines):
        m = VIEW.search(line)
        if not m:
            continue
        # Walk back from "View job:" collecting the card's real lines.
        picked = []
        for prev in reversed(lines[max(0, i - 12):i]):
            if prev.startswith("-----") or HEADER.search(prev):
                break
            if prev and not NOISE.search(prev):
                picked.append(prev)
            if len(picked) == 3:
                break
        if len(picked) < 2:
            continue
        location, company, title = (picked + [""])[:3] if len(picked) == 3 else ("", picked[0], picked[1])
        jobs.append({"id": m.group(1), "title": title, "company": company, "location": location})
    return jobs


def fetch(email_cfg: dict, opts: dict) -> list[dict]:
    """Jobs from LinkedIn alert emails received in the last `lookback_days`."""
    password = (os.environ.get("JOBCRAWLER_SMTP_PASSWORD") or "").replace(" ", "").strip()
    if not password:
        raise RuntimeError("JOBCRAWLER_SMTP_PASSWORD is not set")
    days = int(opts.get("lookback_days", 3))
    imap = imaplib.IMAP4_SSL(opts.get("imap_host", "imap.gmail.com"), 993, timeout=30)
    try:
        imap.login(email_cfg["from"], password)
        # All Mail, so alerts that were archived or labelled still count.
        imap.select('"[Gmail]/All Mail"', readonly=True)
        query = "(" + " OR ".join(f"from:{s}" for s in SENDERS) + f") newer_than:{days}d"
        typ, data = imap.search(None, "X-GM-RAW", f'"{query}"')
        ids = data[0].split() if typ == "OK" else []
        found: dict[str, dict] = {}
        raw = []
        for start in range(0, len(ids), 50):                    # one round trip per 50 emails
            typ, d = imap.fetch(b",".join(ids[start:start + 50]), "(BODY.PEEK[])")   # PEEK: stays unread
            if typ == "OK":
                raw += [part[1] for part in d if isinstance(part, tuple)]
        for blob in raw:
            msg = email.message_from_bytes(blob)
            text = _plain_text(msg)
            if "your saved job" in text[:400].lower():         # reminders about old saved jobs
                continue
            try:
                sent = parsedate_to_datetime(msg["Date"]).timestamp()
            except (TypeError, ValueError):
                sent = None
            for j in parse(text):
                # The same job turns up in several alerts; keep the earliest sighting.
                if j["id"] not in found or (sent and sent < (found[j["id"]]["sent"] or sent)):
                    found[j["id"]] = {**j, "sent": sent}
    finally:
        try:
            imap.logout()
        except Exception:  # noqa: BLE001
            pass
    return [_norm(j["company"], j["title"], f"https://www.linkedin.com/jobs/view/{j['id']}/",
                  j["location"], j["sent"], "", "linkedin")
            for j in found.values()]


# --- de-duplicating against the companies' own boards ---------------------------
_CO_NOISE = re.compile(r"\b(inc|ltd|llc|llp|plc|pvt|private|limited|corp(oration)?|co|"
                       r"technologies|technology|india|global|services|solutions)\b|\(.*?\)|[^a-z0-9 ]")


def _key(company: str, title: str) -> tuple[str, str]:
    co = " ".join(_CO_NOISE.sub(" ", (company or "").lower()).split())
    ti = " ".join(re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).split())
    return co, ti


def drop_duplicates(linkedin_jobs: list[dict], others) -> list[dict]:
    """LinkedIn often reposts a job that's already on the company's own careers
    board; keep the board's copy (it has the real description and dates)."""
    by_title: dict[str, list[str]] = {}
    for o in others:
        co, ti = _key(o["company"], o["title"])
        by_title.setdefault(ti, []).append(co)

    def same_company(a: str, b: str) -> bool:
        # "Cisco" vs "Cisco Systems", "Amazon" vs "Amazon Web Services"
        return a == b or (a and b and (a.startswith(b + " ") or b.startswith(a + " ")))

    out = []
    for j in linkedin_jobs:
        co, ti = _key(j["company"], j["title"])
        if not any(same_company(co, other) for other in by_title.get(ti, [])):
            out.append(j)
    return out
