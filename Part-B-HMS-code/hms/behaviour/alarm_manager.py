"""M7 AlarmManager (behaviour-hiding module).

Responsibility: the alarm lifecycle and routing (FR-HMS-FAUL-1,
FR-HMS-ALM-1, NFR-HMS-SEC-1, AD-04).
Secret: severity rules and who is notified for each alarm type.

Lifecycle table (rows = state, columns = event):
    state          raise      acknowledge(user)              clear
    (none)         -> RAISED  ILLEGAL (UNKNOWN_ALARM)         ILLEGAL (logged)
    RAISED         IGNORE     -> ACKNOWLEDGED, ALARM_ACK sent -> CLEARED
    ACKNOWLEDGED   IGNORE     IGNORE                          -> CLEARED
    CLEARED        IGNORE     IGNORE                          IGNORE

Invariants:
    INV-ALM-1  every RAISED CRITICAL alarm is in active().
    INV-ALM-2  no alarm is ever deleted; cleared alarms stay in history().
    INV-ALM-3  only the ADC (or reconnection, for COMM_LOSS) clears an alarm;
               an operator can only acknowledge.
Every change is written to the EventStore as an ALARM_STATE snapshot, so
active alarms survive an HMS restart.
"""
from __future__ import annotations

import itertools
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Callable

from hms.platform.clock import Clock, iso, parse_iso
from hms.platform.event_store import EventStore

RAISED, ACKNOWLEDGED, CLEARED = "RAISED", "ACKNOWLEDGED", "CLEARED"
CRITICAL, HIGH, LOW = "CRITICAL", "HIGH", "LOW"
_SEVERITY_ORDER = {CRITICAL: 0, HIGH: 1, LOW: 2}

COMM_LOSS = "COMM_LOSS"
AUTH_LOCKOUT = "AUTH_LOCKOUT"
LOW_STOCK = "LOW_STOCK"

OK, UNKNOWN_ALARM = "ok", "UNKNOWN_ALARM"

MAINTENANCE_TEAM, PHARMACY, CHARGE_NURSE_DESK = "Maintenance", "Pharmacy", "Charge nurse"
_ROUTES = {
    "DRAWER_UNLOCK_FAIL": [MAINTENANCE_TEAM],
    "DRAWER_LOCK_FAIL": [MAINTENANCE_TEAM],
    "FORCED_ENTRY": [MAINTENANCE_TEAM, CHARGE_NURSE_DESK],
    LOW_STOCK: [PHARMACY],
    AUTH_LOCKOUT: [CHARGE_NURSE_DESK],
    COMM_LOSS: [MAINTENANCE_TEAM, CHARGE_NURSE_DESK],
}


@dataclass
class Alarm:
    alarm_id: str
    cabinet_id: str
    alarm_type: str
    severity: str
    state: str
    raised_at: datetime
    compartment_id: str | None = None
    notified: tuple = ()
    acknowledged_by: str | None = None
    acknowledged_at: datetime | None = None
    cleared_at: datetime | None = None

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("raised_at", "acknowledged_at", "cleared_at"):
            d[k] = iso(d[k]) if d[k] else None
        d["notified"] = list(self.notified)
        return d


class AlarmManager:
    def __init__(self, store: EventStore, clock: Clock):
        self._store, self._clock = store, clock
        self._alarms: dict[str, Alarm] = {}
        self._listeners: list[Callable[[Alarm], None]] = []
        self._send_alarm_ack: Callable[[str, str, str], None] = lambda c, a, u: None
        self._hms_ids = itertools.count(1)
        self._rebuild()

    # ---------------------------------------------------------- exports
    def set_alarm_ack_sender(self, sender: Callable[[str, str, str], None]) -> None:
        """MessageRouter registers how ALARM_ACK reaches a cabinet (keeps USES acyclic)."""
        self._send_alarm_ack = sender

    def on_change(self, listener: Callable[[Alarm], None]) -> None:
        self._listeners.append(listener)

    def raise_alarm(self, cabinet_id: str, alarm_id: str, alarm_type: str, severity: str,
                    ts: datetime, compartment_id: str | None = None) -> Alarm | None:
        if alarm_id in self._alarms:
            return None                                   # duplicate raise: IGNORE
        a = Alarm(alarm_id, cabinet_id, alarm_type, severity, RAISED, ts, compartment_id,
                  tuple(_ROUTES.get(alarm_type, [MAINTENANCE_TEAM])))
        self._alarms[alarm_id] = a
        self._changed(a, "raised")
        return a

    def raise_hms_alarm(self, cabinet_id: str, alarm_type: str, severity: str) -> Alarm:
        """Alarms the HMS creates itself (COMM_LOSS, AUTH_LOCKOUT)."""
        alarm_id = f"HMS-{cabinet_id}-{alarm_type}-{next(self._hms_ids)}"
        while alarm_id in self._alarms:
            alarm_id = f"HMS-{cabinet_id}-{alarm_type}-{next(self._hms_ids)}"
        return self.raise_alarm(cabinet_id, alarm_id, alarm_type, severity, self._clock.now())

    def acknowledge(self, alarm_id: str, user_id: str) -> str:
        a = self._alarms.get(alarm_id)
        if a is None:
            return UNKNOWN_ALARM
        if a.state != RAISED:
            return OK                                     # IGNORE
        a.state, a.acknowledged_by, a.acknowledged_at = ACKNOWLEDGED, user_id, self._clock.now()
        self._changed(a, "acknowledged")
        if not alarm_id.startswith("HMS-"):
            self._send_alarm_ack(a.cabinet_id, alarm_id, user_id)
        return OK

    def clear(self, cabinet_id: str, alarm_id: str) -> None:
        a = self._alarms.get(alarm_id)
        if a is None or a.cabinet_id != cabinet_id:
            self._store.append(cabinet_id, None, "ALARM_CLEAR_UNKNOWN", self._clock.now(),
                               {"alarmId": alarm_id})
            return
        if a.state == CLEARED:
            return
        a.state, a.cleared_at = CLEARED, self._clock.now()
        self._changed(a, "cleared")

    def clear_comm_loss(self, cabinet_id: str) -> None:
        for a in list(self._alarms.values()):
            if a.cabinet_id == cabinet_id and a.alarm_type == COMM_LOSS and a.state != CLEARED:
                self.clear(cabinet_id, a.alarm_id)

    def active(self) -> list[Alarm]:
        live = [a for a in self._alarms.values() if a.state != CLEARED]
        return sorted(live, key=lambda a: (_SEVERITY_ORDER.get(a.severity, 9), a.raised_at))

    def history(self, cabinet_id: str | None = None) -> list[Alarm]:
        return sorted((a for a in self._alarms.values()
                       if cabinet_id is None or a.cabinet_id == cabinet_id),
                      key=lambda a: a.raised_at, reverse=True)

    def get(self, alarm_id: str) -> Alarm | None:
        return self._alarms.get(alarm_id)

    # ---------------------------------------------------------- secret
    def _changed(self, a: Alarm, what: str) -> None:
        self._store.append(a.cabinet_id, None, "ALARM_STATE", self._clock.now(),
                           {"change": what, **a.to_dict()})
        for listener in self._listeners:
            listener(a)

    def _rebuild(self) -> None:
        """Restore alarms from their last snapshot, so a restart hides nothing."""
        for e in self._store.query(types=["ALARM_STATE"], limit=1_000_000):
            p = e.payload
            self._alarms[p["alarm_id"]] = Alarm(
                p["alarm_id"], p["cabinet_id"], p["alarm_type"], p["severity"], p["state"],
                parse_iso(p["raised_at"]), p.get("compartment_id"), tuple(p.get("notified", [])),
                p.get("acknowledged_by"),
                parse_iso(p["acknowledged_at"]) if p.get("acknowledged_at") else None,
                parse_iso(p["cleared_at"]) if p.get("cleared_at") else None)
