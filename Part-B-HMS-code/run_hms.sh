#!/usr/bin/env bash
# Start the Hospital Monitoring System (dashboard at http://127.0.0.1:8000)
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
pip install -q -r requirements.txt
python -m hms --reset "$@"
