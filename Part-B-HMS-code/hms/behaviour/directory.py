"""Staff, orders and inventory used to answer AUTH and DISPENSE requests
and to push CREDENTIAL_SYNC, SCHEDULE_SYNC and CONFIG.

Secret: the seeded directory and the order of the auth and dose-window checks.
"""
from __future__ import annotations

import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta

from hms.decisions.constants import (
    DOSE_WINDOW_AFTER_MIN,
    DOSE_WINDOW_BEFORE_MIN,
    LOW_STOCK_PCT,
    config_payload,
)
from hms.platform.clock import Clock, iso, parse_iso
from hms.platform.event_store import EventStore

ALLOW, DENY = "ALLOW", "DENY"

WARD_NURSE = "Ward Nurse"
CHARGE_NURSE = "Charge Nurse"
PHARMACIST = "Clinical Pharmacist"
ADMIN = "System Administrator"
TECHNICIAN = "Technician"

CAN_USE_CABINET = {WARD_NURSE, CHARGE_NURSE, PHARMACIST, TECHNICIAN}
CAN_DISPENSE = {WARD_NURSE, CHARGE_NURSE, PHARMACIST}


@dataclass(frozen=True)
class User:
    user_id: str
    badge_id: str
    pin_hash: str
    role: str
    active: bool


@dataclass(frozen=True)
class Order:
    order_id: str
    cabinet_id: str
    patient_id: str
    medication: str
    dose: str
    scheduled_time: datetime
    status: str


@dataclass
class StockRow:
    cabinet_id: str
    compartment_id: str
    medication: str
    quantity: int
    capacity: int
    lot_number: str | None = None
    expiry_date: str | None = None
    ts: datetime | None = None


def _deny(reason: str) -> dict:
    return {"result": DENY, "reason": reason}


class Directory:
    def __init__(self, store: EventStore | None = None, clock: Clock | None = None):
        self._store, self._clock = store, clock
        self.users: dict[str, User] = {}          # badgeId -> user
        self.users_by_id: dict[str, User] = {}
        self.orders: dict[str, Order] = {}
        self._stock: dict[tuple[str, str], StockRow] = {}
        self.credential_version = 1
        self.schedule_version = 1
        self.config_version = 1
        if store is not None:
            self._rebuild_inventory()

    def add_user(self, user: User) -> None:
        self.users[user.badge_id] = user
        self.users_by_id[user.user_id] = user

    def add_order(self, order: Order) -> None:
        self.orders[order.order_id] = order

    def get_user(self, user_id: str) -> User | None:
        return self.users_by_id.get(user_id)

    def get_order(self, order_id: str) -> Order | None:
        return self.orders.get(order_id)

    def verify_credentials(self, payload: dict) -> dict:
        user = self.users.get(payload["badgeId"])
        if user is None:
            return _deny("UNKNOWN_USER")
        if not user.active:
            return _deny("INACTIVE")
        if not hmac.compare_digest(user.pin_hash, payload["pinHash"]):
            return _deny("BAD_PIN")
        if user.role not in CAN_USE_CABINET:
            return _deny("ROLE_NOT_PERMITTED")
        return {"result": ALLOW, "reason": None, "userId": user.user_id, "role": user.role}

    def authorize_dispense(self, cabinet_id: str, payload: dict) -> dict:
        order = self.orders.get(payload["orderId"])
        if order is None or order.cabinet_id != cabinet_id:
            return _deny("UNKNOWN_ORDER")
        user = self.users_by_id.get(payload["userId"])
        if user is None or user.role not in CAN_DISPENSE:
            return _deny("ROLE_NOT_PERMITTED")
        if order.status in ("CANCELLED", "SUPERSEDED"):
            return _deny("SCHEDULE_CHANGED")
        if order.status != "APPROVED":
            return _deny("NOT_APPROVED")
        now = self._clock.now() if self._clock else datetime.now()
        start = order.scheduled_time - timedelta(minutes=DOSE_WINDOW_BEFORE_MIN)
        end = order.scheduled_time + timedelta(minutes=DOSE_WINDOW_AFTER_MIN)
        if now < start or now > end:
            return _deny("OUTSIDE_WINDOW")
        return {"result": ALLOW, "reason": None, "scheduleVersion": self.schedule_version}

    def update_inventory(self, cabinet_id: str, payload: dict, ts: datetime) -> None:
        key = (cabinet_id, payload["compartmentId"])
        old = self._stock.get(key)
        if old is not None and old.ts is not None and ts < old.ts:
            return
        self._stock[key] = StockRow(
            cabinet_id, payload["compartmentId"], payload["medication"],
            int(payload["quantity"]), int(payload["capacity"]),
            payload.get("lotNumber"), payload.get("expiryDate"), ts,
        )

    def low_stock(self, cabinet_id: str) -> list[str]:
        """Compartment IDs below the 20% threshold (FR-HMS-INV-1)."""
        out = []
        for (cab, comp), row in sorted(self._stock.items()):
            if cab == cabinet_id and row.capacity > 0 and row.quantity * 100 < LOW_STOCK_PCT * row.capacity:
                out.append(comp)
        return out

    def credential_list(self) -> list[dict]:
        """CREDENTIAL_SYNC users: hashes only, never PINs."""
        return [{"badgeId": u.badge_id, "pinHash": u.pin_hash, "role": u.role, "active": u.active}
                for u in sorted(self.users.values(), key=lambda u: u.badge_id)]

    def orders_payload(self, cabinet_id: str) -> list[dict]:
        rows = [o for o in self.orders.values() if o.cabinet_id == cabinet_id]
        return [{"orderId": o.order_id, "patientId": o.patient_id, "medication": o.medication,
                 "dose": o.dose, "scheduledTime": iso(o.scheduled_time), "status": o.status}
                for o in sorted(rows, key=lambda o: o.order_id)]

    def config_fields(self) -> dict:
        return config_payload()

    def _rebuild_inventory(self) -> None:
        if self._store is None:
            return
        for e in self._store.query(types=["INVENTORY"], limit=1_000_000):
            self.update_inventory(e.cabinet_id, e.payload, e.ts)
