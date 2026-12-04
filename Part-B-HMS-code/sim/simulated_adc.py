"""Simulated ADC for the demo (not part of the HMS).

Plays up to 10 cabinets against the HMS over the same WebSocket link and
message format a real ADC would use, so the HMS cannot tell the
difference. Type commands to trigger normal and off-normal scenarios.

    python -m sim [--url ws://127.0.0.1:8000/adc] [--count 10]

It follows the ADC side of the alignment doc: heartbeat every 30 s, a
per-cabinet sequence number saved across restarts, and an offline queue
that is replayed in order and only emptied on ACK.
"""
from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import websockets

from hms.decisions.constants import ACK_TIMEOUT_S, HEARTBEAT_PERIOD_S, REPLY_DEADLINE_MS
from hms.platform import message_protocol as mp

STATE_FILE = Path("sim_state.json")
COMPARTMENTS = {"A1": "Morphine", "A2": "Acetaminophen", "A3": "Insulin",
                "A4": "Heparin", "A5": "Ondansetron"}
CAPACITY = 50
SEVERITY = {"DRAWER_UNLOCK_FAIL": "CRITICAL", "DRAWER_LOCK_FAIL": "CRITICAL",
            "FORCED_ENTRY": "CRITICAL", "LOW_STOCK": "LOW", "AUTH_LOCKOUT": "HIGH"}

HELP = """Commands (n = cabinet number 1-10):
  status                         show every simulated cabinet
  alarm n TYPE [comp]            TYPE: DRAWER_UNLOCK_FAIL DRAWER_LOCK_FAIL FORCED_ENTRY LOW_STOCK AUTH_LOCKOUT
  repair n                       technician fixes a fault: Maintenance, self-test, Normal, alarms cleared
  mode n Normal|Maintenance|Fault
  unplug n / plug n              drop / restore the network link (heartbeats stop / resume)
  event n TYPE                   log an event, e.g. event 5 DISPENSE (queued while unplugged)
  login n [BADGE PIN]            e.g. login 1 B-1004 4444  (default: nurse B-1004 4444)
  dispense n [ORDER [BADGE PIN]] e.g. dispense 1 ORD-011  (default nurse B-1004 4444)
  stock n COMP QTY               set a compartment's quantity, e.g. stock 2 A1 3
  lockout n                      send an AUTH_LOCKOUT event (security alarm on the HMS)
  badmsg n                       send malformed JSON
  unknown                        send a message from unregistered cabinet ADC-99
  duplicate n                    resend the last acknowledged message
  help / quit"""


def now() -> datetime:
    return datetime.now(timezone.utc)


def say(cab: str, text: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {cab}: {text}", flush=True)


@dataclass
class Cabinet:
    cid: str
    seq: int = 0
    mode: str = "Normal"
    link_up: bool = True
    ws: object = None
    queue: list = field(default_factory=list)         # sequenced messages awaiting ACK
    last_acked: str | None = None
    alarm_counter: int = 0
    active_alarms: dict = field(default_factory=dict)  # alarmId -> (type, compartment)
    ack_event: asyncio.Event = field(default_factory=asyncio.Event)
    acked_seq: int | None = None
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    pending: dict = field(default_factory=dict)
    synced_users: dict = field(default_factory=dict)
    synced_orders: dict = field(default_factory=dict)
    config: dict = field(default_factory=dict)
    stock: dict = field(default_factory=dict)
    failed_logins: int = 0
    locked_until: datetime | None = None


class Simulator:
    def __init__(self, url: str, count: int):
        self.url = url
        saved = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
        self.cabs = []
        for i in range(1, count + 1):
            cid = f"ADC-{i:02d}"
            st = saved.get(cid, {})
            st = {"seq": st} if isinstance(st, int) else st
            c = Cabinet(cid, seq=st.get("seq", 0), mode=st.get("mode", "Normal"),
                        alarm_counter=st.get("alarmCounter", 0))
            c.active_alarms = {k: tuple(v) for k, v in st.get("alarms", {}).items()}
            c.stock = {comp: CAPACITY for comp in COMPARTMENTS}
            self.cabs.append(c)
        self._req_ids = itertools.count(1)

    # ------------------------------------------------------------ plumbing
    def save(self) -> None:
        """A real ADC keeps its sequence number, mode and alarms across restarts."""
        STATE_FILE.write_text(json.dumps({c.cid: {"seq": c.seq, "mode": c.mode, "alarmCounter": c.alarm_counter,
                                                  "alarms": c.active_alarms}
                                          for c in self.cabs}, indent=1))

    def cab(self, n: str) -> Cabinet:
        return self.cabs[int(n) - 1]

    def queue_msg(self, c: Cabinet, mtype: str, payload: dict) -> None:
        c.seq += 1
        self.save()
        c.queue.append(mp.encode(mtype, c.cid, payload, now(), c.seq))
        c.wake.set()

    async def raw(self, c: Cabinet, text: str) -> bool:
        if not (c.link_up and c.ws):
            return False
        try:
            await c.ws.send(text)
            return True
        except Exception:
            return False

    async def heartbeat(self, c: Cabinet) -> None:
        await self.raw(c, mp.encode(mp.HEARTBEAT, c.cid, {"mode": c.mode, "queueLength": len(c.queue)}, now()))

    async def run_cabinet(self, c: Cabinet) -> None:
        while True:
            if not c.link_up:
                await asyncio.sleep(0.5)
                continue
            try:
                async with websockets.connect(self.url) as ws:
                    c.ws = ws
                    await self.heartbeat(c)
                    for comp in COMPARTMENTS:
                        self.inventory(c, comp)
                    reader = asyncio.create_task(self.reader(c, ws))
                    sender = asyncio.create_task(self.sender(c))
                    beat = asyncio.create_task(self.beats(c))
                    while c.link_up and not reader.done():
                        await asyncio.sleep(0.2)
                    for t in (reader, sender, beat):
                        t.cancel()
                    c.ws = None
            except (OSError, websockets.WebSocketException):
                c.ws = None
                await asyncio.sleep(2)                     # HMS not up yet: retry

    async def beats(self, c: Cabinet) -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_PERIOD_S)
            await self.heartbeat(c)

    async def sender(self, c: Cabinet) -> None:
        """Send queued messages one at a time; remove each only after its ACK (AD-03)."""
        while True:
            if not c.queue:
                c.wake.clear()
                await c.wake.wait()
                continue
            text = c.queue[0]
            seq = json.loads(text)["seq"]
            c.ack_event.clear()
            if not await self.raw(c, text):
                await asyncio.sleep(0.5)
                continue
            try:
                await asyncio.wait_for(c.ack_event.wait(), ACK_TIMEOUT_S)
            except asyncio.TimeoutError:
                say(c.cid, f"no ACK for seq {seq} within {ACK_TIMEOUT_S} s, resending")
                continue
            if c.acked_seq == seq and c.queue and c.queue[0] == text:
                c.queue.pop(0)
                c.last_acked = text
                if not c.queue:
                    await self.heartbeat(c)                # tell the HMS the backlog is empty

    async def reader(self, c: Cabinet, ws) -> None:
        async for text in ws:
            m = mp.parse_outbound(text)
            t, p = m["type"], m["payload"]
            if t == mp.ACK:
                c.acked_seq = p["seq"]
                c.ack_event.set()
            elif t == mp.NACK:
                say(c.cid, f"NACK seq {p['seq']}: {p['reason']}")
                if c.queue and json.loads(c.queue[0])["seq"] == p["seq"]:
                    c.queue.pop(0)                           # kept in our log, not resent
                    c.acked_seq = p["seq"]
                    c.ack_event.set()
            elif t == mp.ALARM_ACK:
                say(c.cid, f"alarm {p['alarmId']} acknowledged by {p['userId']}: local sound silenced, light stays on")
            elif t in (mp.AUTH_RESPONSE, mp.DISPENSE_RESPONSE):
                fut = c.pending.pop(p.get("reqId"), None)
                if fut and not fut.done():
                    fut.set_result(p)
            elif t in (mp.CONFIG, mp.CREDENTIAL_SYNC, mp.SCHEDULE_SYNC):
                say(c.cid, f"got {t} version {p.get('version')}")
                if t == mp.CREDENTIAL_SYNC:
                    c.synced_users = {u["badgeId"]: u for u in p.get("users") or []}
                elif t == mp.SCHEDULE_SYNC:
                    c.synced_orders = {o["orderId"]: o for o in p.get("orders") or []}
                elif t == mp.CONFIG:
                    c.config = p
                await self.raw(c, mp.encode(mp.SYNC_ACK, c.cid,
                                           {"syncType": t, "version": p["version"]}, now()))

    # ------------------------------------------------------------ ADC behaviour
    def set_mode(self, c: Cabinet, mode: str, reason: str = "") -> None:
        if mode != c.mode:
            prev, c.mode = c.mode, mode
            self.queue_msg(c, mp.STATUS, {"mode": mode, "previousMode": prev, "reason": reason})
            say(c.cid, f"mode {prev} -> {mode}")

    def raise_alarm(self, c: Cabinet, atype: str, comp: str | None = None) -> None:
        c.alarm_counter += 1
        alarm_id = f"{c.cid}-A{c.seq + 1}-{c.alarm_counter}"
        c.active_alarms[alarm_id] = (atype, comp)
        self.queue_msg(c, mp.ALARM, {"alarmId": alarm_id, "alarmType": atype,
                                     "severity": SEVERITY.get(atype, "HIGH"), "compartmentId": comp})
        say(c.cid, f"ALARM {atype} ({alarm_id})")
        if SEVERITY.get(atype) == "CRITICAL":
            self.set_mode(c, "Fault", atype)
            say(c.cid, "all compartments locked")

    def clear_alarms(self, c: Cabinet, kinds) -> None:
        for alarm_id, (atype, comp) in list(c.active_alarms.items()):
            if atype in kinds:
                del c.active_alarms[alarm_id]
                self.queue_msg(c, mp.ALARM_CLEARED, {"alarmId": alarm_id, "clearedBy": "ADC"})
                say(c.cid, f"alarm {alarm_id} cleared")

    def event(self, c: Cabinet, event_type: str) -> None:
        self.queue_msg(c, mp.EVENT, {"eventType": event_type, "userId": "U-1004"})
        state = "sent" if c.link_up else "queued (link down)"
        say(c.cid, f"EVENT {event_type} seq {c.seq} {state}")


    def inventory(self, c: Cabinet, comp: str) -> None:
        med = COMPARTMENTS.get(comp, "Unknown")
        qty = int(c.stock.get(comp, CAPACITY))
        self.queue_msg(c, mp.INVENTORY, {
            "compartmentId": comp, "medication": med, "quantity": qty,
            "capacity": CAPACITY, "lotNumber": "L1", "expiryDate": "2027-06-30",
        })
        if qty * 100 < 20 * CAPACITY:
            has = any(a[0] == "LOW_STOCK" and a[1] == comp for a in c.active_alarms.values())
            if not has:
                self.raise_alarm(c, "LOW_STOCK", comp)
        else:
            for alarm_id, (atype, acomp) in list(c.active_alarms.items()):
                if atype == "LOW_STOCK" and acomp == comp:
                    del c.active_alarms[alarm_id]
                    self.queue_msg(c, mp.ALARM_CLEARED, {"alarmId": alarm_id, "clearedBy": "ADC"})
                    say(c.cid, f"alarm {alarm_id} cleared")

    async def request(self, c: Cabinet, mtype: str, payload: dict) -> dict | None:
        req_id = f"{c.cid}-R{next(self._req_ids)}"
        body = {"reqId": req_id, **payload}
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        c.pending[req_id] = fut
        if not await self.raw(c, mp.encode(mtype, c.cid, body, now())):
            c.pending.pop(req_id, None)
            return None
        try:
            return await asyncio.wait_for(fut, REPLY_DEADLINE_MS / 1000)
        except asyncio.TimeoutError:
            c.pending.pop(req_id, None)
            return None

    async def login(self, c: Cabinet, badge: str, pin: str) -> dict | None:
        if c.locked_until and now() < c.locked_until:
            say(c.cid, f"login refused: locked until {c.locked_until.strftime('%H:%M:%S')} UTC")
            return None
        pin_h = mp.hash_pin(badge, pin)
        r = await self.request(c, mp.AUTH_REQUEST, {"badgeId": badge, "pinHash": pin_h})
        source = "HMS"
        if r is None:
            source = "synced list"
            u = c.synced_users.get(badge)
            if u and u.get("active") and u.get("pinHash") == pin_h:
                r = {"result": "ALLOW", "reason": None, "role": u.get("role"), "userId": None}
            else:
                r = {"result": "DENY", "reason": "OFFLINE_DENY"}
        say(c.cid, f"login {badge}: {r['result']} {r.get('reason') or ''} (decided by {source})")
        if r["result"] == "ALLOW":
            c.failed_logins = 0
            self.event(c, "LOGIN")
            return r
        c.failed_logins += 1
        if c.failed_logins >= 3:
            c.locked_until, c.failed_logins = now() + timedelta(minutes=5), 0
            self.queue_msg(c, mp.EVENT, {"eventType": "AUTH_LOCKOUT", "userId": badge,
                                         "outcome": "LOCKED_5_MIN"})
            say(c.cid, "3 failed logins: AUTH_LOCKOUT sent, locked for 5 min")
        return r

    async def dispense(self, c: Cabinet, order_id: str, badge: str, pin: str) -> None:
        if c.mode == "Fault":
            say(c.cid, f"dispense refused locally: cabinet is in {c.mode} mode")
            return
        user = await self.login(c, badge, pin)
        if not user or user.get("result") != "ALLOW":
            say(c.cid, f"dispense {order_id}: refused (login failed)")
            return
        user_id = user.get("userId") or "U-1004"
        r = await self.request(c, mp.DISPENSE_REQUEST, {
            "userId": user_id, "orderId": order_id, "compartmentId": "A1",
        })
        source = "HMS"
        if r is None:
            source = "synced orders"
            r = self.offline_dispense(c, order_id)
        say(c.cid, f"dispense {order_id}: {r['result']} {r.get('reason') or ''} (decided by {source})")
        if r["result"] == "ALLOW":
            self.event(c, "DISPENSE")
            comp = "A1"
            c.stock[comp] = max(0, int(c.stock.get(comp, CAPACITY)) - 1)
            self.inventory(c, comp)

    def offline_dispense(self, c: Cabinet, order_id: str) -> dict:
        order = c.synced_orders.get(order_id)
        if order is None:
            return {"result": "DENY", "reason": "UNKNOWN_ORDER"}
        if order.get("status") in ("CANCELLED", "SUPERSEDED"):
            return {"result": "DENY", "reason": "SCHEDULE_CHANGED"}
        if order.get("status") != "APPROVED":
            return {"result": "DENY", "reason": "NOT_APPROVED"}
        before = int(c.config.get("doseWindowBeforeMin", 15))
        after = int(c.config.get("doseWindowAfterMin", 30))
        try:
            scheduled = datetime.fromisoformat(order["scheduledTime"].replace("Z", "+00:00"))
        except (KeyError, ValueError, TypeError):
            return {"result": "DENY", "reason": "UNKNOWN_ORDER"}
        if now() < scheduled - timedelta(minutes=before) or now() > scheduled + timedelta(minutes=after):
            return {"result": "DENY", "reason": "OUTSIDE_WINDOW"}
        return {"result": "ALLOW", "reason": None}

    def lockout(self, c: Cabinet) -> None:
        self.queue_msg(c, mp.EVENT, {"eventType": "AUTH_LOCKOUT", "userId": "unknown",
                                     "outcome": "LOCKED_5_MIN"})
        say(c.cid, "EVENT AUTH_LOCKOUT sent")

        # ------------------------------------------------------------ commands
    async def command(self, line: str) -> bool:
        parts = line.split()
        if not parts:
            return True
        cmd, args = parts[0].lower(), parts[1:]
        try:
            if cmd == "help":
                print(HELP)
            elif cmd == "quit":
                return False
            elif cmd == "status":
                for c in self.cabs:
                    print(f"  {c.cid}: mode={c.mode} link={'up' if c.link_up else 'DOWN'} "
                          f"queued={len(c.queue)} seq={c.seq} alarms={len(c.active_alarms)}")
            elif cmd == "alarm":
                self.raise_alarm(self.cab(args[0]), args[1].upper(), args[2] if len(args) > 2 else None)
            elif cmd == "repair":
                c = self.cab(args[0])
                self.set_mode(c, "Maintenance", "technician")
                say(c.cid, "self-test passed")
                self.clear_alarms(c, {"DRAWER_UNLOCK_FAIL", "DRAWER_LOCK_FAIL", "FORCED_ENTRY"})
                self.set_mode(c, "Normal", "maintenance ended")
            elif cmd == "mode":
                self.set_mode(self.cab(args[0]), args[1].capitalize())
            elif cmd == "unplug":
                c = self.cab(args[0])
                c.link_up = False
                if c.ws:
                    await c.ws.close()
                say(c.cid, "network link DOWN: heartbeats stop, events queue locally")
            elif cmd == "plug":
                c = self.cab(args[0])
                c.link_up = True
                say(c.cid, f"network link restored: replaying {len(c.queue)} queued message(s)")
            elif cmd == "event":
                self.event(self.cab(args[0]), args[1].upper())
            elif cmd == "login":
                badge, pin = (args[1], args[2]) if len(args) >= 3 else ("B-1004", "4444")
                await self.login(self.cab(args[0]), badge, pin)
            elif cmd == "dispense":
                order = args[1] if len(args) >= 2 else "ORD-011"
                badge, pin = (args[2], args[3]) if len(args) >= 4 else ("B-1004", "4444")
                await self.dispense(self.cab(args[0]), order, badge, pin)
            elif cmd == "stock":
                c, comp = self.cab(args[0]), args[1].upper()
                c.stock[comp] = int(args[2])
                self.inventory(c, comp)
                say(c.cid, f"{comp} now holds {c.stock[comp]} of {CAPACITY}")
            elif cmd == "lockout":
                self.lockout(self.cab(args[0]))
            elif cmd == "badmsg":
                c = self.cab(args[0])
                await self.raw(c, "{this is not json")
                say(c.cid, "sent a malformed message")
            elif cmd == "unknown":
                async with websockets.connect(self.url) as ws:
                    await ws.send(mp.encode(mp.EVENT, "ADC-99", {"eventType": "DISPENSE"}, now(), 1))
                    print("  HMS replied:", await asyncio.wait_for(ws.recv(), 2))
            elif cmd == "duplicate":
                c = self.cab(args[0])
                if c.last_acked:
                    await self.raw(c, c.last_acked)
                    say(c.cid, f"resent seq {json.loads(c.last_acked)['seq']} (duplicate)")
            else:
                print("Unknown command. Type help.")
        except (IndexError, ValueError, KeyError) as e:
            print(f"Could not run that ({e}). Type help.")
        return True

    async def main(self) -> None:
        for c in self.cabs:
            asyncio.create_task(self.run_cabinet(c))
        print(f"Simulating {len(self.cabs)} cabinets against {self.url}. Type help for commands.")
        loop = asyncio.get_running_loop()
        lines: asyncio.Queue = asyncio.Queue()

        def read_stdin():
            while True:
                try:
                    line = input()
                except EOFError:
                    line = "quit"
                loop.call_soon_threadsafe(lines.put_nowait, line)
                if line.strip() == "quit":
                    return

        threading.Thread(target=read_stdin, daemon=True).start()
        while await self.command(await lines.get()):
            pass


def main() -> None:
    ap = argparse.ArgumentParser(description="Simulated ADC cabinets for the HMS demo")
    ap.add_argument("--url", default="ws://127.0.0.1:8000/adc")
    ap.add_argument("--count", type=int, default=10)
    args = ap.parse_args()
    asyncio.run(Simulator(args.url, args.count).main())


if __name__ == "__main__":
    main()
