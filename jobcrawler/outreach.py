"""Recruiter outreach: editable templates, bulk recipient lists, and a
throttled sender that emails each recruiter individually from your Gmail.

Guard rails, because this sends from a personal account:
  - one message per recipient, never a shared To/CC list
  - a pause between messages and a daily cap (Gmail suspends accounts that
    suddenly blast mail)
  - addresses contacted recently are skipped unless explicitly allowed
  - every message is logged, sent or failed
"""
from __future__ import annotations

import os
import re
import smtplib
import sqlite3
import threading
import time
import uuid
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS templates (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    name     TEXT NOT NULL,
    subject  TEXT NOT NULL,
    body     TEXT NOT NULL,
    updated  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS outreach (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    batch    TEXT NOT NULL,
    email    TEXT NOT NULL,
    name     TEXT, company TEXT, role TEXT,
    template TEXT,
    subject  TEXT,
    status   TEXT NOT NULL,      -- queued | sent | failed | skipped
    error    TEXT,
    at       REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS outreach_email ON outreach (email, status, at);
"""

# Starter templates. Personal details (phone, current job, projects) belong in
# your edited copies, which live only in the local database - not in the code.
DEFAULTS = [
    ("Cold intro to a recruiter",
     "Application for {role} – {my_name}",
     """Hi {first_name},

I hope you're doing well. I'm {my_name}, and I'd love to be considered for {role} at {company}.

[Two or three lines on your current role and the work most relevant to this team.]

{resume_line} If there's a fit, I'd be glad to talk.

Thank you for your time,
{my_name}
{my_email}"""),
    ("Referral request",
     "Referral for {role} at {company}",
     """Hi {first_name},

I'm {my_name}. I'm very interested in the {role} opening at {company} and wanted to ask whether you'd be open to referring me, or pointing me to the right person.

[One line on why you're a fit.]

{resume_line} Happy to share anything else that would help.

Thanks a lot,
{my_name}
{my_email}"""),
    ("Follow-up",
     "Following up – {role} application",
     """Hi {first_name},

I wanted to follow up on my application for {role} at {company}. I'm still very interested and would welcome the chance to talk about how I could help your team.

Thank you,
{my_name}
{my_email}"""),
]

PLACEHOLDERS = ("name", "first_name", "company", "role", "my_name", "my_email", "resume_line")
RESUME_ATTACHED = "I've attached my resume."
RESUME_OFFER = "I'd be happy to share my resume."
# Resume sentences people write by hand, swapped to match the attach checkbox
# so a template never claims an attachment that isn't there.
_ATTACHED_PHRASES = [
    (re.compile(r"my resume is attached[;,]\s*happy to share anything else that would help\.?", re.I),
     "I'd be happy to share my resume, or anything else that would help."),
    (re.compile(r"I(?:'|\u2019)ve attached my (?:resume|cv)(?: here| for your reference)?\.?", re.I), RESUME_OFFER),
    (re.compile(r"(?:please find )?my (?:resume|cv) (?:is )?attached\.?", re.I), RESUME_OFFER),
    (re.compile(r"(?:please find )?attached (?:is )?my (?:resume|cv)\.?", re.I), RESUME_OFFER),
]
FALLBACK = {"name": "there", "first_name": "there", "company": "your company",
            "role": "a suitable role"}
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def init(db: sqlite3.Connection) -> None:
    db.executescript(SCHEMA)
    if not db.execute("SELECT 1 FROM templates LIMIT 1").fetchone():
        db.executemany("INSERT INTO templates (name, subject, body, updated) VALUES (?,?,?,?)",
                       [(n, s, b, time.time()) for n, s, b in DEFAULTS])
    db.commit()


# --- templates -------------------------------------------------------------------
def list_templates(db) -> list[dict]:
    return [dict(r) for r in db.execute("SELECT * FROM templates ORDER BY name COLLATE NOCASE")]


def save_template(db, name: str, subject: str, body: str, tid: int | None = None) -> dict:
    name, subject = name.strip(), subject.strip()
    if not name or not subject or not body.strip():
        raise ValueError("a template needs a name, a subject and a body")
    bad = sorted(set(re.findall(r"\{(\w+)\}", subject + body)) - set(PLACEHOLDERS))
    if bad:
        raise ValueError(f"unknown placeholder {{{bad[0]}}} - use one of "
                         + ", ".join("{%s}" % p for p in PLACEHOLDERS))
    if tid:
        cur = db.execute("UPDATE templates SET name=?, subject=?, body=?, updated=? WHERE id=?",
                         (name, subject, body, time.time(), tid))
        if not cur.rowcount:
            raise ValueError("template not found")
    else:
        tid = db.execute("INSERT INTO templates (name, subject, body, updated) VALUES (?,?,?,?)",
                         (name, subject, body, time.time())).lastrowid
    db.commit()
    return dict(db.execute("SELECT * FROM templates WHERE id=?", (tid,)).fetchone())


def delete_template(db, tid: int) -> None:
    if db.execute("SELECT COUNT(*) FROM templates").fetchone()[0] <= 1:
        raise ValueError("keep at least one template")
    db.execute("DELETE FROM templates WHERE id=?", (tid,))
    db.commit()


# --- recipients -----------------------------------------------------------------
def _guess_name(email: str) -> str:
    local = email.split("@")[0]
    if re.search(r"\d|^(hr|careers?|jobs|recruit\w*|talent|hiring|info|team)$", local, re.I):
        return ""
    parts = [p for p in re.split(r"[._-]+", local) if p.isalpha() and len(p) > 1]
    return " ".join(p.capitalize() for p in parts[:2])


def parse(text: str, db, recent_days: int = 14) -> dict:
    """One recipient per line: `email` or `email, name, company, role`
    (commas or tabs, so a pasted spreadsheet works). Bare lists of emails
    separated by spaces/semicolons are accepted too."""
    rows, invalid, seen = [], [], set()
    cutoff = time.time() - recent_days * 86400
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        cells = [c.strip().strip('"') for c in re.split(r"\t|,", line)]
        if len(cells) == 1 or not EMAIL_RE.fullmatch(cells[0]):
            found = EMAIL_RE.findall(line)
            if not found:
                invalid.append(line[:80])
                continue
            if len(found) > 1:                      # "a@x.com; b@y.com c@z.com"
                for e in found:
                    cells_list = [e]
                    _add(rows, seen, cells_list, db, cutoff)
                continue
            cells = [found[0]] + [c for c in cells if c and found[0] not in c]
        _add(rows, seen, cells, db, cutoff)
    return {"rows": rows, "invalid": invalid}


def _add(rows, seen, cells, db, cutoff) -> None:
    email = cells[0].lower()
    if email in seen:
        return
    seen.add(email)
    name = cells[1] if len(cells) > 1 and cells[1] else _guess_name(email)
    last = db.execute("SELECT MAX(at) FROM outreach WHERE email=? AND status='sent'", (email,)).fetchone()[0]
    rows.append({"email": email, "name": name,
                 "company": cells[2] if len(cells) > 2 else "",
                 "role": cells[3] if len(cells) > 3 else "",
                 "last_sent": last, "recent": bool(last and last >= cutoff)})


def render(text: str, row: dict, me: str, my_email: str = "", attached: bool = True) -> str:
    name = (row.get("name") or "").strip()
    values = {
        "name": name or FALLBACK["name"],
        "first_name": name.split()[0] if name else FALLBACK["first_name"],
        "company": (row.get("company") or "").strip() or FALLBACK["company"],
        "role": (row.get("role") or "").strip() or FALLBACK["role"],
        "my_name": me,
        "my_email": my_email,
        "resume_line": RESUME_ATTACHED if attached else RESUME_OFFER,
    }
    if not (row.get("role") or "").strip():
        # "the {role} opening" would read "the a suitable role opening".
        text = re.sub(r"\b(?:the|a|an) (\{role\})", r"\1", text, flags=re.I)
    if not attached:
        for pat, repl in _ATTACHED_PHRASES:
            text = pat.sub(repl, text)
    return re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), m.group(0)), text)


def sent_today(db) -> int:
    midnight = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
    return db.execute("SELECT COUNT(*) FROM outreach WHERE status='sent' AND at >= ?",
                      (midnight,)).fetchone()[0]


def history(db, limit: int = 200) -> list[dict]:
    return [dict(r) for r in db.execute(
        "SELECT * FROM outreach WHERE status != 'queued' ORDER BY at DESC LIMIT ?", (limit,))]


# --- sending ------------------------------------------------------------------------
BATCHES: dict[str, dict] = {}
_lock = threading.Lock()


def running() -> dict | None:
    with _lock:
        return next((b for b in BATCHES.values() if b["state"] == "running"), None)


def start(db_path: Path, email_cfg: dict, me: str, rows: list[dict], template: dict,
          attach: Path | None, limits: dict, allow_recent: bool = False) -> dict:
    """Validate, then send in a background thread. Returns the batch record."""
    if running():
        raise ValueError("a send is already in progress")
    if not rows:
        raise ValueError("add at least one recipient")
    db = sqlite3.connect(str(db_path))
    db.row_factory = sqlite3.Row
    init(db)
    to_send = [r for r in rows if allow_recent or not r.get("recent")]
    skipped = [r for r in rows if r not in to_send]
    cap = int(limits.get("daily_limit", 40))      # 0 = no daily limit
    room = cap - sent_today(db)
    if cap > 0 and len(to_send) > room:
        raise ValueError(f"that's {len(to_send)} emails but only {max(room, 0)} left today "
                         f"(daily limit {limits.get('daily_limit', 40)}) - send the rest tomorrow")
    # Outreach may send from its own Gmail account, with its own App Password.
    var = "JOBCRAWLER_OUTREACH_SMTP_PASSWORD"
    if not os.environ.get(var):
        var = "JOBCRAWLER_SMTP_PASSWORD"
    password = (os.environ.get(var) or "").replace(" ", "").strip()
    if not password or password.startswith(("paste-your", "your-")):
        raise ValueError(f"{var} isn't set - start the dashboard with ./run-web.sh")
    if attach is not None and not attach.exists():
        raise ValueError(f"resume not found at {attach}")

    batch_id = uuid.uuid4().hex[:12]
    now = time.time()
    for r in skipped:
        db.execute("INSERT INTO outreach (batch,email,name,company,role,template,subject,status,error,at)"
                   " VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (batch_id, r["email"], r.get("name"), r.get("company"), r.get("role"),
                    template["name"], render(template["subject"], r, me, email_cfg["from"], attach is not None), "skipped",
                    "emailed in the last 14 days", now))
    db.commit()
    db.close()
    batch = {"id": batch_id, "state": "running", "total": len(to_send), "sent": 0, "failed": 0,
             "skipped": len(skipped), "current": "", "results": [], "started": now}
    with _lock:
        BATCHES[batch_id] = batch
    threading.Thread(target=_send_all, daemon=True,
                     args=(batch, db_path, email_cfg, password, me, to_send, template, attach,
                           float(limits.get("delay_seconds", 4)))).start()
    return batch


def _send_all(batch, db_path, email_cfg, password, me, rows, template, attach, delay) -> None:
    db = sqlite3.connect(str(db_path))
    attachment = (attach.read_bytes(), attach.name) if attach else None
    sender = email_cfg["from"]
    smtp = None
    try:
        for i, r in enumerate(rows):
            batch["current"] = r["email"]
            subject = render(template["subject"], r, me, sender, attachment is not None)
            body = render(template["body"], r, me, sender, attachment is not None)
            status, error = "sent", None
            try:
                if smtp is None:
                    smtp = smtplib.SMTP(email_cfg.get("smtp_host", "smtp.gmail.com"),
                                        int(email_cfg.get("smtp_port", 587)), timeout=30)
                    smtp.starttls()
                    smtp.login(sender, password)
                msg = EmailMessage()
                msg["From"] = formataddr((me, sender)) if me else sender
                msg["To"] = formataddr((r.get("name") or "", r["email"]))
                msg["Subject"] = subject
                msg["Message-ID"] = make_msgid(domain=sender.split("@")[-1])
                msg.set_content(body)
                if attachment:
                    msg.add_attachment(attachment[0], maintype="application", subtype="pdf",
                                       filename=attachment[1])
                smtp.send_message(msg)
                batch["sent"] += 1
            except smtplib.SMTPAuthenticationError:
                status, error = "failed", "Gmail rejected the login - check the App Password"
                batch["failed"] += 1
                batch["fatal"] = error
            except (smtplib.SMTPException, OSError) as e:
                status, error = "failed", f"{type(e).__name__}: {e}"[:300]
                batch["failed"] += 1
                smtp = None                       # reconnect for the next one
            db.execute("INSERT INTO outreach (batch,email,name,company,role,template,subject,status,error,at)"
                       " VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (batch["id"], r["email"], r.get("name"), r.get("company"), r.get("role"),
                        template["name"], subject, status, error, time.time()))
            db.commit()
            batch["results"].append({"email": r["email"], "status": status, "error": error})
            if batch.get("fatal") or batch.get("cancel"):
                break
            if i < len(rows) - 1:
                time.sleep(delay)
    finally:
        if smtp is not None:
            try:
                smtp.quit()
            except Exception:  # noqa: BLE001
                pass
        db.close()
        batch["current"] = ""
        batch["state"] = "cancelled" if batch.get("cancel") else "done"
