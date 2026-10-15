"""Recruiter outreach: parsing pasted lists, templates, and a sender that
emails each recruiter individually, honours the daily cap, skips people
emailed recently, and stops on a bad Gmail login. No real mail is sent."""
import os
import smtplib
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jobcrawler import outreach as O

tmp = Path(tempfile.mkdtemp())
db_path = tmp / "t.db"
db = sqlite3.connect(str(db_path))
db.row_factory = sqlite3.Row
O.init(db)
assert len(O.list_templates(db)) == 3            # starters seeded once
O.init(db)
assert len(O.list_templates(db)) == 3            # ...not twice

# --- parsing pasted lists ------------------------------------------------------------
text = """priya.sharma@acme.com
rahul@startup.in, Rahul Mehta, Startup, Backend Engineer
hr@bigco.com\tBigCo HR\tBigCo\tData Analyst
PRIYA.SHARMA@acme.com
not an email at all
a@x.com; b@y.org c@z.io
"""
p = O.parse(text, db)
emails = [r["email"] for r in p["rows"]]
assert emails == ["priya.sharma@acme.com", "rahul@startup.in", "hr@bigco.com", "a@x.com", "b@y.org", "c@z.io"], emails
assert p["invalid"] == ["not an email at all"], p["invalid"]
rows = {r["email"]: r for r in p["rows"]}
assert rows["priya.sharma@acme.com"]["name"] == "Priya Sharma"          # guessed from the address
assert rows["rahul@startup.in"]["role"] == "Backend Engineer"
assert rows["hr@bigco.com"]["company"] == "BigCo"                         # tab-separated (spreadsheet)

# --- rendering --------------------------------------------------------------------------
out = O.render("Hi {first_name}, {role} at {company}. {my_name} <{my_email}>", rows["rahul@startup.in"], "Alex", "alex@example.com")
assert out == "Hi Rahul, Backend Engineer at Startup. Alex <alex@example.com>", out
assert O.render("Hi {first_name} at {company}", {"email": "x@y.z"}, "M") == "Hi there at your company"

# --- the resume sentence follows the attach checkbox -------------------------------------
line = "{resume_line} If there's a fit, I'd be glad to talk."
assert O.render(line, {}, "A", attached=True).startswith("I've attached my resume.")
assert O.render(line, {}, "A", attached=False).startswith("I'd be happy to share my resume.")
typed = "I've attached my resume. Thanks!"           # hand-written, no placeholder
assert O.render(typed, {}, "A", attached=True) == typed
assert O.render(typed, {}, "A", attached=False) == "I'd be happy to share my resume. Thanks!"

# A blank role doesn't leave "the a suitable role".
assert O.render("in the {role} opening", {}, "A") == "in a suitable role opening"
assert O.render("in the {role} opening", {"role": "AI Engineer"}, "A") == "in the AI Engineer opening"

# --- templates ---------------------------------------------------------------------------
t = O.save_template(db, "Mine", "Hello {company}", "Body {first_name}")
assert O.save_template(db, "Mine v2", "Hello", "Body", t["id"])["name"] == "Mine v2"
try:
    O.save_template(db, "Bad", "Hi {nmae}", "x")
    raise AssertionError("typo placeholder accepted")
except ValueError as e:
    assert "nmae" in str(e)
O.delete_template(db, t["id"])

# --- sending: fake SMTP ---------------------------------------------------------------------
SENT, LOGINS = [], []


class FakeSMTP:
    fail_login = False

    def __init__(self, host, port, timeout=None): pass
    def starttls(self): pass
    def login(self, user, pw):
        LOGINS.append(user)
        if FakeSMTP.fail_login:
            raise smtplib.SMTPAuthenticationError(535, b"bad")
    def send_message(self, msg): SENT.append(msg)
    def quit(self): pass


O.smtplib.SMTP = FakeSMTP
os.environ["JOBCRAWLER_SMTP_PASSWORD"] = "abcd efgh ijkl mnop"
resume = tmp / "resume.pdf"
resume.write_bytes(b"%PDF-1.4 fake")
email_cfg = {"from": "me@gmail.com", "smtp_host": "x", "smtp_port": 587}
tpl = {"name": "T", "subject": "Role: {role}", "body": "Hi {first_name}\n{my_name}"}
limits = {"daily_limit": 5, "delay_seconds": 0}


def wait(batch):
    for _ in range(200):
        if batch["state"] != "running":
            return batch
        time.sleep(0.02)
    raise AssertionError("batch never finished")


recips = [rows["priya.sharma@acme.com"], rows["rahul@startup.in"], rows["hr@bigco.com"]]
b = wait(O.start(db_path, email_cfg, "Alex Morgan", recips, tpl, resume, limits))
assert (b["sent"], b["failed"]) == (3, 0), b
assert len(LOGINS) == 1                                 # one connection for the batch
assert [m["To"] for m in SENT] == ["Priya Sharma <priya.sharma@acme.com>",
                                   "Rahul Mehta <rahul@startup.in>", "BigCo HR <hr@bigco.com>"]
assert all(m["Cc"] is None and m["Bcc"] is None for m in SENT)            # never a shared list
assert SENT[1]["Subject"] == "Role: Backend Engineer"
assert "Hi Rahul" in SENT[1].get_body().get_content()
assert any(part.get_filename() == "resume.pdf" for part in SENT[0].iter_attachments())
assert O.sent_today(db) == 3

# Without the resume, no attachment and the email doesn't claim one.
SENT.clear()
b = wait(O.start(db_path, email_cfg, "A", [{"email": "noattach@x.com"}],
                 {"name": "T", "subject": "s", "body": "I've attached my resume."}, None,
                 {"daily_limit": 50, "delay_seconds": 0}))
assert not list(SENT[0].iter_attachments())
assert SENT[0].get_body().get_content().strip() == "I'd be happy to share my resume."
db.execute("DELETE FROM outreach WHERE email='noattach@x.com'"); db.commit()

# --- recently emailed are skipped, and the daily cap holds ------------------------------------
again = O.parse("priya.sharma@acme.com\nnew@person.com", db)["rows"]
assert [r["recent"] for r in again] == [True, False]
SENT.clear()
b = wait(O.start(db_path, email_cfg, "M", again, tpl, None, limits))
assert (b["sent"], b["skipped"]) == (1, 1) and SENT[0]["To"].endswith("<new@person.com>"), b
try:
    O.start(db_path, email_cfg, "M", [{"email": f"p{i}@x.com"} for i in range(5)], tpl, None, limits)
    raise AssertionError("daily cap ignored")
except ValueError as e:
    assert "left today" in str(e)
# daily_limit 0 turns the cap off.
b = wait(O.start(db_path, email_cfg, "M", [{"email": f"nocap{i}@x.com"} for i in range(6)], tpl, None,
                 {"daily_limit": 0, "delay_seconds": 0}))
assert b["sent"] == 6, b
db.execute("DELETE FROM outreach WHERE email LIKE 'nocap%'"); db.commit()

# --- a rejected Gmail login stops the batch instead of failing every address ------------------
FakeSMTP.fail_login = True
b = wait(O.start(db_path, email_cfg, "M", [{"email": "q1@x.com"}], tpl, None, {"daily_limit": 50, "delay_seconds": 0}))
assert b["failed"] == 1 and "App Password" in b["fatal"], b
statuses = {r["email"]: r["status"] for r in O.history(db)}
assert statuses["q1@x.com"] == "failed" and statuses["priya.sharma@acme.com"] == "sent"

print("outreach tests PASS")
