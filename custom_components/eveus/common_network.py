"""Coordinator-backed network handling for Eveus integration."""
from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timedelta, timezone
import logging
from math import isfinite
import re
import time
from collections.abc import Callable
from typing import Any, Final

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .common_command import LEGACY_SCHEDULE_NAMES, CommandManager
from .const import (
    poll_failure_signal,
    CHARGING_STATES,
    CHARGING_UPDATE_INTERVAL,
    CONNECTED_STATES,
    AVAILABILITY_GRACE_PERIOD,
    CONTROL_GRACE_PERIOD,
    DEFAULT_SCHEME,
    DEVICE_STATE_CHARGING,
    DEVICE_STATE_COMPLETE,
    DEVICE_STATE_STANDBY,
    LEGACY_RAW_STATE_KEY,
    LEGACY_SUBSTATE_MAPPED_KEY,
    LEGACY_UNKNOWN_PILOTS,
    MIN_VOLTAGE_OPTIONS,
    is_modern_firmware_payload,
    DEVICE_STATE_ERROR,
    ERROR_LOG_RATE_LIMIT,
    MAX_COST_VALUE,
    MAX_ENERGY_KWH,
    MAX_SESSION_TIME_SECONDS,
    SESSION_TIME_IDLE_STEP_SECONDS,
    EVENT_CAR_CONNECTED,
    EVENT_CAR_DISCONNECTED,
    EVENT_CHARGING_FINISHED,
    EVENT_CHARGING_STARTED,
    EVENT_ERROR,
    get_error_state,
    FIRST_FAILURE_RETRY_INTERVAL,
    IDLE_UPDATE_INTERVAL,
    OFFLINE_UPDATE_INTERVAL,
    PLUG_UNKNOWN_STATES,
    RESTRICTED_MODE_KEY,
    SESSION_ACTIVE_STATES,
)
from ._payload import PayloadError, validate_main_payload
from .charge_reason import finish_reason, reached_limit, reve_schedule_wait_state
from .client import UPDATE_TIMEOUT_OBJ, basic_auth, fetch_json
from .reve import (
    FAMILY_CLASSIC,
    FAMILY_REVE,
    LEAKAGE_KEY,
    REVE_LIMIT_STORE_VERSION,
    ReveApi,
    is_reve_payload,
    normalize_reve_payload,
    reve_limit_store_key,
    snapshot_limit_refusal,
)
from .meter_guard import (
    METER_SAVE_INTERVAL_SECONDS,
    METER_STORE_VERSION,
    MeterGuard,
    RESET_AT,
    meter_store_key,
)
from .snapshot import EveusSnapshot
from .utils import RateLog, get_safe_value

# Shared with the config flow so setup and polling can never run on two
# different budgets (see client.py).
_UPDATE_TIMEOUT_OBJ: aiohttp.ClientTimeout = UPDATE_TIMEOUT_OBJ

# Sequence of refreshes after a successful command. Covers both fast
# commits (e.g. Charging Current — applied immediately, visible at 3 s)
# and slow state transitions (Stop Charging off + One Charge on — the
# contactor typically closes 5-15 s after the command, so a single early
# poll catches the device still in Standby/Connected and the coordinator
# then reverts to the 60 s idle cadence, hiding the real transition for
# almost a minute).
POST_COMMAND_REFRESH_DELAYS: tuple[int, ...] = (3, 10, 20)

# Minimum gap between transition-triggered poll bursts. A state transition
# observed between two scheduled polls (schedule/charger-UI/OCPP-started
# session, fault, unplug) triggers the same short refresh burst as a command,
# so external changes surface quickly without raising idle traffic. The gap
# stops a flapping state from keeping the coordinator in a permanent burst.
TRANSITION_BURST_MIN_GAP: float = 30.0

_LOGGER = logging.getLogger(__name__)
_CHARGING_INTERVAL = timedelta(seconds=CHARGING_UPDATE_INTERVAL)
_IDLE_INTERVAL = timedelta(seconds=IDLE_UPDATE_INTERVAL)
_OFFLINE_INTERVAL = timedelta(seconds=OFFLINE_UPDATE_INTERVAL)
_UPDATE_INTERVALS = {
    CHARGING_UPDATE_INTERVAL: _CHARGING_INTERVAL,
    IDLE_UPDATE_INTERVAL: _IDLE_INTERVAL,
    OFFLINE_UPDATE_INTERVAL: _OFFLINE_INTERVAL,
}

# Offline backoff is deliberately flat and short: powering the charger off
# between sessions is a normal workflow, so a returning charger must show up
# within one OFFLINE_UPDATE_INTERVAL tick (worst case 60 s). The deadline only
# dedupes extra attempts inside a cycle (e.g. burst refreshes landing during an
# outage); it never defers past the next scheduled tick. It also bounds the
# skip check, so a backward wall-clock step (which would otherwise leave the
# deadline far in the future) can't strand the charger as unavailable: a
# remaining wait beyond this means the clock moved.
_MAX_OFFLINE_BACKOFF = min(30, OFFLINE_UPDATE_INTERVAL // 2)
# Sensors asking for the last session in the same moment share one read.
LAST_SESSION_SHARE_SECONDS = 10.0


class EveusUnreachable(UpdateFailed):
    """The charger did not answer at all.

    Distinct from every other poll failure because it is the only one that a
    later poll can fix on its own: the charger is switched off, or off the
    network. Setup reads the type, not the message, to decide whether an entry
    may start without a first reading (see ``async_setup_entry``).
    """


_SESSION_FIGURES: Final = (
    ("sessionEnergy", float, MAX_ENERGY_KWH),
    ("sessionMoney", float, MAX_COST_VALUE),
    ("sessionTime", int, MAX_SESSION_TIME_SECONDS),
)


def _carry_session_figures(prior: Any, current: dict[str, Any]) -> dict[str, Any]:
    """This charging poll as the finish sample, keeping a session figure from
    the previous charging poll of the same charge when this one has none (a
    REVE /main fallback stops carrying the counters after five minutes)."""
    if prior is None:
        return current
    carried = {
        key: prior[key]
        for key, kind, maximum in _SESSION_FIGURES
        if _bounded(get_safe_value(current, key, kind), maximum) is None
        and _bounded(get_safe_value(prior, key, kind), maximum) is not None
    }
    return {**current, **carried} if carried else current


def _final(charging: Any, stopped: Any, key: str, kind: type, maximum: float) -> Any:
    """A session figure as the charge ended: the stop poll's when it grew past
    the last charging poll (the charge ran on between them), else the last
    charging poll's (a reset to 0 on unplug or completion never wins).
    ``None`` for a charge no poll measured: a lone 0 is that reset too."""
    # Reject each impossible endpoint before choosing the larger one; an
    # outlier must not mask the other poll's valid, persistent summary.
    last = _bounded(get_safe_value(charging, key, kind), maximum)
    end = _bounded(get_safe_value(stopped, key, kind), maximum)
    if last is None:
        return end or None
    return end if end is not None and end > last else last


def _bounded(value: float | int | None, maximum: float) -> float | int | None:
    """Return the value only when it sits in [0, maximum], else None.

    The charging_finished event snapshot feeds the persistent Last Session
    sensors, so it must apply the same sanity bounds as the live sensors
    reading these fields — a corrupt finite outlier in the final charging
    poll would otherwise latch (and survive restarts) until the next session.

    Precision is part of that parity: the live Session Energy/Cost specs
    declare ``precision=2``, so the firmware's float dust never reaches their
    state. Rounding here keeps the captured twin from publishing it either
    (live HA read ``last_session_energy = 27.9899997711182`` against a Session
    Energy of 28.0 on 2026-09-12). ``round`` returns an int unchanged, so the
    integer duration field keeps its type. The bound is still checked on the
    RAW value, so rounding can never lift a reading in through the ceiling.
    """
    if value is None or not 0 <= value <= maximum:
        return None
    return round(value, 2)


def _apply_legacy_state(data: dict[str, Any], state: int, mapped: tuple[int, int]) -> None:
    """Replace a pre-R3 state code with its canonical state and substate."""
    data[LEGACY_RAW_STATE_KEY] = state
    data["state"], substate = mapped
    if "subState" not in data:
        data["subState"] = substate
        data[LEGACY_SUBSTATE_MAPPED_KEY] = True


def _looks_charging_from_measurements(data: dict[str, Any]) -> bool:
    """Electrical-measurement signal that a session is actually delivering power.

    Used for firmware whose state codes can't answer the question themselves
    (firmware 1.x / MCU_SW_version 151, GitHub issue #11): unmapped states in
    the adaptive-interval fallback, and the legacy code 3 in
    ``normalize_legacy_device_state`` (1.x reports 3 both plugged-idle and
    actively charging). Modern known states 0-7 always decide charging
    activity from the state value itself and never reach this helper.
    """
    snapshot = EveusSnapshot.parse(data)
    power = snapshot.power_w
    current = snapshot.cur_meas[0]
    return (power is not None and power > 0) or (current is not None and current > 0)


# Firmware-1.x device-state codes with a different meaning than the modern
# 0-7 map (GitHub issue #11). The 1.x web page names 1-6 after the pilot
# states A-F (Ready, Wait, Charge, D, E, F); 3 is reported during active
# charging (modern firmware: 3 = connected-idle, 4 = charging). 20 is the
# page's "Disabled by user": the #11 capture shows it with the Stop flag set.
_LEGACY_USER_STOP_STATE = 20
_LEGACY_CHARGING_CANDIDATE_STATE = 3
# `pilot` values the 1.x page shows as "car connected" (states B, C and E).
_LEGACY_CAR_CONNECTED_PILOTS: Final = frozenset({2, 3, 5})
# The 1.x page shows Ground control on for 2 and off for 1; 3.x uses 1 and 0.
_LEGACY_GROUND_CTRL: Final = {2: 1, 1: 0}
# limitsStatus holds the Stop, schedule and limit flags as one word; every
# pre-R3 build reports it, while the separate keys are missing on older 1.x.
_LEGACY_LIMITS_STATUS_BITS: Final = {
    "energyLimitS": 0,
    "timeLimitS": 1,
    "moneyLimitS": 2,
    "sh1Enabled": 3,
    "sh2Enabled": 4,
    "sh1EnergyEnable": 5,
    "sh1CurrentEnable": 6,
    "sh2EnergyEnable": 7,
    "sh2CurrentEnable": 8,
    "evseEnabled": 9,
    "suspendLimits": 10,
    "delayedLimit": 11,
    "suspendErrors": 12,
    "suspendSchedules": 13,
}

# 1.x codes 1-7 also exist on newer firmware with other meanings, so they
# translate only after /init has reported a 1.x version (see
# ``_legacy_confirmed``); a missing verFWMain alone does not prove 1.x.
_LEGACY_LOW_STATE_MAP: Final[dict[int, tuple[int, int]]] = {
    1: (DEVICE_STATE_STANDBY, 0),  # Ready: no car
    2: (3, 0),  # Wait: car connected
    4: (DEVICE_STATE_ERROR, 7),  # D, E, F: pilot faults
    5: (DEVICE_STATE_ERROR, 7),
    6: (DEVICE_STATE_ERROR, 7),
    7: (DEVICE_STATE_ERROR, 2),  # Leakage; 24 is the low-leak code
}
# An MCU_SW_version below this is firmware 1.x (151 = 1.51, issue #11); an
# ESP_SW_version of any value proves 1.x or 2.x on its own.
_LEGACY_INIT_VERSION_LIMIT: Final = 200
# /init is the only proof of 1.x: a transient failure is retried this much later.
_INIT_RETRY_SECONDS: Final = 300
_MANUAL_MODE_STORAGE_KEY: Final = "manual_mode_started_at"
_MANUAL_MODE_CLOCK_KEY: Final = "manual_mode_session_time"
_R3018_WIFI_STORAGE_KEY: Final = "r3018_wifi_host"
# Stop deferring state interpretation after this many failed discovery attempts.
_INIT_STATE_DEFER_ATTEMPTS: Final = 3
# HTTP answers to /init that may change on the next try; any other status is final.
_INIT_RETRY_STATUSES: Final = frozenset({408, 425, 429, 500, 502, 503, 504})
# Pre-R3 Minimum voltage is readable only from /init; a change made on the
# charger's own page shows up within this period.
_LEGACY_INIT_REFRESH_SECONDS: Final = 900

_LEGACY_TARIFF_CURRENCY_VERSION_MAX: Final = 133
_LEGACY_TARIFF_PRICE_KEYS: Final = ("tarif", "tarif_2", "tarif_3")
_LEGACY_TARIFF_NAMES: Final = {
    "tarifAValue": "tarif_2",
    "tarifBValue": "tarif_3",
    "tarifAEnable": "tarif_2_status",
    "tarifBEnable": "tarif_3_status",
    "tarifAStart": "tarif_2_start",
    "tarifAStop": "tarif_2_stop",
    "tarifBStart": "tarif_3_start",
    "tarifBStop": "tarif_3_stop",
    "activeTarif": "current_tarif",
}

# Codes from the 1.x web interface mapped to canonical (state, subState) pairs.
# None of them occurs on newer firmware, whose states are 0-7.
_LEGACY_STATE_MAP: Final[dict[int, tuple[int, int]]] = {
    8: (DEVICE_STATE_ERROR, 1),
    9: (DEVICE_STATE_ERROR, 5),
    10: (DEVICE_STATE_ERROR, 6),
    11: (DEVICE_STATE_ERROR, 5),  # Relay overheat is inside the box.
    12: (DEVICE_STATE_ERROR, 10),
    13: (DEVICE_STATE_ERROR, 14),
    14: (DEVICE_STATE_ERROR, 8),
    15: (DEVICE_STATE_COMPLETE, 3),
    16: (DEVICE_STATE_COMPLETE, 2),
    17: (DEVICE_STATE_COMPLETE, 4),
    18: (DEVICE_STATE_COMPLETE, 5),
    19: (DEVICE_STATE_COMPLETE, 7),
    21: (DEVICE_STATE_ERROR, 3),
    22: (6, 10),  # Paused by Adaptive Mode
    23: (DEVICE_STATE_ERROR, 9),
    24: (DEVICE_STATE_ERROR, 4),
}
# Consecutive zero-power polls tolerated before a translated legacy Charging
# state reverts to Connected. A momentary zero-power sample mid-session
# (charge-current renegotiation, a balancing tick) would otherwise flip the
# state for one poll and fire a spurious charging_finished/charging_started
# event pair, corrupting the Last Session sensors.
_LEGACY_PAUSE_GRACE_POLLS = 2


type _PollReading = tuple[dict[str, Any], float, frozenset[str], bool]


def _state_needs_firmware(data: dict[str, Any]) -> bool:
    """Whether these same wire values can describe different device states."""
    state = get_safe_value(data, "state", int)
    return state in _LEGACY_LOW_STATE_MAP or (
        state == _LEGACY_CHARGING_CANDIDATE_STATE and _looks_charging_from_measurements(data)
    )


def _possible_legacy_pilot_fault(data: dict[str, Any]) -> bool:
    """A matching D, E or F pilot corroborates the legacy fault code."""
    state = get_safe_value(data, "state", int)
    return state in (4, 5, 6) and get_safe_value(data, "pilot", int) == state


def _has_fractional_legacy_tariff(data: dict[str, Any]) -> bool:
    return any(
        isinstance(value := data.get(key), float)
        and isfinite(value)
        and not value.is_integer()
        for key in _LEGACY_TARIFF_PRICE_KEYS
    )


def _modern_payload(data: dict[str, Any]) -> bool:
    """An R3 Wi-Fi version identifies the state map even without verFWMain."""
    wifi = data.get("verFWWifi")
    return is_modern_firmware_payload(data) or (
        isinstance(wifi, str) and bool(re.search(r"(?:^|-)R3\.\d+\.\d+$", wifi.strip()))
    )


class EveusUpdater(DataUpdateCoordinator[dict[str, Any]]):
    """Data coordinator for an Eveus charger."""

    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        hass: HomeAssistant,
        scheme: str = DEFAULT_SCHEME,
        config_entry: ConfigEntry | None = None,
        device_number: int | None = None,
        model: str | None = None,
    ) -> None:
        """Initialize updater."""
        # HA logs the coordinator name at ERROR/INFO level on poll failures, so
        # it must stay host-free to honor the host-redaction-in-logs guarantee.
        # The device number keeps multi-charger logs distinguishable instead.
        coordinator_name = (
            f"Eveus EV Charger {device_number}"
            if device_number is not None
            else "Eveus EV Charger"
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=coordinator_name,
            update_interval=_CHARGING_INTERVAL,
        )
        self.host = host
        self.scheme = scheme
        self.device_number = device_number
        # Configured charger model, so runtime polls reject a currentSet above
        # THIS model's maximum (a wrong-host/corrupt payload) instead of only the
        # largest supported model's maximum.
        self._model = model
        self._basic_auth = basic_auth(username or "", password or "")
        self._command_manager = CommandManager(self)

        self._poll_results: deque[bool] = deque(maxlen=20)
        self.poll_sequence = 0
        self._consecutive_failures = 0
        # 0.0 until the first successful poll, so connection_quality does not
        # report "healthy" before the charger has ever answered.
        self._last_success_time = 0.0
        # Monotonic twin of _last_success_time: ages must survive wall-clock
        # corrections (NTP, VM resume), which would otherwise freeze offline
        # detection and health reporting until wall time catches up.
        self._last_success_monotonic = 0.0
        self._latency_samples: deque[float] = deque(maxlen=10)
        self._connection_quality_cache: dict[str, Any] | None = None

        self._availability_log = RateLog()
        self._silent_mode = False
        self._offline_announced = False
        self._last_error: str | None = None
        self._device_available = True
        self._device_registry_finalized = False
        self._next_poll_attempt = 0.0
        # Successful polls still owed at the offline cadence after an outage,
        # so a single recovered tick can't snap straight back to fast polling.
        self._offline_probation = 0
        # The cadence a quick retry after one missed poll replaced; see
        # FIRST_FAILURE_RETRY_INTERVAL.
        self._interval_before_retry: timedelta | None = None
        self._last_observed_state: int | None = None
        self._last_burst_monotonic: float | None = None
        # Transition-event memory, separate from the burst tracker above:
        # unlike it, this resets on every failed poll so transitions that
        # happened across an offline gap stay silent.
        self._event_prev_state: int | None = None
        # Car presence behind the plug events: None while unknown or across a gap.
        self._event_prev_plugged: bool | None = None
        self._event_prev_error_code: int | None = None
        # Last payload seen while genuinely Charging, held until the session
        # ends. A fault can interrupt a session for several polls, so the
        # finished event cannot rely on Charging being the immediately
        # preceding state.
        self._event_charging_payload: dict[str, Any] | None = None
        self._force_refresh_requests = 0
        self._poll_lock = asyncio.Lock()
        self._pending_refresh_unsubs: list = []
        # The one outage clock. Anchored to the FIRST failed poll and cleared by
        # the next good one; every entity reads its visibility from here instead
        # of running its own timer. One wake-up per distinct grace period tells
        # the listeners a window closed, because HA notifies them only on the
        # success -> failure edge, never on a repeated failure.
        self._first_failure_monotonic: float | None = None
        # A grace period holds the LAST reading. Until one exists there is
        # nothing to hold, and an entry can now be set up with the charger
        # switched off, so this is a state entities really reach.
        self._ever_succeeded = False  # pragma: no mutate - False vs None is not observable: every read is a truthiness test
        # Set by setup when it could not spend the once-ever /init firmware
        # probe, because no poll had landed yet; see
        # ``probe_init_firmware_on_first_success``.
        self._probe_fw_on_first_success = False  # pragma: no mutate - False vs None is not observable: every read is a truthiness test
        self._grace_timer_unsubs: list = []
        # Set once async_shutdown runs (entry unload / HA stop). Blocks a command
        # that completes mid-unload from scheduling fresh refresh timers, and a
        # just-fired timer from starting a refresh on a torn-down coordinator.
        self._shutting_down = False
        # Firmware-version /init fallback (GitHub issue #11): fw-1.x omits
        # verFWMain/firmware from /main entirely. Populated at most once, on
        # the first successful poll that lacks a firmware field; None means
        # either "not needed" (modern firmware) or "fetch failed/pending".
        self._init_fw_fallback: str | None = None
        self._init_fw_version: int | None = None
        self._init_fw_fetch_done = False
        self._init_fw_lock = asyncio.Lock()
        self._init_fw_failures = 0
        # /init replies in a row that were not JSON: the same page three times is final.
        self._init_fw_bad_replies = 0
        self._init_fw_task: asyncio.Task | None = None
        self._legacy_tariff_hold_until: float | None = None
        self._legacy_init_read_at: float | None = None
        self._legacy_min_voltage: int | None = None
        self._legacy_raw_main: dict[str, Any] | None = None
        # Replaced on every accepted Minimum voltage write; /init compares identity.
        self._legacy_min_voltage_write: object = object()  # pragma: no mutate - only identity against a later object() is compared
        self.legacy_socket_limited = False  # pragma: no mutate - False and None are read only for truthiness
        self._legacy_socket_write = object()  # pragma: no mutate - only identity against a later object() is compared
        # Polls begun so far: a write accepted during a poll is shown only by a
        # later one (the SOC limit's "Disable limits" hold).
        self.polls_started = 0
        # True once /init reported a 1.x version: the positive proof the
        # low-code translation and the 1.x command form need.
        self._legacy_confirmed = False  # pragma: no mutate - False vs None is not observable: every read is a truthiness test
        self._legacy_fractional_tariff_seen = False  # pragma: no mutate - False vs None is not observable: it is only combined with `or`
        # Legacy-firmware charging latch (GitHub issue #11): fw-1.x reports
        # code 3 both plugged-idle and actively charging, distinguishable
        # only by the electrical measurements. Once a session is observed,
        # the translation tolerates _LEGACY_PAUSE_GRACE_POLLS consecutive
        # zero-power polls before reverting, so a momentary dip can't fire a
        # spurious charging_finished/started event pair. Cleared on any
        # failed poll: events across offline gaps are suppressed anyway, and
        # a stale latch must not resurrect "Charging" after an outage.
        self._legacy_charging_latched = False
        self._legacy_zero_power_polls = 0
        # Car presence from the last 1.x reply with a definite pilot, for a
        # Stop whose pilot reads unknown. Forgotten across a poll gap.
        self._legacy_car_present: bool | None = None  # pragma: no mutate - read only through `is True`, so any falsy start is the same
        self._init_fw_retry_at: float | None = None
        # Sticky, never cleared: a charger does not change firmware generation
        # while the entry is loaded. verFWMain is not a required payload field,
        # so one degraded reply that omits it must not demote a modern charger
        # to the 1.x code translation for that poll.
        self._modern_firmware_seen = False
        self.wifi_firmware: str | None = None
        # Sticky like the marker above, for the same reason: one reply that
        # omits the REVE markers must not hand that poll the unreliable
        # tariff/schedule/leak fields REVE reports.
        self._reve_seen = False
        # A charger that is still starting reports its lifetime meters as 0.
        self._meter_guard = MeterGuard()
        # Where its last accepted readings are kept, and what was last saved.
        self._meter_store: Store | None = None
        self._meter_saved: dict[str, Any] = {}
        # A reset being written right now: the shutdown flush saves it, not
        # the guard's older count, which would land on disk after it.
        self._meter_reset_saving: dict[str, Any] | None = None
        self._meter_saved_at: float | None = None
        self._reve = ReveApi(self)
        self._reve.on_limit_values_changed = self._save_reve_limits
        self._limit_store: Store | None = None
        self._limits_saved: dict[str, int | float | str] = {}  # pragma: no mutate - async_load_reve_limits sets it before any save or flush can pass the store check
        self._limits_save_pending = False
        self._manual_mode_loaded = False
        self._last_session_lock = asyncio.Lock()
        self._last_session_read: tuple[float, dict[str, Any]] | None = None
        # Reads finished so far, and whether the last one gave nothing: a
        # reader that waited behind a read shares its outcome, a failure too.
        self._last_session_reads = 0
        self._last_session_empty = False
        # Typed view of the last SUCCESSFUL payload. Held (not cleared) across a
        # failed poll, exactly like `self.data`, so an entity inside its
        # availability grace window keeps republishing the reading behind it.
        self._snapshot = EveusSnapshot.empty()
        self._reve_stop_readback = False
        # Whether the current stretch of state 5 has shown subState 0 — the
        # car ended the charge itself (see `_track_charge_completion`). Held
        # across a failed poll: an outage says nothing about the session, and a
        # Wi-Fi drop after the window closes must not relabel a full car.
        self._charge_completed = False  # pragma: no mutate - False and None are equally falsy; the flag is only read for truthiness
        # The charger's sessionTime at the last poll that confirmed it. The
        # counter runs from plug-in, so going below it means a new plug-in.
        self._charge_completed_at: int | None = None  # pragma: no mutate - only ever read behind the completed flag, which is off here
        # The device state the last good poll showed, and when it was entered:
        # stamped when a change is SEEN between two consecutive good polls,
        # restored across a restart, otherwise None (see `_track_state_since`).
        self._state_since_state: int | None = None
        self._state_since: datetime | None = None
        # The (state, moment) the previous run saved, or the one a poll gap
        # interrupted; settled against the first poll that follows.
        self._state_since_seed: tuple[int, datetime] | None = None
        # A completion restored from the previous run, applied to the first
        # poll that can confirm it is still the same plug-in.
        self._charge_completion_seed: int | None = None

    @property
    def snapshot(self) -> EveusSnapshot:
        """The last good payload, converted and bounded once.

        Sits next to `self.data`: the raw dict stays the source for diagnostics,
        the dashboard card and the device-registry strings, while everything
        that reads a VALUE reads it from here.
        """
        return self._snapshot

    @property
    def is_modern_firmware(self) -> bool:
        """Whether this charger's codes follow the modern state/substate maps."""
        return self._modern_firmware_seen or _modern_payload(self.data or {})

    @property
    def is_legacy_firmware(self) -> bool:
        """Whether a polled reply identifies this charger as firmware 1.x.

        Needs positive evidence: /init reported a 1.x version, the classic
        reply lacks the version marker, and no modern reply was seen before. Before the first poll, on REVE and on
        any newer firmware this is False, so those keep their current forms.
        """
        return (
            self._legacy_confirmed
            and bool(self.data)
            and not self.is_modern_firmware
            and self.firmware_family == FAMILY_CLASSIC
        )

    @property
    def _firmware_state_pending(self) -> bool:
        """Whether to defer ambiguous states while firmware discovery retries."""
        return not self._init_fw_fetch_done and self._init_fw_failures < _INIT_STATE_DEFER_ATTEMPTS

    @property
    def firmware_family(self) -> str:
        """``reve`` once this charger has identified as REVE, else ``classic``."""
        return FAMILY_REVE if self._reve_seen else FAMILY_CLASSIC

    def reve_command_route(self, command: str) -> Callable[[Any], Any] | None:
        """The GraphQL write REVE needs for this command, or ``None`` for ``/pageEvent``."""
        return self._reve.route(command) if self._reve_seen else None

    def command_refusal(self, command: str) -> str | None:
        """Why this charger cannot take the command now, said before it is sent;
        ``None`` to send it (always, except REVE's session limits)."""
        if self.write_profile_pending:
            return "The charger's firmware is not identified yet, so the command form is unknown: try again in a few minutes"  # pragma: no mutate - message text
        if not self._reve_seen:
            return None
        return snapshot_limit_refusal(command, self._snapshot, self._reve.manual_mode)

    @property
    def write_profile_pending(self) -> bool:
        """Whether a classic charger answers /main without saying which firmware
        it runs and /init has not told yet: 1.x and newer firmware take
        different command forms and units, so nothing is sent on a guess."""
        return self._write_profile_pending(self.data)

    def _write_profile_pending(self, data: dict[str, Any] | None) -> bool:
        return (
            bool(data)
            and not self._reve_seen
            and not (self._modern_firmware_seen or _modern_payload(data or {}))
            and not self._legacy_confirmed
            and not self._init_fw_fetch_done
        )

    @property
    def reve_api_answering(self) -> bool | None:
        """Whether REVE's GraphQL answered the last read; ``None`` if unknown."""
        return self._reve.answering if self._reve_seen else None

    @property
    def reve_manual_mode(self) -> bool | None:
        """Whether a REVE station is in manual mode (see ``ManualMode``); ``None`` otherwise."""
        return self._reve.manual_mode.on if self._reve_seen else None

    @property
    def reve_manual_mode_can_turn_off(self) -> bool:
        """Whether releasing Stop or One Charge ends manual mode (REVE_PLUS 1.0.3)."""
        return self._reve_seen and self._reve.manual_mode.supported

    @property
    def reve_station_system(self) -> dict[str, Any]:
        """REVE_PLUS 1.0.3's memory figures and start time; empty otherwise."""
        return self._reve.station_system if self._reve_seen else {}

    async def async_read_last_session(self) -> dict[str, Any] | None:
        """REVE's record of its newest finished session (voltages, end time),
        or None: classic firmware, no session, or the read failed.

        Sensors ask together; reads within ``LAST_SESSION_SHARE_SECONDS`` share
        one answer, so a finish costs one request. A failed read is shared only
        with the readers that waited behind it; a later reader asks again.
        """
        if not self._reve_seen:
            return None
        reads_before = self._last_session_reads
        async with self._last_session_lock:
            now = time.monotonic()
            cached = self._last_session_read
            if cached is not None and now - cached[0] < LAST_SESSION_SHARE_SECONDS:
                return cached[1]
            if self._last_session_reads != reads_before and self._last_session_empty:
                # A read that finished while this one waited gave nothing.
                return None
            result = await self._reve.read_last_session()
            self._last_session_read = None if result is None else (time.monotonic(), result)
            self._last_session_reads += 1
            self._last_session_empty = result is None
            return result

    async def async_load_meter_baseline(self) -> None:
        """Take the lifetime meters' last accepted readings from storage, before
        the first poll: a charger that boots with them at 0 is held against
        them even when Home Assistant began after the charger was switched off.
        Storage trouble leaves the guard with only what it sees itself."""
        entry = self.config_entry
        if entry is None:
            return
        try:
            self._meter_store = Store(self.hass, METER_STORE_VERSION, meter_store_key(entry.entry_id))
            saved = await self._meter_store.async_load()
        except Exception as err:  # noqa: BLE001
            self._meter_store = None
            _LOGGER.debug("Could not load the meter readings: %s", type(err).__name__)
            return
        self._meter_guard.seed(saved)
        self._meter_saved = self._meter_guard.record()

    @property
    def stored_meters(self) -> frozenset[str]:
        """The meters shown from storage: the charger's own reading is not in."""
        return self._meter_guard.stored

    @property
    def held_meters(self) -> frozenset[str]:
        """The meters kept at their last reading while a lower one is confirmed."""
        return self._meter_guard.held

    def meter_reset_at(self, key: str) -> datetime | None:
        """When the meter was last reset, also when that was before a restart."""
        return self._meter_guard.reset_at(key)

    async def async_load_reve_limits(self) -> None:
        """Take the REVE limit values kept by a previous run, before the first
        poll: a value set while its limit was off lives nowhere on the charger,
        so switching the limit on after a restart would otherwise apply the
        charger's older one. Storage trouble leaves only what is read."""
        entry = self.config_entry
        if entry is None:
            return
        try:
            self._limit_store = Store(self.hass, REVE_LIMIT_STORE_VERSION, reve_limit_store_key(entry.entry_id))
            saved = await self._limit_store.async_load()
        except Exception as err:  # noqa: BLE001
            self._limit_store = None
            _LOGGER.debug("Could not load the REVE limit values: %s", type(err).__name__)
            return
        self._reve.seed_limit_values(saved)
        self._limits_saved = self._reve.limit_values()
        if isinstance(saved, dict) and saved.get(_R3018_WIFI_STORAGE_KEY) == self.host:
            self.wifi_firmware = "R3.01.8"
            self._limits_saved[_R3018_WIFI_STORAGE_KEY] = self.host
        started_at = saved.get(_MANUAL_MODE_STORAGE_KEY) if isinstance(saved, dict) else None
        now = time.time()
        if type(started_at) in (int, float) and 0 <= started_at <= now:
            self._manual_mode_loaded = True
            self._limits_saved[_MANUAL_MODE_STORAGE_KEY] = started_at
            clock = saved.get(_MANUAL_MODE_CLOCK_KEY)
            if type(clock) in (int, float):
                self._limits_saved[_MANUAL_MODE_CLOCK_KEY] = clock
            else:
                clock = None
            if started_at > 0:
                self._reve.manual_mode.restore_started_at(started_at, now=now, clock=clock)

    def _reve_storage_values(self) -> dict[str, int | float | str]:
        values: dict[str, int | float | str] = dict(self._reve.limit_values())
        if self.wifi_firmware == "R3.01.8":
            values[_R3018_WIFI_STORAGE_KEY] = self.host
        started_at = self._reve.manual_mode.started_at
        if started_at is not None or _MANUAL_MODE_STORAGE_KEY in self._limits_saved:
            values[_MANUAL_MODE_STORAGE_KEY] = started_at or 0
        clock = self._reve.manual_mode.started_clock
        if clock is not None:
            values[_MANUAL_MODE_CLOCK_KEY] = clock
        return values

    def _save_reve_limits(self) -> None:
        """Save changed charger settings or the Wi-Fi write profile."""
        store = self._limit_store
        if store is None or self._shutting_down:
            return
        values = self._reve_storage_values()
        if values == self._limits_saved:
            return
        self._limits_saved = values
        self._limits_save_pending = True

        def written() -> dict[str, int | float | str]:
            # Called as the delayed save writes: nothing is pending after it.
            if self._limits_saved is values:
                self._limits_save_pending = False
            return values

        store.async_delay_save(written, 1)

    async def async_flush_reve_limits(self) -> bool:
        """Write unsaved limit values on a local-only edit or unload. A delayed save
        still pending is replaced too: removing the entry deletes the file
        through another ``Store``, which cannot cancel it, so it would land
        after the removal and leave the file behind.

        ``False`` when the values could not be written (no storage, or the
        write failed): a caller that promised the user persistence must say so."""
        store = self._limit_store
        values = self._reve_storage_values()
        if store is None:
            # An entry whose storage did not load cannot keep the value; with no
            # entry there is nothing to persist to.
            return self.config_entry is None
        if values == self._limits_saved and not self._limits_save_pending:
            return True
        scheduled = self._limits_saved
        try:
            await store.async_save(values)
        except Exception as err:  # noqa: BLE001 - unloading must not fail on storage
            _LOGGER.debug("Could not save the REVE limit values: %s", type(err).__name__)
            return False
        # A poll may have scheduled a newer snapshot during the disk write.
        if self._limits_saved is scheduled:
            self._limits_saved = values
            self._limits_save_pending = False
        return True

    async def _persist_meter_reset(self, record: dict[str, Any]) -> bool:
        """Write an accepted reset to storage now, before this poll publishes it.

        Left to the quarter-hour throttle, an abrupt restart would seed the
        guard with the pre-reset reading and hold the fresh zero against it,
        resurrecting the old count for the statistics, and would forget the
        moment of the reset. Resets are rare, so this costs a write per reset.
        """
        store = self._meter_store
        if store is None or self._shutting_down:
            return False
        if record.get(RESET_AT) == self._meter_saved.get(RESET_AT):
            return False
        self._meter_reset_saving = record
        try:
            await store.async_save(record)
        except Exception as err:  # noqa: BLE001 - a poll must not fail on storage
            _LOGGER.debug("Could not save the meter readings: %s", type(err).__name__)
            return False
        finally:
            self._meter_reset_saving = None
        self._meter_saved, self._meter_saved_at = record, time.monotonic()
        return True

    def _save_meter_baseline(self) -> None:
        """Save the accepted readings once they changed; between saves only
        after ``METER_SAVE_INTERVAL_SECONDS``, so a charge writes a file every
        quarter hour, not a row's worth every poll."""
        store = self._meter_store
        record = self._meter_guard.record()
        # Once unloading, only _flush_meter_baseline writes: a delayed save
        # from a poll still finishing could land after the entry was removed.
        if store is None or self._shutting_down or record == self._meter_saved:
            return
        now = time.monotonic()
        if (
            self._meter_saved_at is not None
            and now - self._meter_saved_at < METER_SAVE_INTERVAL_SECONDS
        ):
            return
        self._meter_saved, self._meter_saved_at = record, now
        store.async_delay_save(lambda: record, 1)

    async def async_save_meters_at_stop(self, _event: Event) -> None:
        """Write the accepted readings: Home Assistant stops without unloading."""
        await self._flush_meter_baseline()

    async def _flush_meter_baseline(self) -> None:
        """Write the accepted readings now, as the entry unloads.

        A delayed save still pending on this store would land after removing
        the entry deleted the file, and leave it behind for good. Saving now
        replaces that pending save and finishes before the removal runs.
        """
        store = self._meter_store
        record = self._meter_reset_saving or self._meter_guard.record()
        if store is None or not record:
            return
        try:
            await store.async_save(record)
        except Exception as err:  # noqa: BLE001 - unloading must not fail on storage
            _LOGGER.debug("Could not save the meter readings: %s", type(err).__name__)
            return
        self._meter_saved, self._meter_saved_at = record, time.monotonic()

    def reve_restore_manual_mode(self, on_for: float | None = None) -> None:
        """Migrate a previous entity restore value to the config entry store."""
        if not self._manual_mode_loaded:
            self._reve.manual_mode.restore(on_for)
            self._save_reve_limits()

    def reve_schedules(self) -> tuple[dict[str, Any], ...] | None:
        """Every REVE schedule as last read, while that read stands; ``None``
        for classic firmware."""
        if not self._reve_seen:
            return None
        extras = self._reve.extras
        return () if extras is None else extras.schedules

    @property
    def session_energy_measured(self) -> bool:
        """Whether the last poll measured the session counters itself. REVE's
        ``/main`` fallback shows the last GraphQL session for a while; that is
        fine to display, but must not anchor a new calculation."""
        return not self._reve_seen or self._reve.session_measured

    @property
    def stop_readback(self) -> bool:
        """Whether a reported Stop came from the current device reading."""
        return not self._reve_seen or self._reve_stop_readback

    def reve_card_schedules(self) -> dict[str, Any]:
        """The schedules and rates as the card shows them, and how old the read
        is. ``set`` marks what the owner has set up: the charger keeps empty
        slots (off, 00:00-00:00, price 0), which the card leaves out."""
        schedules = self.reve_schedules()
        if schedules is None:
            return {"reve": False}
        extras = self._reve.extras
        return {
            "reve": True,
            "schedules": [
                {
                    "name": item["name"],
                    "start": item["start"],
                    "end": item["end"],
                    "weekdays": list(item["weekdays"]),
                    "enabled": item["enabled"],
                    "current_limit": item["value"] if item["currentLimitEnabled"] else None,
                    "set": item["enabled"] or item["start"] != item["end"],
                }
                for item in schedules
            ],
            "base_rate": None if extras is None else extras.base_rate,
            "rates": [
                {
                    "name": rate["name"],
                    "start": rate["start"],
                    "end": rate["end"],
                    "weekdays": rate["weekdays"],
                    "enabled": rate["enabled"],
                    "price": rate["value"],
                    "set": rate["enabled"] or rate["start"] != rate["end"] or rate["value"] > 0,
                }
                for rate in (() if extras is None else extras.rates)
            ],
            "read_age_seconds": self._reve.diagnostics()["read_age_seconds"],
        }

    @property
    def last_command_failure(self) -> str | None:
        """Why the last command failed, when the user should hear it (REVE's
        interface not answering); ``None`` otherwise."""
        return self._command_manager.last_failure

    @property
    def last_command_refusal(self) -> str | None:
        """The reason REVE's limit rules refused the last command after it
        was queued, when ``last_command_failure`` says so; else ``None``."""
        return self._command_manager.last_refusal

    @property
    def reve_missing_fields(self) -> tuple[str, ...]:
        """Fields a REVE charger's firmware stopped reporting; empty otherwise."""
        return self._reve.missing_fields if self._reve_seen else ()

    @property
    def reve_fields_missing_now(self) -> frozenset[str] | None:
        """Fields a REVE charger's last measurements read lacked; ``None``
        before its first such read; empty when it is not REVE."""
        return self._reve.missing_now if self._reve_seen else frozenset()

    def reve_diagnostics(self) -> dict[str, Any] | None:
        """REVE's GraphQL side and the fields it cannot provide; ``None`` otherwise."""
        if not self._reve_seen:
            return None
        return {
            **self._reve.diagnostics(),
            "unsupported_fields": sorted(self._snapshot.unsupported),
        }

    def _reset_legacy_charging_latch(self) -> None:
        self._legacy_charging_latched = False
        self._legacy_zero_power_polls = 0

    def _forget_poll_gap_state(self) -> None:
        """Drop the state that is only meaningful between consecutive good polls.

        Every interrupted poll clears this, including an auth rejection, which
        deliberately skips the connectivity accounting but is just as much a gap.
        """
        if self.is_legacy_firmware and self._legacy_tariff_hold_until is None:
            self._legacy_tariff_hold_until = time.monotonic() + _INIT_RETRY_SECONDS
        self._meter_guard.forget_pending_drops()
        self._legacy_car_present = None  # pragma: no mutate - read only through `is True`, so any falsy reset is the same
        self._forget_state_since()
        self._reve.manual_mode.poll_gap()

    def _forget_transitions(self) -> None:
        """An outage: a change across it stays silent (see
        ``_emit_transition_events``), and a stale legacy latch must not
        resurrect "Charging" afterwards."""
        self._reset_legacy_charging_latch()
        self._forget_event_state()

    def _forget_event_state(self) -> None:
        """End the sequence of comparable state readings."""
        self._event_prev_state = None
        self._event_prev_error_code = None
        self._event_prev_plugged = None
        self._event_charging_payload = None

    def _normalize_legacy_device_state(
        self, data: dict[str, Any], *, state_ambiguous: bool = False
    ) -> dict[str, Any]:
        """Translate firmware-1.x state codes to their modern equivalents.

        Known modern and REVE payloads pass through. While a classic charger
        is unidentified, ambiguous codes are retained in the raw payload
        and omitted from the snapshot. Codes exclusive to pre-R3 firmware
        can be translated even before /init identifies it.

        Code 20, a user stop, translates to Connected with a car plugged in
        and Standby without one, both Limited by User; 3 translates to Charging while the
        electrical measurements confirm power is flowing (with a short
        zero-power grace window mid-session — see
        ``_LEGACY_PAUSE_GRACE_POLLS``). A powerless 3 with no session in
        progress keeps its modern "Connected" reading, which matches a
        plugged-idle car on either firmware generation. Error, limit and
        adaptive pause codes carry a substate unless the payload supplies one;
        a limit or schedule hold (15-19) with no car reads Standby.
        The original code is preserved under LEGACY_RAW_STATE_KEY for the
        State sensor's `raw_state` diagnostic attribute. Unmapped codes
        outside the 0–7 domain render as "Unknown".
        """
        if _modern_payload(data):
            self._modern_firmware_seen = True
            return data
        if self._modern_firmware_seen or self._reve_seen or is_reve_payload(data):
            # A modern charger that dropped the marker on this reply. Applying
            # the 1.x translation here would rewrite a Connected charger that
            # is drawing power into Charging, firing a bogus transition event.
            return data
        state = get_safe_value(data, "state", int)
        pilot = get_safe_value(data, "pilot", int)  # pragma: no mutate - float and int pilot codes are equal set members for every whole-number code
        if pilot is not None and pilot not in LEGACY_UNKNOWN_PILOTS:
            self._legacy_car_present = pilot in _LEGACY_CAR_CONNECTED_PILOTS
        if state_ambiguous:
            return data
        if self._legacy_confirmed:
            self._normalize_legacy_controls(data, state)
        if state == _LEGACY_CHARGING_CANDIDATE_STATE:
            if not (self._legacy_confirmed or self._firmware_state_pending):
                return data
            if _looks_charging_from_measurements(data):
                self._legacy_charging_latched = True
                self._legacy_zero_power_polls = 0
            elif (
                self._legacy_charging_latched
                and self._legacy_zero_power_polls < _LEGACY_PAUSE_GRACE_POLLS
            ):
                self._legacy_zero_power_polls += 1
            else:
                self._reset_legacy_charging_latch()
                return data
            data[LEGACY_RAW_STATE_KEY] = state
            data["state"] = DEVICE_STATE_CHARGING
            return data
        self._reset_legacy_charging_latch()
        if state == _LEGACY_USER_STOP_STATE:
            # A definite pilot in this reply has already updated the memory.
            car = self._legacy_car_present is True
            mapped = (3 if car else DEVICE_STATE_STANDBY, 1)  # Limited by User
        elif self._legacy_confirmed and state in _LEGACY_LOW_STATE_MAP:
            mapped = _LEGACY_LOW_STATE_MAP[state]
        else:
            mapped = _LEGACY_STATE_MAP.get(state)
            if mapped is not None and mapped[0] == DEVICE_STATE_COMPLETE and self._legacy_car_present is False:
                # Limit and schedule holds (15-19) also hold an empty charger.
                mapped = (DEVICE_STATE_STANDBY, mapped[1])
        if mapped is not None:
            _apply_legacy_state(data, state, mapped)
        return data

    @property
    def basic_auth(self) -> aiohttp.BasicAuth | None:
        """Cached Basic Auth credentials for charger requests."""
        return self._basic_auth

    @property
    def available(self) -> bool:
        """Return whether the most recent poll succeeded.

        Kept in sync with `last_update_success` via `_record_success` /
        `_record_failure` so the entity layer and HA's coordinator framework
        agree on reachability. Entities layer their own grace period on top
        of this in `BaseEveusEntity`.
        """
        return self._device_available

    def visible_within(self, grace: int) -> bool:
        """Whether an entity with this grace period is still visible.

        The grace period exists to hold the last reading through a missed
        poll. Before the first successful poll there is no reading to hold,
        so an entity must be unavailable rather than stay visible with
        nothing to show -- that publishes `unknown`, which helpers and
        automations ingest, where `unavailable` is one they skip.
        """
        if not self._ever_succeeded:
            return False
        return self.seconds_unavailable < grace

    @property
    def seconds_unavailable(self) -> float:
        """Monotonic seconds since the first failed poll of the current outage."""
        if self._first_failure_monotonic is None:
            return 0.0
        return time.monotonic() - self._first_failure_monotonic

    def _start_outage_clock(self) -> None:
        if self._first_failure_monotonic is not None:
            return
        self._first_failure_monotonic = time.monotonic()
        if self.hass is None:
            return

        @callback
        def _grace_closed(_now) -> None:
            self.async_update_listeners()

        for grace in sorted({CONTROL_GRACE_PERIOD, AVAILABILITY_GRACE_PERIOD}):
            # +0.5 s so the wake-up lands just past the boundary, never on it.
            self._grace_timer_unsubs.append(
                async_call_later(self.hass, grace + 0.5, _grace_closed)
            )

    def _stop_outage_clock(self) -> None:
        self._first_failure_monotonic = None
        unsubs, self._grace_timer_unsubs = self._grace_timer_unsubs, []
        for unsub in unsubs:
            unsub()

    @property
    def connection_quality(self) -> dict[str, Any]:
        """Connection metrics exposed for diagnostics and sensors."""
        if self._connection_quality_cache is not None:
            # is_healthy is time-dependent; recompute it on every read so a
            # cached snapshot can't keep reporting "healthy" while polling is
            # stalled past the freshness threshold.
            return {
                **self._connection_quality_cache,
                "is_healthy": self._is_healthy(
                    self._connection_quality_cache["success_rate"]
                ),
            }

        if self._poll_results:
            success_rate = (sum(self._poll_results) / len(self._poll_results)) * 100
        else:
            success_rate = 100.0
        avg_latency = (
            (sum(self._latency_samples) / len(self._latency_samples))
            if self._latency_samples
            else 0.0
        )
        self._connection_quality_cache = {
            "success_rate": success_rate,
            "latency_avg": avg_latency,
            # How much of the rolling window the average is built from. A cold
            # start pays for connection setup, so the first samples run high
            # and the average is not yet representative — the sensor uses this
            # to keep tracking until the window has filled instead of holding
            # the spike. Diagnostics gets it for free.
            "latency_samples": len(self._latency_samples),
            "consecutive_failures": self._consecutive_failures,
            "consecutive_command_failures": self._command_manager.consecutive_failures,
            "is_healthy": self._is_healthy(success_rate),
            "last_success_time": self._last_success_time,
            "last_error": self._last_error,
            "sample_count": len(self._poll_results),
        }
        return self._connection_quality_cache

    def _seconds_since_success(self) -> float:
        """Age of the last successful poll, immune to wall-clock jumps."""
        if self._last_success_monotonic <= 0:
            return float("inf")
        return time.monotonic() - self._last_success_monotonic

    def _is_healthy(self, success_rate: float) -> bool:
        """Whether the connection is currently considered healthy."""
        return (
            self._last_success_time > 0
            and success_rate > 80
            and self._seconds_since_success() < 300
        )

    @property
    def is_likely_offline(self) -> bool:
        """Check if the device appears to be powered off."""
        return self._consecutive_failures > 10 and self._seconds_since_success() > 600

    def get_session(self) -> aiohttp.ClientSession:
        """Get Home Assistant shared HTTP session."""
        return async_get_clientsession(self.hass)

    def url_for(self, path: str) -> str:
        """Build a charger URL with the configured transport."""
        return f"{self.scheme}://{self.host}{path}"

    @property
    def command_reply_lost(self) -> bool:
        """Whether the last command went out without a known outcome."""
        return self._command_manager.reply_lost

    async def send_command(
        self,
        command: str,
        value: Any,
        *,
        retry: bool = True,
        extra: dict[str, Any] | None = None,
        preflight: Callable[[], bool] | None = None,
    ) -> bool:
        """Send command to the device and schedule a delayed refresh on success."""
        if self._shutting_down:
            # Reject new/queued commands once unload has begun so a control or
            # background task can't mutate the charger after teardown.
            return False
        try:
            success = await self._command_manager.send_command(
                command, value, retry=retry, extra=extra, preflight=preflight
            )
        finally:
            # Invalidate even on the raising path (401 -> ConfigEntryAuthFailed)
            # so the cached consecutive_command_failures can't go stale.
            self._connection_quality_cache = None
            if self._reve_seen:
                self._save_reve_limits()
            if self._command_manager.reply_lost and not self._shutting_down:
                # Sent, no answer: the charger may have applied it. Read it back,
                # and take a counter reset's first drop as the reset it may be.
                self._meter_guard.expect_reset(command)
                self._schedule_post_command_refresh()
        if success and not self._shutting_down:
            if command == RESTRICTED_MODE_KEY and value == 1 and self.is_legacy_firmware:
                # Share the accepted command with the three current controls.
                # Only a subsequent definite read can lift the restriction.
                self._legacy_socket_write = object()
                if not self.legacy_socket_limited:
                    self.legacy_socket_limited = True
                    self.async_update_listeners()
            if command == "minVoltage" and self.is_legacy_firmware:
                # Marked even before /init has given a value, so a reply
                # already in flight cannot overwrite this accepted write.
                self._legacy_min_voltage_write = object()
                if self._legacy_min_voltage is not None:
                    self._legacy_min_voltage = value
            self._meter_guard.expect_reset(command)
            self._schedule_post_command_refresh()
        return success

    async def async_force_refresh(self) -> None:
        """Force an immediate refresh, bypassing offline-backoff skips.

        The bypass is scoped to this call via a counter rather than a single
        consumable flag, so a scheduled poll that interleaves with the forced
        refresh cannot steal the bypass and leave the forced poll skipped.
        """
        self._force_refresh_requests += 1
        try:
            await self.async_refresh()
        finally:
            self._force_refresh_requests -= 1

    def _schedule_post_command_refresh(self) -> None:
        """Schedule delayed refreshes after a successful command.

        Refreshes fire at POST_COMMAND_REFRESH_DELAYS to catch both fast
        commits (e.g. setting current) and slower transitions (Stop Charging
        off + One Charge on, where the contactor may take 5-15 s to close).
        A single early poll is not enough: it sees the device still idle and
        the coordinator reverts to the 60 s idle cadence, so the real
        CHARGING state is hidden for almost a minute. Multiple polls bracket
        the transition window so the coordinator snaps to the 30 s charging
        cadence as soon as the device actually transitions.

        Rapid toggles cancel ALL pending refreshes and reschedule, so refreshes
        always fire relative to the most recent command. A timer that has not
        fired yet is cancelled via its async_call_later unsub. A refresh that
        has already fired is not tracked: the poll lock lets only one request
        run at a time and the request timeout bounds it, so the entity-level
        optimistic state TTL covers the few seconds it can still publish.
        """
        self._cancel_pending_refreshes()

        async def _run(_now) -> None:
            if self._shutting_down or self.hass is None or self.hass.is_stopping:
                return
            try:
                await self.async_refresh()
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Post-command refresh failed: %s", type(err).__name__)

        for delay in POST_COMMAND_REFRESH_DELAYS:
            self._pending_refresh_unsubs.append(async_call_later(self.hass, delay, _run))

    def _pop_pending_refreshes(self) -> list:
        pending, self._pending_refresh_unsubs = self._pending_refresh_unsubs, []
        return pending

    def _cancel_pending_refreshes(self) -> None:
        for unsub in self._pop_pending_refreshes():
            unsub()

    async def async_shutdown(self) -> None:
        """Stop new refreshes, cancel the /init probe, then flush storage."""
        self._shutting_down = True
        await super().async_shutdown()
        self._cancel_pending_refreshes()
        self._stop_outage_clock()
        if self._init_fw_task is not None:
            self._init_fw_task.cancel()
            await asyncio.gather(self._init_fw_task, return_exceptions=True)
            self._init_fw_task = None
        await self._flush_meter_baseline()
        await self.async_flush_reve_limits()

    def _should_log(self) -> bool:
        """Rate-limit availability logging."""
        return self._availability_log.should_log(ERROR_LOG_RATE_LIMIT)

    def probe_init_firmware_on_first_success(self) -> None:
        """Owe the once-ever /init firmware probe to the first poll that lands.

        Setup normally awaits the probe itself, right after its first refresh.
        An entry can now be created while the charger is switched off, and
        that refresh never returns a payload -- but the probe is the only
        firmware source a fw-1.x charger has (it omits verFWMain from /main,
        GitHub issue #11), so skipping it there has to mean *later*, not
        *never*: device_info would otherwise read "Unknown" until the entry is
        reloaded.
        """
        self._probe_fw_on_first_success = True

    def _start_init_firmware_probe(self, *, reconnect: bool = False) -> None:
        """Keep at most one /init request in flight without delaying /main."""
        if (
            self._shutting_down
            or (self._init_fw_fetch_done and not reconnect)
            or (self._init_fw_task is not None and not self._init_fw_task.done())
        ):
            return
        probe = (
            self.async_maybe_fetch_init_firmware(reconnect=True)
            if reconnect else self._run_deferred_init_probe()
        )
        self._init_fw_task = self.hass.async_create_background_task(
            probe, f"eveus {self.host} /init firmware fallback",
        )

    async def _run_deferred_init_probe(self) -> None:
        """Let the triggering poll publish its payload before initial discovery."""
        async with self._poll_lock:
            pass
        await self.async_maybe_fetch_init_firmware()

    def _record_success(
        self, response_time: float, new_data: dict[str, Any], *, state_ambiguous: bool = False
    ) -> None:
        """Record a successful poll and tune the next interval."""
        if self._probe_fw_on_first_success and (
            self._init_fw_retry_at is None or time.monotonic() >= self._init_fw_retry_at
        ):
            self._probe_fw_on_first_success = False  # pragma: no mutate - False vs None is not observable: every read is a truthiness test
            self._start_init_firmware_probe()
        self._connection_quality_cache = None
        was_likely_offline = self.is_likely_offline
        self._poll_results.append(True)
        self.poll_sequence += 1
        self._consecutive_failures = 0
        self._interval_before_retry = None
        self._device_available = True
        self._ever_succeeded = True
        self._stop_outage_clock()
        self._next_poll_attempt = 0.0
        self._last_success_time = time.time()
        self._last_success_monotonic = time.monotonic()
        self._latency_samples.append(response_time)
        self._silent_mode = False
        self._offline_announced = False
        self._last_error = None
        # Two-success recovery probation: the first successes after a long
        # outage stay on the offline cadence so one lucky tick (a router blip
        # mid-outage) doesn't snap polling back to the fast cycle.
        if was_likely_offline:
            self._offline_probation = 2
        elif self._offline_probation:
            self._offline_probation -= 1
        self._tune_update_interval(
            new_data,
            preserve_offline=was_likely_offline or self._offline_probation > 0,
            state_ambiguous=state_ambiguous,
        )
        self._track_charge_completion(self._snapshot)
        self._track_state_since(self._snapshot)
        if state_ambiguous:
            self._last_observed_state = None
            self._forget_event_state()
        else:
            self._maybe_burst_on_transition(new_data)
            self._emit_transition_events(new_data)

    @property
    def charge_completed(self) -> bool:
        """Whether the charger's state 5 right now is a charge the car ended."""
        return self._charge_completed

    @property
    def charge_completion_anchor(self) -> int | None:
        """What the Not Charging Reason sensor saves across a restart."""
        if self._charge_completed and self._charge_completed_at is not None:
            return self._charge_completed_at
        # Setup can remain offline, or the first reply can lack sessionTime.
        # Save the pending seed too: neither has disproved the old completion.
        return self._charge_completion_seed

    def seed_charge_completion(self, session_time: Any) -> None:
        """Re-arm a completion saved by the previous run.

        Applied on the first poll that shows the same plug-in still parked in
        state 5 (sessionTime at or past the saved one); dropped otherwise. The
        value comes back from disk, so anything but a sane whole number is
        ignored.
        """
        if (
            not isinstance(session_time, int)
            or isinstance(session_time, bool)
            or not 0 <= session_time <= MAX_SESSION_TIME_SECONDS
        ):
            return
        self._charge_completion_seed = session_time
        # Setup may already have polled: settle it against that reading now, so
        # the sensor's first published value is already the right one. Before
        # the first poll the snapshot is empty and the seed waits for it.
        self._track_charge_completion(self._snapshot)

    def _track_charge_completion(self, snapshot: EveusSnapshot) -> None:
        """Remember whether this stretch of state 5 is a finished charge.

        The firmware parks a charge in state 5 both when the car is full and
        when a schedule window or a limit stops it; subState tells them apart,
        but only at that moment. It is a live signal: it reads "Schedule 1
        Limit" all day outside the window, so a car that finished at 03:00
        sees it flip at 07:00. subState 0 anywhere in the stretch therefore
        marks it complete until the charger leaves state 5 or is replugged.
        """
        state = snapshot.known_state
        if state is None:
            # No reading yet, or a code the map cannot name: neither says
            # anything about the session.
            return
        if state != DEVICE_STATE_COMPLETE:
            self._charge_completion_seed = None
            self._charge_completed = False  # pragma: no mutate - False and None are equally falsy; the flag is only read for truthiness
            self._charge_completed_at = None  # pragma: no mutate - only ever read behind the completed flag, which is off here
            return
        if not (self._modern_firmware_seen or snapshot.modern_firmware):
            # An optional firmware marker may arrive after the first poll.
            # Keep a restored seed until its subState map can be established.
            return
        # Bounded by the snapshot: None when missing or out of range.
        session_time = snapshot.session_time_s
        if session_time is not None:
            seed, self._charge_completion_seed = self._charge_completion_seed, None
            anchor = self._charge_completed_at if self._charge_completed else seed
            if anchor is not None and session_time >= anchor:
                self._charge_completed = True
            elif anchor is not None:
                # Counter went backwards: a new plug-in since the anchor.
                self._charge_completed = False  # pragma: no mutate - False and None are equally falsy; the flag is only read for truthiness
        if snapshot.get_int("subState") == 0:
            self._charge_completed = True
        if not self._charge_completed:
            self._charge_completed_at = None  # pragma: no mutate - only ever read behind the completed flag, which is off here
        elif session_time is not None:
            self._charge_completed_at = session_time

    @property
    def state_since(self) -> datetime | None:
        """When the charger entered the state it is in now; None when unknown."""
        return self._state_since

    @property
    def state_since_anchor(self) -> tuple[int, datetime] | None:
        """What the State sensor saves across a restart."""
        if self._state_since_state is not None and self._state_since is not None:
            return self._state_since_state, self._state_since
        # Setup can remain offline: save the pending seed too, nothing has
        # disproved it yet.
        return self._state_since_seed

    def seed_state_since(self, state: Any, since: Any) -> None:
        """Re-arm the stamp the previous run saved.

        It applies to the first poll that finds the charger in the same state
        and the same plug-in; otherwise the moment is unknown and stays so. The
        pair comes back from disk, so anything but a known state code with a
        zoned ISO time is ignored.
        """
        if (
            not isinstance(state, int)
            or isinstance(state, bool)
            or state not in CHARGING_STATES
            or not isinstance(since, str)
        ):
            return
        try:
            moment = datetime.fromisoformat(since)
        except ValueError:
            return
        if moment.tzinfo is None:
            return
        moment = moment.astimezone(timezone.utc).replace(microsecond=0)
        if self._state_since_state is None:
            self._state_since_seed = (state, moment)
        elif self._state_since is None and self._state_since_state == state:
            # Setup has already polled: settle it now, so the sensor's first
            # published attributes are already right.
            self._state_since = self._plausible_since(moment, self._snapshot)

    def _forget_state_since(self) -> None:
        """A gap in the polls: what was known waits to be confirmed afterwards."""
        if self._state_since_state is not None and self._state_since is not None:
            self._state_since_seed = (self._state_since_state, self._state_since)
        self._state_since_state = None
        self._state_since = None

    def _plausible_since(self, since: datetime, snapshot: EveusSnapshot) -> datetime | None:
        """The stamp, if it can belong to the plug-in the charger reports now."""
        session_time = snapshot.session_time_s
        now = dt_util.utcnow().replace(microsecond=0)
        if session_time is None or since > now:
            return None
        plugged_in = now - timedelta(seconds=session_time + SESSION_TIME_IDLE_STEP_SECONDS)
        return since if since >= plugged_in else None

    def _track_state_since(self, snapshot: EveusSnapshot) -> None:
        """Stamp the moment the charger enters a state, when it is seen.

        Only a change between two consecutive good polls is a moment we know:
        the first reading after a start, a gap or an unnameable code says
        nothing about when the state began, so it carries no time rather than
        the time we noticed.
        """
        state = snapshot.known_state
        if state is None:
            self._forget_state_since()
            return
        previous = self._state_since_state
        if previous == state:
            return
        seed, self._state_since_seed = self._state_since_seed, None
        self._state_since_state = state
        if previous is not None:
            self._state_since = dt_util.utcnow().replace(microsecond=0)
        elif seed is not None and seed[0] == state:
            self._state_since = self._plausible_since(seed[1], snapshot)
        else:
            self._state_since = None

    def _reve_schedule_on(self, data: dict[str, Any]) -> bool:
        """Whether a REVE schedule is on, as the Not Charging Reason sensor
        reads it: the first two through their fields, the rest as last read."""
        if not (self._reve_seen or is_reve_payload(data)):
            return False
        if any(get_safe_value(data, key, int) == 1 for key in ("sh1Enabled", "sh2Enabled")):
            return True
        return any(item["enabled"] for item in self.reve_schedules() or ())

    def _emit_transition_events(self, new_data: dict[str, Any]) -> None:
        """Fire bus events for device-state transitions between valid polls.

        A reply lost while the entities are still visible is no gap, or a charge
        that ends in it would have no event and no Last Session. After a longer
        outage (or while HA was down) a change never produces an event.
        """
        try:
            state = int(new_data.get("state")) if new_data.get("state") is not None else None
        except (TypeError, ValueError):
            state = None
        if state is None or state not in CHARGING_STATES:
            return
        previous = self._event_prev_state
        self._event_prev_state = state
        was_plugged = self._event_prev_plugged
        if state in PLUG_UNKNOWN_STATES:
            plugged = None
            self._event_prev_plugged = None
        elif self._pilot_unknown(new_data):
            # Pre-R3 pilot 0/4/6: the charger cannot tell. Keep the last
            # definite presence, so neither side of a hold invents a plug event.
            plugged = None
        else:
            plugged = state in CONNECTED_STATES
            self._event_prev_plugged = plugged
        # Refresh on EVERY charging poll, not just the transition into
        # Charging: the session summary must reflect the last reading of the
        # session, and a continuing session returns early below.
        if state == DEVICE_STATE_CHARGING:
            self._event_charging_payload = _carry_session_figures(self._event_charging_payload, new_data)
        if previous is None or self._shutting_down:
            # First poll after start/offline gap: remember the fault code so a
            # later code change within a persisting Error state still fires.
            self._event_prev_error_code = (
                get_safe_value(new_data, "subState", int)
                if state == DEVICE_STATE_ERROR
                else None
            )
            return
        bus = getattr(self.hass, "bus", None)
        if bus is None:
            return
        base = {"device_number": self.device_number or 1}

        if previous != state:
            if state == DEVICE_STATE_CHARGING:
                bus.async_fire(EVENT_CHARGING_STARTED, dict(base))
            elif state != DEVICE_STATE_ERROR and self._event_charging_payload is not None:
                # Firmware resets session counters at the START of the next session,
                # not at charge end; snapshotting the last charging poll keeps the
                # numbers stable regardless of when the next session begins — and
                # also carries them across a fault that ended the session, where
                # Charging is no longer the immediately preceding state.
                snapshot = self._event_charging_payload
                self._event_charging_payload = None
                bus.async_fire(
                    EVENT_CHARGING_FINISHED,
                    {
                        **base,
                        "reason": finish_reason(
                            state,
                            get_safe_value(new_data, "subState", int),
                            modern=self._modern_firmware_seen
                            or is_modern_firmware_payload(new_data)
                            or new_data.get(LEGACY_SUBSTATE_MAPPED_KEY) is True,
                            ocpp=bool(get_safe_value(new_data, "ocppEnabled", int)),
                            stopped=get_safe_value(new_data, "evseEnabled", int) == 1,
                            limit_reached=(
                                reached_limit(lambda key: get_safe_value(new_data, key, float))
                                if self._reve_seen or is_reve_payload(new_data)
                                else None
                            ),
                            schedule_waiting=(
                                reve_schedule_wait_state(state, session_measured=self.session_energy_measured)
                                and self._reve_schedule_on(new_data)
                            ),
                        ),
                        "session_energy_kwh": _final(
                            snapshot, new_data, "sessionEnergy", float, MAX_ENERGY_KWH
                        ),
                        "session_cost": _final(
                            snapshot, new_data, "sessionMoney", float, MAX_COST_VALUE
                        ),
                        "session_duration_s": _final(
                            snapshot, new_data, "sessionTime", int, MAX_SESSION_TIME_SECONDS,
                        ),
                    },
                )

        if state == DEVICE_STATE_ERROR:
            # A new fault code can arrive while the station stays in Error.
            code = get_safe_value(new_data, "subState", int)
            if previous != state or code != self._event_prev_error_code:
                self._event_prev_error_code = code
                bus.async_fire(
                    EVENT_ERROR,
                    {
                        **base,
                        "error_code": code,
                        "error_text": get_error_state(code) if code is not None else None,
                    },
                )

        # Plugged-in status is indeterminate in the Error state and on an
        # unknown pre-R3 pilot; only fire when both sides are definite.
        if was_plugged is not None and plugged is not None and was_plugged != plugged:
            bus.async_fire(
                EVENT_CAR_CONNECTED if plugged else EVENT_CAR_DISCONNECTED,
                dict(base),
            )

    def _legacy_init_due(self) -> bool:
        """Whether a confirmed pre-R3 charger's /init reading is due for a refresh."""
        read_at = self._legacy_init_read_at
        return (
            self.is_legacy_firmware
            and read_at is not None
            and time.monotonic() - read_at >= _LEGACY_INIT_REFRESH_SECONDS
        )

    def _observe_legacy_socket_mode(self) -> None:
        """Remember the last definite reading across polls that omit the flag."""
        mode = self._snapshot.get_int(RESTRICTED_MODE_KEY)
        if mode in (0, 1):
            self.legacy_socket_limited = mode == 1

    def _pilot_unknown(self, data: dict[str, Any]) -> bool:
        """Whether a pre-R3 reply's pilot leaves car presence unknown."""
        return self.is_legacy_firmware and get_safe_value(data, "pilot", int) in LEGACY_UNKNOWN_PILOTS  # pragma: no mutate - float and int pilot codes are equal set members

    def _maybe_burst_on_transition(self, data: dict[str, Any]) -> None:
        """Briefly poll fast after an observed device state transition.

        Covers transitions HA did not initiate (schedules, the charger's own
        UI, OCPP). An invalid/missing state neither bursts nor clears the
        transition memory, so a glitched payload can't fabricate a transition
        on the next valid poll.
        """
        try:
            state = int(data.get("state")) if data.get("state") is not None else None
        except (TypeError, ValueError):
            state = None
        if state is None or state not in CHARGING_STATES:
            return
        previous, self._last_observed_state = self._last_observed_state, state
        if previous is None or previous == state or self._shutting_down:
            return
        now = time.monotonic()
        if (
            self._last_burst_monotonic is not None
            and now - self._last_burst_monotonic < TRANSITION_BURST_MIN_GAP
        ):
            return
        self._last_burst_monotonic = now
        self._schedule_post_command_refresh()

    def _record_failure(self, error: Exception) -> None:
        """Record a failed poll and tune retry cadence."""
        if self._shutting_down:
            return
        self._connection_quality_cache = None
        self._forget_poll_gap_state()
        self._poll_results.append(False)
        self._consecutive_failures += 1
        self._device_available = False
        self._start_outage_clock()
        # HA notifies listeners only on the success->failure edge, so without
        # this Connection Quality froze at its first-failure value for the
        # whole outage. Only the sensors that describe the link subscribe;
        # every other entity keeps the edge-only update.
        if self.hass is not None and self.config_entry is not None:
            async_dispatcher_send(
                self.hass, poll_failure_signal(self.config_entry.entry_id)
            )
        # Same reasoning as the UpdateFailed message below: a PayloadError's
        # text is ours, names the rule that rejected the poll, and carries no
        # credentials, host, or body content. Diagnostics is the artifact users
        # attach to an issue, so it must not be the one place that still says
        # only "ValueError". Read by diagnostics alone — not published as an
        # entity attribute, so a message that varies costs no database rows.
        self._last_error = (
            str(error) if isinstance(error, PayloadError) else type(error).__name__
        )
        # A failure during recovery probation restarts it: the two qualifying
        # successes must be consecutive, or an unstable link could reach the
        # fast cadence on alternating good/bad polls.
        if self._offline_probation:
            self._offline_probation = 2

        if self._consecutive_failures > 20:
            self._silent_mode = True

        # One miss is retried quickly, so it is answered inside the grace
        # windows; a second miss is an outage and keeps the ordinary cadence.
        # A charger that has not answered since setup has no reading to keep
        # inside a grace period: the offline cadence from the first miss.
        if not self._ever_succeeded:
            self._interval_before_retry = None
            self._set_update_interval(OFFLINE_UPDATE_INTERVAL)
        elif self._consecutive_failures == 1:
            self._interval_before_retry = self.update_interval
            self._set_update_interval(FIRST_FAILURE_RETRY_INTERVAL)
        elif self._interval_before_retry is not None:
            self.update_interval = self._interval_before_retry
            self._interval_before_retry = None

        if self.is_likely_offline:
            # Monotonic, like every other deadline in this module: an NTP step
            # or a VM resume must not lengthen or shorten the backoff.
            self._next_poll_attempt = time.monotonic() + _MAX_OFFLINE_BACKOFF
            self._set_update_interval(OFFLINE_UPDATE_INTERVAL)
            if not self._offline_announced:
                _LOGGER.debug("Eveus device appears offline, reducing poll frequency")
                self._offline_announced = True

        if not self._silent_mode and self._should_log():
            _LOGGER.debug("Eveus connection issue: %s", type(error).__name__)

    def _tune_update_interval(
        self, data: dict[str, Any], *, preserve_offline: bool = False,
        state_ambiguous: bool = False,
    ) -> None:
        """Pick a poll cadence based on charger activity.

        An active session (Charging, or briefly Paused mid-session) is where
        users want fast feedback, so both get CHARGING_UPDATE_INTERVAL. When the
        charger is merely idle/connected we relax to IDLE_UPDATE_INTERVAL to
        halve background HTTP load, and snap back the moment a session resumes.

        ``preserve_offline`` keeps the long offline cadence for the first
        successful poll right after a long outage, so the coordinator does
        not snap straight back to a 30s cycle on a single recovered tick.
        """
        if preserve_offline or self.is_likely_offline:
            self._set_update_interval(OFFLINE_UPDATE_INTERVAL)
            return

        state_value = None if state_ambiguous else get_safe_value(data, "state", int)

        if state_value in SESSION_ACTIVE_STATES:
            self._set_update_interval(CHARGING_UPDATE_INTERVAL)
        elif state_value is not None and state_value in CHARGING_STATES:
            self._set_update_interval(IDLE_UPDATE_INTERVAL)
        elif (state_ambiguous or state_value is not None) and _looks_charging_from_measurements(data):
            # Firmware 1.x (MCU_SW_version 151, GitHub issue #11) reports device
            # states outside CHARGING_STATES (observed: 20), which the payload
            # validator now accepts rather than rejecting the whole poll. There
            # is no state-based signal for those firmwares, so fall back to the
            # electrical measurements: nonzero power/current means a session is
            # actually running and deserves the fast cadence. This branch is
            # unreachable for any state in CHARGING_STATES (0-7).
            self._set_update_interval(CHARGING_UPDATE_INTERVAL)
        else:
            # Unknown/invalid state with no sign of an active session: hold
            # offline cadence rather than snap to idle polling.
            self._set_update_interval(OFFLINE_UPDATE_INTERVAL)

    def _set_update_interval(self, seconds: int) -> None:
        """Apply a new poll interval if it differs from the current one."""
        new_interval = _UPDATE_INTERVALS.get(seconds)
        if new_interval is None:
            new_interval = timedelta(seconds=seconds)
        if self.update_interval != new_interval:
            self.update_interval = new_interval

    def _normalize_legacy_controls(self, data: dict[str, Any], raw_state: int | None) -> None:
        """Expose the pre-R3 controls under their canonical keys."""
        self._project_legacy_init_controls(data, data)
        if isinstance(data.get("one_charge"), int):
            # The 1.x page writes and shows one_charge; oneCharge may lag it.
            data["oneCharge"] = data["one_charge"]
        word = data.get("limitsStatus")
        if type(word) is int and 0 <= word <= 0xFFFF:
            for key, bit in _LEGACY_LIMITS_STATUS_BITS.items():
                data[key] = word >> bit & 1
        else:
            # On 1.33 the evseEnabled key stays at 1 through charging, Stop and Resume.
            data["evseEnabled"] = int(raw_state == _LEGACY_USER_STOP_STATE)
        if "groundCtrl" in data:
            ground = _LEGACY_GROUND_CTRL.get(get_safe_value(data, "groundCtrl", int))  # pragma: no mutate - float and int codes are equal keys for every whole-number code
            if ground is None:
                del data["groundCtrl"]
            else:
                data["groundCtrl"] = ground
        for key, legacy_name in LEGACY_SCHEDULE_NAMES.items():
            if legacy_name in data:
                data[key] = data[legacy_name]

    def _project_legacy_init_controls(self, data: dict[str, Any], raw: dict[str, Any]) -> None:
        """Apply the current profile to the original voltage and tariff fields."""
        if "minVoltage" in raw:
            data["minVoltage"] = raw["minVoltage"]
        elif self._legacy_min_voltage is not None:
            data["minVoltage"] = self._legacy_min_voltage
        else:
            data.pop("minVoltage", None)
        # Older firmware sends currency units, including whole prices as ints.
        # A fractional price also identifies currency units for future polls.
        self._legacy_fractional_tariff_seen = (
            self._legacy_fractional_tariff_seen or _has_fractional_legacy_tariff(raw)
        )
        currency_units = self._legacy_fractional_tariff_seen or (
            self._init_fw_version is not None
            and self._init_fw_version <= _LEGACY_TARIFF_CURRENCY_VERSION_MAX
        )
        scale = 100 if currency_units else 1
        for key in _LEGACY_TARIFF_PRICE_KEYS:
            if key not in raw:
                data.pop(key, None)
                continue
            value = raw[key]
            if type(value) is int:
                value *= scale
            elif isinstance(value, float) and isfinite(scaled := value * scale):
                value = round(scaled)
            data[key] = value
        for key, legacy_name in _LEGACY_TARIFF_NAMES.items():
            if key in raw:
                data[key] = raw[key]
            elif legacy_name in data:
                data[key] = data[legacy_name]
            else:
                data.pop(key, None)

    def _legacy_init_profile(self) -> tuple[int | None, str | None, int | None, bool, bool]:
        """The parts of /init discovery used by entities."""
        return (
            self._init_fw_version,
            self._init_fw_fallback,
            self._legacy_min_voltage,
            self._legacy_confirmed,
            self._legacy_fractional_tariff_seen,
        )

    async def async_maybe_fetch_init_firmware(self, *, reconnect: bool = False) -> None:
        """Resolve a firmware-version fallback from /init.

        Firmware 1.x drops verFWMain (and the legacy `firmware` alias) from
        /main entirely (GitHub issue #11), so device_info's sw_version would
        stay "Unknown" forever. /init exposes the firmware as an integer --
        ESP_SW_version, falling back to MCU_SW_version -- e.g. 151, formatted
        here as "1.51".

        At startup the probe runs after the first successful /main. A confirmed
        pre-R3 charger refreshes its profile in the background, after recovery
        or when its /init data ages out. A failed probe keeps the previous profile.
        """
        if self._init_fw_lock.locked() or (self._init_fw_fetch_done and not reconnect):
            return
        if self.is_modern_firmware or self._reve_seen:
            self._init_fw_fetch_done = True
            return
        async with self._init_fw_lock:
            min_voltage_write = self._legacy_min_voltage_write
            transient = False  # pragma: no mutate - False and None are equally falsy; transient is only read as a condition
            try:
                init_data = await fetch_json(
                    self.get_session(),
                    self.url_for("/init"),
                    auth=self._basic_auth,
                    timeout=_UPDATE_TIMEOUT_OBJ,
                )
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
                _LOGGER.debug(
                    "Eveus /init firmware fallback fetch failed: %s", type(err).__name__
                )
                transient = self._init_failure_transient(err)
                init_data = None  # pragma: no mutate - only isinstance(init_data, dict) reads it, false for None and "" alike
            else:
                self._init_fw_bad_replies = 0
            # A poll that normalised its reply while /init was pending must
            # publish before discovery can reinterpret that snapshot.
            async with self._poll_lock:
                self._apply_init_firmware_result(
                    init_data, reconnect=reconnect, transient=transient,
                    min_voltage_write=min_voltage_write,
                )

    def _init_failure_transient(self, err: BaseException) -> bool:
        """Whether a failed /init may still identify the charger on a retry.

        Only 1.x and 2.x carry ESP_SW_version there. A charger that refuses
        the page outright, or answers it with the same non-JSON page three
        times, is not one of them: its writes are not held for an answer that
        never comes. A timeout, a lost connection or a busy server says nothing.
        """
        if isinstance(err, ValueError):
            self._init_fw_bad_replies += 1
            return self._init_fw_bad_replies < _INIT_STATE_DEFER_ATTEMPTS
        self._init_fw_bad_replies = 0
        return not (
            isinstance(err, aiohttp.ClientResponseError)
            and err.status not in _INIT_RETRY_STATUSES
        )

    def _apply_init_firmware_result(
        self, init_data: Any, *, reconnect: bool, transient: bool, min_voltage_write: object,
    ) -> None:
        """Record discovery and release deferred state once it can be interpreted."""
        if self._modern_firmware_seen or self._reve_seen:
            # A newer /main identified the charger while /init waited.
            self._init_fw_fetch_done = True
            self._probe_fw_on_first_success = False
            self._init_fw_retry_at = None
            return
        self._init_fw_fetch_done = not (reconnect or transient)
        if reconnect:
            retry_seconds = _INIT_RETRY_SECONDS
            if self._legacy_tariff_hold_until is not None and not transient:
                # A definitive reply during tariff recovery ends the short
                # retries. Check again on the normal profile refresh cadence.
                retry_seconds = _LEGACY_INIT_REFRESH_SECONDS
            self._init_fw_retry_at = time.monotonic() + retry_seconds
        elif transient:
            self._init_fw_failures += 1
            self._init_fw_retry_at = time.monotonic() + _INIT_RETRY_SECONDS
            self._probe_fw_on_first_success = True
            if self._init_fw_failures == _INIT_STATE_DEFER_ATTEMPTS:
                self._publish_resolved_init_state()
            return
        else:
            self._init_fw_retry_at = None
            self._probe_fw_on_first_success = False

        raw_version = (
            init_data.get("ESP_SW_version", init_data.get("MCU_SW_version"))
            if isinstance(init_data, dict) else None
        )
        if type(raw_version) is not int or not 0 <= raw_version <= 10**6:
            if not reconnect:
                self._publish_resolved_init_state()
            return
        previous_profile = self._legacy_init_profile()
        self._init_fw_fetch_done = True
        self._init_fw_retry_at = None
        if reconnect and raw_version != self._init_fw_version:
            self._legacy_fractional_tariff_seen = False  # pragma: no mutate - False vs None is equivalent in the tariff inference
        self._init_fw_version = raw_version
        self._init_fw_fallback = f"{raw_version / 100:.2f}"
        self._legacy_init_read_at = time.monotonic()
        # ESP_SW_version exists only on the pre-R3 Wi-Fi API: 1.x and 2.x, the
        # first two hardware generations. The MCU-only fallback keeps the bound.
        self._legacy_confirmed = (
            "ESP_SW_version" in init_data or raw_version < _LEGACY_INIT_VERSION_LIMIT
        )
        if not self._legacy_confirmed and raw_version >= 300:
            # An MCU-only 3.x version also identifies the modern state map.
            self._modern_firmware_seen = True
        if self._legacy_confirmed and min_voltage_write is self._legacy_min_voltage_write:
            min_voltage = get_safe_value(init_data, "minVoltage", int)
            self._legacy_min_voltage = min_voltage if str(min_voltage) in MIN_VOLTAGE_OPTIONS else None
        if reconnect:
            self._legacy_tariff_hold_until = None
            self._publish_refreshed_legacy_state(previous_profile)
            return
        self._publish_resolved_init_state()

    def _publish_refreshed_legacy_state(
        self, previous_profile: tuple[int | None, str | None, int | None, bool, bool],
    ) -> None:
        """Reproject the last poll when a refreshed profile or held reading changed."""
        raw = self._legacy_raw_main
        if raw is None or self.data is None:
            return
        legacy = self.is_legacy_firmware
        previous = self._snapshot
        changed_map = previous.legacy_firmware != legacy
        if changed_map:
            data = self._normalize_legacy_device_state(dict(raw))
        else:
            data = dict(self.data)
            if legacy:
                self._project_legacy_init_controls(data, raw)
        if previous_profile == self._legacy_init_profile() and data == self.data:
            return

        self.data = data
        self._snapshot = EveusSnapshot.parse(data, self._model, legacy_firmware=legacy)
        if changed_map and self.available:
            self._seed_init_event_state(data, previous.known_state)
        self.async_update_listeners()

    def _publish_resolved_init_state(self) -> None:
        """Publish the last reading under its resolved map without adding a poll."""
        data = self.data if isinstance(self.data, dict) else {}
        raw_state = get_safe_value(data, LEGACY_RAW_STATE_KEY, int)
        state_needs_map = raw_state is None and _state_needs_firmware(data)
        legacy = self.is_legacy_firmware
        previous_state = self._snapshot.known_state
        stop_flag_withheld = (
            get_safe_value(data, "evseEnabled", int) in (0, 1)
            and self._snapshot.get_int("evseEnabled") is None
        )
        if legacy:
            if self._pilot_unknown(data):
                self._event_prev_plugged = None
            data = dict(data)
            if raw_state is None:
                data = self._normalize_legacy_device_state(data)
            else:
                self._normalize_legacy_controls(data, raw_state)
            self.data = data
        elif (not self._modern_firmware_seen and _possible_legacy_pilot_fault(data)) or not (
            self._snapshot.raw is data
            and ((state_needs_map and previous_state is None) or (
                stop_flag_withheld and not self.write_profile_pending
            ))
        ):
            return

        self._snapshot = EveusSnapshot.parse(
            data, self._model, legacy_firmware=legacy,
            stop_flag_ambiguous=self.write_profile_pending,
        )
        if legacy:
            self._observe_legacy_socket_mode()
        if self.available and state_needs_map and (legacy or previous_state is None):
            self._seed_init_event_state(data, previous_state)
        self.async_update_listeners()

    def _seed_init_event_state(self, data: dict[str, Any], previous_state: int | None) -> None:
        """Establish a baseline without replaying or backdating transitions."""
        self._forget_event_state()
        self._last_observed_state = self._snapshot.known_state
        if previous_state is not None and previous_state != self._snapshot.known_state:
            self._forget_state_since()
        self._track_state_since(self._snapshot)
        self._emit_transition_events(data)

    @property
    def _poll_stopping(self) -> bool:
        return self._shutting_down or getattr(self.hass, "is_stopping", False) is True

    def _reject_credentials(self) -> None:
        """What a 401 means to the poll: reauth, not a connectivity failure.

        Don't feed the offline-backoff counters or the connection-quality
        stats, or reauth recovery gets misattributed/deferred as "device
        offline". Just mark unavailable and hand off to HA's reauth flow.
        """
        if self._poll_stopping:
            raise asyncio.CancelledError
        self._connection_quality_cache = None
        self._device_available = False
        # Polling stops until reauth, and entities read only the outage clock:
        # without it every entity would stay visible on the pre-401 reading.
        self._start_outage_clock()
        self._last_error = "ConfigEntryAuthFailed"
        # The event stream still has a hole here: polling stops until reauth or
        # a manual refresh, so a transition that happens meanwhile must not be
        # reconstructed from the pre-401 payload once the charger answers again.
        self._forget_poll_gap_state()
        self._forget_transitions()
        raise ConfigEntryAuthFailed("Invalid authentication")

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch current device data."""
        if self._poll_stopping:
            raise asyncio.CancelledError
        # Every deadline here is on the monotonic clock, so a wall-clock step
        # during the request can't record a negative or absurd latency sample
        # or stretch the offline backoff.
        start_monotonic = time.monotonic()
        bypass_backoff = self._force_refresh_requests > 0
        backoff_remaining = self._next_poll_attempt - start_monotonic
        if 0 < backoff_remaining <= _MAX_OFFLINE_BACKOFF and not bypass_backoff:
            raise UpdateFailed("Skipping Eveus poll during offline backoff")

        # Home Assistant serialises coordinator refreshes only from 2025.11 and
        # the manifest floor is 2025.1, so a post-command burst can arrive while
        # a scheduled poll is still waiting for the charger. A second request
        # could be answered first and then overwritten by the older reply,
        # reversing the transition events: hand back what is held instead. With
        # nothing held yet there is nothing to hand back, so wait for the lock.
        if self._poll_lock.locked() and self.data is not None:
            return self.data
        async with self._poll_lock:
            if self._poll_stopping:
                raise asyncio.CancelledError
            # Counted only for a poll that asks the charger: one handed the
            # held data or skipped in a backoff read nothing new.
            self.polls_started += 1
            if not self.visible_within(AVAILABILITY_GRACE_PERIOD):
                self._forget_transitions()
            socket_write = self._legacy_socket_write
            try:
                new_data, response_time, unsupported, state_ambiguous = await self._poll_charger()
                # A poll still waiting for the charger when the entry unloads
                # must not publish or start reauth on the old coordinator.
                if self._poll_stopping:
                    raise asyncio.CancelledError
                # Publish the typed snapshot and transition events in the
                # refresh caller, on the same turn as HA receives the raw data.
                legacy = self._legacy_confirmed and not (self._modern_firmware_seen or self._reve_seen)
                wifi = new_data.get("verFWWifi")
                if self._reve_seen:
                    self.wifi_firmware = None
                elif isinstance(wifi, str):
                    version = wifi.strip().rsplit("-", 1)[-1].upper()  # pragma: no mutate - any maxsplit leaves the same last part
                    if re.fullmatch(r"R3\.\d+\.\d+", version) and version != self.wifi_firmware:
                        self.wifi_firmware = version
                        self._save_reve_limits()
                self._snapshot = EveusSnapshot.parse(
                    new_data, self._model, unsupported=unsupported,
                    legacy_firmware=legacy,
                    state_ambiguous=state_ambiguous,
                    stop_flag_ambiguous=self._write_profile_pending(new_data),
                )
                if self._reve_seen:
                    self._reve_stop_readback = self._reve.measured_stop
                    self._reve.publish_limit_readback(new_data)
                    self._save_reve_limits()
                if legacy and socket_write is self._legacy_socket_write:
                    self._observe_legacy_socket_mode()

                self._record_success(response_time, new_data, state_ambiguous=state_ambiguous)
                return new_data

            except asyncio.CancelledError:
                if not self._poll_stopping:
                    self._forget_poll_gap_state()
                raise
            except ConfigEntryAuthFailed:
                if self._poll_stopping:
                    raise asyncio.CancelledError from None
                raise
            except ValueError as err:
                self._record_failure(err)
                # PayloadError messages are ours: they name the exact rule that
                # failed ("'currentSet' value 32 exceeds model maximum 16") and
                # contain no credentials, host, or body content. Surface them —
                # this string is also the ConfigEntryNotReady reason shown on the
                # integration card, and "PayloadError" alone leaves a charger with
                # zero entities and nothing to diagnose. Any other ValueError
                # (e.g. JSONDecodeError) keeps the type name, since its message is
                # not ours to vouch for.
                detail = str(err) if isinstance(err, PayloadError) else type(err).__name__
                raise UpdateFailed(f"Invalid Eveus response: {detail}") from err
            except (
                aiohttp.ClientResponseError,
                aiohttp.ClientConnectorError,
                aiohttp.ClientError,
                asyncio.TimeoutError,
            ) as err:
                self._record_failure(err)
                raise EveusUnreachable(f"Eveus connection issue: {type(err).__name__}") from err
            except Exception as err:
                # Anything else is still a failed poll: account for it like one,
                # or the charger reads available with no outage clock running and
                # every entity keeps its last reading while the error lasts. Home
                # Assistant logs the message, which names only the error type.
                self._record_failure(err)
                raise UpdateFailed(f"Unexpected Eveus poll error: {type(err).__name__}") from err

    def _validate(self, payload: dict[str, Any]) -> dict[str, Any]:
        return validate_main_payload(payload, self._model)

    async def _read_reve_measurements(self) -> tuple[dict[str, Any], float] | None:
        """A known REVE charger's measurements from GraphQL and their latency,
        or ``None`` to read ``/main`` instead. Never raises for a charger that
        does not answer, or answers with a reply ``/main``'s rules reject."""
        if not self._reve_seen:
            return None
        if not self._reve.measurements_due() and self._force_refresh_requests == 0:
            return None
        start = time.monotonic()
        try:
            measurements = await self._reve.read_measurements(self._validate)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            return None
        latency = time.monotonic() - start
        if self._reve.main_residue_due(measurements):
            # What only /main carries; a /main that does not answer leaves the
            # kept values standing until they age out.
            self._reve.main_residue_tried()
            try:
                main = await fetch_json(
                    self.get_session(),
                    self.url_for("/main"),
                    auth=self._basic_auth,
                    timeout=_UPDATE_TIMEOUT_OBJ,
                )
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                pass
            else:
                if isinstance(main, dict):
                    self._reve.keep_main_residue(main)
        return self._reve.with_main_residue(measurements), latency

    async def _reve_without_main(self) -> tuple[dict[str, Any], float] | None:
        """A charger whose ``/main`` answers with an HTTP error or not JSON,
        read through GraphQL when it answers as REVE; else ``None``."""
        # This poll asked /main already: the next try for its own fields is
        # five minutes away.
        self._reve.main_residue_tried()
        start = time.monotonic()
        try:
            measurements = await self._reve.read_measurements(self._validate)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            return None
        if not is_reve_payload(measurements):
            return None
        return self._reve.with_main_residue(measurements), time.monotonic() - start

    async def _reve_measurements_or(self, main: dict[str, Any]) -> dict[str, Any]:
        """A poll that has just read ``/main`` shows GraphQL's measurements
        when they answer and pass validation, else ``main``."""
        try:
            measurements = await self._reve.read_measurements(self._validate)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            return main
        return self._reve.with_main_residue(measurements)

    async def _poll_charger(self) -> _PollReading:
        """Read and normalize /main, or GraphQL for a known REVE charger."""
        resting = not (self._reve.measurements_due() or self._force_refresh_requests)
        measured = await self._read_reve_measurements()
        from_graphql = measured is not None
        new_data: Any
        if measured is not None:
            new_data, response_time = measured
        else:
            main_start = time.monotonic()
            try:
                new_data = await fetch_json(
                    self.get_session(),
                    self.url_for("/main"),
                    auth=self._basic_auth,
                    timeout=_UPDATE_TIMEOUT_OBJ,
                    on_unauthorized=self._reject_credentials,
                )
            except (aiohttp.ClientResponseError, ValueError) as err:
                # The charger is there but /main is not: REVE without it?
                # Never after a redirect, which may point at another host.
                missing = not isinstance(err, aiohttp.ClientResponseError) or err.status >= 400
                found = (
                    await self._reve_without_main()
                    if missing and not self._reve_seen
                    else None
                )
                if found is None:
                    raise
                new_data, response_time = found
                from_graphql = True
            else:
                # Latency is the answering source's own: a GraphQL read
                # that failed first, or the one a REVE poll makes below,
                # takes up to its own timeout when that server hangs.
                response_time = time.monotonic() - main_start
        # Shared validator retains the historical common-network guards:
        # "Eveus 'state' field is boolean" / "Eveus 'state' field is not finite".
        # Passing the configured model bounds currentSet to this charger's
        # maximum, so a wrong-device or corrupt payload fails the poll
        # rather than being published as healthy.
        new_data = validate_main_payload(new_data, self._model)
        legacy_reply = not (
            from_graphql or self._reve_seen or self._modern_firmware_seen
            or is_reve_payload(new_data) or _modern_payload(new_data)
        )
        if (
            legacy_reply and self._legacy_confirmed
            and (self._legacy_tariff_hold_until is not None or self._legacy_init_due())
            and (self._init_fw_retry_at is None or time.monotonic() >= self._init_fw_retry_at)
        ):
            self._start_init_firmware_probe(reconnect=True)
        state_ambiguous = (
            legacy_reply and not self._legacy_confirmed
            and (
                (self._firmware_state_pending and _state_needs_firmware(new_data))
                or _possible_legacy_pilot_fault(new_data)
            )
        )
        if not legacy_reply:
            new_data = self._normalize_legacy_device_state(new_data)
        unsupported: frozenset[str] = frozenset()
        if from_graphql or self._reve_seen or is_reve_payload(new_data):
            if not from_graphql:
                first = not self._reve_seen
                # Known at once: a command sent while the first GraphQL read
                # is in flight must already take REVE's route.
                self._reve_seen = True
                new_data = self._reve.from_main(new_data, fallback=not first)
                ended = (
                    self._event_prev_state == DEVICE_STATE_CHARGING
                    and new_data.get("state") != DEVICE_STATE_CHARGING
                )
                # /main has no session counters: the end of a charge is worth
                # asking GraphQL before its next turn, or Last Session would
                # keep the figures from before GraphQL went quiet. So is the
                # first poll after an outage, even when GraphQL has just failed
                # in it: a Stop released meanwhile would show as still on.
                if first or self._consecutive_failures or (ended and resting):
                    new_data = await self._reve_measurements_or(new_data)
            self._reve_seen = True
            # Never raises: a GraphQL read that fails leaves the schedule
            # and tariff fields unsupported, it does not fail this poll.
            await self._reve.refresh_if_due()
            new_data, unsupported = normalize_reve_payload(
                new_data, self._reve.extras,
                charging_command=self._reve.charging_command,
                one_charge_held=self._reve.one_charge_held,
            )
            leakage = self._reve.leakage
            if leakage is not None:
                new_data[LEAKAGE_KEY] = leakage
                unsupported = unsupported - {LEAKAGE_KEY}
            self._reve.manual_mode.observe(
                new_data, charging_command=self._reve.measured_charging_command,
                session_measured=self.session_energy_measured,
            )
        if self._poll_stopping:
            raise asyncio.CancelledError
        raw_legacy_main = None
        with self._meter_guard.stage() as meters:
            new_data = meters.apply(new_data)
            if legacy_reply:
                # Keep the guarded readings so /init cannot replay a meter sample.
                raw_legacy_main = dict(new_data)
                new_data = self._normalize_legacy_device_state(
                    new_data, state_ambiguous=state_ambiguous,
                )
                if (
                    self._legacy_tariff_hold_until is not None
                    and not _has_fractional_legacy_tariff(raw_legacy_main)
                ):
                    # A firmware update during the gap can change the price units.
                    fresh_enough = time.monotonic() < self._legacy_tariff_hold_until
                    for key in (*_LEGACY_TARIFF_PRICE_KEYS, "tarifAValue", "tarifBValue"):
                        if fresh_enough and self.data is not None and key in self.data:
                            new_data[key] = self.data[key]
                        else:
                            new_data.pop(key, None)
            reset_saved = await self._persist_meter_reset(meters.record())
            # A reset already on disk is kept in the guard too, or the
            # shutdown save would write the old count back over it.
            if self._poll_stopping and not reset_saved:
                raise asyncio.CancelledError
        if self._poll_stopping:
            raise asyncio.CancelledError
        self._save_meter_baseline()
        self._legacy_raw_main = raw_legacy_main
        return new_data, response_time, unsupported, state_ambiguous
