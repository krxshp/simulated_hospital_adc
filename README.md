# Simulated Hospital ADC

Simulated hospital monitoring system and nurse-facing automated dispensing cabinet (ADC) web app.

## How to run

Python 3.11 or newer is required. From `Part-A-ADC-code`, start the HMS dashboard, then start a cabinet in a second terminal:

```bash
./start_hms.sh
./adc.sh 1
```

The dashboard is at http://127.0.0.1:8000 and cabinet ADC-01 is at http://127.0.0.1:8101. To run all 10 simulated cabinets instead, use `./run_hms.sh` and `./run_sim.sh` from `Part-B-HMS-code`.

Done for a 3K04 software dev course project.
