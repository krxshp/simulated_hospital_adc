"""AlarmManager lifecycle table and INV-ALM-1..3 (FR-HMS-FAUL-1, FR-HMS-ALM-1, AD-04)."""
from hms.app import Hms
from hms.platform import message_protocol as mp


def raise_fault(adc, alarm_id="ADC-01-A1"):
    adc.heartbeat()
    adc.send(mp.ALARM, {"alarmId": alarm_id, "alarmType": "DRAWER_LOCK_FAIL", "severity": "CRITICAL",
                        "compartmentId": "A1"})


def test_Alarm_Raise_ShownActive_RoutedToMaintenance(hms, adc):
    raise_fault(adc)
    a = hms.alarms.get("ADC-01-A1")
    assert a.state == "RAISED" and a in hms.alarms.active()          # INV-ALM-1
    assert a.notified == ("Maintenance",)


def test_Alarm_ForcedEntry_RoutedToMaintenanceAndChargeNurse(hms, adc):
    adc.heartbeat()
    adc.send(mp.ALARM, {"alarmId": "x", "alarmType": "FORCED_ENTRY", "severity": "CRITICAL"})
    assert hms.alarms.get("x").notified == ("Maintenance", "Charge nurse")


def test_Alarm_DuplicateRaise_Ignored(hms, adc):
    raise_fault(adc)
    hms.alarms.raise_alarm("ADC-01", "ADC-01-A1", "DRAWER_LOCK_FAIL", "CRITICAL", hms.clock.now())
    assert len([a for a in hms.alarms.active() if a.alarm_id == "ADC-01-A1"]) == 1


def test_Alarm_Raised_Acknowledge_SendsAlarmAck(hms, adc):
    raise_fault(adc)
    assert hms.alarms.acknowledge("ADC-01-A1", "Charge nurse") == "ok"
    assert hms.alarms.get("ADC-01-A1").state == "ACKNOWLEDGED"
    ack = adc.last(mp.ALARM_ACK)
    assert ack["payload"] == {"alarmId": "ADC-01-A1", "userId": "Charge nurse"}


def test_Alarm_Acknowledge_Unknown(hms):
    assert hms.alarms.acknowledge("nope", "Charge nurse") == "UNKNOWN_ALARM"


def test_Alarm_Acknowledged_OperatorCannotClear(hms, adc):
    raise_fault(adc)
    hms.alarms.acknowledge("ADC-01-A1", "Charge nurse")
    assert hms.alarms.get("ADC-01-A1") in hms.alarms.active()          # INV-ALM-3
    adc.send(mp.ALARM_CLEARED, {"alarmId": "ADC-01-A1"})
    assert hms.alarms.get("ADC-01-A1").state == "CLEARED"
    assert hms.alarms.get("ADC-01-A1") not in hms.alarms.active()
    assert hms.alarms.get("ADC-01-A1") in hms.alarms.history()         # INV-ALM-2


def test_Alarm_ClearFromWrongCabinet_Ignored(hms, adc):
    raise_fault(adc)
    hms.alarms.clear("ADC-02", "ADC-01-A1")
    assert hms.alarms.get("ADC-01-A1").state == "RAISED"


def test_Alarm_SurvivesRestart(tmp_path):
    from hms.platform.adc_transport import InMemoryTransport
    from hms.platform.clock import FakeClock
    from tests.conftest import Adc
    db = str(tmp_path / "hms.db")
    h1 = Hms(clock=FakeClock(), db_path=db, transport=InMemoryTransport())
    raise_fault(Adc(h1))
    h2 = Hms(clock=FakeClock(), db_path=db, transport=InMemoryTransport())
    assert [a.alarm_id for a in h2.alarms.active()] == ["ADC-01-A1"]


def test_Alarm_CommLoss_AcknowledgeSendsNothingToCabinet(hms, adc):
    adc.heartbeat()
    hms.clock.advance(90)
    hms.router.tick()
    cl = next(a for a in hms.alarms.active() if a.alarm_type == "COMM_LOSS")
    assert hms.alarms.acknowledge(cl.alarm_id, "Charge nurse") == "ok"
    assert adc.last(mp.ALARM_ACK) is None
