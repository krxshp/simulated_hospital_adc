"""M6 CabinetHealth (behaviour-hiding module).

Responsibility: track each registered cabinet's status exactly as the D1
state machine SM-02 draws it (FR-HMS-TRAC-1, FR-HMS-TRAC-2).
Secret: the heartbeat period and the missed-heartbeat limit.

The state machine is the transition table T below: one cell per
(state, event). Every cell says something: a target state, IGNORE, or
ILLEGAL (no change plus a log entry).

Safety invariant (INV-HEALTH-1):
    status(c) in {ONLINE, MAINTENANCE, FAULT}  =>  now - lastRx(c) < OFFLINE_TIMEOUT_S
i.e. the HMS never shows a silent cabinet as healthy.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from hms.decisions.constants import OFFLINE_TIMEOUT_S
from hms.platform.clock import Clock
from hms.platform.event_store import EventStore

# States (SM-02)
OFFLINE = "Offline"
ONLINE = "Online"
MAINTENANCE = "Maintenance"
FAULT = "Fault"
CONNECTED = (ONLINE, MAINTENANCE, FAULT)

# Events
EV_HEARTBEAT = "heartbeat"
EV_NORMAL = "status(Normal)"
EV_MAINTENANCE = "status(Maintenance)"
EV_FAULT = "status(Fault)/faultAlert"
EV_TIMEOUT = "timeout"

IGNORE = "IGNORE"
ILLEGAL = "ILLEGAL"
TO_MODE = "TO_MODE"      # go to the state that matches the reported mode
REFRESH = "REFRESH"      # still alive; if the mode differs, act on that mode

MODE_TO_STATE = {"Normal": ONLINE, "Maintenance": MAINTENANCE, "Fault": FAULT}
MODE_TO_EVENT = {"Normal": EV_NORMAL, "Maintenance": EV_MAINTENANCE, "Fault": EV_FAULT}

#: SM-02 as data. Rows = current state, columns = event.
T: dict[str, dict[str, str]] = {
    OFFLINE: {EV_HEARTBEAT: TO_MODE, EV_NORMAL: IGNORE, EV_MAINTENANCE: IGNORE,
              EV_FAULT: IGNORE, EV_TIMEOUT: IGNORE},
    ONLINE: {EV_HEARTBEAT: REFRESH, EV_NORMAL: IGNORE, EV_MAINTENANCE: MAINTENANCE,
             EV_FAULT: FAULT, EV_TIMEOUT: OFFLINE},
    MAINTENANCE: {EV_HEARTBEAT: REFRESH, EV_NORMAL: ONLINE, EV_MAINTENANCE: IGNORE,
                  EV_FAULT: FAULT, EV_TIMEOUT: OFFLINE},
    # SM-01: an ADC leaves Fault only through Maintenance, so Normal is illegal here.
    FAULT: {EV_HEARTBEAT: REFRESH, EV_NORMAL: ILLEGAL, EV_MAINTENANCE: MAINTENANCE,
            EV_FAULT: IGNORE, EV_TIMEOUT: OFFLINE},
}


@dataclass
class CabinetStatus:
    cabinet_id: str
    location: str
    status: str = OFFLINE
    last_rx: datetime | None = None
    last_status_ts: datetime | None = None
    data_stale: bool = True
    never_connected: bool = True
    queue_length: int = 0


ChangeListener = Callable[[str, str, str], None]   # (cabinetId, old, new)


class CabinetHealth:
    def __init__(self, store: EventStore, clock: Clock):
        self._store, self._clock = store, clock
        self._table = {c.cabinet_id: CabinetStatus(c.cabinet_id, c.location)
                       for c in store.list_cabinets()}
        self._listeners: list[ChangeListener] = []
        self._fresh_listeners: list[Callable[[str], None]] = []

    # ---------------------------------------------------------- exports
    def on_change(self, listener: ChangeListener) -> None:
        self._listeners.append(listener)

    def on_data_fresh(self, listener: Callable[[str], None]) -> None:
        """Called when a reconnected cabinet has finished replaying its queue."""
        self._fresh_listeners.append(listener)

    def on_heartbeat(self, cabinet_id: str, mode: str, queue_length: int, ts: datetime) -> None:
        c = self._get(cabinet_id)
        c.last_rx = self._clock.now()
        c.queue_length = queue_length
        if c.last_status_ts is None or ts >= c.last_status_ts:
            c.last_status_ts = ts      # older replayed STATUS messages are now ignored
        cell = T[c.status][EV_HEARTBEAT]
        if cell == TO_MODE:
            self._enter(c, MODE_TO_STATE[mode], EV_HEARTBEAT)
        elif cell == REFRESH and MODE_TO_STATE[mode] != c.status:
            self._fire(c, MODE_TO_EVENT[mode])
        if queue_length == 0 and c.status != OFFLINE and c.data_stale:
            c.data_stale = False
            for listener in self._fresh_listeners:
                listener(cabinet_id)

    def on_status(self, cabinet_id: str, mode: str, ts: datetime) -> None:
        c = self._get(cabinet_id)
        if c.last_status_ts is not None and ts < c.last_status_ts:
            return                     # an older value never overwrites a newer one
        c.last_status_ts = ts
        c.last_rx = self._clock.now()
        self._fire(c, MODE_TO_EVENT[mode])

    def on_fault_alert(self, cabinet_id: str) -> None:
        self._fire(self._get(cabinet_id), EV_FAULT)

    def check_timeouts(self) -> None:
        now = self._clock.now()
        for c in self._table.values():
            if c.status != OFFLINE and (now - c.last_rx).total_seconds() >= OFFLINE_TIMEOUT_S:
                self._fire(c, EV_TIMEOUT)

    def get_status(self, cabinet_id: str) -> CabinetStatus:
        return self._get(cabinet_id)

    def all(self) -> list[CabinetStatus]:
        return list(self._table.values())

    # ---------------------------------------------------------- secret
    def _get(self, cabinet_id: str) -> CabinetStatus:
        return self._table[cabinet_id]

    def _fire(self, c: CabinetStatus, event: str) -> None:
        cell = T[c.status][event]
        if cell == IGNORE:
            return
        if cell == ILLEGAL:
            self._store.append(c.cabinet_id, None, "FSM_ILLEGAL", self._clock.now(),
                               {"state": c.status, "event": event})
            return
        self._enter(c, cell, event)

    def _enter(self, c: CabinetStatus, new: str, event: str) -> None:
        old = c.status
        if new == old:
            return
        c.status = new
        if new == OFFLINE:
            c.data_stale = True
        if old == OFFLINE:
            c.never_connected = False
        # every state change produces exactly one log entry
        self._store.append(c.cabinet_id, None, "STATUS_CHANGE", self._clock.now(),
                           {"from": old, "to": new, "event": event})
        for listener in self._listeners:
            listener(c.cabinet_id, old, new)
