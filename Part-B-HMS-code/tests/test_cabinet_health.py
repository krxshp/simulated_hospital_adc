"""CabinetHealth transition table (SM-02) and INV-HEALTH-1 (FR-HMS-TRAC-1/2)."""
from datetime import timedelta

from hms.behaviour import cabinet_health as ch
from hms.platform import message_protocol as mp


def status(hms):
    return hms.health.get_status("ADC-01").status


def test_Health_Table_EveryCellDefined():
    events = [ch.EV_HEARTBEAT, ch.EV_NORMAL, ch.EV_MAINTENANCE, ch.EV_FAULT, ch.EV_TIMEOUT]
    for state in (ch.OFFLINE, *ch.CONNECTED):
        assert set(ch.T[state]) == set(events)


def test_Health_Offline_Heartbeat_GoesOnline(hms, adc):
    assert status(hms) == ch.OFFLINE
    adc.heartbeat()
    assert status(hms) == ch.ONLINE
    assert hms.health.get_status("ADC-01").never_connected is False


def test_Health_Offline_HeartbeatFault_GoesFault(hms, adc):
    adc.heartbeat(mode="Fault")
    assert status(hms) == ch.FAULT


def test_Health_Online_StatusMaintenance_GoesMaintenance(hms, adc):
    adc.heartbeat()
    adc.send(mp.STATUS, {"mode": "Maintenance"})
    assert status(hms) == ch.MAINTENANCE


def test_Health_Online_FaultAlert_GoesFault(hms, adc):
    adc.heartbeat()
    adc.send(mp.ALARM, {"alarmId": "a1", "alarmType": "DRAWER_LOCK_FAIL", "severity": "CRITICAL"})
    assert status(hms) == ch.FAULT


def test_Health_Fault_StatusNormal_Illegal_StaysFault(hms, adc):
    adc.heartbeat(mode="Fault")
    adc.send(mp.STATUS, {"mode": "Normal"})
    assert status(hms) == ch.FAULT
    assert hms.store.query(cabinet_id="ADC-01", types=["FSM_ILLEGAL"])


def test_Health_Fault_StatusMaintenance_ThenNormal_GoesOnline(hms, adc):
    adc.heartbeat(mode="Fault")
    adc.send(mp.STATUS, {"mode": "Maintenance"})
    adc.send(mp.STATUS, {"mode": "Normal"})
    assert status(hms) == ch.ONLINE


def test_Health_Online_Timeout_GoesOffline_RaisesCommLoss(hms, adc):
    adc.heartbeat()
    hms.clock.advance(89)
    hms.router.tick()
    assert status(hms) == ch.ONLINE
    hms.clock.advance(1)
    hms.router.tick()
    assert status(hms) == ch.OFFLINE
    assert hms.health.get_status("ADC-01").data_stale
    assert any(a.alarm_type == "COMM_LOSS" for a in hms.alarms.active())


def test_Health_Invariant_NeverOnlineAfter90sSilence(hms, adc):
    adc.heartbeat()
    for _ in range(200):
        hms.clock.advance(1)
        hms.router.tick()
        s = hms.health.get_status("ADC-01")
        if s.status in ch.CONNECTED:
            assert (hms.clock.now() - s.last_rx).total_seconds() < 90


def test_Health_Reconnect_ClearsStaleAndCommLoss(hms, adc):
    adc.heartbeat()
    hms.clock.advance(90)
    hms.router.tick()
    adc.heartbeat(queue=2)
    assert status(hms) == ch.ONLINE and hms.health.get_status("ADC-01").data_stale
    adc.heartbeat(queue=0)
    assert not hms.health.get_status("ADC-01").data_stale
    assert not any(a.alarm_type == "COMM_LOSS" for a in hms.alarms.active())


def test_Health_OlderReplayedStatus_Ignored(hms, adc):
    old = hms.clock.now()
    hms.clock.advance(120)
    adc.heartbeat(mode="Normal")                      # current mode, newer time
    adc.send(mp.STATUS, {"mode": "Maintenance"}, ts=old - timedelta(seconds=1))
    assert status(hms) == ch.ONLINE


def test_Health_EveryChange_OneLogEntry(hms, adc):
    adc.heartbeat()
    adc.send(mp.STATUS, {"mode": "Maintenance"})
    changes = hms.store.query(cabinet_id="ADC-01", types=["STATUS_CHANGE"])
    assert [(e.payload["from"], e.payload["to"]) for e in changes] == [("Offline", "Online"),
                                                                       ("Online", "Maintenance")]
