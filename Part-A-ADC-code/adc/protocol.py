"""Wire protocol helpers matching the HMS message_protocol and constants."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

PROTOCOL_VERSION = 1

# Default timing and policy constants (overridden by HMS CONFIG sync)
DEFAULT_HEARTBEAT_PERIOD_S = 30
ACK_TIMEOUT_S = 5.0
REPLY_DEADLINE_S = 1.0
DEFAULT_DOSE_WINDOW_BEFORE_MIN = 15
DEFAULT_DOSE_WINDOW_AFTER_MIN = 30
DEFAULT_LOW_STOCK_PCT = 20
DEFAULT_STALE_AFTER_H = 24
LOCKOUT_ATTEMPTS = 3
LOCKOUT_MINUTES = 5

# ADC -> HMS message types
HEARTBEAT = "HEARTBEAT"
STATUS = "STATUS"
EVENT = "EVENT"
ALARM = "ALARM"
ALARM_CLEARED = "ALARM_CLEARED"
INVENTORY = "INVENTORY"
AUTH_REQUEST = "AUTH_REQUEST"
DISPENSE_REQUEST = "DISPENSE_REQUEST"
SYNC_ACK = "SYNC_ACK"

# HMS -> ADC message types
ACK = "ACK"
NACK = "NACK"
AUTH_RESPONSE = "AUTH_RESPONSE"
DISPENSE_RESPONSE = "DISPENSE_RESPONSE"
ALARM_ACK = "ALARM_ACK"
CREDENTIAL_SYNC = "CREDENTIAL_SYNC"
SCHEDULE_SYNC = "SCHEDULE_SYNC"
CONFIG = "CONFIG"

# Sequenced message types
SEQUENCED = frozenset({STATUS, EVENT, ALARM, ALARM_CLEARED, INVENTORY})

# Alarm types and severities
HARDWARE_FAULTS = ("DRAWER_UNLOCK_FAIL", "DRAWER_LOCK_FAIL", "FORCED_ENTRY")
ALARM_SEVERITY = {
    "DRAWER_UNLOCK_FAIL": "CRITICAL",
    "DRAWER_LOCK_FAIL": "CRITICAL",
    "FORCED_ENTRY": "CRITICAL",
    "LOW_STOCK": "LOW",
    "AUTH_LOCKOUT": "HIGH",
}

# Staff roles matching HMS directory.py
CAN_USE_CABINET = frozenset({
    "Ward Nurse",
    "Charge Nurse",
    "Clinical Pharmacist",
    "Technician",
})
CAN_DISPENSE = frozenset({
    "Ward Nurse",
    "Charge Nurse",
    "Clinical Pharmacist",
})

# Compartment layout matching HMS seed.py and sim/simulated_adc.py
COMPARTMENTS = {
    "A1": {"medication": "Morphine", "dose": "2 mg", "capacity": 50, "lotNumber": "LOT-A1", "expiryDate": "2027-06-30"},
    "A2": {"medication": "Acetaminophen", "dose": "500 mg", "capacity": 50, "lotNumber": "LOT-A2", "expiryDate": "2027-06-30"},
    "A3": {"medication": "Insulin", "dose": "10 units", "capacity": 50, "lotNumber": "LOT-A3", "expiryDate": "2027-06-30"},
    "A4": {"medication": "Heparin", "dose": "5000 units", "capacity": 50, "lotNumber": "LOT-A4", "expiryDate": "2027-06-30"},
    "A5": {"medication": "Ondansetron", "dose": "4 mg", "capacity": 50, "lotNumber": "LOT-A5", "expiryDate": "2027-06-30"},
}
MED_TO_COMPARTMENT = {info["medication"]: comp for comp, info in COMPARTMENTS.items()}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    """UTC ISO-8601 text with milliseconds, e.g. 2026-11-05T17:02:15.123Z."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def parse_iso(text: str) -> datetime:
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def hash_pin(badge_id: str, pin: str) -> str:
    """SHA-256 hex digest of 'badgeId:pin' matching HMS hash_pin()."""
    return hashlib.sha256(f"{badge_id}:{pin}".encode("utf-8")).hexdigest()


def encode(mtype: str, cabinet_id: str, payload: dict, ts: datetime, seq: int | None = None) -> str:
    return json.dumps({
        "v": PROTOCOL_VERSION,
        "type": mtype,
        "cabinetId": cabinet_id,
        "seq": seq,
        "ts": iso(ts),
        "payload": payload,
    })


def decode_outbound(text: str) -> dict:
    return json.loads(text)
