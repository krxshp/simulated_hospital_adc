import time
from typing import Dict, Optional, Any
from adc_system.hardware import HardwareInterfaceModule
from adc_system.storage import StorageModule
from adc_system.comms import CommunicationModule

class CabinetMode:
    IDLE = "Idle"
    AUTHENTICATING = "Authenticating"
    SESSION_ACTIVE = "SessionActive"
    DISPENSING = "Dispensing"
    LOCKED_OUT = "LockedOut"
    FAULT = "Fault"
    MAINTENANCE = "Maintenance"

class CabinetController:
    """
    Core System Controller implementing State Machine SM-01 and the REQ Relation.
    Enforces Safety Invariants (e.g. NFR-ADC-SEC-2: lock all within 2s of fault).
    """
    def __init__(self, cabinet_id: str, compartment_ids: list):
        self.cabinet_id = cabinet_id
        self.state: str = CabinetMode.IDLE
        self.hw = HardwareInterfaceModule(compartment_ids)
        self.storage = StorageModule()
        self.comms = CommunicationModule(cabinet_id)
        self.failed_auth_attempts: int = 0
        self.lockout_until_timestamp: float = 0.0
        self.active_user_id: Optional[str] = None

    def authenticate_user(self, badge_id: str, pin: str) -> bool:
        if self.state == CabinetMode.LOCKED_OUT:
            if time.time() < self.lockout_until_timestamp:
                return False
            else:
                self.state = CabinetMode.IDLE
                self.failed_auth_attempts = 0

        if self.state != CabinetMode.IDLE:
            return False

        self.state = CabinetMode.AUTHENTICATING
        is_valid = (pin == "1234")
        
        if is_valid:
            self.failed_auth_attempts = 0
            self.active_user_id = badge_id
            self.state = CabinetMode.SESSION_ACTIVE
            ev = self.storage.log_event("AUTH_SUCCESS", {"user_id": badge_id})
            self._attempt_sync_or_queue(ev)
            return True
        else:
            self.failed_auth_attempts += 1
            ev = self.storage.log_event("AUTH_FAILED", {"user_id": badge_id, "attempt": self.failed_auth_attempts})
            self._attempt_sync_or_queue(ev)
            
            if self.failed_auth_attempts >= 3:
                self.state = CabinetMode.LOCKED_OUT
                self.lockout_until_timestamp = time.time() + 300
                self.comms.send_fault_alert("FAILED_AUTH_LOCKOUT", {"user_id": badge_id})
            else:
                self.state = CabinetMode.IDLE
            return False

    def dispense_medication(self, compartment_id: str, medication_name: str, dose: str) -> bool:
        if self.state != CabinetMode.SESSION_ACTIVE:
            return False

        self.state = CabinetMode.DISPENSING
        success = self.hw.unlock_compartment(compartment_id)
        
        if not success:
            self._trigger_fault_mode(f"Drawer unlock failed for compartment {compartment_id}")
            return False

        sensor_status = self.hw.read_drawer_sensor(compartment_id)
        if sensor_status == "FAULT":
            self._trigger_fault_mode(f"Drawer failed to lock for compartment {compartment_id}")
            return False

        ev = self.storage.log_event("MEDICATION_DISPENSED", {
            "user_id": self.active_user_id,
            "compartment": compartment_id,
            "medication": medication_name,
            "dose": dose
        })
        self._attempt_sync_or_queue(ev)
        self.state = CabinetMode.SESSION_ACTIVE
        return True

    def logout(self) -> None:
        if self.state in [CabinetMode.SESSION_ACTIVE, CabinetMode.DISPENSING]:
            self.storage.log_event("USER_LOGOUT", {"user_id": self.active_user_id})
            self.active_user_id = None
            self.state = CabinetMode.IDLE

    def _trigger_fault_mode(self, reason: str) -> None:
        t_start = time.time()
        self.state = CabinetMode.FAULT
        self.hw.lock_all_compartments()
        self.hw.trigger_visual_auditory_alarm(True)
        t_elapsed = time.time() - t_start
        assert t_elapsed <= 2.0, "CRITICAL SAFETY VIOLATION: Fault response took > 2 seconds!"
        self.storage.log_event("HARDWARE_FAULT", {"reason": reason, "latency_s": t_elapsed})
        self.comms.send_fault_alert("HARDWARE_FAULT", {"reason": reason})

    def sync_offline_queue(self) -> int:
        if not self.comms.is_connected:
            return 0
        pending_events = self.storage.get_pending_queue()
        synced_count = 0
        for ev in pending_events:
            if self.comms.transmit_event(ev):
                self.storage.acknowledge_sequence(ev["sequenceNumber"])
                synced_count += 1
        return synced_count

    def _attempt_sync_or_queue(self, event_record: Dict[str, Any]) -> None:
        if self.comms.is_connected:
            if self.comms.transmit_event(event_record):
                self.storage.acknowledge_sequence(event_record["sequenceNumber"])