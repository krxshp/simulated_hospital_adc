"""Alignment messages added for the D3 integration: inventory, lockout and
low-stock routing, AUTH and DISPENSE replies, and sync pushes.
"""
from datetime import timedelta

from hms.platform import message_protocol as mp


def _inventory(adc, comp="A1", qty=40, cap=50, ts=None):
    return adc.send(mp.INVENTORY, {
        "compartmentId": comp, "medication": "Morphine", "quantity": qty,
        "capacity": cap, "lotNumber": "L1", "expiryDate": "2027-06-30",
    }, ts=ts)


def _auth(adc, badge, pin, req="r1"):
    adc.send(mp.AUTH_REQUEST, {"reqId": req, "badgeId": badge, "pinHash": mp.hash_pin(badge, pin)})
    return adc.last(mp.AUTH_RESPONSE)["payload"]


def _dispense(adc, order_id, user="U-1004", req="d1"):
    adc.send(mp.DISPENSE_REQUEST, {
        "reqId": req, "userId": user, "orderId": order_id, "compartmentId": "A1",
    })
    return adc.last(mp.DISPENSE_RESPONSE)["payload"]


def test_Inventory_StoredAndAcked(hms, adc):
    seq = _inventory(adc)
    assert hms.router.last_rule == "R5"
    assert adc.last(mp.ACK)["payload"]["seq"] == seq
    assert hms.store.has_seq("ADC-01", seq)
    assert "A1" not in hms.directory.low_stock("ADC-01")


def test_Inventory_Below20Pct_Flagged_Exactly20PctIsNot(hms, adc):
    _inventory(adc, qty=9, cap=50)          # 18%
    assert hms.directory.low_stock("ADC-01") == ["A1"]
    _inventory(adc, qty=10, cap=50)         # 20% is not below 20%
    assert hms.directory.low_stock("ADC-01") == []


def test_Alarm_LowStock_RoutedToPharmacy(hms, adc):
    adc.heartbeat()
    adc.send(mp.ALARM, {"alarmId": "ls1", "alarmType": "LOW_STOCK", "severity": "LOW",
                        "compartmentId": "A1"})
    a = hms.alarms.get("ls1")
    assert a.notified == ("Pharmacy",)


def test_Event_AuthLockout_RaisedAsSecurityAlarm(hms, adc):
    adc.send(mp.EVENT, {"eventType": "AUTH_LOCKOUT", "userId": "B-1004", "outcome": "LOCKED_5_MIN"})
    locks = [a for a in hms.alarms.active() if a.alarm_type == "AUTH_LOCKOUT"]
    assert len(locks) == 1
    assert locks[0].severity == "HIGH" and locks[0].notified == ("Charge nurse",)


def test_Auth_ValidAllows_BadPinAndUnknownDeny(hms, adc):
    ok = _auth(adc, "B-1004", "4444", "a1")
    assert ok["result"] == "ALLOW" and ok["userId"] == "U-1004" and ok["role"] == "Ward Nurse"
    bad = _auth(adc, "B-1004", "0000", "a2")
    assert bad["result"] == "DENY" and bad["reason"] == "BAD_PIN"
    unknown = _auth(adc, "B-9999", "0000", "a3")
    assert unknown["result"] == "DENY" and unknown["reason"] == "UNKNOWN_USER"
    # PINs must not be stored on the wire log
    for e in hms.store.query(types=["AUTH_REQUEST_DECISION"]):
        assert "pinHash" not in e.payload["request"]


def test_Dispense_InWindowAllows_OutsideWindowDenies(hms, adc):
    allow = _dispense(adc, "ORD-011", req="d1")
    assert allow["result"] == "ALLOW" and allow["scheduleVersion"] == 1
    deny = _dispense(adc, "ORD-012", req="d2")
    assert deny["result"] == "DENY" and deny["reason"] == "OUTSIDE_WINDOW"
    # window edges: 15 min before and 30 min after are allowed
    t = hms.directory.get_order("ORD-011").scheduled_time
    hms.clock._now = t - timedelta(minutes=15)
    assert _dispense(adc, "ORD-011", req="d3")["result"] == "ALLOW"
    hms.clock._now = t - timedelta(minutes=15, seconds=1)
    assert _dispense(adc, "ORD-011", req="d4")["reason"] == "OUTSIDE_WINDOW"


def test_Connect_PushesCredentialScheduleAndConfig(hms, adc):
    adc.heartbeat()
    types = [m["type"] for m in adc.replies()]
    assert mp.CREDENTIAL_SYNC in types and mp.SCHEDULE_SYNC in types and mp.CONFIG in types
    cred = adc.last(mp.CREDENTIAL_SYNC)["payload"]
    assert cred["version"] == 1
    for u in cred["users"]:
        assert set(u) == {"badgeId", "pinHash", "role", "active"}
        assert len(u["pinHash"]) == 64
    cfg = adc.last(mp.CONFIG)["payload"]
    assert cfg["doseWindowBeforeMin"] == 15 and cfg["doseWindowAfterMin"] == 30
    assert cfg["heartbeatPeriodS"] == 30 and cfg["lowStockPct"] == 20


def test_SyncAck_AcceptedNoNack(hms, adc):
    adc.heartbeat()
    adc.send(mp.SYNC_ACK, {"syncType": mp.CREDENTIAL_SYNC, "version": 1})
    assert hms.router.last_rule == "R7"
    assert all(m["type"] != mp.NACK for m in adc.replies())
    assert hms.store.query(cabinet_id="ADC-01", types=["SYNC_APPLIED"])
