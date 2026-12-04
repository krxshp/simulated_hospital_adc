# 3K04 Group 33, Part B: Hospital Monitoring System (HMS)

This is the Team B implementation of the Hospital Monitoring System. The HMS monitors 10 Automated Dispensing Cabinets (ADCs). It shows each cabinet's status and alarms on one live screen, and raises an alarm when a cabinet stops responding. The ADCs are simulated (`sim/`). The same WebSocket messages can be used by Team A's real cabinet.

You need Python 3.11 or newer.

## Run it (Windows)

1. Double-click `run_hms.bat`. The first run creates `.venv` and installs the packages. Leave this window open.
2. Open http://127.0.0.1:8000. There is no login. Click **Turn sound on** once so the alarm can beep.
3. Double-click `run_sim.bat` to connect the 10 simulated cabinets. Type `help` in that window to see the commands.
4. To run the tests, double-click `run_tests.bat`.

## Run it (macOS and Linux)

1. In a terminal, from this folder, run `chmod +x run_hms.sh run_sim.sh run_tests.sh` once if the scripts are not already executable.
2. Run `./run_hms.sh`. The first run creates `.venv` and installs the packages. Leave this terminal open.
3. Open http://127.0.0.1:8000. There is no login. Click **Turn sound on** once so the alarm can beep.
4. In a second terminal, run `./run_sim.sh`. Type `help` to see the commands.
5. To run the tests, run `./run_tests.sh`.

You can also do the same steps by hand: `python3 -m venv .venv`, activate it (`source .venv/bin/activate` on macOS/Linux, `.venv\Scripts\activate` on Windows), run `pip install -r requirements.txt`, then `python -m hms --reset` in one terminal and `python -m sim` in another.

## Demo script (simulator commands)

| Shows | Command | What to point at |
|---|---|---|
| Receive alarm, then display | `alarm 3 DRAWER_UNLOCK_FAIL A2` | Red banner and sound, ADC-03 turns Fault, alarm routed to Maintenance |
| Acknowledge | Click **Acknowledge** | The state changes to ACKNOWLEDGED and the cabinet receives ALARM_ACK |
| Repair | `repair 3` | Maintenance, then Normal; the alarm clears |
| Communication loss | `unplug 5`, then `event 5 DISPENSE`, wait about 90 s | ADC-05 is Offline, "Data may be out of date", COMM_LOSS alarm |
| Catching up | `plug 5` | The queued event replays with its original time and COMM_LOSS clears |
| Bad messages | `badmsg 1`, `unknown`, `duplicate 1` | NACK MALFORMED, NACK UNKNOWN_CABINET, re-ACK without storing twice |
| Login (ALLOW) | `login 1 B-1004 4444` | AUTH_RESPONSE ALLOW for the seeded ward nurse |
| Login denied, then lockout | `login 1 B-1004 0000` three times | AUTH_RESPONSE DENY, then an AUTH_LOCKOUT security alarm on the Charge nurse route |
| Dispense in the dose window | `dispense 1 ORD-011` | AUTH then DISPENSE_RESPONSE ALLOW (15 min before to 30 min after) |
| Dispense outside the window | `dispense 1 ORD-012` | DISPENSE_RESPONSE DENY OUTSIDE_WINDOW |
| Low stock | `stock 2 A1 3` | INVENTORY stored, LOW_STOCK alarm routed to Pharmacy, "Low stock" on the cabinet card |

Demo staff (PINs are hashed on the wire; these are only for the sim): B-1004 / 4444 (Ward Nurse), B-1001 / 1111 (Charge Nurse), B-1002 / 2222 (Clinical Pharmacist), B-1005 / 5555 (Technician, cannot dispense), B-1006 / 6666 (inactive). Orders for ADC-01: ORD-011 in the window, ORD-012 three hours away, ORD-013 not approved, ORD-014 cancelled.

## Module map

| Module | File |
|---|---|
| M1 AdcTransport | `hms/platform/adc_transport.py` |
| M2 MessageProtocol | `hms/platform/message_protocol.py` |
| M3 EventStore | `hms/platform/event_store.py` |
| M4 Clock | `hms/platform/clock.py` |
| M5 DashboardView | `hms/ui/dashboard_view.py`, `hms/ui/static/` |
| M6 CabinetHealth | `hms/behaviour/cabinet_health.py` |
| M7 AlarmManager | `hms/behaviour/alarm_manager.py` |
| M8 MessageRouter | `hms/behaviour/message_router.py` |
| Directory (staff, orders, inventory) | `hms/behaviour/directory.py` |
| Constants | `hms/decisions/constants.py` |
| Composition root | `hms/app.py` |
