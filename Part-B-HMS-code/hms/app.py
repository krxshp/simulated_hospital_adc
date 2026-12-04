"""Composition root: builds every module, wires the callbacks, and serves
the dashboard plus the ADC WebSocket endpoint.

This file contains no behaviour of its own; it only connects modules in
USES order (bottom up), so a TA can read the whole decomposition here.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket
from fastapi.staticfiles import StaticFiles

from hms.behaviour.alarm_manager import AlarmManager
from hms.behaviour.cabinet_health import CabinetHealth
from hms.behaviour.directory import Directory
from hms.behaviour.message_router import MessageRouter
from hms.decisions.constants import HEALTH_CHECK_PERIOD_S
from hms.platform.adc_transport import AdcTransport, WebSocketTransport
from hms.platform.clock import Clock, RealClock
from hms.platform.event_store import EventStore
from hms.seed import seed
from hms.ui.dashboard_view import STATIC, build_router


class Hms:
    """All modules of the Monitoring System, wired together."""

    def __init__(self, clock: Clock | None = None, db_path: str = ":memory:",
                 transport: AdcTransport | None = None, do_seed: bool = True):
        # bottom layer: platform (MessageProtocol is a stateless module)
        self.clock = clock or RealClock()
        self.store = EventStore(self.clock, db_path)
        self.directory = Directory(self.store, self.clock)
        if do_seed:
            seed(self.store, self.clock, self.directory)
        self.transport = transport or WebSocketTransport()
        # middle layer: behaviour
        self.health = CabinetHealth(self.store, self.clock)
        self.alarms = AlarmManager(self.store, self.clock)
        # top of behaviour: the router, which uses all of the above
        self.router = MessageRouter(self.transport, self.store, self.clock,
                                    self.health, self.alarms, self.directory)
        self.router.start()


def create_app(db_path: str = "hms.db") -> FastAPI:
    hms = Hms(db_path=db_path)

    @asynccontextmanager
    async def lifespan(_app):
        async def ticker():
            while True:
                await asyncio.sleep(HEALTH_CHECK_PERIOD_S)
                hms.router.tick()
        task = asyncio.create_task(ticker())
        yield
        task.cancel()

    app = FastAPI(title="3K04 Hospital Monitoring System", lifespan=lifespan)
    app.state.hms = hms
    app.include_router(build_router(hms))
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.websocket("/adc")
    async def adc_endpoint(websocket: WebSocket):
        await hms.transport.serve(websocket)

    return app
