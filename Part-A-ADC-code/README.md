# 3K04 Group 33 - ADC Web App

Nurse-facing Automated Dispensing Cabinet (ADC) web application connected to the Hospital Monitoring System (HMS) over localhost WebSockets.

This folder is `Part-A-ADC-code` in the course repo. The HMS lives next to it in `Part-B-HMS-code`. The same scripts also work in a standalone copy where `Part-B-HMS-code` sits beside this folder.

## Quick Start (macOS)

Open a terminal in this folder.

1. Start the HMS and open its dashboard (`http://127.0.0.1:8000`):

```bash
./start_hms.sh
```

2. Open a second terminal in this folder and start cabinet `ADC-01` (`http://127.0.0.1:8101`):

```bash
./adc.sh 1
```

3. Open another terminal for each additional cabinet (`ADC-02` through `ADC-10` on ports `8102` through `8110`):

```bash
./adc.sh 2
```

On macOS the scripts open Firefox if it is installed, otherwise the default browser. If macOS says permission denied on the scripts, run once:

```bash
chmod +x start_hms.sh adc.sh
```

First run automatically creates `.venv` and installs Python dependencies from `requirements.txt`. Python 3.9 or newer is enough.

## Windows Equivalent

From Command Prompt or PowerShell in this folder:

```bat
start_hms.bat
adc.bat 1
adc.bat 2
```

## Demo Walkthrough

1. **Log in as Ward Nurse (`B-1234` / `1234`)**
   - Open `http://127.0.0.1:8101` (`ADC-01`).
   - Under **Staff Login**, Badge ID `B-1234` and PIN `1234` are pre-filled.
   - Click **Log In**. The cabinet sends `AUTH_REQUEST` with a SHA-256 PIN hash and displays `LOGIN ALLOW`.
   - Other seeded staff also work: `B-1004 / 4444` (Ward Nurse), `B-1001 / 1111` (Charge Nurse), `B-1005 / 5555` (Technician, cannot dispense), `B-1006 / 6666` (Inactive).

2. **Dispense an In-Window Order (`ORD-011` on `ADC-01`)**
   - Under **Medication Orders (Due Doses)**, `ORD-011` (Morphine 2 mg, compartment `A1`) is highlighted in green (`APPROVED` and `IN WINDOW`).
   - Click **Dispense** on `ORD-011`.
   - The cabinet receives `DISPENSE_RESPONSE` (`ALLOW`), queues `EVENT DISPENSE` and `INVENTORY` decrement (`49 / 50`), and updates the HMS dashboard.
   - Clicking **Dispense** on `ORD-012` (`OUTSIDE_WINDOW`), `ORD-013` (`NOT_APPROVED`), or `ORD-014` (`SCHEDULE_CHANGED`) demonstrates HMS denial reasons.

3. **Raise a Hardware Fault and Recover**
   - Under **Cabinet Controls**, choose a fault type (such as `DRAWER_UNLOCK_FAIL`) and click **Report Fault**.
   - The cabinet raises a `CRITICAL` alarm, locks all compartments, enters `Fault` mode, and appears in `Fault` on the HMS dashboard (`http://127.0.0.1:8000`).
   - Acknowledge the alarm on the HMS dashboard to send `ALARM_ACK` back to the cabinet (silences local sound while keeping the visual alert).
   - Click **Repair & Self-Test** on the cabinet to enter `Maintenance`, pass self-test, send `ALARM_CLEARED`, and return to `Normal` (`Online` on HMS).

4. **Unplug, Queue Offline, and Replay**
   - Click **Unplug Link (Go Offline)**. Connection status changes to `link down`, heartbeats stop, and sequenced actions are queued locally.
   - Perform an action while unplugged (for example, dispense `ORD-011` using the synced offline schedule, return/waste a dose, or restock a compartment). Watch **Queued** increment.
   - Click **Plug In Link (Reconnect & Replay)**. The cabinet reconnects, sends a heartbeat first, replays queued messages one at a time in `seq` order waiting for each `ACK`, and sends a final heartbeat with `queueLength = 0` so the HMS clears stale status.

## Layout

- `start_hms.sh` / `start_hms.bat` - Starts HMS (`../Part-B-HMS-code` or `./Part-B-HMS-code`) and opens `http://127.0.0.1:8000`
- `adc.sh` / `adc.bat` - Starts cabinet `N` (`1..10`) and opens `http://127.0.0.1:810N`
- `adc/` - ADC web server, WebSocket client, offline queue, and static nurse UI
- `../Part-B-HMS-code/` - Existing HMS codebase (with `U-1234` / `B-1234` / `1234` added in `hms/seed.py`)
- `mismatches.txt` - Differences observed between HMS code and the alignment document
- `requirements.txt` - Python dependencies shared by HMS and ADC
