import time
from adc_system.controller import CabinetController, CabinetMode

def run_adc_demo():
    print("=" * 60)
    print("MECHTRON / SFWRENG 3K04: ADC Software System Demonstration")
    print("=" * 60)

    adc = CabinetController(cabinet_id="ADC-WARD-04", compartment_ids=["C1", "C2", "C3"])
    print(f"[INIT] Cabinet state: {adc.state} | Locks secured: {all(adc.hw.lock_states.values())}\n")

    print("--- SCENARIO 1: Normal Authentication & Dispense ---")
    auth_success = adc.authenticate_user(badge_id="NURSE_991", pin="1234")
    print(f"-> Authenticating Nurse (PIN: 1234): Success = {auth_success}")
    print(f"-> Cabinet State: {adc.state} | Active User: {adc.active_user_id}")

    dispense_success = adc.dispense_medication(compartment_id="C1", medication_name="Morphine", dose="10mg")
    print(f"-> Dispensing Morphine from C1: Success = {dispense_success}")
    print(f"-> Compartment C1 Lock State: {adc.hw.lock_states['C1']} (True = Locked)")
    
    adc.logout()
    print(f"-> User Logged Out. Cabinet State: {adc.state}\n")

    print("--- SCENARIO 2: Failed Authentication Lockout ---")
    for attempt in range(1, 4):
        res = adc.authenticate_user(badge_id="BADGE_UNAUTH", pin="0000")
        print(f"-> Attempt {attempt} (PIN: 0000): Granted = {res} | Current State: {adc.state}")
    print(f"-> Lockout Triggered! Lockout until timestamp: {adc.lockout_until_timestamp}\n")
    adc.state = CabinetMode.IDLE

    print("--- SCENARIO 3: Communication Loss & Offline Queueing ---")
    adc.comms.set_network_status(online=False)
    print("-> Network Connection Lost (Simulated Wi-Fi Dropout).")
    adc.authenticate_user(badge_id="NURSE_991", pin="1234")
    adc.dispense_medication(compartment_id="C2", medication_name="Heparin", dose="5000U")
    
    pending_queue = adc.storage.get_pending_queue()
    print(f"-> Offline Transactions Completed. Pending Queue Size: {len(pending_queue)} events")
    
    print("-> Restoring Network Connection...")
    adc.comms.set_network_status(online=True)
    synced = adc.sync_offline_queue()
    print(f"-> Batch Sync Executed! Synced {synced} events. Remaining Queue Size: {len(adc.storage.get_pending_queue())}\n")

    print("--- SCENARIO 4: Safety-Critical Hardware Fault ---")
    adc.hw.force_solenoid_failure = True
    print("-> Hardware Solenoid Failure Injected.")
    fault_dispense = adc.dispense_medication(compartment_id="C3", medication_name="Ativan", dose="2mg")
    print(f"-> Dispense Command Executed: Success = {fault_dispense}")
    print(f"-> System State: {adc.state} (Expected: Fault)")
    print(f"-> Emergency Lock engaged on all drawers: {all(adc.hw.lock_states.values())}")
    print("=" * 60)

if __name__ == "__main__":
    run_adc_demo()