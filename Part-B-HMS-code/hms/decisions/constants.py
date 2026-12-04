"""Constants (decision-hiding module).

Secret: the timing and policy values shared with the ADC team.
Every number used by the HMS comes from here, so a change to a value
(for example a longer offline timeout) touches only this file.
The ADC team uses the same values (alignment doc, shared constants).
Values marked CONFIG are also pushed to each ADC in the CONFIG message.
"""

PROTOCOL_VERSION = 1

# Health monitoring (FR-HMS-TRAC-2, AD-03)
HEARTBEAT_PERIOD_S = 30              # CONFIG
MISSED_HEARTBEATS_OFFLINE = 3        # 3 x 30 s = 90 s
OFFLINE_TIMEOUT_S = HEARTBEAT_PERIOD_S * MISSED_HEARTBEATS_OFFLINE
HEALTH_CHECK_PERIOD_S = 1            # how often the HMS looks for silent cabinets

# Messaging (alignment doc)
ACK_TIMEOUT_S = 5                    # ADC side: resend if no ACK
REPLY_DEADLINE_MS = 1000             # AUTH and DISPENSE answers
DISPLAY_DEADLINE_MS = 2000           # ADC detection -> dashboard (NFR-HMS-SEC-1)

# Dispensing policy (AD-02)
DOSE_WINDOW_BEFORE_MIN = 15          # CONFIG
DOSE_WINDOW_AFTER_MIN = 30           # CONFIG

# Inventory (FR-ADC-INV-2, FR-HMS-INV-1)
LOW_STOCK_PCT = 20                   # CONFIG

# Synced schedule older than this is too stale for offline use
STALE_AFTER_H = 24                   # CONFIG

# Dashboard refresh: well inside DISPLAY_DEADLINE_MS
DASHBOARD_POLL_MS = 1000


def config_payload() -> dict:
    """The values every ADC receives in the CONFIG message (version is added by the sender)."""
    return {
        "heartbeatPeriodS": HEARTBEAT_PERIOD_S,
        "doseWindowBeforeMin": DOSE_WINDOW_BEFORE_MIN,
        "doseWindowAfterMin": DOSE_WINDOW_AFTER_MIN,
        "lowStockPct": LOW_STOCK_PCT,
        "staleAfterH": STALE_AFTER_H,
    }
