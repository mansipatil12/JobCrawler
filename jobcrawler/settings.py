"""Edit config.yaml from the dashboard: email recipients and watched companies.

config.yaml is hand-written and commented, so it is never re-serialised. Each
change touches only the lines it must - one company line, or the `to:` line -
and the result is re-parsed before it replaces the file, so a bad edit can
never leave a broken config behind.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import urlparse

import requests
import yaml

from . import sources

ADDED_MARKER = "  # ---- Added from the dashboard ----"
EMAIL_RE = re.compile(r"^[^@\s,\[\]]+@[^@\s,\[\]]+\.[a-z]{2,}$", re.I)


# --- file plumbing -------------------------------------------------------------
def _write(path: Path, text: str) -> dict:
    """Validate, back up, and atomically replace the config."""
    parsed = yaml.safe_load(text)
    if not isinstance(parsed, dict) or "companies" not in parsed or "email" not in parsed:
        raise ValueError("edit would break config.yaml; nothing was changed")
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text(text)
    if path.exists():
        path.with_suffix(".yaml.bak").write_text(path.read_text())
    os.replace(tmp, path)
    return parsed


def _q(value: str) -> str:
    # JSON strings are valid YAML scalars and escape anything awkward.
    return json.dumps(value, ensure_ascii=False)


def _companies_block(lines: list[str]) -> tuple[int, int]:
    """Line range [start, end) of the top-level `companies:` list."""
    start = next(i for i, l in enumerate(lines) if l.rstrip() == "companies:")
    end = next((i for i in range(start + 1, len(lines))
                if lines[i] and not lines[i].startswith((" ", "#", "\n"))), len(lines))
    # Trailing comments/blank lines belong to the next section.
    while end > start + 1 and not lines[end - 1].strip().startswith("- "):
        end -= 1
    return start, end


def _entry_name(line: str) -> str | None:
    s = line.strip()
    if not s.startswith("- "):
        return None
    try:
        item = yaml.safe_load(s[2:])
    except yaml.YAMLError:
        return None
    return item.get("name") if isinstance(item, dict) else None


# --- recipients ------------------------------------------------------------------
def set_recipients(path: Path, recipients: list[str]) -> list[str]:
    clean = []
    for r in recipients:
        r = r.strip()
        if not EMAIL_RE.match(r):
            raise ValueError(f"'{r}' is not a valid email address")
        if r.lower() not in (c.lower() for c in clean):
            clean.append(r)
    if not clean:
        raise ValueError("keep at least one recipient")
    lines = path.read_text().splitlines(keepends=True)
    in_email = False
    for i, line in enumerate(lines):
        if line.rstrip() == "email:":
            in_email = True
            continue
        if in_email and line and not line.startswith((" ", "#")):
            break
        if in_email and re.match(r"^\s+to:", line):
            indent = line[: len(line) - len(line.lstrip())]
            comment = "   # one address or a list"
            lines[i] = f"{indent}to: [{', '.join(_q(r) for r in clean)}]{comment}\n"
            _write(path, "".join(lines))
            return clean
    raise ValueError("couldn't find email.to in config.yaml")


# --- companies ---------------------------------------------------------------------
def add_company(path: Path, entry: dict) -> dict:
    name = (entry.get("name") or "").strip()
    if not name:
        raise ValueError("company name is required")
    board = entry.get("board")
    if board not in sources.BOARDS:
        raise ValueError(f"unsupported board '{board}'")
    cfg = yaml.safe_load(path.read_text())
    if any(c["name"].lower() == name.lower() for c in cfg.get("companies", [])):
        raise ValueError(f"{name} is already being watched")
    fields = [f"name: {_q(name)}", f"board: {board}", f"slug: {_q(entry['slug'])}"]
    if entry.get("search"):
        fields.append(f"search: {_q(entry['search'])}")
    if entry.get("domain"):
        fields.append(f"domain: {entry['domain']}")
    new_line = "  - { " + ", ".join(fields) + " }\n"

    lines = path.read_text().splitlines(keepends=True)
    start, end = _companies_block(lines)
    if not any(l.rstrip() == ADDED_MARKER for l in lines[start:end]):
        lines[end:end] = ["\n", ADDED_MARKER + "\n"]
        end += 2
    lines.insert(end, new_line)
    _write(path, "".join(lines))
    return {k: v for k, v in entry.items() if v}


def remove_company(path: Path, name: str) -> None:
    lines = path.read_text().splitlines(keepends=True)
    start, end = _companies_block(lines)
    for i in range(start, end):
        if (_entry_name(lines[i]) or "").lower() == name.lower():
            del lines[i]
            _write(path, "".join(lines))
            return
    raise ValueError(f"{name} isn't in the company list")


# --- detecting a board from a careers URL ---------------------------------------------
PATTERNS = [
    (r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([\w-]+)", "greenhouse"),
    (r"jobs\.(?:eu\.)?lever\.co/([\w.-]+)", "lever"),
    (r"jobs\.ashbyhq\.com/([\w.-]+)", "ashby"),
    (r"apply\.workable\.com/([\w-]+)", "workable"),
    (r"(?:jobs|careers)\.smartrecruiters\.com/([\w-]+)", "smartrecruiters"),
]
WORKDAY = re.compile(r"([\w-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([\w-]+)")
ORACLE = re.compile(r"([\w.-]+\.oraclecloud\.com)/hcmUI/CandidateExperience/[a-z]{2}/sites/([\w-]+)")
ATS_LINK = re.compile(
    r"https?://(?:boards\.greenhouse\.io|job-boards\.greenhouse\.io|jobs\.lever\.co|jobs\.ashbyhq\.com|"
    r"apply\.workable\.com|(?:jobs|careers)\.smartrecruiters\.com|[\w-]+\.wd\d+\.myworkdayjobs\.com|"
    r"[\w.-]+\.oraclecloud\.com/hcmUI)[^\s\"'<>]*")


def _match(url: str) -> dict | None:
    for pat, board in PATTERNS:
        m = re.search(pat, url)
        if m and m.group(1) not in ("embed", "v1"):
            return {"board": board, "slug": m.group(1)}
    m = WORKDAY.search(url)
    if m:
        return {"board": "workday", "slug": "/".join(m.groups()), "search": "India"}
    m = ORACLE.search(url)
    if m:
        return {"board": "oracle", "slug": f"{m.group(1)}/{m.group(2)}", "search": "India"}
    return None


def detect(url: str) -> dict:
    """Work out board + slug from any careers link. Known job-board URLs are
    parsed directly; a company's own careers page is fetched and searched for a
    link to one, or checked for a Teamtailor feed."""
    url = url.strip()
    if not re.match(r"https?://", url):
        url = "https://" + url
    found = _match(url)
    host = urlparse(url).netloc.lower()
    if not found:
        try:
            r = requests.get(url, headers=sources.BROWSER, timeout=20)
            for link in ATS_LINK.findall(r.text):
                found = _match(link)
                if found:
                    break
        except requests.RequestException:
            pass
    if not found:
        try:
            r = requests.get(f"https://{host}/jobs.rss", headers=sources.BROWSER, timeout=15)
            if r.ok and "teamtailor" in r.text[:2000]:
                found = {"board": "teamtailor", "slug": host}
        except requests.RequestException:
            pass
    if not found:
        raise ValueError("couldn't find a supported job board at that link - try the URL of "
                         "the page that lists the jobs (Greenhouse, Lever, Ashby, Workable, "
                         "SmartRecruiters, Workday, Oracle or Teamtailor)")
    # A readable default name and a logo domain, both editable before saving.
    slug_host = found["slug"].split("/")[0]
    base = (re.sub(r"^(www|careers|jobs)\.", "", slug_host) if found["board"] == "teamtailor"
            else slug_host).split(".")[0]
    found["name"] = re.sub(r"[-_]+", " ", base).strip().title()
    on_ats = re.search(r"greenhouse|lever|ashby|workable|smartrecruiters|myworkdayjobs|oraclecloud", host)
    found["domain"] = "" if on_ats else re.sub(r"^(www|careers|jobs)\.", "", host)
    return found


def preview(entry: dict, filters: dict) -> dict:
    """Fetch the board once so the user sees it works - and how many of its
    openings would pass their filters - before saving."""
    from .main import location_ok, passes_filters
    jobs, err = sources.fetch_company({**entry, "name": entry.get("name") or "?"})
    if err:
        raise ValueError(f"the board didn't load: {err[:160]}")
    locs = [l.lower() for l in filters.get("locations") or []]
    india = [j for j in jobs if not locs or location_ok(j["location"].lower(), locs)]
    match = [j for j in jobs if passes_filters(j, filters)]
    return {"total": len(jobs), "india": len(india), "match": len(match),
            "sample": [j["title"] for j in match[:5]]}
