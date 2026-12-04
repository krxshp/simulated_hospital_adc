"""M5 DashboardView (UI-hiding module).

Responsibility: the operator screen (FR-HMS-TRAC-1) and the small web API
it polls. Secret: layout, wording and language (the HTML/JS lives in static/).
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from hms.platform.clock import iso

STATIC = Path(__file__).parent / "static"
RECENT_EVENTS = 50


class AckBody(BaseModel):
    user: str = "Charge nurse"


def build_router(m) -> APIRouter:
    """m is the composed application (see hms.app.Hms)."""
    api = APIRouter()

    @api.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @api.get("/api/state")
    def state():
        """Everything the screen shows, refreshed every DASHBOARD_POLL_MS."""
        now = m.clock.now()
        cabinets = [{
            "cabinetId": c.cabinet_id, "location": c.location, "status": c.status,
            "lastHeardS": round((now - c.last_rx).total_seconds()) if c.last_rx else None,
            "dataStale": c.data_stale, "neverConnected": c.never_connected,
            "queueLength": c.queue_length,
            "activeAlarms": sum(1 for a in m.alarms.active() if a.cabinet_id == c.cabinet_id),
            "lowStock": m.directory.low_stock(c.cabinet_id),
        } for c in m.health.all()]
        return {"serverTime": iso(now), "cabinets": cabinets,
                "alarms": [a.to_dict() for a in m.alarms.active()]}

    @api.post("/api/alarms/{alarm_id}/ack")
    def ack(alarm_id: str, body: Optional[AckBody] = None):
        r = m.alarms.acknowledge(alarm_id, (body or AckBody()).user)
        if r != "ok":
            raise HTTPException(404, r)
        return {"ok": True}

    @api.get("/api/events")
    def events(cabinetId: Optional[str] = None):
        """The most recent stored events, newest first (FR-HMS-LOG-1)."""
        rows = m.store.recent(RECENT_EVENTS, cabinet_id=cabinetId or None)
        return [{"time": iso(e.ts), "receivedAt": iso(e.received_at), "cabinetId": e.cabinet_id,
                 "seq": e.seq, "type": e.type, "payload": e.payload} for e in rows]

    return api
