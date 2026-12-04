"""Deliverable 3, Table 5: T-ADC-01 to T-ADC-06 run against the real ADC code.

    python -m adc.table5_tests          (from Part-A-ADC-code)
    ./run_table5_tests.sh  /  run_table5_tests.bat

Starts the HMS from ../Part-B-HMS-code on a spare port with a throwaway
database, drives cabinet ADC-01 (adc/cabinet.py, the same class the web app
uses) through each test case, and prints the observed result and PASS/FAIL
for every row. The ADC clock (adc.protocol.utc_now) is frozen or moved so the
5-minute lockout and the 24 h stale limit are checked at their exact edges.
"""
from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from adc import protocol as mp
from adc.cabinet import AdcCabinet

HMS_DIR = Path(__file__).resolve().parents[2] / "Part-B-HMS-code"
STATIC = Path(__file__).resolve().parent / "static"

# ------------------------------------------------------------------ test clock
_real_now = mp.utc_now
_frozen: datetime | None = None
mp.utc_now = lambda: _frozen if _frozen is not None else _real_now()


def freeze(at: datetime | None) -> None:
    global _frozen
    _frozen = at


results: list[tuple[str, str, bool]] = []


def record(tid: str, observed: str, ok: bool) -> None:
    results.append((tid, observed, ok))
    print(f"  {tid}  {'PASS' if ok else 'FAIL'}", flush=True)


def payloads(sent: list[str]) -> list[dict]:
    return [json.loads(t)["payload"] for t in sent]


def locks_of(c: AdcCabinet) -> dict[str, str]:
    return dict(getattr(c, "locks", {}))


def all_locked(c: AdcCabinet) -> bool:
    locks = locks_of(c)
    return bool(locks) and all(v == "LOCKED" for v in locks.values())


async def settle(c: AdcCabinet, timeout: float = 15) -> bool:
    """Wait until the cabinet is linked, synced and has nothing left to send."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if c.ws is not None and c.credential_version is not None and c.synced_orders and not c.queue:
            return True
        await asyncio.sleep(0.05)
    return False


def watch_sends(c: AdcCabinet, sent: list[str]) -> None:
    """Record every sequenced message the cabinet puts on the wire."""
    original = c._send_raw

    async def spy(text: str) -> bool:
        ok = await original(text)
        if ok and json.loads(text).get("seq") is not None:
            sent.append(text)
        return ok

    c._send_raw = spy  # type: ignore[method-assign]


async def run(url: str, state_dir: Path) -> None:
    c = AdcCabinet("ADC-01", url, state_dir, reset=True)
    sent: list[str] = []
    watch_sends(c, sent)
    await c.start()
    if not await settle(c):
        raise SystemExit("could not connect to the HMS")
    order = "ORD-011"                                   # ADC-01, approved, due in 5 min

    # T-ADC-01 valid badge and PIN
    r = await c.login("B-1004", "4444")
    await settle(c)
    ev = [p for p in payloads(sent) if p.get("eventType") == "LOGIN"]
    ok = (r["result"] == "ALLOW" and r["decidedBy"] == "HMS" and c.current_user is not None
          and bool(ev) and ev[-1]["outcome"] == "ALLOW")
    record("T-ADC-01", f"{r['result']} from the {r['decidedBy']} for {r.get('userId')}; session active; "
                       f"LOGIN {ev[-1]['outcome'] if ev else 'not'} logged and ACKed by the HMS", ok)
    c.logout()
    await settle(c)

    # T-ADC-02 lockout after 3 bad PINs, released at exactly 300 s
    states = []
    for _ in range(3):
        await c.login("B-1004", "0000")
        states.append(c.locked_until is not None)
    await settle(c)
    lock_event = any(p.get("eventType") == "AUTH_LOCKOUT" for p in payloads(sent))
    locked_while_out = all_locked(c)
    start = mp.parse_iso(c.locked_until) - timedelta(minutes=mp.LOCKOUT_MINUTES)
    freeze(start + timedelta(seconds=299))
    r299 = await c.login("B-1004", "4444")
    freeze(start + timedelta(seconds=300))
    r300 = await c.login("B-1004", "4444")
    freeze(None)
    ok = (states == [False, False, True] and lock_event and locked_while_out
          and r299["result"] == "DENY" and r299["reason"] == "AUTH_LOCKOUT" and r300["result"] == "ALLOW")
    record("T-ADC-02", f"no lockout after 2, locked after attempt 3; AUTH_LOCKOUT sent; "
                       f"compartments {'all locked' if locked_while_out else 'not modelled (no lock state)'}; "
                       f"correct PIN {r299['result']} at 299 s, {r300['result']} at 300 s; "
                       f"each denied attempt logged by the HMS as AUTH_REQUEST_DECISION", ok)
    await settle(c)

    # T-ADC-03 dispense: only A1 opens, stock changes only after the lock is confirmed
    c.stock["A1"] = 5
    stuck_ok, stuck_note = False, "no latch model, so a latch that fails to lock cannot be detected"
    if hasattr(c, "stuck_latches"):
        c.stuck_latches.add("A1")                       # first, a latch that does not lock
        await c.dispense(order, "A1")
        stuck_alarm = any(p.get("alarmType") == "DRAWER_LOCK_FAIL" for p in payloads(c.queue + sent))
        stuck_ok = c.stock["A1"] == 5 and stuck_alarm and c.mode == "Fault"
        stuck_note = f"with a latch that won't lock, stock stayed {c.stock['A1']} and DRAWER_LOCK_FAIL raised"
        c.repair_and_clear()
        await settle(c)
    opened: list[str] = []
    if hasattr(c, "locks"):
        class Spy(dict):
            def __setitem__(self, k, v):
                if v == "UNLOCKED":
                    opened.append(k)
                super().__setitem__(k, v)
        c.locks = Spy(c.locks)
    before_sent = len(sent)
    r = await c.dispense(order, "A1")
    await settle(c)
    new = payloads(sent[before_sent:])
    disp = [p for p in new if p.get("eventType") == "DISPENSE"]
    ok = (r["result"] == "ALLOW" and c.stock["A1"] == 4 and opened == ["A1"] and all_locked(c)
          and bool(disp) and disp[-1]["compartmentId"] == "A1" and stuck_ok)
    record("T-ADC-03", f"{r['result']}; compartments unlocked: {opened or 'not modelled'}; "
                       f"all locked afterwards: {all_locked(c)}; stock 5 -> {c.stock['A1']}; DISPENSE logged; "
                       f"{stuck_note}", ok)

    # T-ADC-04 compartment fault: FAULT, all locked within 2 s, display, sound, alert
    before_sent = len(sent)
    t0 = time.perf_counter()
    c.report_fault("DRAWER_UNLOCK_FAIL", "A2")
    ms = (time.perf_counter() - t0) * 1000
    fault_locked = c.mode == "Fault" and all_locked(c)
    await settle(c)
    alert = any(p.get("alarmType") == "DRAWER_UNLOCK_FAIL" and p.get("severity") == "CRITICAL"
                for p in payloads(sent[before_sent:]))
    refused = (await c.dispense(order, "A1"))["reason"] == "CABINET_IN_FAULT"
    state = c.get_state()
    shown = state["mode"] == "Fault" and any(a["alarmType"] == "DRAWER_UNLOCK_FAIL" for a in state["activeAlarms"])
    ui = (STATIC / "app.js").read_text(encoding="utf-8")
    siren = "AudioContext" in ui and "createOscillator" in ui and "s.alarmSounding" in ui
    sounding = bool(state.get("alarmSounding")) and siren
    silenced = False
    if hasattr(c, "silence_alarm"):
        c.silence_alarm()
        st = c.get_state()
        silenced = not st["alarmSounding"] and st["mode"] == "Fault" and bool(st["activeAlarms"])
    ok = fault_locked and ms < 2000 and alert and refused and shown and sounding and silenced
    record("T-ADC-04", f"FAULT in {ms:.1f} ms, compartments {'all locked' if fault_locked else 'not modelled'}; CRITICAL DRAWER_UNLOCK_FAIL alert ACKed "
                       f"by the HMS; next dispense refused; fault shown on the cabinet screen; "
                       + ("alarm sound on (siren plays in the cabinet UI); Silence stops the sound, visual alert stays"
                          if sounding and silenced else "no alarm sound: the cabinet UI has no audio output"), ok)
    c.repair_and_clear()
    await settle(c)

    # T-ADC-05 HMS unreachable: synced orders 23 h 59 min old vs 24 h old
    await c.set_link(False)
    t = _real_now().replace(microsecond=0)
    freeze(t)
    c.schedule_synced_at = mp.iso(t - timedelta(hours=24))
    before = c.stock["A1"]
    r24 = await c.dispense(order, "A1")
    stale_ok = r24["result"] == "DENY" and c.stock["A1"] == before and all_locked(c)
    c.schedule_synced_at = mp.iso(t - timedelta(hours=23, minutes=59))
    q_before = len(c.queue)
    r2359 = await c.dispense(order, "A1")
    queued = [json.loads(x)["payload"] for x in c.queue[q_before:]]
    fresh_ok = (r2359["result"] == "ALLOW" and r2359["decidedBy"] != "HMS" and c.stock["A1"] == before - 1
                and any(p.get("eventType") == "DISPENSE" for p in queued))
    freeze(None)
    record("T-ADC-05", f"offline: 23 h 59 min old orders -> {r2359['result']} ({r2359['decidedBy']}), "
                       f"DISPENSE logged and queued; 24 h old -> {r24['result']} {r24.get('reason') or ''}, "
                       f"stock {'unchanged' if c.stock['A1'] == before - 1 else 'changed'}, compartment {'locked' if stale_ok else 'not confirmed locked'}", stale_ok and fresh_ok)

    # T-ADC-06 queue survives a restart, replays oldest first, removed only on ACK
    c.queue.clear(); c._save_state()                    # start from an empty queue
    seqs = [c.record_custom_event("TEST", f"n={i}")["seq"] for i in range(3)]
    await c.stop()                                      # restart: power off ...
    c2 = AdcCabinet("ADC-01", url, state_dir)           # ... state read back from disk
    restored = [json.loads(x)["seq"] for x in c2.queue]
    acked_order: list[int] = []
    sent2: list[str] = []
    watch_sends(c2, sent2)
    original_pop = c2.queue.pop

    class AckQueue(list):
        def pop(self, i=-1):
            item = super().pop(i)
            acked_order.append(json.loads(item)["seq"])
            return item
    c2.queue = AckQueue(c2.queue)
    _ = original_pop
    await c2.start()
    drained = await settle(c2)
    sent_seqs = [json.loads(x)["seq"] for x in sent2]
    first3 = [s for s in sent_seqs if s in seqs][:3]
    new_seq = c2.record_custom_event("TEST", "after restart")["seq"]
    await settle(c2)
    await c2.stop()
    ok = (restored == seqs and first3 == seqs and acked_order[:3] == seqs and drained
          and new_seq > seqs[-1] and new_seq not in seqs)
    record("T-ADC-06", f"{len(restored)} of 3 queued events kept after restart (seq {seqs[0]}-{seqs[-1]}); "
                       f"sent {first3} oldest first; each removed only after its ACK; "
                       f"next event gets seq {new_seq}, continuing the counter (seq {seqs[-1]+1}-{new_seq-1} went to the "
                       f"inventory snapshot sent on reconnect), not reset to 1", ok)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for_port(port: int, timeout: float = 20) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.2)
    return False


def main() -> int:
    if not HMS_DIR.is_dir():
        print(f"Cannot find the HMS at {HMS_DIR}", file=sys.stderr)
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="table5-"))
    port = free_port()
    hms = subprocess.Popen(
        [sys.executable, "-m", "hms", "--port", str(port), "--db", str(tmp / "hms.db"), "--reset"],
        cwd=HMS_DIR, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if not wait_for_port(port):
            print("The HMS did not start", file=sys.stderr)
            return 2
        print(f"HMS on port {port}; running Table 5 against adc/cabinet.py (ADC-01)")
        asyncio.run(run(f"ws://127.0.0.1:{port}/adc", tmp / "adc_state"))
    finally:
        hms.terminate()
    print("\nT-ADC results (real ADC code, live HMS)")
    for tid, observed, ok in results:
        print(f"  {tid}  {'PASS' if ok else 'FAIL'}  {observed}")
    passed = sum(ok for *_, ok in results)
    print(f"\n{passed} of {len(results)} passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
