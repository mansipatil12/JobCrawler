#!/bin/bash
# Copy to run.sh and fill in your keys. run.sh is gitignored.
cd "$(dirname "$0")" || exit 1

export XKIRO_API_KEY="your-key-here"
export JOBCRAWLER_SMTP_PASSWORD="your-gmail-app-password"

exec ./.venv/bin/python -m jobcrawler.main "${@:-run}" >> jobcrawler.log 2>&1
