<p align="center">
  <img src="docs/logo/logo-wordmark.png" alt="JobCrawler" width="360">
</p>

# JobCrawler

**A personal job crawler for India-based tech roles.** Twice a day, JobCrawler
checks the careers pages of 100+ companies, keeps the fresher-friendly roles
in India that match your resume, and emails you only what was posted in the
last 24 hours.

It runs on your own Mac. It needs no server and no paid API, and it tracks
nothing.

<p align="center">
  <a href="docs/jobcrawler-demo.mp4" title="Watch the 22-second voiceover video (with sound)">
    <img src="docs/jobcrawler-demo.gif" alt="JobCrawler demo: crawl 100+ careers pages, filter the noise, get one email twice a day" width="720">
  </a>
  <br><sub>▶ <a href="docs/jobcrawler-demo.mp4">Watch with voiceover (22s, mp4)</a></sub>
</p>

---

## What it does

| | |
|---|---|
| **Crawls** | 100+ companies across Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Teamtailor, Workday and Oracle Cloud, plus the custom careers sites of Google, Microsoft, Amazon, Apple and IBM |
| **Filters** | Your preferred roles, India-only locations (on-site, hybrid or remote-in-India), 0–1 years of experience, a Bachelor's in CS/AI/ML, and no senior titles |
| **Emails** | One digest at **9 AM** and **9 PM** with only the openings posted in the last 24 hours, to one or more addresses |
| **Remembers** | Every job it has seen, in a local SQLite file, so you never get the same job twice |
| **Shows** | Everything it found, in a local web dashboard with filters for role family, city, work mode and recency, a detail panel for each job, and light and dark themes |

## How it works

```
 careers sites ──► fetch ──► filter ──► store ──► email (last 24h)
 (104 companies)          role       SQLite    9 AM / 9 PM
                          location
                          experience
                          degree
                          title
```

1. **Fetch.** Each company's board is read through its public API, several at a time.
2. **Filter.** A job is dropped if any of these is true:
   - it isn't in India
   - it asks for more than 1 year of experience
   - it requires a Master's, a PhD or an unrelated degree
   - its title is senior, staff, principal, manager or similar
3. **Store.** New jobs are saved, and jobs that vanished from their board are marked closed.
4. **Email.** It sends whatever was posted in the last 24 hours that you haven't been sent yet, newest first.

### Architecture

```mermaid
flowchart TD

subgraph group_crawl["Job discovery"]
  node_main["CLI scan workflow<br/>[main.py]"]
  node_adapters["Board adapters<br/>[sources.py]"]
  node_linkedin["LinkedIn alerts<br/>[linkedin.py]"]
  node_discovery["Job discovery<br/>[sources.py]"]
end

subgraph group_match["Filtering and scoring"]
  node_filters["Role and location filters<br/>[main.py]"]
  node_relevance["Relevance checks<br/>[relevance.py]"]
  node_seniority["Seniority checks<br/>[seniority.py]"]
  node_scorers["Optional scorers<br/>[localmatch.py]"]
  node_batch["Batch scoring<br/>[batch.py]"]
  node_llm["LLM scoring client<br/>[llm.py]"]
  node_cursor["Cursor scorer<br/>[cursor.py]"]
  node_jev["Scoring backend<br/>[jev.py]"]
end

subgraph group_state["Persistence and email"]
  node_store[("Job history<br/>[store.py]")]
  node_digest["Email digest<br/>[digest.py]"]
  node_alerts["Job alerts<br/>[alerts.py]"]
end

subgraph group_personal["Candidate profile"]
  node_resume["Resume parsing<br/>[resume.py]"]
end

subgraph group_interface["Dashboard and outreach"]
  node_settings["Configuration editing<br/>[settings.py]"]
  node_server["Dashboard API<br/>[server.py]"]
  node_frontend["Dashboard UI<br/>[app.js]"]
  node_outreach["Recruiter outreach<br/>[outreach.py]"]
end

node_user(("Job seeker"))
node_boards(("Career boards"))
node_scoring_service(("Scoring providers"))
node_gmail(("Gmail SMTP"))

node_user -->|"runs scan"| node_main
node_main -->|"fetches postings"| node_adapters
node_adapters -->|"reads boards"| node_boards
node_main -->|"imports alerts"| node_linkedin
node_main -->|"discovers jobs"| node_discovery
node_main -->|"filters jobs"| node_filters
node_filters -->|"checks fit"| node_relevance
node_filters -->|"checks seniority"| node_seniority
node_main -.->|"optionally scores"| node_scorers
node_main -->|"configures scorer"| node_llm
node_llm -->|"builds batches"| node_batch
node_llm -.->|"uses backend"| node_cursor
node_llm -.->|"uses backend"| node_jev
node_llm -->|"sends requests"| node_scoring_service
node_main -->|"saves jobs"| node_store
node_store -->|"returns matches"| node_main
node_main -->|"prepares digest"| node_digest
node_digest -->|"sends email"| node_gmail
node_main -->|"uses alerts"| node_alerts
node_alerts -->|"uses rendering"| node_digest
node_user -->|"opens dashboard"| node_server
node_server -->|"reads job data"| node_store
node_server -->|"starts crawl"| node_main
node_frontend -->|"uses dashboard API"| node_server
node_server -->|"edits configuration"| node_settings
node_server -->|"supports outreach"| node_outreach
node_server -->|"parses resume"| node_resume
node_resume -.->|"optionally enriches"| node_scoring_service


classDef toneNeutral fill:#f8fafc,stroke:#334155,stroke-width:1.5px,color:#0f172a
classDef toneBlue fill:#dbeafe,stroke:#2563eb,stroke-width:1.5px,color:#172554
classDef toneAmber fill:#fef3c7,stroke:#d97706,stroke-width:1.5px,color:#78350f
classDef toneMint fill:#dcfce7,stroke:#16a34a,stroke-width:1.5px,color:#14532d
classDef toneRose fill:#ffe4e6,stroke:#e11d48,stroke-width:1.5px,color:#881337
classDef toneIndigo fill:#e0e7ff,stroke:#4f46e5,stroke-width:1.5px,color:#312e81
classDef toneTeal fill:#ccfbf1,stroke:#0f766e,stroke-width:1.5px,color:#134e4a
class node_main,node_adapters,node_linkedin,node_discovery toneBlue
class node_filters,node_relevance,node_seniority,node_scorers,node_batch,node_llm,node_cursor,node_jev toneAmber
class node_store,node_digest,node_alerts toneMint
class node_resume toneRose
class node_settings,node_server,node_frontend,node_outreach,node_user,node_boards,node_scoring_service,node_gmail toneIndigo
```

## Quick start

Needs **macOS** (the schedule uses `launchd`) and **Python 3.11+**.

```bash
git clone https://github.com/<your-username>/JobCrawler.git
cd JobCrawler
./install.sh                 # virtualenv, dependencies, twice-daily schedule
cp run.example.sh run.sh     # secrets live here (gitignored)
```

Then:

1. **Add your resume.** Save it as `resume.pdf` in the project folder (it's gitignored).
2. **Edit `config.yaml`.** Set `email.from` and `email.to`.
3. **Add a Gmail App Password to `run.sh`.** Turn on 2-step verification on the
   sending Gmail account, then create a password at
   <https://myaccount.google.com/apppasswords>.
4. **Check it works:**

```bash
./run.sh test        # sends a test email
./run.sh run         # scan now and email the last 24h
./run-web.sh         # dashboard at http://localhost:8765
```

## Configuration

Everything lives in `config.yaml`. `config.example.yaml` has the full annotated
version.

### Who gets the email

```yaml
email:
  to: [me@gmail.com, friend@gmail.com]   # one address or a list
  from: me@gmail.com                     # the Gmail account that sends
```

### Role preferences

Only job titles that match one of your roles are kept. Roles are grouped into
families, which become filters in the dashboard:

```yaml
filters:
  roles:
    Software:         [Software Engineer – New Grad, Backend Engineer, Cloud Engineer, ...]
    AI / ML:          [AI Engineer, Machine Learning Engineer, Applied Scientist, ...]
    Data & Analytics: [Data Analyst, Business Analyst, Analytics Engineer, ...]
    GenAI & LLM:      [LLM Engineer, RAG Engineer, Applied AI Engineer, ...]
```

Matching is forgiving:

- **Synonyms are treated as the same:** `ML` and *Machine Learning*, `SDE` and
  *Software Development Engineer*, `GenAI` and *Generative AI*, *Developer* and
  *Engineer*.
- **Qualifiers are ignored:** anything after " – " (like *New Grad*) and a
  trailing level `I`.
- **Extra words are allowed:** "Software Engineer II, Backend" still matches
  *Software Engineer*.

### What counts as a match

```yaml
filters:
  title_exclude: ["senior", "sr.", " iii", "staff", "principal", "manager", "director"]
  max_experience_years: 1      # "0-2 yrs" counts as 0; postings that don't say are kept
  degree_filter: true          # drop jobs needing a Master's/PhD or a non-CS degree
  locations: ["india", "bengaluru", "hyderabad", "pune", "noida", "gurugram", ...]
  allow_sponsored: false       # true = also keep jobs abroad that offer visa sponsorship
```

### Email window

```yaml
digest:
  max_jobs: 100                # most jobs in one email
  max_age_hours: 24            # only jobs posted in the last 24 hours
```

### Scoring

Scoring is off (`llm.provider: none`). Every job that passes the filters above
is kept and emailed, newest first. Optional scorers are still in the code if you
ever want a ranking: `local` (free keyword match against your resume) or
`openai` (needs `OPENAI_API_KEY` in `run.sh`).

### Adding a company

Find the company's careers page and work out which system hosts it:

| Careers URL looks like | `board` | `slug` |
|---|---|---|
| `boards.greenhouse.io/figma` | `greenhouse` | `figma` |
| `jobs.lever.co/meesho` | `lever` | `meesho` |
| `jobs.ashbyhq.com/sarvam` | `ashby` | `sarvam` |
| `apply.workable.com/planso` | `workable` | `planso` |
| `jobs.smartrecruiters.com/Freshworks` | `smartrecruiters` | `Freshworks` |
| `careers.lyzr.ai` (Teamtailor) | `teamtailor` | `careers.lyzr.ai` |
| `cisco.wd5.myworkdayjobs.com/Cisco_Careers` | `workday` | `cisco/wd5/Cisco_Careers` |
| `jpmc.fa.oraclecloud.com/.../sites/CX_1001` | `oracle` | `jpmc.fa.oraclecloud.com/CX_1001` |

```yaml
companies:
  - { name: 'Cisco', board: workday, slug: 'cisco/wd5/Cisco_Careers', search: 'India', domain: cisco.com }
```

`search` narrows a large global Workday or Oracle board to India postings.
`domain` is only used for the logo on the dashboard.

## Commands

| Command | What it does |
|---|---|
| `./run.sh run` | Scan, then email the last 24 hours. This is what the schedule runs |
| `./run.sh scan` | Fetch, filter and store, without sending email |
| `./run.sh digest` | Email the last 24 hours without scanning |
| `./run.sh digest --dry-run` | Write the email to `digest_preview.html` instead of sending it |
| `./run.sh list` | Print recent matches in the terminal |
| `./run.sh test` | Send a test email |
| `./run-web.sh` | Start the dashboard at <http://localhost:8765> |

## Schedule

`install.sh` registers one `launchd` job, `com.jobcrawler.twicedaily`, which
runs `./run.sh run` every day at **09:00** and **21:00**. If the Mac is asleep
at that time, the job runs when it wakes up. If the Mac is shut down, that run
is skipped.

```bash
launchctl list | grep jobcrawler                                          # is it loaded?
launchctl unload ~/Library/LaunchAgents/com.jobcrawler.twicedaily.plist   # pause
```

Logs go to `jobcrawler.log` (app output) and `launchd.*.log` (scheduler).

## Project layout

```
jobcrawler/
  main.py        CLI: scan, digest, run, list; filters (location, experience, degree)
  sources.py     one adapter per job board / careers site
  store.py       SQLite: seen, emailed, closed
  digest.py      email rendering + Gmail SMTP
  localmatch.py  optional keyword scorer (off by default)
  llm.py         OpenAI-compatible scorer (optional)
  resume.py      resume PDF → text/profile
  web/           FastAPI dashboard
tests/           regression tests, one file per area
```

## Tests

```bash
for t in tests/test_*.py; do ./.venv/bin/python "$t"; done
```

## Privacy

- **Stays on your Mac:** your resume, `config.yaml`, `run.sh` (your keys) and the
  job database. All of them are gitignored.
- **With scoring off (the default):** nothing about you leaves your machine. The
  only network calls are to public job boards and to Gmail to send the email.
- **With an LLM provider:** your resume profile and job text are sent to that
  provider.

## Limitations

- **Missing companies.** Some companies (for example Walmart, Deloitte, PepsiCo,
  Qualcomm and PhonePe) have careers sites with no public data feed, so they
  aren't covered.
- **Large Workday boards.** For companies like Citi or Accenture, the crawler reads
  up to 200 India postings per run.
- **Postings without descriptions.** Some boards (Microsoft, SmartRecruiters)
  give none, so the experience and degree filters can't check them, and those
  jobs are kept.

