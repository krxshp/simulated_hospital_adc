"""Run the Monitoring System:  python -m hms  [--port 8000] [--db hms.db] [--reset]"""
import argparse
import os

import uvicorn

from hms.app import create_app


def main() -> None:
    ap = argparse.ArgumentParser(description="3K04 Hospital Monitoring System")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--db", default="hms.db", help="SQLite file for the audit store")
    ap.add_argument("--reset", action="store_true", help="delete the audit store and start fresh")
    args = ap.parse_args()
    if args.reset and os.path.exists(args.db):
        os.remove(args.db)
    print(f"Dashboard: http://{args.host}:{args.port}   ADC link: ws://{args.host}:{args.port}/adc")
    uvicorn.run(create_app(args.db), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
