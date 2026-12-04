import json
import time
from typing import Dict, List, Any

class StorageModule:
    """
    Hides local non-volatile storage implementation (SQLite/JSON/Encrypted File).
    Manages local audit logs and offline queued transaction events during network dropouts.
    """
    def __init__(self):
        self._local_audit_log: List[Dict[str, Any]] = []
        self._offline_queue: List[Dict[str, Any]] = []
        self._sequence_counter: int = 1

    def log_event(self, event_type: str, details: Dict[str, Any]) -> Dict[str, Any]:
        record = {
            "sequenceNumber": self._sequence_counter,
            "timestamp": time.time(),
            "eventType": event_type,
            "details": details,
            "syncStatus": "PENDING"
        }
        self._sequence_counter += 1
        self._local_audit_log.append(record)
        self._offline_queue.append(record)
        return record

    def get_pending_queue(self) -> List[Dict[str, Any]]:
        return list(self._offline_queue)

    def acknowledge_sequence(self, sequence_number: int) -> None:
        self._offline_queue = [
            ev for ev in self._offline_queue if ev["sequenceNumber"] != sequence_number
        ]
        for ev in self._local_audit_log:
            if ev["sequenceNumber"] == sequence_number:
                ev["syncStatus"] = "SYNCED"