"""M2 MessageProtocol (platform-hiding module).

Secret: the message format. Nothing outside this module knows that
messages are JSON, what the envelope looks like, or how PINs are hashed.
Changing to HL7/FHIR later means rewriting only this file.

Envelope: {"v": 1, "type": ..., "cabinetId": ..., "seq": ..., "ts": ..., "payload": {...}}
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime

from hms.decisions.constants import PROTOCOL_VERSION
from hms.platform.clock import iso, parse_iso

# ADC -> HMS
HEARTBEAT = "HEARTBEAT"
STATUS = "STATUS"
EVENT = "EVENT"
ALARM = "ALARM"
ALARM_CLEARED = "ALARM_CLEARED"
INVENTORY = "INVENTORY"
AUTH_REQUEST = "AUTH_REQUEST"
DISPENSE_REQUEST = "DISPENSE_REQUEST"
SYNC_ACK = "SYNC_ACK"
# HMS -> ADC
ACK = "ACK"
NACK = "NACK"
AUTH_RESPONSE = "AUTH_RESPONSE"
DISPENSE_RESPONSE = "DISPENSE_RESPONSE"
ALARM_ACK = "ALARM_ACK"
CREDENTIAL_SYNC = "CREDENTIAL_SYNC"
SCHEDULE_SYNC = "SCHEDULE_SYNC"
CONFIG = "CONFIG"

# NACK reasons
MALFORMED = "MALFORMED"
UNSUPPORTED_VERSION = "UNSUPPORTED_VERSION"
UNKNOWN_CABINET = "UNKNOWN_CABINET"

MODES = {"Normal", "Maintenance", "Fault"}

#: Messages the ADC numbers and the HMS must ACK.
SEQUENCED = frozenset({STATUS, EVENT, ALARM, ALARM_CLEARED, INVENTORY})

#: Required payload fields per inbound type.
_REQUIRED = {
    HEARTBEAT: ("mode", "queueLength"),
    STATUS: ("mode",),
    EVENT: ("eventType",),
    ALARM: ("alarmId", "alarmType", "severity"),
    ALARM_CLEARED: ("alarmId",),
    INVENTORY: ("compartmentId", "medication", "quantity", "capacity"),
    AUTH_REQUEST: ("reqId", "badgeId", "pinHash"),
    DISPENSE_REQUEST: ("reqId", "userId", "orderId", "compartmentId"),
    SYNC_ACK: ("syncType", "version"),
}
INBOUND_TYPES = frozenset(_REQUIRED)


@dataclass(frozen=True)
class Message:
    type: str
    cabinet_id: str
    seq: int | None
    ts: datetime
    payload: dict = field(default_factory=dict)


@dataclass(frozen=True)
class DecodeError:
    reason: str
    cabinet_id: str | None = None
    seq: int | None = None


def hash_pin(badge_id: str, pin: str) -> str:
    """SHA-256 of 'badgeId:pin'. The alignment doc does not name a hash, so this
    is the scheme the HMS and the simulated ADC both use. PINs never go on the wire.
    """
    return hashlib.sha256(f"{badge_id}:{pin}".encode()).hexdigest()


def decode(text: str) -> Message | DecodeError:
    """Turn raw text from an ADC into a Message, or say why it is not valid."""
    try:
        obj = json.loads(text)
    except (ValueError, TypeError):
        return DecodeError(MALFORMED)
    if not isinstance(obj, dict):
        return DecodeError(MALFORMED)
    cab, seq = obj.get("cabinetId"), obj.get("seq")
    seq = seq if isinstance(seq, int) and not isinstance(seq, bool) else None
    if obj.get("v") != PROTOCOL_VERSION:
        return DecodeError(UNSUPPORTED_VERSION, cab, seq)
    mtype, payload = obj.get("type"), obj.get("payload")
    if mtype not in INBOUND_TYPES or not isinstance(cab, str) or not isinstance(payload, dict):
        return DecodeError(MALFORMED, cab, seq)
    if any(f not in payload for f in _REQUIRED[mtype]):
        return DecodeError(MALFORMED, cab, seq)
    if mtype in SEQUENCED and (seq is None or seq < 1):
        return DecodeError(MALFORMED, cab, seq)
    if mtype in (HEARTBEAT, STATUS) and payload["mode"] not in MODES:
        return DecodeError(MALFORMED, cab, seq)
    try:
        ts = parse_iso(obj["ts"])
    except (KeyError, ValueError, TypeError, AttributeError):
        return DecodeError(MALFORMED, cab, seq)
    return Message(mtype, cab, seq if mtype in SEQUENCED else None, ts, payload)


def encode(mtype: str, cabinet_id: str | None, payload: dict, ts: datetime,
           seq: int | None = None) -> str:
    """Build the wire text for any message (also used by the simulated ADC)."""
    return json.dumps({"v": PROTOCOL_VERSION, "type": mtype, "cabinetId": cabinet_id,
                       "seq": seq, "ts": iso(ts), "payload": payload}, default=str)


def parse_outbound(text: str) -> dict:
    """Read an HMS -> ADC message (used by the simulated ADC and tests)."""
    return json.loads(text)


# Convenience encoders for what the HMS sends ---------------------------------
def encode_ack(cabinet_id: str, seq: int, ts: datetime) -> str:
    return encode(ACK, cabinet_id, {"seq": seq}, ts)


def encode_nack(cabinet_id: str | None, seq: int | None, reason: str, ts: datetime) -> str:
    return encode(NACK, cabinet_id, {"seq": seq, "reason": reason}, ts)


def encode_alarm_ack(cabinet_id: str, alarm_id: str, user_id: str, ts: datetime) -> str:
    return encode(ALARM_ACK, cabinet_id, {"alarmId": alarm_id, "userId": user_id}, ts)


def encode_auth_response(cabinet_id: str, req_id: str, decision: dict, ts: datetime) -> str:
    return encode(AUTH_RESPONSE, cabinet_id, {
        "reqId": req_id,
        "result": decision["result"],
        "userId": decision.get("userId"),
        "role": decision.get("role"),
        "reason": decision.get("reason"),
    }, ts)


def encode_dispense_response(cabinet_id: str, req_id: str, decision: dict, ts: datetime) -> str:
    return encode(DISPENSE_RESPONSE, cabinet_id, {
        "reqId": req_id,
        "result": decision["result"],
        "reason": decision.get("reason"),
        "scheduleVersion": decision.get("scheduleVersion"),
    }, ts)


def encode_sync(cabinet_id: str, sync_type: str, version: int, fields: dict, ts: datetime) -> str:
    """fields are the catalogue payload fields other than version."""
    return encode(sync_type, cabinet_id, {"version": version, **fields}, ts)

