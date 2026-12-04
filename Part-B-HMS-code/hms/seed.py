"""Demo data: 10 registered cabinets, one user per role, and a day of orders.

A cabinet must be registered before it connects (FR-HMS-COMM-1); any other
cabinet ID is refused with NACK UNKNOWN_CABINET.

Orders are placed relative to the time the HMS starts, so the dose-window
scenarios (inside, outside, not approved, cancelled) always work in a demo.
PINs are stored as hashes only.
"""
from __future__ import annotations

from datetime import timedelta

from hms.behaviour.directory import (
    ADMIN,
    CHARGE_NURSE,
    Directory,
    Order,
    PHARMACIST,
    TECHNICIAN,
    User,
    WARD_NURSE,
)
from hms.platform.clock import Clock
from hms.platform.event_store import EventStore
from hms.platform.message_protocol import hash_pin

CABINETS = [(f"ADC-{i:02d}", loc) for i, loc in enumerate(
    ["Ward 3A", "Ward 3B", "Ward 4A", "Ward 4B", "Emergency", "ICU North", "ICU South",
     "Surgery Recovery", "Oncology", "Pediatrics"], start=1)]

# (userId, role, badge, pin, active)
USERS = [
    ("U-1001", CHARGE_NURSE, "B-1001", "1111", True),
    ("U-1002", PHARMACIST, "B-1002", "2222", True),
    ("U-1003", ADMIN, "B-1003", "3333", True),
    ("U-1004", WARD_NURSE, "B-1004", "4444", True),
    ("U-1005", TECHNICIAN, "B-1005", "5555", True),
    ("U-1006", WARD_NURSE, "B-1006", "6666", False),
    ("U-1234", WARD_NURSE, "B-1234", "1234", True),
]

# medication -> dose
MEDS = {
    "Morphine": "2 mg",
    "Acetaminophen": "500 mg",
    "Insulin": "10 units",
    "Heparin": "5000 units",
    "Ondansetron": "4 mg",
}


def seed(store: EventStore, clock: Clock, directory: Directory) -> None:
    for cab, loc in CABINETS:
        store.register_cabinet(cab, loc)
    for uid, role, badge, pin, active in USERS:
        directory.add_user(User(uid, badge, hash_pin(badge, pin), role, active))

    now = clock.now().replace(second=0, microsecond=0)
    med_names = list(MEDS)
    # suffix, minutes from now, status, medication index
    plan = [
        ("1", 5, "APPROVED", 0),     # inside the window -> ALLOW
        ("2", 180, "APPROVED", 1),   # 3 h away          -> OUTSIDE_WINDOW
        ("3", 0, "PENDING", 2),      # not approved      -> NOT_APPROVED
        ("4", 10, "CANCELLED", 3),   # cancelled         -> SCHEDULE_CHANGED
        ("5", 20, "APPROVED", 4),
    ]
    for i, (cab, _) in enumerate(CABINETS, start=1):
        for suffix, minutes, status, mid in plan:
            med = med_names[mid]
            directory.add_order(Order(
                f"ORD-{i:02d}{suffix}", cab, f"P-{i:02d}{suffix}", med, MEDS[med],
                now + timedelta(minutes=minutes), status,
            ))
