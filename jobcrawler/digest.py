"""Render the weekly digest and hand it to Gmail over SMTP."""
from __future__ import annotations

import os
import smtplib
import time
from email.message import EmailMessage
from html import escape

CSS = """
body{font:15px/1.55 -apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;color:#1a1a1a;
     background:#f6f7f9;margin:0;padding:24px}
.wrap{max-width:640px;margin:0 auto;background:#fff;border-radius:12px;padding:28px;
      border:1px solid #e3e5e9}
h1{font-size:20px;margin:0 0 4px}
.sub{color:#6b7280;font-size:13px;margin:0 0 24px}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.06em;color:#6b7280;
   margin:28px 0 10px;padding-bottom:6px;border-bottom:1px solid #eceef2}
.job{padding:12px 0;border-bottom:1px solid #f1f2f5}
.job:last-child{border-bottom:none}
.t{font-weight:600;text-decoration:none;color:#0b5cff}
.m{color:#6b7280;font-size:13px;margin-top:3px}
.empty{color:#9ca3af;font-size:14px}
.foot{color:#9ca3af;font-size:12px;margin-top:28px;border-top:1px solid #eceef2;padding-top:12px}
.closed{color:#9ca3af;font-size:13px;padding:4px 0}
"""


def _age(r) -> str:
    ts = r["posted_at"] or r["first_seen"]
    if not ts:
        return ""
    hours = max(0, int((time.time() - ts) / 3600))
    return "posted just now" if hours < 1 else f"posted {hours}h ago" if hours < 48 else f"posted {hours // 24}d ago"


def _job_html(r) -> str:
    age = _age(r)
    return f"""<div class="job">
      <a class="t" href="{escape(r["url"] or "#")}">{escape(r["title"])}</a>
      <div class="m">{escape(r["company"])} · {escape(r["location"] or "India")}{" · " + age if age else ""}</div>
    </div>"""


def render(new_jobs, closed_jobs, period_label: str, notes: list[str]) -> tuple[str, str]:
    newest = sorted(new_jobs, key=lambda r: r["posted_at"] or r["first_seen"] or 0, reverse=True)
    jobs_html = "".join(_job_html(r) for r in newest) or '<p class="empty">No new openings.</p>'

    closed_html = "".join(
        f'<div class="closed">✕ {escape(r["title"])} — {escape(r["company"])}</div>'
        for r in closed_jobs
    ) or '<p class="empty">Nothing closed.</p>'

    err_html = ""
    if notes:
        err_html = ('<p class="empty" style="margin-top:22px">' +
                    "<br>".join(escape(e) for e in notes[:8]) + "</p>")

    html = f"""<html><head><meta charset="utf-8"><style>{CSS}</style></head><body>
      <div class="wrap">
        <h1>JobCrawler</h1>
        <p class="sub">{escape(period_label)} · {len(new_jobs)} new · {len(closed_jobs)} closed</p>
        <h2>New in the last 24 hours</h2>{jobs_html}
        <h2>Closed / filled</h2>{closed_html}
        {err_html}
        <p class="foot">Sent by JobCrawler running on your Mac. Every role here matches your
        role, location, experience and degree filters.</p>
      </div></body></html>"""

    lines = [f"JOBCRAWLER — {period_label}", ""]
    for r in newest:
        lines.append(f"{r['title']} — {r['company']} ({r['location'] or 'India'})\n  {r['url']}")
    for r in closed_jobs:
        lines.append(f"CLOSED: {r['title']} — {r['company']}")
    return html, "\n".join(lines) or "No updates."


def send(cfg: dict, subject: str, html: str, text: str) -> None:
    # Google displays app passwords as "abcd efgh ijkl mnop" for readability,
    # but SMTP wants the bare 16 characters. Stripping here means a copy-paste
    # straight from Google's page just works.
    password = (os.environ.get("JOBCRAWLER_SMTP_PASSWORD") or "").replace(" ", "").strip()
    if not password:
        raise RuntimeError(
            "JOBCRAWLER_SMTP_PASSWORD is not set. Create a Gmail App Password and export it."
        )
    if password.startswith("paste-your"):
        raise RuntimeError("JOBCRAWLER_SMTP_PASSWORD is still the placeholder in run.sh.")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg["from"]
    # email.to may be one address or a list of them.
    to = cfg["to"]
    msg["To"] = ", ".join(to) if isinstance(to, list) else to
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")

    try:
        with smtplib.SMTP(cfg["smtp_host"], cfg["smtp_port"], timeout=30) as s:
            s.starttls()
            s.login(cfg["from"], password)
            s.send_message(msg)
    except (smtplib.SMTPAuthenticationError, smtplib.SMTPServerDisconnected) as e:
        # Gmail hangs up rather than answering when the app password is wrong,
        # so a bare disconnect here almost always means bad credentials.
        raise RuntimeError(
            f"Gmail rejected the login for {cfg['from']}. Check that:\n"
            f"  - the app password is the bare 16 characters (spaces are stripped for you)\n"
            f"  - email.from in config.yaml is the same account that generated it\n"
            f"  - 2-Step Verification is still on for that account\n"
            f"(underlying: {type(e).__name__})"
        ) from e
