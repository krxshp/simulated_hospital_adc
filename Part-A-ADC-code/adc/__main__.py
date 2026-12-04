"""Entry point: python -m adc --cabinet N [--port 810N] [--hms-url ws://127.0.0.1:8000/adc]"""
from __future__ import annotations

import argparse
import sys

import uvicorn

from adc.app import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="3K04 Automated Dispensing Cabinet (ADC) Web App")
    parser.add_argument(
        "--cabinet",
        type=int,
        required=True,
        help="Cabinet number from 1 to 10 (maps to ADC-01 .. ADC-10)",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=None, help="HTTP port (default: 8100 + cabinet)")
    parser.add_argument("--hms-url", default="ws://127.0.0.1:8000/adc", help="HMS WebSocket URL")
    parser.add_argument("--state-dir", default="adc_state", help="Directory for per-cabinet state files")
    parser.add_argument("--reset", action="store_true", help="Reset this cabinet's saved state file")
    args = parser.parse_args()

    if args.cabinet < 1 or args.cabinet > 10:
        print("Error: cabinet number must be between 1 and 10 (ADC-01 .. ADC-10).", file=sys.stderr)
        sys.exit(1)

    cabinet_id = f"ADC-{args.cabinet:02d}"
    port = args.port if args.port is not None else 8100 + args.cabinet

    print(f"Cabinet {cabinet_id} UI: http://{args.host}:{port}   HMS link: {args.hms_url}", flush=True)
    app = create_app(
        cabinet_id=cabinet_id,
        hms_url=args.hms_url,
        state_dir=args.state_dir,
        reset=args.reset,
    )
    uvicorn.run(app, host=args.host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
