import time
from typing import Dict, Any, Optional

class CommunicationModule:
    """
    Hides network layer, RPC/REST/MQTT sockets, and payload packaging.
    Handles communication with the Hospital Monitoring System (HMS).
    """
    def __init__(self, cabinet_id: str):
        self.cabinet_id = cabinet_id
        self.is_connected: bool = True

    def set_network_status(self, online: bool) -> None:
        self.is_connected = online

    def transmit_event(self, event_record: Dict[str, Any]) -> bool:
        if not self.is_connected:
            return False
        return True

    def send_fault_alert(self, fault_type: str, details: Dict[str, Any]) -> bool:
        if not self.is_connected:
            return False
        return True