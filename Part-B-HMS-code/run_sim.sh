#!/usr/bin/env bash
# Start the 10 simulated ADC cabinets (run after run_hms.sh is up)
set -e
cd "$(dirname "$0")"
# shellcheck disable=SC1091
source .venv/bin/activate
python -m sim "$@"
