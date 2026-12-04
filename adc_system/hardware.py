import time
from typing import Dict, List, Optional

class HardwareInterfaceModule:
    """
    Hides hardware physical details (GPIO pins, solenoids, sensor readouts).
    Controls Controlled Variables: Controlled_LockState, Controlled_AlarmVisual, Controlled_AlarmAudio.
    Monitors Monitored Variables: Monitored_RFID, Monitored_PIN, Monitored_DrawerPos, Monitored_LockSensor.
    """
    def __init__(self, compartment_ids: List[str]):
        self.lock_states: Dict[str, bool] = {cid: True for cid in compartment_ids} # True = Locked
        self.visual_alarm_active: bool = False
        self.audio_alarm_active: bool = False
        self.force_solenoid_failure: bool = False

    def unlock_compartment(self, compartment_id: str) -> bool:
        if self.force_solenoid_failure:
            return False
        if compartment_id in self.lock_states:
            self.lock_states[compartment_id] = False # Unlocked
            return True
        return False

    def lock_all_compartments(self) -> None:
        for cid in self.lock_states:
            self.lock_states[cid] = True

    def trigger_visual_auditory_alarm(self, enable: bool = True) -> None:
        self.visual_alarm_active = enable
        self.audio_alarm_active = enable

    def read_drawer_sensor(self, compartment_id: str) -> str:
        if self.force_solenoid_failure and not self.lock_states[compartment_id]:
            return "FAULT"
        return "CLOSED" if self.lock_states[compartment_id] else "OPEN"