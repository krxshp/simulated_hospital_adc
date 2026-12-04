"""FastAPI web server for a single Automated Dispensing Cabinet."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from adc.cabinet import AdcCabinet

STATIC_DIR = Path(__file__).parent / "static"


class LoginBody(BaseModel):
    badgeId: str
    pin: str


class DispenseBody(BaseModel):
    orderId: str
    compartmentId: Optional[str] = None


class ReturnBody(BaseModel):
    compartmentId: str
    quantity: int = 1
    action: str = "RETURN"


class RestockBody(BaseModel):
    compartmentId: str
    quantity: Optional[int] = None
    delta: Optional[int] = None


class FaultBody(BaseModel):
    alarmType: str = "DRAWER_UNLOCK_FAIL"
    compartmentId: Optional[str] = None


class LinkBody(BaseModel):
    up: bool


class EventBody(BaseModel):
    eventType: str = "DISPENSE"
    note: str = ""


def create_app(
    cabinet_id: str,
    hms_url: str = "ws://127.0.0.1:8000/adc",
    state_dir: str = "adc_state",
    reset: bool = False,
) -> FastAPI:
    cabinet = AdcCabinet(
        cabinet_id=cabinet_id,
        hms_url=hms_url,
        state_dir=state_dir,
        reset=reset,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await cabinet.start()
        try:
            yield
        finally:
            await cabinet.stop()

    app = FastAPI(title=f"ADC {cabinet_id}", lifespan=lifespan)
    app.state.cabinet = cabinet
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/")
    def index():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/state")
    def state():
        return cabinet.get_state()

    @app.post("/api/login")
    async def login(body: LoginBody):
        res = await cabinet.login(body.badgeId, body.pin)
        return {**res, "state": cabinet.get_state()}

    @app.post("/api/logout")
    def logout():
        res = cabinet.logout()
        return {**res, "state": cabinet.get_state()}

    @app.post("/api/dispense")
    async def dispense(body: DispenseBody):
        res = await cabinet.dispense(body.orderId, body.compartmentId)
        return {**res, "state": cabinet.get_state()}

    @app.post("/api/return")
    def return_med(body: ReturnBody):
        res = cabinet.return_or_waste(body.compartmentId, body.quantity, body.action)
        return {**res, "state": cabinet.get_state()}

    @app.post("/api/restock")
    def restock(body: RestockBody):
        res = cabinet.restock(body.compartmentId, body.quantity, body.delta)
        return {**res, "state": cabinet.get_state()}

    @app.post("/api/fault")
    def report_fault(body: FaultBody):
        res = cabinet.report_fault(body.alarmType, body.compartmentId)
        return {**res, "state": cabinet.get_state()}

    @app.post("/api/silence")
    def silence():
        res = cabinet.silence_alarm()
        return {**res, "state": cabinet.get_state()}

    @app.post("/api/repair")
    def repair():
        res = cabinet.repair_and_clear()
        return {**res, "state": cabinet.get_state()}

    @app.post("/api/link")
    async def set_link(body: LinkBody):
        res = await cabinet.set_link(body.up)
        return {**res, "state": cabinet.get_state()}

    @app.post("/api/event")
    def custom_event(body: EventBody):
        res = cabinet.record_custom_event(body.eventType, body.note)
        return {**res, "state": cabinet.get_state()}

    return app
