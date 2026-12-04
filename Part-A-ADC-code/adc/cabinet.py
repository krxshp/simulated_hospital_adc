"""Core ADC cabinet state machine, WebSocket client, offline queue, and nurse actions."""
from __future__ import annotations

import asyncio
import itertools
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import websockets

from adc import protocol as mp


class AdcCabinet:
    """Manages one Automated Dispensing Cabinet (ADC-01 .. ADC-10)."""

    def __init__(
        self,
        cabinet_id: str,
        hms_url: str = "ws://127.0.0.1:8000/adc",
        state_dir: Path | str = "adc_state",
        reset: bool = False,
    ) -> None:
        self.cabinet_id = cabinet_id
        self.hms_url = hms_url
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.state_dir / f"{cabinet_id}.json"

        # Persisted cabinet state
        self.seq: int = 0
        self.mode: str = "Normal"
        self.alarm_counter: int = 0
        self.active_alarms: dict[str, dict[str, Any]] = {}
        self.stock: dict[str, int] = {
            comp: info["capacity"] for comp, info in mp.COMPARTMENTS.items()
        }
        self.queue: list[str] = []
        self.nacks: list[dict[str, Any]] = []

        # Compartment latches (SR-ADC-02/03). Not persisted: every latch is
        # LOCKED at power-up. stuck_latches is the hardware stand-in for a
        # latch that will not re-engage (used by tests and fault demos).
        self.locks: dict[str, str] = {comp: "LOCKED" for comp in mp.COMPARTMENTS}
        self.stuck_latches: set[str] = set()

        # Synced data from HMS
        self.synced_users: dict[str, dict[str, Any]] = {}
        self.credential_version: int | None = None
        self.synced_orders: dict[str, dict[str, Any]] = {}
        self.schedule_version: int | None = None
        self.schedule_synced_at: str | None = None
        self.config: dict[str, Any] = {
            "heartbeatPeriodS": mp.DEFAULT_HEARTBEAT_PERIOD_S,
            "doseWindowBeforeMin": mp.DEFAULT_DOSE_WINDOW_BEFORE_MIN,
            "doseWindowAfterMin": mp.DEFAULT_DOSE_WINDOW_AFTER_MIN,
            "lowStockPct": mp.DEFAULT_LOW_STOCK_PCT,
            "staleAfterH": mp.DEFAULT_STALE_AFTER_H,
        }
        self.config_version: int | None = None
        self.known_user_ids: dict[str, str] = {}

        # Auth and lockout state
        self.current_user: dict[str, Any] | None = None
        self.failed_logins: int = 0
        self.locked_until: str | None = None

        # Runtime link and async primitives
        self.link_up: bool = True
        self.ws: Any = None
        self.last_connected_at: str | None = None
        self.last_heartbeat_at: str | None = None
        self.activity: list[dict[str, Any]] = []

        self._req_ids = itertools.count(1)
        self._pending: dict[str, asyncio.Future] = {}
        self._ack_event: asyncio.Event | None = None
        self._acked_seq: int | None = None
        self._wake: asyncio.Event | None = None
        self._stop_event: asyncio.Event | None = None
        self._runner_task: asyncio.Task | None = None

        if reset and self.state_path.exists():
            self.state_path.unlink()
        self._load_state()

    # ------------------------------------------------------------ persistence
    def _load_state(self) -> None:
        if not self.state_path.exists():
            return
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.seq = int(data.get("seq", 0))
        mode = data.get("mode", "Normal")
        self.mode = mode if mode in ("Normal", "Maintenance", "Fault") else "Normal"
        self.alarm_counter = int(data.get("alarmCounter", 0))
        self.active_alarms = data.get("activeAlarms", {})
        saved_stock = data.get("stock", {})
        for comp, info in mp.COMPARTMENTS.items():
            if comp in saved_stock:
                self.stock[comp] = max(0, min(info["capacity"], int(saved_stock[comp])))
        self.queue = list(data.get("queue", []))
        self.nacks = list(data.get("nacks", []))[-50:]
        self.synced_users = data.get("syncedUsers", {})
        self.credential_version = data.get("credentialVersion")
        self.synced_orders = data.get("syncedOrders", {})
        self.schedule_version = data.get("scheduleVersion")
        self.schedule_synced_at = data.get("scheduleSyncedAt")
        if isinstance(data.get("config"), dict):
            self.config.update(data["config"])
        self.config_version = data.get("configVersion")
        self.known_user_ids = data.get("knownUserIds", {})
        self.failed_logins = int(data.get("failedLogins", 0))
        self.locked_until = data.get("lockedUntil")

    def _save_state(self) -> None:
        payload = {
            "cabinetId": self.cabinet_id,
            "seq": self.seq,
            "mode": self.mode,
            "alarmCounter": self.alarm_counter,
            "activeAlarms": self.active_alarms,
            "stock": self.stock,
            "queue": self.queue,
            "nacks": self.nacks[-50:],
            "syncedUsers": self.synced_users,
            "credentialVersion": self.credential_version,
            "syncedOrders": self.synced_orders,
            "scheduleVersion": self.schedule_version,
            "scheduleSyncedAt": self.schedule_synced_at,
            "config": self.config,
            "configVersion": self.config_version,
            "knownUserIds": self.known_user_ids,
            "failedLogins": self.failed_logins,
            "lockedUntil": self.locked_until,
        }
        tmp_path = self.state_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp_path, self.state_path)

    def _log(self, category: str, message: str) -> None:
        self.activity.insert(0, {
            "ts": mp.iso(mp.utc_now()),
            "category": category,
            "message": message,
        })
        if len(self.activity) > 60:
            self.activity = self.activity[:60]

    # ------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        self._ack_event = asyncio.Event()
        self._wake = asyncio.Event()
        self._stop_event = asyncio.Event()
        self._runner_task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        if self._stop_event:
            self._stop_event.set()
        if self.ws is not None:
            try:
                await self.ws.close()
            except Exception:
                pass
            self.ws = None
        if self._runner_task:
            self._runner_task.cancel()
            try:
                await self._runner_task
            except asyncio.CancelledError:
                pass
            self._runner_task = None

    # ------------------------------------------------------------ wire I/O
    def _queue_sequenced(self, mtype: str, payload: dict[str, Any]) -> int:
        self.seq += 1
        seq = self.seq
        text = mp.encode(mtype, self.cabinet_id, payload, mp.utc_now(), seq)
        self.queue.append(text)
        self._save_state()
        if self._wake is not None:
            self._wake.set()
        return seq

    async def _send_raw(self, text: str) -> bool:
        if not self.link_up or self.ws is None:
            return False
        try:
            await self.ws.send(text)
            return True
        except Exception:
            return False

    async def send_heartbeat(self) -> bool:
        text = mp.encode(
            mp.HEARTBEAT,
            self.cabinet_id,
            {"mode": self.mode, "queueLength": len(self.queue)},
            mp.utc_now(),
        )
        ok = await self._send_raw(text)
        if ok:
            self.last_heartbeat_at = mp.iso(mp.utc_now())
        return ok

    async def _run_loop(self) -> None:
        while self._stop_event and not self._stop_event.is_set():
            if not self.link_up:
                await asyncio.sleep(0.2)
                continue
            try:
                async with websockets.connect(self.hms_url) as ws:
                    self.ws = ws
                    self.last_connected_at = mp.iso(mp.utc_now())
                    self._log("LINK", f"Connected to HMS at {self.hms_url}")

                    # 1. Send heartbeat first so HMS registers this cabinet and pushes syncs
                    await self.send_heartbeat()

                    # 2. Queue full inventory snapshot (joins behind any existing offline queue)
                    self._queue_inventory_snapshot()

                    reader_task = asyncio.create_task(self._reader(ws))
                    sender_task = asyncio.create_task(self._sender())
                    beat_task = asyncio.create_task(self._heartbeat_loop())

                    try:
                        while (
                            self.link_up
                            and self._stop_event
                            and not self._stop_event.is_set()
                            and not reader_task.done()
                        ):
                            await asyncio.sleep(0.15)
                    finally:
                        for task in (reader_task, sender_task, beat_task):
                            task.cancel()
                        await asyncio.gather(
                            reader_task, sender_task, beat_task, return_exceptions=True
                        )
                        self.ws = None
                        if self.link_up and self._stop_event and not self._stop_event.is_set():
                            self._log("LINK", "Connection lost, reconnecting...")
            except (OSError, websockets.WebSocketException):
                self.ws = None
                await asyncio.sleep(2.0)

    async def _heartbeat_loop(self) -> None:
        while True:
            period = max(5, int(self.config.get("heartbeatPeriodS", mp.DEFAULT_HEARTBEAT_PERIOD_S)))
            await asyncio.sleep(period)
            await self.send_heartbeat()

    async def _sender(self) -> None:
        """Send queued sequenced messages one at a time, deleting only on ACK."""
        assert self._wake is not None and self._ack_event is not None
        while True:
            if not self.queue:
                self._wake.clear()
                await self._wake.wait()
                continue
            text = self.queue[0]
            msg = json.loads(text)
            seq = msg["seq"]
            mtype = msg["type"]
            self._ack_event.clear()
            if not await self._send_raw(text):
                await asyncio.sleep(0.3)
                continue
            try:
                await asyncio.wait_for(self._ack_event.wait(), mp.ACK_TIMEOUT_S)
            except asyncio.TimeoutError:
                self._log("QUEUE", f"No ACK for seq {seq} ({mtype}) within 5 s, resending")
                continue
            if self._acked_seq == seq and self.queue and self.queue[0] == text:
                self.queue.pop(0)
                self._save_state()
                if not self.queue:
                    # Notify HMS immediately that queueLength is 0 so stale/COMM_LOSS clear
                    await self.send_heartbeat()

    async def _reader(self, ws: Any) -> None:
        assert self._ack_event is not None
        async for text in ws:
            msg = mp.decode_outbound(text)
            mtype = msg.get("type")
            payload = msg.get("payload") or {}

            if mtype == mp.ACK:
                self._acked_seq = payload.get("seq")
                self._ack_event.set()
            elif mtype == mp.NACK:
                nack_seq = payload.get("seq")
                reason = payload.get("reason")
                self._log("NACK", f"HMS rejected seq {nack_seq}: {reason}")
                self.nacks.append({
                    "ts": mp.iso(mp.utc_now()),
                    "seq": nack_seq,
                    "reason": reason,
                })
                if self.queue and json.loads(self.queue[0]).get("seq") == nack_seq:
                    self.queue.pop(0)
                    self._acked_seq = nack_seq
                    self._ack_event.set()
                self._save_state()
            elif mtype == mp.ALARM_ACK:
                alarm_id = payload.get("alarmId")
                user_id = payload.get("userId", "Operator")
                if alarm_id in self.active_alarms:
                    self.active_alarms[alarm_id]["acknowledged"] = True
                    self.active_alarms[alarm_id]["acknowledgedBy"] = user_id
                    self.active_alarms[alarm_id]["soundSilenced"] = True
                    self._save_state()
                self._log(
                    "ALARM",
                    f"Alarm {alarm_id} acknowledged by {user_id} (local sound silenced, visual alert active)",
                )
            elif mtype in (mp.AUTH_RESPONSE, mp.DISPENSE_RESPONSE):
                req_id = payload.get("reqId")
                fut = self._pending.pop(req_id, None)
                if fut is not None and not fut.done():
                    fut.set_result(payload)
            elif mtype == mp.CREDENTIAL_SYNC:
                users = payload.get("users") or []
                self.synced_users = {u["badgeId"]: u for u in users if "badgeId" in u}
                self.credential_version = payload.get("version")
                self._save_state()
                await self._send_sync_ack(mp.CREDENTIAL_SYNC, self.credential_version)
                self._log("SYNC", f"Applied CREDENTIAL_SYNC v{self.credential_version} ({len(self.synced_users)} users)")
            elif mtype == mp.SCHEDULE_SYNC:
                orders = payload.get("orders") or []
                self.synced_orders = {o["orderId"]: o for o in orders if "orderId" in o}
                self.schedule_version = payload.get("version")
                self.schedule_synced_at = mp.iso(mp.utc_now())
                self._save_state()
                await self._send_sync_ack(mp.SCHEDULE_SYNC, self.schedule_version)
                self._log("SYNC", f"Applied SCHEDULE_SYNC v{self.schedule_version} ({len(self.synced_orders)} orders)")
            elif mtype == mp.CONFIG:
                for key in (
                    "heartbeatPeriodS",
                    "doseWindowBeforeMin",
                    "doseWindowAfterMin",
                    "lowStockPct",
                    "staleAfterH",
                ):
                    if key in payload:
                        self.config[key] = payload[key]
                self.config_version = payload.get("version")
                self._save_state()
                await self._send_sync_ack(mp.CONFIG, self.config_version)
                self._log("SYNC", f"Applied CONFIG v{self.config_version}")

    async def _send_sync_ack(self, sync_type: str, version: Any) -> None:
        text = mp.encode(
            mp.SYNC_ACK,
            self.cabinet_id,
            {"syncType": sync_type, "version": version},
            mp.utc_now(),
        )
        await self._send_raw(text)

    async def _request(self, mtype: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        req_id = f"{self.cabinet_id}-R{next(self._req_ids)}"
        body = {"reqId": req_id, **payload}
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self._pending[req_id] = fut
        sent = await self._send_raw(mp.encode(mtype, self.cabinet_id, body, mp.utc_now()))
        if not sent:
            self._pending.pop(req_id, None)
            return None
        try:
            return await asyncio.wait_for(fut, mp.REPLY_DEADLINE_S)
        except asyncio.TimeoutError:
            self._pending.pop(req_id, None)
            return None

    # ------------------------------------------------------------ cabinet logic
    def _set_mode(self, new_mode: str, reason: str = "") -> None:
        if new_mode == self.mode:
            return
        prev = self.mode
        self.mode = new_mode
        seq = self._queue_sequenced(
            mp.STATUS,
            {"mode": new_mode, "previousMode": prev, "reason": reason},
        )
        self._log("STATUS", f"Mode {prev} -> {new_mode} (seq {seq})")

    def _raise_alarm(self, alarm_type: str, compartment_id: str | None = None) -> dict[str, Any]:
        severity = mp.ALARM_SEVERITY.get(alarm_type, "HIGH")
        self.alarm_counter += 1
        alarm_id = f"{self.cabinet_id}-A{self.seq + 1}-{self.alarm_counter}"
        alarm_rec = {
            "alarmId": alarm_id,
            "alarmType": alarm_type,
            "severity": severity,
            "compartmentId": compartment_id,
            "raisedAt": mp.iso(mp.utc_now()),
            "acknowledged": False,
            "acknowledgedBy": None,
            "soundSilenced": False,
        }
        self.active_alarms[alarm_id] = alarm_rec
        payload: dict[str, Any] = {
            "alarmId": alarm_id,
            "alarmType": alarm_type,
            "severity": severity,
        }
        if compartment_id:
            payload["compartmentId"] = compartment_id
        seq = self._queue_sequenced(mp.ALARM, payload)
        self._log("ALARM", f"Raised {alarm_type} ({severity}) {alarm_id} (seq {seq})")
        if severity == "CRITICAL":
            self._lock_all()
            self._set_mode("Fault", alarm_type)
            self._log("SAFETY", "All compartments locked due to CRITICAL fault")
        return alarm_rec

    def _lock_all(self) -> None:
        """Drive every latch to LOCKED (fail-safe). A stuck latch stays FAULT."""
        for comp in self.locks:
            self.locks[comp] = "FAULT" if comp in self.stuck_latches else "LOCKED"

    def _unlock(self, comp: str) -> None:
        self.locks[comp] = "UNLOCKED"
        self._log("LOCK", f"Compartment {comp} unlocked")

    def _relock(self, comp: str) -> bool:
        """Drawer closed: re-engage the latch and confirm it. False if it will not lock."""
        if comp in self.stuck_latches:
            self.locks[comp] = "FAULT"
            return False
        self.locks[comp] = "LOCKED"
        self._log("LOCK", f"Compartment {comp} locked (confirmed)")
        return True

    def _clear_alarm(self, alarm_id: str, cleared_by: str) -> None:
        if alarm_id not in self.active_alarms:
            return
        del self.active_alarms[alarm_id]
        seq = self._queue_sequenced(
            mp.ALARM_CLEARED,
            {"alarmId": alarm_id, "clearedBy": cleared_by},
        )
        self._log("ALARM", f"Cleared {alarm_id} by {cleared_by} (seq {seq})")

    def _queue_inventory_for(self, comp: str, cleared_by: str = "ADC") -> int:
        info = mp.COMPARTMENTS[comp]
        qty = int(self.stock.get(comp, info["capacity"]))
        cap = int(info["capacity"])
        seq = self._queue_sequenced(
            mp.INVENTORY,
            {
                "compartmentId": comp,
                "medication": info["medication"],
                "quantity": qty,
                "capacity": cap,
                "lotNumber": info["lotNumber"],
                "expiryDate": info["expiryDate"],
            },
        )
        low_pct = int(self.config.get("lowStockPct", mp.DEFAULT_LOW_STOCK_PCT))
        is_low = cap > 0 and (qty * 100 < low_pct * cap)
        existing_low = [
            aid
            for aid, a in self.active_alarms.items()
            if a["alarmType"] == "LOW_STOCK" and a.get("compartmentId") == comp
        ]
        if is_low and not existing_low:
            self._raise_alarm("LOW_STOCK", comp)
        elif not is_low and existing_low:
            for aid in existing_low:
                self._clear_alarm(aid, cleared_by)
        return seq

    def _queue_inventory_snapshot(self) -> None:
        for comp in mp.COMPARTMENTS:
            self._queue_inventory_for(comp)

    def _is_locked_out(self) -> tuple[bool, int]:
        if not self.locked_until:
            return False, 0
        until = mp.parse_iso(self.locked_until)
        remaining = int((until - mp.utc_now()).total_seconds())
        if remaining > 0:
            return True, remaining
        self.locked_until = None
        self._save_state()
        return False, 0

    def _order_window_status(self, order: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
        now = now or mp.utc_now()
        before = int(self.config.get("doseWindowBeforeMin", mp.DEFAULT_DOSE_WINDOW_BEFORE_MIN))
        after = int(self.config.get("doseWindowAfterMin", mp.DEFAULT_DOSE_WINDOW_AFTER_MIN))
        try:
            sched = mp.parse_iso(order["scheduledTime"])
        except (KeyError, ValueError, TypeError):
            return {"inWindow": False, "windowLabel": "INVALID_TIME"}
        start = sched - timedelta(minutes=before)
        end = sched + timedelta(minutes=after)
        in_window = start <= now <= end
        if in_window:
            label = "IN WINDOW"
        elif now < start:
            mins = int((start - now).total_seconds() // 60) + 1
            label = f"Early ({mins}m)"
        else:
            mins = int((now - end).total_seconds() // 60) + 1
            label = f"Late ({mins}m)"
        return {"inWindow": in_window, "windowLabel": label}

    # ------------------------------------------------------------ nurse actions
    async def login(self, badge_id: str, pin: str) -> dict[str, Any]:
        badge_id = badge_id.strip()
        pin = pin.strip()
        locked, remaining = self._is_locked_out()
        if locked:
            return {
                "result": "DENY",
                "reason": "AUTH_LOCKOUT",
                "message": f"Login locked for {remaining} s after 3 failed attempts.",
                "decidedBy": "ADC",
            }
        if not badge_id or not pin:
            return {
                "result": "DENY",
                "reason": "MISSING_CREDENTIALS",
                "message": "Enter both Badge ID and PIN.",
                "decidedBy": "ADC",
            }

        pin_h = mp.hash_pin(badge_id, pin)
        resp = await self._request(mp.AUTH_REQUEST, {"badgeId": badge_id, "pinHash": pin_h})
        decided_by = "HMS"

        if resp is None:
            decided_by = "offline synced credentials"
            user = self.synced_users.get(badge_id)
            if user is None:
                resp = {"result": "DENY", "reason": "UNKNOWN_USER"}
            elif not user.get("active"):
                resp = {"result": "DENY", "reason": "INACTIVE"}
            elif user.get("pinHash") != pin_h:
                resp = {"result": "DENY", "reason": "BAD_PIN"}
            elif user.get("role") not in mp.CAN_USE_CABINET:
                resp = {"result": "DENY", "reason": "ROLE_NOT_PERMITTED"}
            else:
                resp = {
                    "result": "ALLOW",
                    "reason": None,
                    "userId": self.known_user_ids.get(badge_id, badge_id),
                    "role": user.get("role"),
                }

        if resp.get("result") == "ALLOW":
            self.failed_logins = 0
            user_id = resp.get("userId") or self.known_user_ids.get(badge_id, badge_id)
            if resp.get("userId"):
                self.known_user_ids[badge_id] = resp["userId"]
            self.current_user = {
                "badgeId": badge_id,
                "userId": user_id,
                "role": resp.get("role"),
                "decidedBy": decided_by,
            }
            self._save_state()
            seq = self._queue_sequenced(
                mp.EVENT,
                {"eventType": "LOGIN", "userId": user_id, "outcome": "ALLOW"},
            )
            self._log("AUTH", f"LOGIN ALLOW for {badge_id} ({user_id}, {resp.get('role')}) via {decided_by} (seq {seq})")
            return {
                "result": "ALLOW",
                "userId": user_id,
                "badgeId": badge_id,
                "role": resp.get("role"),
                "reason": None,
                "decidedBy": decided_by,
            }

        # Failed login handling (3 attempts -> 5 minute lockout)
        self.failed_logins += 1
        reason = resp.get("reason") or "DENY"
        if self.failed_logins >= mp.LOCKOUT_ATTEMPTS:
            until = mp.utc_now() + timedelta(minutes=mp.LOCKOUT_MINUTES)
            self.locked_until = mp.iso(until)
            self.failed_logins = 0
            self._save_state()
            seq = self._queue_sequenced(
                mp.EVENT,
                {"eventType": "AUTH_LOCKOUT", "userId": badge_id, "outcome": "LOCKED_5_MIN"},
            )
            self._log("AUTH", f"3 failed logins: AUTH_LOCKOUT sent (seq {seq}), locked 5 min")
            return {
                "result": "DENY",
                "reason": "AUTH_LOCKOUT",
                "message": "3 failed login attempts. Cabinet locked for 5 minutes.",
                "decidedBy": decided_by,
            }

        self._save_state()
        left = mp.LOCKOUT_ATTEMPTS - self.failed_logins
        self._log("AUTH", f"LOGIN DENY for {badge_id}: {reason} via {decided_by} ({left} tries left)")
        return {
            "result": "DENY",
            "reason": reason,
            "message": f"Login denied ({reason}). {left} attempt(s) remaining before lockout.",
            "decidedBy": decided_by,
        }

    def logout(self) -> dict[str, Any]:
        if not self.current_user:
            return {"ok": True, "message": "No active user session."}
        uid = self.current_user["userId"]
        seq = self._queue_sequenced(
            mp.EVENT,
            {"eventType": "LOGOUT", "userId": uid, "outcome": "LOGGED_OUT"},
        )
        self.current_user = None
        self._log("AUTH", f"LOGOUT {uid} (seq {seq})")
        return {"ok": True, "userId": uid, "seq": seq}

    def _offline_dispense_check(self, order_id: str) -> dict[str, Any]:
        if not self.schedule_synced_at:
            return {"result": "DENY", "reason": "STALE_SCHEDULE"}
        stale_h = float(self.config.get("staleAfterH", mp.DEFAULT_STALE_AFTER_H))
        age_h = (mp.utc_now() - mp.parse_iso(self.schedule_synced_at)).total_seconds() / 3600.0
        if age_h >= stale_h:          # exactly 24 h old is already stale (T-ADC-05)
            return {"result": "DENY", "reason": "STALE_SCHEDULE"}

        assert self.current_user is not None
        if self.current_user.get("role") not in mp.CAN_DISPENSE:
            return {"result": "DENY", "reason": "ROLE_NOT_PERMITTED"}

        order = self.synced_orders.get(order_id)
        if order is None:
            return {"result": "DENY", "reason": "UNKNOWN_ORDER"}
        if order.get("status") in ("CANCELLED", "SUPERSEDED"):
            return {"result": "DENY", "reason": "SCHEDULE_CHANGED"}
        if order.get("status") != "APPROVED":
            return {"result": "DENY", "reason": "NOT_APPROVED"}

        win = self._order_window_status(order)
        if not win["inWindow"]:
            return {"result": "DENY", "reason": "OUTSIDE_WINDOW"}

        return {
            "result": "ALLOW",
            "reason": None,
            "scheduleVersion": self.schedule_version,
        }

    async def dispense(
        self,
        order_id: str,
        compartment_id: str | None = None,
    ) -> dict[str, Any]:
        order_id = order_id.strip()
        if self.mode == "Fault":
            return {
                "result": "DENY",
                "reason": "CABINET_IN_FAULT",
                "message": "Cabinet is in Fault mode. All compartments are locked.",
                "decidedBy": "ADC",
            }
        if self.mode == "Maintenance":
            return {
                "result": "DENY",
                "reason": "CABINET_IN_MAINTENANCE",
                "message": "Cabinet is in Maintenance mode.",
                "decidedBy": "ADC",
            }
        if not self.current_user:
            return {
                "result": "DENY",
                "reason": "NOT_LOGGED_IN",
                "message": "Log in with badge and PIN before dispensing.",
                "decidedBy": "ADC",
            }

        order = self.synced_orders.get(order_id)
        comp = compartment_id
        if not comp:
            if order and order.get("medication") in mp.MED_TO_COMPARTMENT:
                comp = mp.MED_TO_COMPARTMENT[order["medication"]]
            else:
                comp = "A1"
        if comp not in mp.COMPARTMENTS:
            return {
                "result": "DENY",
                "reason": "UNKNOWN_COMPARTMENT",
                "message": f"Unknown compartment {comp}.",
                "decidedBy": "ADC",
            }
        if self.stock.get(comp, 0) <= 0:
            return {
                "result": "DENY",
                "reason": "OUT_OF_STOCK",
                "message": f"Compartment {comp} is empty.",
                "decidedBy": "ADC",
            }

        user_id = self.current_user["userId"]
        resp = await self._request(
            mp.DISPENSE_REQUEST,
            {"userId": user_id, "orderId": order_id, "compartmentId": comp},
        )
        decided_by = "HMS"
        if resp is None:
            decided_by = "offline synced schedule"
            resp = self._offline_dispense_check(order_id)

        if resp.get("result") == "ALLOW":
            # Only the ordered compartment opens; stock and the DISPENSE event
            # are recorded only once the latch is confirmed locked again.
            self._unlock(comp)
            if not self._relock(comp):
                self._raise_alarm("DRAWER_LOCK_FAIL", comp)
                self._log("DISPENSE", f"{order_id}: {comp} did not lock after closing; stock not changed")
                return {
                    "result": "DENY",
                    "reason": "DRAWER_LOCK_FAIL",
                    "message": f"Compartment {comp} did not lock. Cabinet in Fault mode.",
                    "orderId": order_id,
                    "compartmentId": comp,
                    "decidedBy": "ADC",
                }
            med = order["medication"] if order else mp.COMPARTMENTS[comp]["medication"]
            dose = order["dose"] if order else mp.COMPARTMENTS[comp]["dose"]
            patient_id = order["patientId"] if order else None
            ev_payload: dict[str, Any] = {
                "eventType": "DISPENSE",
                "userId": user_id,
                "orderId": order_id,
                "medication": med,
                "dose": dose,
                "quantity": 1,
                "compartmentId": comp,
                "outcome": "ALLOW",
            }
            if patient_id:
                ev_payload["patientId"] = patient_id
            ev_seq = self._queue_sequenced(mp.EVENT, ev_payload)

            self.stock[comp] = max(0, self.stock.get(comp, 0) - 1)
            self._save_state()
            inv_seq = self._queue_inventory_for(comp, cleared_by=user_id)
            self._log(
                "DISPENSE",
                f"ALLOW {order_id} ({med} from {comp}) via {decided_by} (event seq {ev_seq}, inv seq {inv_seq})",
            )
            return {
                "result": "ALLOW",
                "reason": None,
                "orderId": order_id,
                "compartmentId": comp,
                "medication": med,
                "remainingQuantity": self.stock[comp],
                "scheduleVersion": resp.get("scheduleVersion"),
                "decidedBy": decided_by,
                "eventSeq": ev_seq,
                "inventorySeq": inv_seq,
            }

        reason = resp.get("reason") or "DENY"
        self._log("DISPENSE", f"DENY {order_id}: {reason} via {decided_by}")
        return {
            "result": "DENY",
            "reason": reason,
            "orderId": order_id,
            "compartmentId": comp,
            "decidedBy": decided_by,
        }

    def return_or_waste(self, compartment_id: str, quantity: int = 1, action: str = "RETURN") -> dict[str, Any]:
        if self.mode == "Fault":
            return {"ok": False, "error": "Cabinet is in Fault mode. Compartments are locked."}
        if compartment_id not in mp.COMPARTMENTS:
            return {"ok": False, "error": f"Unknown compartment {compartment_id}."}
        qty = max(1, int(quantity))
        info = mp.COMPARTMENTS[compartment_id]
        user_id = self.current_user["userId"] if self.current_user else "U-1234"
        act = action.upper()

        if act == "WASTE":
            self.stock[compartment_id] = max(0, self.stock.get(compartment_id, 0) - qty)
            outcome = "WASTED"
        else:
            self.stock[compartment_id] = min(info["capacity"], self.stock.get(compartment_id, 0) + qty)
            outcome = "RETURNED"

        self._save_state()
        ev_seq = self._queue_sequenced(
            mp.EVENT,
            {
                "eventType": "RETURN",
                "userId": user_id,
                "medication": info["medication"],
                "dose": info["dose"],
                "quantity": qty,
                "compartmentId": compartment_id,
                "outcome": outcome,
            },
        )
        inv_seq = self._queue_inventory_for(compartment_id, cleared_by=user_id)
        self._log("RETURN", f"{outcome} {qty} x {info['medication']} ({compartment_id}) (seq {ev_seq})")
        return {
            "ok": True,
            "compartmentId": compartment_id,
            "quantity": self.stock[compartment_id],
            "outcome": outcome,
            "eventSeq": ev_seq,
            "inventorySeq": inv_seq,
        }

    def restock(self, compartment_id: str, quantity: int | None = None, delta: int | None = None) -> dict[str, Any]:
        if compartment_id not in mp.COMPARTMENTS:
            return {"ok": False, "error": f"Unknown compartment {compartment_id}."}
        info = mp.COMPARTMENTS[compartment_id]
        cap = info["capacity"]
        cur = self.stock.get(compartment_id, cap)
        if quantity is not None:
            new_qty = max(0, min(cap, int(quantity)))
        elif delta is not None:
            new_qty = max(0, min(cap, cur + int(delta)))
        else:
            new_qty = cap

        user_id = self.current_user["userId"] if self.current_user else "U-1234"
        self.stock[compartment_id] = new_qty
        self._save_state()
        ev_seq = self._queue_sequenced(
            mp.EVENT,
            {
                "eventType": "RESTOCK",
                "userId": user_id,
                "medication": info["medication"],
                "dose": info["dose"],
                "quantity": new_qty,
                "compartmentId": compartment_id,
                "outcome": "RESTOCKED",
            },
        )
        inv_seq = self._queue_inventory_for(compartment_id, cleared_by=user_id)
        self._log("RESTOCK", f"Compartment {compartment_id} ({info['medication']}) set to {new_qty}/{cap} (seq {ev_seq})")
        return {
            "ok": True,
            "compartmentId": compartment_id,
            "quantity": new_qty,
            "capacity": cap,
            "eventSeq": ev_seq,
            "inventorySeq": inv_seq,
        }

    def report_fault(self, alarm_type: str = "DRAWER_UNLOCK_FAIL", compartment_id: str | None = None) -> dict[str, Any]:
        atype = alarm_type.strip().upper()
        if atype not in mp.HARDWARE_FAULTS:
            return {"ok": False, "error": f"Unsupported fault type: {atype}"}
        comp = compartment_id if compartment_id in mp.COMPARTMENTS else None
        alarm = self._raise_alarm(atype, comp)
        return {"ok": True, "alarm": alarm, "mode": self.mode}

    def repair_and_clear(self) -> dict[str, Any]:
        """Follow SM-01/SM-02: Fault -> Maintenance -> self-test -> ALARM_CLEARED -> Normal."""
        user_id = self.current_user["userId"] if self.current_user else "Technician"
        if self.mode != "Maintenance":
            self._set_mode("Maintenance", "technician repair")
        self._queue_sequenced(
            mp.EVENT,
            {"eventType": "MAINTENANCE_START", "userId": user_id, "outcome": "STARTED"},
        )
        self.stuck_latches.clear()
        self._lock_all()
        self._log("REPAIR", "Running hardware self-test... PASSED (all latches lock)")
        cleared_ids = []
        for aid, alarm in list(self.active_alarms.items()):
            if alarm["alarmType"] in mp.HARDWARE_FAULTS:
                self._clear_alarm(aid, user_id)
                cleared_ids.append(aid)
        self._queue_sequenced(
            mp.EVENT,
            {"eventType": "MAINTENANCE_END", "userId": user_id, "outcome": "SELF_TEST_PASSED"},
        )
        self._set_mode("Normal", "maintenance ended")
        self._log("REPAIR", "Compartments unlocked, cabinet returned to Normal")
        return {"ok": True, "clearedAlarms": cleared_ids, "mode": self.mode}

    def alarm_sounding(self) -> bool:
        """The local alarm sounds while any non-LOW alarm is active and not yet silenced."""
        return any(
            a.get("severity") != "LOW" and not a.get("soundSilenced")
            for a in self.active_alarms.values()
        )

    def silence_alarm(self) -> dict[str, Any]:
        """Silence the local sound at the cabinet; the visual alert stays until repair."""
        user_id = self.current_user["userId"] if self.current_user else "Operator"
        silenced = []
        for aid, a in self.active_alarms.items():
            if a.get("severity") != "LOW" and not a.get("soundSilenced"):
                a["soundSilenced"] = True
                silenced.append(aid)
        if silenced:
            self._save_state()
            self._log("ALARM", f"Alarm sound silenced at the cabinet by {user_id} (visual alert active)")
        return {"ok": True, "silenced": silenced}

    async def set_link(self, up: bool) -> dict[str, Any]:
        if up:
            self.link_up = True
            self._log("LINK", f"Link restored (plugged in); {len(self.queue)} message(s) queued for replay")
        else:
            self.link_up = False
            if self.ws is not None:
                try:
                    await self.ws.close()
                except Exception:
                    pass
                self.ws = None
            self._log("LINK", "Link dropped (unplugged); heartbeats stopped, sequenced messages will queue")
        return {"ok": True, "linkUp": self.link_up, "queueLength": len(self.queue)}

    def record_custom_event(self, event_type: str, note: str = "") -> dict[str, Any]:
        etype = event_type.strip().upper()
        user_id = self.current_user["userId"] if self.current_user else "U-1234"
        payload: dict[str, Any] = {"eventType": etype, "userId": user_id}
        if note:
            payload["outcome"] = note
        seq = self._queue_sequenced(mp.EVENT, payload)
        self._log("EVENT", f"Queued EVENT {etype} (seq {seq})")
        return {"ok": True, "seq": seq, "queueLength": len(self.queue)}

    # ------------------------------------------------------------ UI state view
    def get_state(self) -> dict[str, Any]:
        if not self.link_up:
            conn_status = "link down"
        elif self.ws is not None:
            conn_status = "connected"
        else:
            conn_status = "reconnecting"

        hms_mapped = "Online" if self.mode == "Normal" else self.mode
        locked, lock_remaining = self._is_locked_out()
        low_pct = int(self.config.get("lowStockPct", mp.DEFAULT_LOW_STOCK_PCT))

        inventory = []
        for comp, info in mp.COMPARTMENTS.items():
            qty = int(self.stock.get(comp, info["capacity"]))
            cap = int(info["capacity"])
            pct = round((qty / cap) * 100) if cap > 0 else 0
            inventory.append({
                "compartmentId": comp,
                "medication": info["medication"],
                "dose": info["dose"],
                "quantity": qty,
                "capacity": cap,
                "pct": pct,
                "lowStock": cap > 0 and (qty * 100 < low_pct * cap),
                "lotNumber": info["lotNumber"],
                "expiryDate": info["expiryDate"],
            })

        now = mp.utc_now()
        orders = []
        for oid, o in sorted(self.synced_orders.items()):
            win = self._order_window_status(o, now)
            comp = mp.MED_TO_COMPARTMENT.get(o.get("medication", ""), "A1")
            orders.append({
                **o,
                "compartmentId": comp,
                "inWindow": win["inWindow"],
                "windowLabel": win["windowLabel"],
                "dueNow": o.get("status") == "APPROVED" and win["inWindow"],
            })

        return {
            "cabinetId": self.cabinet_id,
            "hmsUrl": self.hms_url,
            "connectionStatus": conn_status,
            "linkUp": self.link_up,
            "mode": self.mode,
            "hmsMappedStatus": hms_mapped,
            "compartmentsLocked": all(v == "LOCKED" for v in self.locks.values()),
            "locks": dict(self.locks),
            "seq": self.seq,
            "queueLength": len(self.queue),
            "currentUser": self.current_user,
            "lockedOut": locked,
            "lockoutRemainingS": lock_remaining,
            "failedLogins": self.failed_logins,
            "activeAlarms": list(self.active_alarms.values()),
            "alarmSounding": self.alarm_sounding(),
            "inventory": inventory,
            "orders": orders,
            "sync": {
                "credentialVersion": self.credential_version,
                "credentialCount": len(self.synced_users),
                "scheduleVersion": self.schedule_version,
                "scheduleSyncedAt": self.schedule_synced_at,
                "configVersion": self.config_version,
                "config": self.config,
            },
            "lastConnectedAt": self.last_connected_at,
            "lastHeartbeatAt": self.last_heartbeat_at,
            "activity": self.activity[:30],
            "serverTime": mp.iso(now),
        }
