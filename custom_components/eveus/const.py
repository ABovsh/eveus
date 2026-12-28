"""Constants for the Eveus integration."""
from typing import Final, Dict, List, Literal

DOMAIN: Final[str] = "eveus"

# Update intervals
CHARGING_UPDATE_INTERVAL: Final[int] = 30
IDLE_UPDATE_INTERVAL: Final[int] = 60
# Kept short on purpose: powering the charger off between sessions is a
# normal workflow here, so a returning charger must reappear in HA within
# one offline cycle (worst case 60 s). A refused LAN request once a minute
# is negligible load.
OFFLINE_UPDATE_INTERVAL: Final[int] = 60
# The poll after a single miss. Home Assistant schedules a poll at a whole
# second plus a per-coordinator offset, so the ordinary next one landed 59-62 s
# after the miss, racing the 60 s grace window; every miss then published a
# zero-length `unavailable` on every entity (REVE misses one /main reply about
# every 40 minutes). A retry well inside the 30 s control grace covers it.
FIRST_FAILURE_RETRY_INTERVAL: Final[int] = 15
# Request timeouts. Measured /main latency is p99 0.36 s, max 0.41 s over 200
# polls on one charger with good Wi-Fi; 10 s keeps wide headroom for weak links
# and older firmware, which that sample did not cover, and a command gets two
# more. A stalled charger holds the command lock for three timeouts plus
# backoff (~40 s), down from ~77 s at the old 20/25 s, so a queued SOC-limit
# Stop no longer waits more than a minute behind a dead request.
UPDATE_TIMEOUT: Final[int] = 10
COMMAND_TIMEOUT: Final[int] = 12
# REVE's GraphQL answers in ~0.05-0.3 s, but ~5.2 s on every request while the
# charger has no internet (up to 7.5 s as it sets up a cloud session; measured
# 2026-10-24 on REVE_PLUS 1.0.3), so it waits as long as a /main read. A read
# rides inside a /main poll, so a hanging one may delay that poll by at most
# this much, once per retry window.
GRAPHQL_TIMEOUT: Final[int] = 10

# Charger device-state value that means "idle/standby" (CHARGING_STATES[2]).
DEVICE_STATE_STANDBY: Final[int] = 2
# Charger device-state value that means "actively charging" (CHARGING_STATES[4]).
DEVICE_STATE_CHARGING: Final[int] = 4
# Charger device-state value that the firmware names "Charge Complete"
# (CHARGING_STATES[5]) — also where a closing schedule window or a fired limit
# parks a charge, so on its own it does not mean the car is full.
DEVICE_STATE_COMPLETE: Final[int] = 5
# Charger device-state value that means "error" (CHARGING_STATES[7]).
DEVICE_STATE_ERROR: Final[int] = 7

# Payload key holding the original device-state code when a firmware-1.x
# state was translated to its modern equivalent (GitHub issue #11). Synthetic
# (never sent by the charger); surfaced as the State sensor's `raw_state`
# attribute for diagnostics.
LEGACY_RAW_STATE_KEY: Final[str] = "_legacy_raw_state"
# Substate derived from the legacy state table and safe to read as a modern code.
LEGACY_SUBSTATE_MAPPED_KEY: Final[str] = "_legacy_substate_mapped"
# Pilot codes reported as unknown by the pre-R3 charger page.
LEGACY_UNKNOWN_PILOTS: Final = frozenset({0, 4, 6})


def is_modern_firmware_payload(data: dict) -> bool:
    """Whether a /main payload comes from firmware that uses the modern maps.

    Firmware 1.x (MCU_SW_version 151, GitHub issue #11) omits verFWMain and
    its legacy `firmware` alias entirely; modern firmware always sends one of
    them. This single marker — not the field values — is what decides whether
    the payload's `state`/`subState` codes can be read with CHARGING_STATES,
    NORMAL_SUBSTATES and ERROR_STATES.
    """
    return bool(data.get("verFWMain") or data.get("firmware"))

# INVARIANT: a "session" for the charger's own counters is a PLUG-IN CYCLE,
# not a charge. sessionEnergy/sessionTime/sessionMoney run from plug-in to
# unplug and keep accumulating across pauses, manual stops, Charge Complete
# and recovered faults; only unplugging zeroes them. Anything anchored to
# those counters — Initial SOC above all — must be anchored per plug-in too.
# The state sets below describe what the charger is doing right now, which is
# a different question; do not read them as session boundaries.
#
# Device states that count as "a charging session is in progress": actively
# Charging (4) or briefly Paused (6) mid-session. Excludes Connected (3) where
# the car is plugged in but no session is running, and Charge Complete (5).
SESSION_ACTIVE_STATES: Final[frozenset[int]] = frozenset({4, 6})

# Device states in which a car is physically plugged in (mirrors the Car
# Connected binary sensor). Error (7) is indeterminate — the firmware cannot
# tell whether the plug is still seated.
CONNECTED_STATES: Final[frozenset[int]] = frozenset({3, 4, 5, 6})
PLUG_UNKNOWN_STATES: Final[frozenset[int]] = frozenset({DEVICE_STATE_ERROR})

# Bus events fired by the coordinator on observed device-state transitions.
# Transitions across an offline gap are deliberately silent: after any failed
# poll the transition memory resets, so a state change that happened while the
# charger was unreachable never fabricates an event.
EVENT_CHARGING_STARTED: Final[str] = "eveus_charging_started"
EVENT_CHARGING_FINISHED: Final[str] = "eveus_charging_finished"
EVENT_ERROR: Final[str] = "eveus_error"
EVENT_CAR_CONNECTED: Final[str] = "eveus_car_connected"
EVENT_CAR_DISCONNECTED: Final[str] = "eveus_car_disconnected"

# Why a charging session ended, keyed by the state it transitioned into.
FINISHED_REASONS: Final[Dict[int, str]] = {
    2: "unplugged",
    3: "stopped",
    5: "complete",
    6: "paused",
}

# Default SOC efficiency correction (%) when the user has not provided the helper.
DEFAULT_SOC_CORRECTION: Final[float] = 7.5

# Availability and resilience - optimized for WiFi connections
AVAILABILITY_GRACE_PERIOD: Final[int] = 60
CONTROL_GRACE_PERIOD: Final[int] = 30
ERROR_LOG_RATE_LIMIT: Final[int] = 300
OPTIMISTIC_CONTROL_TTL: Final[int] = 120

# What Home Assistant hands back when it has no usable value to restore. Every
# `_async_restore_state` on every platform rejects the same three, so the rule
# is spelled once here rather than re-typed per platform: a control seeded from
# "unknown" would take that string as a device reading. Each path also runs its
# own parse or option lookup afterwards, which rejects these anyway, so this is
# an early exit rather than the only defence.
UNUSABLE_RESTORED_STATES: Final[tuple] = (None, "unknown", "unavailable")

# CR2032 coin cell inside the charger (reported as `vBat`). A low reading is
# surfaced as an informational "replace soon" notice (we don't model exactly
# which charger functions depend on it, only that some may be limited). The
# CR2032 discharge curve
# is flat until end of life, then drops off a cliff. The charger
# is observed to run fine down to ~2.1 V, so the warning holds off until below
# 2.0 V — deep on the discharge tail but still at the edge of the RTC's retention
# floor, replace-now territory. The clear threshold sits above the fire threshold
# so a reading hovering at the edge can't flap, and the warning only fires after
# several consecutive low polls so a single glitchy ADC read can't raise a scary
# "replace your battery" notice.
BATTERY_LOW_THRESHOLD_VOLTS: Final[float] = 2.0
BATTERY_OK_THRESHOLD_VOLTS: Final[float] = 2.3
BATTERY_LOW_DEBOUNCE_POLLS: Final[int] = 3
# A CR2032 cell cannot physically read above a few volts; anything higher is a
# corrupt sample and must neither advance the debounce nor clear an active
# warning.
BATTERY_VBAT_MAX_PLAUSIBLE_VOLTS: Final[float] = 5.0

# Safety repair thresholds. Firmware faults trigger immediately; raw telemetry
# requires consecutive valid polls and recovery hysteresis to prevent flapping.
GROUND_TRIGGER_POLLS: Final[int] = 3
GROUND_CLEAR_POLLS: Final[int] = 2
GROUND_CONTROL_TRIGGER_POLLS: Final[int] = 3
GROUND_CONTROL_CLEAR_POLLS: Final[int] = 2
# Error state with an unrecognized/zero fault code: debounce harder than the
# per-code policies since the cause is by definition unverified.
UNKNOWN_ERROR_TRIGGER_POLLS: Final[int] = 3

TEMPERATURE_HIGH_C: Final[float] = 80.0
TEMPERATURE_RECOVERED_C: Final[float] = 75.0
TEMPERATURE_TRIGGER_POLLS: Final[int] = 2
TEMPERATURE_RECOVERY_POLLS: Final[int] = 3
MIN_VALID_TEMPERATURE_C: Final[float] = -40.0
MAX_VALID_TEMPERATURE_C: Final[float] = 150.0

MAX_VALID_LEAKAGE_CURRENT_MA: Final[float] = 100_000.0

FAULT_RECOVERY_POLLS: Final[int] = 2

# Charger clock drift vs Home Assistant. Beyond the threshold, schedules and
# tariff windows execute at the wrong wall-clock time, so a Repairs notice
# points the user at the Time Zone select and the Sync Time button. Debounced
# like the other notices so a single corrupt RTC reading can't alarm, and the
# notice clears only after consecutive in-sync polls. The integration never
# rewrites the charger clock by itself.
CLOCK_DRIFT_THRESHOLD_SECONDS: Final[int] = 600
CLOCK_DRIFT_TRIGGER_POLLS: Final[int] = 3
CLOCK_DRIFT_CLEAR_POLLS: Final[int] = 2
# Recovery hysteresis (same idea as the battery-voltage OK threshold): once the
# notice is active, drift must drop below this — not merely under the trigger
# threshold — to count toward clearing, so a clock hovering at nine minutes
# wrong can't silently dismiss the warning. A real fix (Sync Time) lands ~0.
CLOCK_DRIFT_CLEAR_THRESHOLD_SECONDS: Final[int] = 120
# A drift within this distance of a non-zero whole hour is classified as a
# wrong Time Zone select / DST mismatch (the RTC may be slightly off on top),
# selecting the timezone-specific repair message instead of the sync one.
CLOCK_DRIFT_TZ_MATCH_TOLERANCE_SECONDS: Final[int] = 300
# Sanity window for the charger RTC (shared by the Time Drift sensor and the
# clock-drift Repairs notice via get_charger_utc_seconds).
MAX_VALID_SYSTEM_TIME: Final[int] = 4102444800
# Plausible charger timeZone offsets, hours.
MIN_VALID_TIMEZONE_H: Final[int] = -12
MAX_VALID_TIMEZONE_H: Final[int] = 14
# Time Drift sensor banding: drift within the tolerance reads as exactly 0 and
# larger drifts snap to a coarse grid, so a second or two of poll-timing jitter
# never produces a new recorded state in the HA database.
TIME_DRIFT_TOLERANCE_SECONDS: Final[int] = 5
TIME_DRIFT_QUANTUM_SECONDS: Final[int] = 30

# Opt-in "follow Home Assistant time zone": the charger holds one whole-hour
# offset and never follows daylight saving, so the integration can write Home
# Assistant's current offset to it. The offset must differ for several polls
# before it is written (a transient reading never moves the charger), and a
# write that did not take is retried only after a pause so a charger that
# refuses it is not hit on every poll.
CONF_FOLLOW_HA_TIME_ZONE: Final[str] = "follow_ha_time_zone"
TIME_ZONE_FOLLOW_POLLS: Final[int] = 3
TIME_ZONE_FOLLOW_RETRY_POLLS: Final[int] = 10

# Current limits
MIN_CURRENT: Final[int] = 7
RESTRICTED_MODE_KEY: Final[str] = "restricted_mode"
# Pre-R3 firmware: 16 while the 16 A adapter is fitted, 255 without one.
ADAPTER_KEY: Final[str] = "adapter"
MODEL_16A: Final[str] = "16A"
MODEL_32A: Final[str] = "32A"
MODEL_40A: Final[str] = "40A"
MODEL_48A: Final[str] = "48A"
MODELS: Final[List[str]] = [MODEL_16A, MODEL_32A, MODEL_40A, MODEL_48A]

MODEL_MAX_CURRENT: Final[Dict[str, int]] = {
    MODEL_16A: 16,
    MODEL_32A: 32,
    MODEL_40A: 40,
    MODEL_48A: 48,
}

# Firmware-supported "Minimum voltage" values (gridRange=0 / 230 V), in the
# order the select shows them. Single source of truth: the Minimum voltage
# select offers exactly these, and the Undervoltage threshold number derives
# its dynamic write floor (minVoltage + 10) only from a value on this list —
# a malformed or off-list minVoltage must not widen the floor below the safe
# static minimum. Kept here so the two platforms cannot drift apart.
MIN_VOLTAGE_OPTIONS: Final[List[str]] = [
    "200", "180", "175", "170", "165", "160", "155", "150",
]

# Upper sanity ceilings for live telemetry, shared by the display sensors and
# the SOC/ETA calculations so both reject the same corrupt finite outliers
# (a finite but impossible value like 1e100) instead of only the display side.
MAX_POWER_W: Final[int] = 100_000
MAX_ENERGY_KWH: Final[int] = 1_000_000
# Generous on purpose — real readings sit far below these. They exist only to
# reject corrupt finite outliers (e.g. voltMeas1 = 1e100) before they reach a
# sensor, a safety policy, or HA long-term statistics.
MAX_VOLTAGE_V: Final[int] = 500
MAX_CURRENT_A: Final[int] = 200
# Largest plausible per-slot schedule energy cap (kWh).
MAX_SCHEDULE_ENERGY_KWH: Final[int] = 200
# `tarif*` fields are reported in hundredths of a currency unit; this bounds the
# RAW value (checked before the /100 transform), so the published per-kWh rate
# cannot exceed ~100k.
MAX_RATE_HUNDREDTHS: Final[int] = 10_000_000
# RSSI is reported in dBm — physically always <= 0, with a typical floor
# around -120 dBm.
MIN_VALID_RSSI_DBM: Final[int] = -120
MAX_VALID_RSSI_DBM: Final[int] = 0
# Upper sanity cap for session duration (seconds). A charging session never runs
# anywhere near a year; the bound only rejects corrupt outliers that would
# otherwise render an overlong HA state string.
MAX_SESSION_TIME_SECONDS: Final[int] = 366 * 24 * 3600
# sessionTime is floored to this step while the charger idles, so the plug-in
# moment derived from it can read this much late. A restored "in this state
# since" stamp is checked against that moment with this much slack.
SESSION_TIME_IDLE_STEP_SECONDS: Final[int] = 300

# An accumulated energy or cost meter writes a recorder row only after this much
# energy has gathered since its last row (and at most once a minute). At 3.6 kW
# that is one row every other minute; above ~6 kW the minute alone paces it.
METER_PUBLISH_BAND_KWH: Final[float] = 0.1
# Upper sanity cap for monetary values (session/tariff cost counters).
MAX_COST_VALUE: Final[int] = 100_000_000

# Configuration
CONF_MODEL: Final[str] = "model"
CONF_SCHEME: Final[str] = "scheme"
DEFAULT_SCHEME: Final[str] = "http"
CONF_PHASES: Final[str] = "phases"
PHASE_OPTIONS: Final[List[int]] = [1, 3]
DEFAULT_PHASES: Final[int] = 1
# "reve" once the charger has answered as REVE, absent otherwise: the entities
# REVE cannot fill are built from it while the charger is switched off.
CONF_FIRMWARE_FAMILY: Final[str] = "firmware_family"
# Built for Eveus firmware only: REVE schedules have no energy limit and REVE
# resets suspendLimits within seconds (hardware test 2026-10-18), so on REVE
# these would read unavailable forever.
EVEUS_FIRMWARE_ONLY_ENTITIES: Final[tuple[tuple[str, str], ...]] = (
    ("switch", "household_socket_16_a"),
    ("switch", "limit_disable_all"),
    ("switch", "schedule_1_energy_limit_enabled"),
    ("switch", "schedule_2_energy_limit_enabled"),
    ("number", "schedule_1_energy_limit"),
    ("number", "schedule_2_energy_limit"),
)

# Integration mode (Basic / Advanced); key kept as soc_mode for entry compatibility
CONF_SOC_MODE: Final[str] = "soc_mode"
SOC_MODE_BASIC: Final[str] = "basic"
SOC_MODE_ADVANCED: Final[str] = "advanced"
SOC_MODE_OPTIONS: Final[List[str]] = [SOC_MODE_BASIC, SOC_MODE_ADVANCED]

# SOC input seed keys (stored in entry.data) + defaults
CONF_INITIAL_SOC: Final[str] = "initial_soc"
CONF_TARGET_SOC: Final[str] = "target_soc"
CONF_BATTERY_CAPACITY: Final[str] = "battery_capacity"
CONF_SOC_CORRECTION: Final[str] = "soc_correction"
# The live SOC inputs, kept in the entry on every change (never by a flow).
CONF_SOC_SAVED: Final[str] = "soc_saved"

# Optional entity_id of an external car SOC sensor. When set, Initial SOC is
# seeded from it once per plug-in cycle; everything downstream keeps using the
# integration's own calculation.
CONF_EXTERNAL_SOC_ENTITY: Final[str] = "external_soc_entity"

DEFAULT_INITIAL_SOC: Final[float] = 20
DEFAULT_TARGET_SOC: Final[float] = 80
DEFAULT_BATTERY_CAPACITY: Final[float] = 50
SOC_CORRECTION_MAX: Final[float] = 20
# The SOC limit stops only at a Target SOC of this much or more: below it any
# real SOC is already past the target, so the stop would end the charge at once.
SOC_LIMIT_MIN_TARGET: Final[float] = 20
SOC_RESET_CHECKPOINT_VERSION: Final = 1

# (min, max) guardrails shared by number ranges and config-flow validation.
SOC_INPUT_LIMITS: Final[Dict[str, tuple]] = {
    "initial_soc": (0, 100),
    "target_soc": (0, 100),
    "battery_capacity": (10, 160),
    "soc_correction": (0, SOC_CORRECTION_MAX),
}


def soc_reset_checkpoint_key(entry_id: str) -> str:
    """Storage key for the reading kept before this entry resets Counter A."""
    return f"eveus_soc_reset_checkpoint_{entry_id}"


def soc_update_signal(entry_id: str) -> str:
    """Per-entry dispatcher signal fired when a SOC input value changes."""
    return f"eveus_soc_update_{entry_id}"


def poll_failure_signal(entry_id: str) -> str:
    """Per-entry dispatcher signal fired on every failed poll."""
    return f"eveus_poll_failure_{entry_id}"


def get_soc_mode(entry) -> str:
    """Return the SOC mode for a config entry.

    An absent OR invalid stored value resolves to advanced, so a corrupt
    ``soc_mode`` can never silently strip the SOC sensors and number entities.
    """
    mode = entry.data.get(CONF_SOC_MODE, SOC_MODE_ADVANCED)
    return mode if mode in SOC_MODE_OPTIONS else SOC_MODE_ADVANCED


# Rate States
RATE_STATES: Final[Dict[int, str]] = {
    0: "Primary Rate",
    1: "Rate 2",
    2: "Rate 3",
    # REVE only: its third and fourth rates, named in its app.
    3: "Rate 4",
    4: "Rate 5",
}

# State Mappings
DeviceState = Literal[0, 1, 2, 3, 4, 5, 6, 7]
ErrorState = Literal[0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14]
SubState = Literal[0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]

CHARGING_STATES: Final[Dict[DeviceState, str]] = {
    0: "Startup",
    1: "System Test",
    2: "Standby",
    3: "Connected",
    4: "Charging",
    5: "Charge Complete",
    6: "Paused",
    7: "Error",
}

ERROR_STATES: Final[Dict[ErrorState, str]] = {
    0: "No Error",
    1: "Grounding Error",
    2: "Current Leak High",
    3: "Relay Error",
    4: "Current Leak Low",
    5: "Box Overheat",
    6: "Plug Overheat",
    7: "Pilot Error",
    8: "Low Voltage",
    9: "Diode Error",
    10: "Overcurrent",
    11: "Interface Timeout",
    12: "Software Failure",
    13: "GFCI Test Failure",
    14: "High Voltage",
}

NORMAL_SUBSTATES: Final[Dict[SubState, str]] = {
    0: "No Limits",
    1: "Limited by User",
    2: "Energy Limit",
    3: "Time Limit",
    4: "Cost Limit",
    5: "Schedule 1 Limit",
    6: "Schedule 1 Energy Limit",
    7: "Schedule 2 Limit",
    8: "Schedule 2 Energy Limit",
    9: "Waiting for Activation",
    10: "Paused by Adaptive Mode",
}


def get_charging_state(state_value: int) -> str:
    """Get charging state mapping."""
    return CHARGING_STATES.get(state_value, "Unknown")


def get_error_state(state_value: int) -> str:
    """Get error state mapping."""
    return ERROR_STATES.get(state_value, "Unknown Error")


def get_normal_substate(state_value: int) -> str:
    """Get normal substate mapping."""
    return NORMAL_SUBSTATES.get(state_value, "Unknown State")
