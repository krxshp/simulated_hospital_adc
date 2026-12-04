#!/usr/bin/env bash
# Start one ADC cabinet (1-10) on http://127.0.0.1:810N and open it in the browser.
set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# Works from the standalone bundle or from Part-A-ADC-code in the course repo.
if [ -d "$SCRIPT_DIR/adc" ]; then
  ADC_DIR="$SCRIPT_DIR"
elif [ -d "$SCRIPT_DIR/../Part-A-ADC-code/adc" ]; then
  ADC_DIR="$(cd "$SCRIPT_DIR/../Part-A-ADC-code" && pwd)"
else
  echo "Could not find the adc package." >&2
  exit 1
fi

if [ -z "$1" ]; then
  echo "Usage: ./adc.sh <cabinet-number 1-10> [extra options]" >&2
  exit 1
fi

CAB="$1"
shift

if ! [[ "$CAB" =~ ^[0-9]+$ ]] || [ "$CAB" -lt 1 ] || [ "$CAB" -gt 10 ]; then
  echo "Error: cabinet number must be an integer from 1 to 10 (ADC-01 through ADC-10)." >&2
  exit 1
fi

PORT=$((8100 + CAB))
URL="http://127.0.0.1:${PORT}"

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

# Wait for the cabinet HTTP port in the background, then open the browser
(
  for _ in $(seq 1 60); do
    if python3 -c "import socket, sys; s = socket.socket(); s.settimeout(0.5); sys.exit(0 if s.connect_ex(('127.0.0.1', ${PORT})) == 0 else 1)" 2>/dev/null; then
      open_url "$URL"
      exit 0
    fi
    sleep 0.5
  done
) &

exec python -m adc --cabinet "$CAB" --port "$PORT" "$@"
