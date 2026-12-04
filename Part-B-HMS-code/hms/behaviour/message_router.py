"""M8 MessageRouter (behaviour-hiding module).

Responsibility: receive every ADC message and decide what happens to it
(FR-HMS-COMM-1, FR-HMS-COMM-2, FR-HMS-LOG-1; HMS side of AD-03 and AD-04).
Secret: the dispatch order - validate, store, acknowledge, then act.

Function table for on_raw (every message matches exactly one row):
    R1 cannot be decoded                         -> NACK(reason), log, no state change
    R2 decoded, cabinet not registered           -> NACK(UNKNOWN_CABINET), log
    R3 registered, HEARTBEAT                     -> CabinetHealth.on_heartbeat, no ACK
    R4 registered, sequenced, seq already stored -> re-ACK, no state change
    R5 registered, sequenced, seq new            -> store, ACK, then apply effect
    R6 registered, AUTH/DISPENSE_REQUEST         -> decide, reply, log
    R7 registered, SYNC_ACK                      -> record applied version

Invariant INV-RTR-1: an ACK for (cabinet, seq) is sent only if the
EventStore already holds (cabinet, seq).
"""
from __future__ import annotations

from hms.behaviour.alarm_manager import AUTH_LOCKOUT, COMM_LOSS, CRITICAL, HIGH, AlarmManager
from hms.behaviour.cabinet_health import OFFLINE, CabinetHealth
from hms.behaviour.directory import Directory
from hms.platform import message_protocol as mp
from hms.platform.adc_transport import AdcTransport
from hms.platform.clock import Clock
from hms.platform.event_store import DUPLICATE, EventStore


class MessageRouter:
    def __init__(self, transport: AdcTransport, store: EventStore, clock: Clock,
                 health: CabinetHealth, alarms: AlarmManager, directory: Directory):
        self._transport, self._store, self._clock = transport, store, clock
        self._health, self._alarms, self._directory = health, alarms, directory
        self._conn_of: dict[str, int] = {}          # cabinetId -> connection
        self.last_rule: str | None = None           # which row ran (for tests and demo log)

    # ---------------------------------------------------------- exports
    def start(self) -> None:
        self._transport.start(self.on_raw, self.on_closed)
        self._health.on_change(self._on_status_change)
        self._health.on_data_fresh(self._alarms.clear_comm_loss)
        self._alarms.set_alarm_ack_sender(self._send_alarm_ack)

    def tick(self) -> None:
        """Called every HEALTH_CHECK_PERIOD_S by the application."""
        self._health.check_timeouts()

    def on_raw(self, conn_id: int, text: str) -> None:
        now = self._clock.now()
        msg = mp.decode(text)
        if isinstance(msg, mp.DecodeError):                                    # R1
            self._reply(conn_id, mp.encode_nack(msg.cabinet_id, msg.seq, msg.reason, now))
            self._store.append(None, None, "REJECTED", now,
                               {"reason": msg.reason, "text": text[:500], "row": "R1"})
            self.last_rule = "R1"
            return
        if self._store.get_cabinet(msg.cabinet_id) is None:                    # R2
            self._reply(conn_id, mp.encode_nack(msg.cabinet_id, msg.seq, mp.UNKNOWN_CABINET, now))
            self._store.append(None, None, "REJECTED", now,
                               {"reason": mp.UNKNOWN_CABINET, "cabinetId": msg.cabinet_id, "row": "R2"})
            self.last_rule = "R2"
            return
        is_new_link = self._conn_of.get(msg.cabinet_id) != conn_id
        self._conn_of[msg.cabinet_id] = conn_id
        self._handle(conn_id, msg)
        if is_new_link:
            self._push_syncs(msg.cabinet_id)

    def _handle(self, conn_id: int, msg: mp.Message) -> None:
        now = self._clock.now()

        if msg.type == mp.HEARTBEAT:                                           # R3
            self._health.on_heartbeat(msg.cabinet_id, msg.payload["mode"],
                                      int(msg.payload["queueLength"]), msg.ts)
            self.last_rule = "R3"
            return

        if msg.type in mp.SEQUENCED:
            stored = self._store.append(msg.cabinet_id, msg.seq, msg.type, msg.ts, msg.payload)
            self._reply(conn_id, mp.encode_ack(msg.cabinet_id, msg.seq, now))   # after store
            if stored == DUPLICATE:                                            # R4
                self.last_rule = "R4"
                return
            self.last_rule = "R5"                                              # R5
            self._apply_effect(msg)
            return

        if msg.type in (mp.AUTH_REQUEST, mp.DISPENSE_REQUEST):                 # R6
            if msg.type == mp.AUTH_REQUEST:
                decision = self._directory.verify_credentials(msg.payload)
                text = mp.encode_auth_response(msg.cabinet_id, msg.payload["reqId"],
                                               decision, self._clock.now())
            else:
                decision = self._directory.authorize_dispense(msg.cabinet_id, msg.payload)
                text = mp.encode_dispense_response(msg.cabinet_id, msg.payload["reqId"],
                                                   decision, self._clock.now())
            self._reply(conn_id, text)
            logged = {k: v for k, v in msg.payload.items() if k != "pinHash"}
            self._store.append(msg.cabinet_id, None, msg.type + "_DECISION", msg.ts,
                               {"request": logged, "decision": decision})
            self.last_rule = "R6"
            return

        if msg.type == mp.SYNC_ACK:                                            # R7
            self._store.append(msg.cabinet_id, None, "SYNC_APPLIED", now,
                               {"syncType": msg.payload["syncType"],
                                "version": msg.payload["version"]})
            self.last_rule = "R7"

    def on_closed(self, conn_id: int) -> None:
        # The status changes only on timeout (SM-02), not on a closed socket.
        for cab, c in list(self._conn_of.items()):
            if c == conn_id:
                del self._conn_of[cab]

    # ---------------------------------------------------------- secret
    def _apply_effect(self, msg: mp.Message) -> None:
        p, c = msg.payload, msg.cabinet_id
        if msg.type == mp.STATUS:
            self._health.on_status(c, p["mode"], msg.ts)
        elif msg.type == mp.ALARM:
            self._alarms.raise_alarm(c, p["alarmId"], p["alarmType"], p["severity"], msg.ts,
                                     p.get("compartmentId"))
            if p["severity"] == CRITICAL:
                self._health.on_fault_alert(c)
        elif msg.type == mp.ALARM_CLEARED:
            self._alarms.clear(c, p["alarmId"])
        elif msg.type == mp.INVENTORY:
            self._directory.update_inventory(c, p, msg.ts)
        elif msg.type == mp.EVENT and p["eventType"] == AUTH_LOCKOUT:
            self._alarms.raise_hms_alarm(c, AUTH_LOCKOUT, HIGH)
        # any other EVENT is stored only (history, FR-HMS-LOG-1)

    def _on_status_change(self, cabinet_id: str, old: str, new: str) -> None:
        if new == OFFLINE:
            self._alarms.raise_hms_alarm(cabinet_id, COMM_LOSS, HIGH)

    def _reply(self, conn_id: int, text: str) -> None:
        self._transport.send(conn_id, text)     # False = link down; the ADC will resend

    def _send_to_cabinet(self, cabinet_id: str, text: str) -> bool:
        conn = self._conn_of.get(cabinet_id)
        return conn is not None and self._transport.send(conn, text)

    def _send_alarm_ack(self, cabinet_id: str, alarm_id: str, user_id: str) -> None:
        self._send_to_cabinet(cabinet_id, mp.encode_alarm_ack(cabinet_id, alarm_id, user_id,
                                                              self._clock.now()))

    def _push_syncs(self, cabinet_id: str) -> None:
        """Push versioned credentials, schedule and config on connect (alignment doc)."""
        d, now = self._directory, self._clock.now()
        self._send_to_cabinet(cabinet_id, mp.encode_sync(
            cabinet_id, mp.CREDENTIAL_SYNC, d.credential_version,
            {"users": d.credential_list()}, now))
        self._send_to_cabinet(cabinet_id, mp.encode_sync(
            cabinet_id, mp.SCHEDULE_SYNC, d.schedule_version,
            {"orders": d.orders_payload(cabinet_id)}, now))
        self._send_to_cabinet(cabinet_id, mp.encode_sync(
            cabinet_id, mp.CONFIG, d.config_version, d.config_fields(), now))
