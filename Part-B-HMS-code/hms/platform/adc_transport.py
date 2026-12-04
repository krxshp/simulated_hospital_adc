"""M1 AdcTransport (platform-hiding module).

Secret: how bytes travel to and from each ADC. The HMS uses a WebSocket
per cabinet; tests use an in-memory link. Both implement the same
interface, so nothing above this module knows which one is in use.

Exports:
    start(on_raw, on_closed)   register who receives incoming text
    send(conn_id, text) -> bool   False means the link is down (never raises)
"""
from __future__ import annotations

import asyncio
import itertools
from typing import Callable

OnRaw = Callable[[int, str], None]
OnClosed = Callable[[int], None]


class AdcTransport:
    def start(self, on_raw: OnRaw, on_closed: OnClosed) -> None:  # pragma: no cover
        raise NotImplementedError

    def send(self, conn_id: int, text: str) -> bool:  # pragma: no cover
        raise NotImplementedError


class WebSocketTransport(AdcTransport):
    """One WebSocket per ADC. Outgoing messages go through a per-connection
    queue so they leave in exactly the order they were sent."""

    def __init__(self):
        self._ids = itertools.count(1)
        self._queues: dict[int, asyncio.Queue] = {}
        self._on_raw: OnRaw = lambda c, t: None
        self._on_closed: OnClosed = lambda c: None

    def start(self, on_raw: OnRaw, on_closed: OnClosed) -> None:
        self._on_raw, self._on_closed = on_raw, on_closed

    def send(self, conn_id: int, text: str) -> bool:
        q = self._queues.get(conn_id)
        if q is None:
            return False
        q.put_nowait(text)
        return True

    async def serve(self, websocket) -> None:
        """Run one ADC connection (called by the web server for /adc)."""
        from starlette.websockets import WebSocketDisconnect

        await websocket.accept()
        conn_id = next(self._ids)
        queue: asyncio.Queue = asyncio.Queue()
        self._queues[conn_id] = queue

        async def writer():
            while True:
                text = await queue.get()
                await websocket.send_text(text)

        writer_task = asyncio.create_task(writer())
        try:
            while True:
                text = await websocket.receive_text()
                self._on_raw(conn_id, text)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            writer_task.cancel()
            self._queues.pop(conn_id, None)
            self._on_closed(conn_id)


class InMemoryTransport(AdcTransport):
    """Test double: deliver() plays the ADC, sent[conn_id] records replies."""

    def __init__(self):
        self.sent: dict[int, list[str]] = {}
        self._open: set[int] = set()
        self._on_raw: OnRaw = lambda c, t: None
        self._on_closed: OnClosed = lambda c: None

    def start(self, on_raw: OnRaw, on_closed: OnClosed) -> None:
        self._on_raw, self._on_closed = on_raw, on_closed

    def connect(self, conn_id: int) -> None:
        self._open.add(conn_id)
        self.sent.setdefault(conn_id, [])

    def disconnect(self, conn_id: int) -> None:
        self._open.discard(conn_id)
        self._on_closed(conn_id)

    def deliver(self, conn_id: int, text: str) -> None:
        if conn_id not in self._open:
            self.connect(conn_id)
        self._on_raw(conn_id, text)

    def send(self, conn_id: int, text: str) -> bool:
        if conn_id not in self._open:
            return False
        self.sent[conn_id].append(text)
        return True
