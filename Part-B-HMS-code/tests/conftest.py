import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hms.app import Hms  # noqa: E402
from hms.platform import message_protocol as mp  # noqa: E402
from hms.platform.adc_transport import InMemoryTransport  # noqa: E402
from hms.platform.clock import FakeClock  # noqa: E402


class Adc:
    """Plays one ADC against the HMS in tests."""

    def __init__(self, hms, cabinet_id="ADC-01", conn=1):
        self.hms, self.cid, self.conn, self.seq = hms, cabinet_id, conn, 0
        hms.transport.connect(conn)

    def send(self, mtype, payload, seq=None, ts=None):
        if mtype in mp.SEQUENCED and seq is None:
            self.seq += 1
            seq = self.seq
        text = mp.encode(mtype, self.cid, payload, ts or self.hms.clock.now(), seq)
        self.hms.transport.deliver(self.conn, text)
        return seq

    def heartbeat(self, mode="Normal", queue=0, ts=None):
        self.send(mp.HEARTBEAT, {"mode": mode, "queueLength": queue}, ts=ts)

    def replies(self):
        return [json.loads(t) for t in self.hms.transport.sent[self.conn]]

    def last(self, mtype=None):
        r = [m for m in self.replies() if mtype is None or m["type"] == mtype]
        return r[-1] if r else None


@pytest.fixture
def hms():
    return Hms(clock=FakeClock(), transport=InMemoryTransport())


@pytest.fixture
def adc(hms):
    return Adc(hms)
