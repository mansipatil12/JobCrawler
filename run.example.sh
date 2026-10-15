#!/bin/bash
# Copy to run.sh and fill in your keys. run.sh is gitignored.
cd "$(dirname "$0")" || exit 1

export XKIRO_API_KEY="your-key-here"
export JOBCRAWLER_SMTP_PASSWORD="your-gmail-app-password"
# Only if outreach.from in config.yaml is a different Gmail account:
# export JOBCRAWLER_OUTREACH_SMTP_PASSWORD="its-gmail-app-password"
# Optional, for Find contacts (or set contacts.*_api_key in config.yaml):
# export JOBCRAWLER_BRAVE_API_KEY="..."
# export JOBCRAWLER_HUNTER_API_KEY="..."

exec ./.venv/bin/python -m jobcrawler.main "${@:-run}" >> jobcrawler.log 2>&1
