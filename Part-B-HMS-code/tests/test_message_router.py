"""MessageRouter function table R1-R5 and INV-RTR-1 (FR-HMS-COMM-1/2, FR-HMS-LOG-1)."""
from hms.platform import message_protocol as mp


def test_Receive_R1_Malformed_Nacks_NoStateChange(hms, adc):
    hms.transport.deliver(adc.conn, "{not json")
    assert hms.router.last_rule == "R1"
    assert adc.last()["type"] == mp.NACK and adc.last()["payload"]["reason"] == mp.MALFORMED
    assert hms.health.get_status("ADC-01").status == "Offline"


def test_Receive_R1_WrongVersion_Nacks(hms, adc):
    hms.transport.deliver(adc.conn, '{"v": 9, "type": "EVENT", "cabinetId": "ADC-01", "seq": 1, '
                                    '"ts": "2026-11-05T12:00:00Z", "payload": {"eventType": "X"}}')
    assert adc.last()["payload"]["reason"] == mp.UNSUPPORTED_VERSION


def test_Receive_R2_UnknownCabinet_Nacks(hms):
    from tests.conftest import Adc
    rogue = Adc(hms, "ADC-99", conn=9)
    rogue.send(mp.EVENT, {"eventType": "LOGIN"})
    assert hms.router.last_rule == "R2"
    assert rogue.last()["payload"]["reason"] == mp.UNKNOWN_CABINET
    assert not hms.store.has_seq("ADC-99", 1)


def test_Receive_R3_Heartbeat_NoAck(hms, adc):
    adc.heartbeat()
    assert hms.router.last_rule == "R3"
    assert adc.replies() == [] or all(m["type"] != mp.ACK for m in adc.replies())


def test_Receive_R4_DuplicateSeq_ReAcks_NotStoredTwice(hms, adc):
    seq = adc.send(mp.EVENT, {"eventType": "DISPENSE", "medication": "Morphine"})
    adc.send(mp.EVENT, {"eventType": "DISPENSE", "medication": "Morphine"}, seq=seq)
    assert hms.router.last_rule == "R4"
    acks = [m for m in adc.replies() if m["type"] == mp.ACK]
    assert [a["payload"]["seq"] for a in acks] == [seq, seq]
    assert len(hms.store.query(cabinet_id="ADC-01", types=["EVENT"])) == 1


def test_Receive_R5_NewEvent_StoredBeforeAck(hms, adc):
    seq = adc.send(mp.EVENT, {"eventType": "LOGIN", "userId": "U-1004"})
    assert hms.router.last_rule == "R5"
    assert adc.last(mp.ACK)["payload"]["seq"] == seq
    assert hms.store.has_seq("ADC-01", seq)          # INV-RTR-1


def test_Receive_R5_ReplayKeepsOriginalTimestamp(hms, adc):
    original = hms.clock.now()
    hms.clock.advance(600)
    adc.send(mp.EVENT, {"eventType": "DISPENSE"}, ts=original)
    e = hms.store.query(cabinet_id="ADC-01", types=["EVENT"])[0]
    assert e.ts == original and e.received_at > original


def test_Events_AreAppendOnly():
    from hms.platform.event_store import EventStore
    exported = [n for n in dir(EventStore) if not n.startswith("_")]
    assert not any(n.startswith(("update_event", "delete")) for n in exported)


def test_Receive_R1_UnknownType_Nacks(hms, adc):
    hms.transport.deliver(adc.conn, mp.encode("INVENTORY", "ADC-01", {"x": 1}, hms.clock.now(), 1))
    assert hms.router.last_rule == "R1"
    assert adc.last()["payload"]["reason"] == mp.MALFORMED


def test_Receive_R5_Event_StoredAndShownInRecent(hms, adc):
    seq = adc.send(mp.EVENT, {"eventType": "DISPENSE", "medication": "Morphine"})
    assert hms.store.recent(1)[0].seq == seq
