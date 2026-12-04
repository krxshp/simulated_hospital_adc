#!/usr/bin/env bash
# Run Deliverable 3 Table 5 (T-ADC-01..06) against this ADC code and a live HMS.
set -e
cd "$(dirname "$0")"
if [ ! -d ".venv" ]; then python3 -m venv .venv; fi
# shellcheck disable=SC1091
source .venv/bin/activate
pip install -q -r requirements.txt
python -m adc.table5_tests
