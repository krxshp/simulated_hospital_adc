#!/usr/bin/env bash
# Start the Hospital Monitoring System on http://127.0.0.1:8000 and open it in the browser.
set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# Works from the standalone bundle (script next to Part-B-HMS-code)
# or from Part-A-ADC-code in the course repo (HMS is the sibling folder).
if [ -d "$SCRIPT_DIR/Part-B-HMS-code" ]; then
  HMS_DIR="$SCRIPT_DIR/Part-B-HMS-code"
  ADC_DIR="$SCRIPT_DIR"
elif [ -d "$SCRIPT_DIR/../Part-B-HMS-code" ]; then
  HMS_DIR="$(cd "$SCRIPT_DIR/../Part-B-HMS-code" && pwd)"
  ADC_DIR="$SCRIPT_DIR"
else
  echo "Could not find Part-B-HMS-code next to this script or in the parent folder." >&2
  exit 1
fi

cd "$ADC_DIR"
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
pip install -q -r "$ADC_DIR/requirements.txt"

open_url() {
  if command -v open >/dev/null 2>&1; then
    if [ -d "/Applications/Firefox.app" ]; then
      open -a Firefox "$1"
    else
      open "$1"
    fi
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$1" >/dev/null 2>&1 &
  fi
}

# Wait for the HMS HTTP port in the background, then open the browser
(
  for _ in $(seq 1 60); do
    if python3 -c "import socket, sys; s = socket.socket(); s.settimeout(0.5); sys.exit(0 if s.connect_ex(('127.0.0.1', 8000)) == 0 else 1)" 2>/dev/null; then
      open_url "http://127.0.0.1:8000"
      exit 0
    fi
    sleep 0.5
  done
) &

cd "$HMS_DIR"
exec python -m hms --reset "$@"
