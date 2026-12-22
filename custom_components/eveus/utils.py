"""Utility functions for Eveus integration."""
from __future__ import annotations

import logging
import math
import time
from collections.abc import Hashable
from typing import Any, Callable, TypeVar, Optional, Dict

from homeassistant.core import State, HomeAssistant
from homeassistant.util import dt as dt_util

from .const import (
    DEFAULT_SOC_CORRECTION,
    DOMAIN,
    SOC_INPUT_LIMITS,
)

_LOGGER = logging.getLogger(__name__)

T = TypeVar('T')


def normalize_soc_input(key: str, value, default: float) -> float:
    """Coerce a SOC input to a finite, in-range float.

    Non-numeric / non-finite -> default. Finite but out-of-range -> clamped to
    the SOC_INPUT_LIMITS[key] bounds. Used by migration seeding, config-flow
    prefill consumption, and number construction so a bad value can never reach
    the SOC calculator.
    """
    lo, hi = SOC_INPUT_LIMITS[key]
    # A bool is an int subclass; float(True) is 1.0, which would masquerade as a
    # real 1%/1 kWh seed. Reject it so a stray bool falls back to the default.
    if isinstance(value, bool):
        return float(default)
    try:
        v = float(value)
    except (TypeError, ValueError, OverflowError):
        # OverflowError: float() of a multi-thousand-digit JSON/stored integer.
        return float(default)
    if not math.isfinite(v):
        return float(default)
    return float(min(hi, max(lo, v)))


class RateLog:
    """Small helper for rate-limiting repeated log messages."""

    def __init__(self, max_keys: int = 64) -> None:
        """Initialize an optional per-key rate limiter."""
        # None = "never logged yet". A numeric 0.0 sentinel would misbehave on the
        # monotonic clock, whose value is small right after boot: the first log
        # could be suppressed because `monotonic() - 0` is below the interval.
        self._last_log: float | None = None
        self._last_logs: dict[Hashable, float] = {}
        self._max_keys = max_keys

    def should_log(self, interval: float, key: Hashable | None = None) -> bool:
        """Return whether a message should be logged for the interval."""
        # Monotonic clock: a backward wall-clock step (NTP, VM resume) would
        # otherwise make the elapsed time negative and suppress all logging until
        # wall time caught back up.
        current_time = time.monotonic()
        if key is None:
            if self._last_log is None or current_time - self._last_log > interval:
                self._last_log = current_time
                return True
            return False

        last_log = self._last_logs.get(key)
        if last_log is not None and current_time - last_log <= interval:
            return False

        if key not in self._last_logs and len(self._last_logs) >= self._max_keys:
            oldest_key = min(self._last_logs, key=self._last_logs.get)
            self._last_logs.pop(oldest_key, None)
        self._last_logs[key] = current_time
        return True

# =============================================================================
# Multi-Device Support Utilities
# =============================================================================


def _used_device_numbers(hass: HomeAssistant, exclude_entry_id: str | None = None) -> set:
    """Return device numbers already assigned to other Eveus entries."""
    existing_numbers = set()
    for entry in hass.config_entries.async_entries(DOMAIN):
        if exclude_entry_id is not None and entry.entry_id == exclude_entry_id:
            continue
        device_number = entry.data.get("device_number")
        try:
            if device_number is not None:
                existing_numbers.add(int(device_number))
        except (TypeError, ValueError, OverflowError):
            continue
    return existing_numbers


def get_next_device_number(hass: HomeAssistant, exclude_entry_id: str | None = None) -> int:
    """Find the next available device number for multi-device support."""
    existing_numbers = _used_device_numbers(hass, exclude_entry_id)
    next_number = 1
    while next_number in existing_numbers:
        next_number += 1
    return next_number


def is_device_number_taken(
    hass: HomeAssistant, device_number: int, exclude_entry_id: str | None = None
) -> bool:
    """Return True when another Eveus entry already uses this device number."""
    return device_number in _used_device_numbers(hass, exclude_entry_id)


def get_device_suffix(device_number: int) -> str:
    """Get device suffix for unique IDs (empty for device 1, number for others)."""
    return "" if device_number == 1 else str(device_number)


def get_device_display_suffix(device_number: int) -> str:
    """Get device suffix for display names (empty for device 1, ' N' for others)."""
    return "" if device_number == 1 else f" {device_number}"


def get_device_identifier(host: str, device_number: int) -> tuple:
    """Get device identifier for device registry (backward compatible)."""
    if device_number == 1:
        return (DOMAIN, host)
    return (DOMAIN, f"{host}_{device_number}")


# =============================================================================
# Data Conversion and Validation Utilities
# =============================================================================


def get_safe_value(
    source: Any,
    key: Optional[str] = None,
    converter: Callable[[Any], T] = float,
    default: Optional[T] = None,
) -> Optional[T]:
    """Safely extract and convert values with comprehensive error handling."""
    try:
        if source is None:
            return default

        if isinstance(source, State):
            value = source.state
        elif isinstance(source, dict) and key is not None:
            value = source.get(key)
        else:
            value = source

        if value in (None, 'unknown', 'unavailable', ''):
            return default

        if isinstance(value, bool) and converter in (float, int):
            return default

        if isinstance(value, float) and not math.isfinite(value):
            return default

        # Integer fields (state, switch flags, schedule minutes, tariff index,
        # timezone offset, ...) must be exact. A fractional float like 4.9 would
        # otherwise truncate to 4 and masquerade as a valid enum value, so reject
        # non-integral floats instead of silently truncating them.
        if converter is int and isinstance(value, float) and not value.is_integer():
            return default

        converted = converter(value)
        if isinstance(converted, float) and not math.isfinite(converted):
            return default
        return converted

    except (TypeError, ValueError, OverflowError, AttributeError):
        return default


# =============================================================================
# Device Information
# =============================================================================


def get_local_utc_offset_seconds() -> int:
    """Home Assistant's current local UTC offset in seconds (DST-aware)."""
    offset = dt_util.now().utcoffset()
    return int(offset.total_seconds()) if offset else 0


def get_local_wall_clock_seconds() -> int:
    """Home Assistant's local wall clock as epoch-style seconds.

    DST-aware: uses HA's configured time zone, so the local offset follows
    summer/winter transitions automatically.
    """
    return int(time.time()) + get_local_utc_offset_seconds()


def _safe_str(
    value: Any, fallback: str = "Unknown", min_len: int = 2, max_len: int = 128
) -> str:
    """Coerce a /main field to a trimmed string or a fallback.

    ``max_len`` caps the result so a huge firmware/model/serial string can't be
    written verbatim into the device registry (oversized registry/UI payloads).
    """
    # bool is an int subclass; reject it and other non-scalar containers so a
    # malformed firmware field (e.g. verFWMain=true) can't render as "True" and
    # get permanently finalized into device_info.
    if value is None or isinstance(value, (bool, dict, list, tuple, set)):
        return fallback
    # A non-finite float would otherwise become the literal string "nan"/"inf"
    # in the device registry.
    if isinstance(value, float) and not math.isfinite(value):
        return fallback
    text = str(value).strip()
    if len(text) < min_len:
        return fallback
    return text[:max_len]


# Strings some firmware builds put in a version field to mean "no value". They
# must not be persisted into the device registry (or combined into a firmware
# string like "Unknown (GRM070A-…)" that slips past the "== Unknown" guard).
_PLACEHOLDER_FIRMWARE = frozenset({"unknown", "unavailable", "n/a", "none"})


def _real_firmware(*values: Any) -> str:
    """First sanitized firmware string that isn't a placeholder, else ``""``."""
    for value in values:
        text = _safe_str(value, fallback="")
        if text and text.lower() not in _PLACEHOLDER_FIRMWARE:
            return text
    return ""


def _sanitized_serial(value: Any) -> str:
    """Sanitize a serial-number candidate, treating decode garbage as absent.

    The serial is a manually entered field on the charger; units where it was
    never set return raw uninitialized bytes, which the lenient body decode
    turns into U+FFFD replacement characters. Strip those so a garbage-only
    serial is dropped (and a valid stationId can take over) instead of being
    registered verbatim.
    """
    text = _safe_str(value, fallback="").replace("�", "").strip()
    return text if len(text) >= 2 else ""


def get_device_info(
    host: str,
    data: Dict[str, Any],
    device_number: int = 1,
    scheme: str = "http",
    init_fw_fallback: str | None = None,
) -> Dict[str, Any]:
    """Get standardized device information with multi-device support.

    The charger exposes its own model, manufacturer, and serial in /main. When
    those fields are present we surface them in device_info so the Devices
    page shows real device metadata instead of generic strings.
    """
    # The charger reports two firmware strings and the field names are misleading
    # on R3.05.x hardware: verFWWifi (e.g. "1PGRW001A-R3.05.5") is the application
    # /controller board that gets OTA-updated and is what the charger's own update
    # UI labels as the version "installed to your EVEUS Pro" — so it leads.
    # verFWMain (e.g. "GRM070A-R3.05.4") is the lower-level module firmware, shown
    # in parentheses. Both are surfaced so neither is hidden. Each alias is
    # sanitized independently (a truthy-but-invalid field like verFWMain=true must
    # not suppress the other); the legacy "firmware" key still backs verFWMain.
    fw_app = _real_firmware(data.get("verFWWifi"))
    fw_module = _real_firmware(data.get("verFWMain"), data.get("firmware"))
    if not fw_module and init_fw_fallback:
        # Firmware 1.x (GitHub issue #11) drops verFWMain/firmware from /main
        # entirely; the caller resolves a fallback from /init once (see
        # EveusUpdater._maybe_fetch_init_firmware) and threads it through here.
        fw_module = _real_firmware(init_fw_fallback)
    if fw_app and fw_module:
        firmware = f"{fw_app} ({fw_module})"
    else:
        firmware = fw_app or fw_module or "Unknown"
    manufacturer = _safe_str(data.get("manufacturer"), fallback="Eveus")
    model = _safe_str(data.get("model"), fallback="Eveus EV Charger")
    # _safe_str rejects bools/containers so a malformed firmware field can't
    # become the literal device serial in the registry; aliases are sanitized
    # independently so a corrupt primary doesn't hide a valid stationId.
    serial_str = _sanitized_serial(data.get("serialNum")) or _sanitized_serial(
        data.get("stationId")
    )

    device_suffix = get_device_display_suffix(device_number)
    device_identifier = get_device_identifier(host, device_number)

    info: Dict[str, Any] = {
        "identifiers": {device_identifier},
        "name": f"Eveus EV Charger{device_suffix}",
        "manufacturer": manufacturer,
        "model": model,
        "sw_version": firmware,
        # No hw_version: the firmware exposes no hardware-revision field. Both
        # firmware strings (verFWWifi app board + verFWMain module) are folded
        # into sw_version above; the full raw payload is still in diagnostics.
        "configuration_url": f"{scheme}://{host}",
    }
    if serial_str:
        info["serial_number"] = serial_str
    return info


def format_duration(seconds: int) -> str:
    """Format duration in seconds to human readable string."""
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        return "0m"
    if seconds <= 0:
        return "0m"

    days = seconds // 86400
    hours = (seconds % 86400) // 3600
    minutes = (seconds % 3600) // 60

    if days > 0:
        return f"{days}d {hours:02d}h {minutes:02d}m"
    if hours > 0:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m"


# =============================================================================
# EV Calculation Utilities
# =============================================================================


def _validate_soc_inputs(
    initial_soc: float,
    battery_capacity: float,
    energy_charged: float,
    efficiency_loss: float,
) -> tuple[float, float, float, float] | None:
    """Validate SOC calculation inputs and return normalized floats."""
    try:
        initial_soc = float(initial_soc)
        battery_capacity = float(battery_capacity)
        energy_charged = float(energy_charged)
        efficiency_loss = float(efficiency_loss)
        if not all(
            math.isfinite(value)
            for value in (initial_soc, battery_capacity, energy_charged, efficiency_loss)
        ):
            return None
        if not 0 <= initial_soc <= 100:
            return None
        if battery_capacity <= 0:
            return None
        if energy_charged < 0:
            return None
        if not 0 <= efficiency_loss < 100:
            return None
        return initial_soc, battery_capacity, energy_charged, efficiency_loss
    except (TypeError, ValueError):
        return None


def _soc_kwh_from_inputs(
    initial_soc: float,
    battery_capacity: float,
    energy_charged: float,
    efficiency_loss: float,
) -> float:
    """Compute clamped SOC kWh from already-validated inputs (no revalidation)."""
    initial_kwh = (initial_soc / 100) * battery_capacity
    charged_kwh = energy_charged * (1 - efficiency_loss / 100)
    total_kwh = initial_kwh + charged_kwh
    return round(max(0, min(total_kwh, battery_capacity)), 2)


def calculate_soc_kwh(
    initial_soc: float,
    battery_capacity: float,
    energy_charged: float,
    efficiency_loss: float,
) -> float:
    """Calculate SOC in kWh."""
    inputs = _validate_soc_inputs(
        initial_soc, battery_capacity, energy_charged, efficiency_loss
    )
    if inputs is None:
        return 0.0
    return _soc_kwh_from_inputs(*inputs)


def calculate_soc_percent(
    initial_soc: float,
    battery_capacity: float,
    energy_charged: float,
    efficiency_loss: float,
) -> float:
    """Calculate SOC percentage."""
    inputs = _validate_soc_inputs(
        initial_soc, battery_capacity, energy_charged, efficiency_loss
    )
    if inputs is None:
        return 0.0
    # _validate_soc_inputs guarantees battery_capacity > 0, so a single
    # validation feeds both the kWh figure and the percentage.
    _initial_soc, battery_capacity, _energy, _loss = inputs
    soc_kwh = _soc_kwh_from_inputs(*inputs)
    percentage = (soc_kwh / battery_capacity) * 100
    return round(max(0, min(percentage, 100)), 0)


_REMAINING_TARGET_REACHED = "target_reached"
_REMAINING_NOT_CHARGING = "not_charging"
_REMAINING_UNAVAILABLE = "unavailable"

# Ceiling on a computed ETA. A finite-but-tiny corrupt powerMeas (e.g. 1e-250)
# divides to an astronomically large-but-finite duration, which would render a
# state string far beyond Home Assistant's 255-character limit. No real EV charge
# approaches 30 days, so anything past it is corrupt telemetry -> "unavailable".
_MAX_REMAINING_SECONDS = 30 * 24 * 3600


def _remaining_seconds_or_state(
    current_soc, target_soc, power_meas, battery_capacity, correction,
):
    """Return remaining charging seconds or a sentinel string for special states.

    Returns:
      float seconds (>0)   — still charging, ETA known
      "target_reached"     — current_soc already meets/exceeds target
      "not_charging"       — power is zero/negative
      "unavailable"        — inputs missing or invalid
    """
    try:
        if None in (current_soc, target_soc, power_meas, battery_capacity):
            return _REMAINING_UNAVAILABLE

        current_soc = float(current_soc)
        target_soc = float(target_soc)
        power_meas = float(power_meas)
        battery_capacity = float(battery_capacity)
        correction = float(correction) if correction is not None else DEFAULT_SOC_CORRECTION

        if not (0 <= current_soc <= 100) or not (0 <= target_soc <= 100):
            return _REMAINING_UNAVAILABLE
        if battery_capacity <= 0:
            return _REMAINING_UNAVAILABLE

        remaining_kwh = (target_soc - current_soc) * battery_capacity / 100
        if remaining_kwh <= 0:
            return _REMAINING_TARGET_REACHED
        if power_meas <= 0:
            return _REMAINING_NOT_CHARGING

        power_kw = power_meas * (1 - correction / 100) / 1000
        if power_kw <= 0:
            return _REMAINING_NOT_CHARGING

        # A finite-but-tiny power_kw can overflow the division to +inf; surface
        # that as "unavailable" rather than returning inf (which int() would
        # later reject) or freezing a stale ETA.
        seconds = remaining_kwh / power_kw * 3600
        if not math.isfinite(seconds) or seconds > _MAX_REMAINING_SECONDS:
            return _REMAINING_UNAVAILABLE
        return seconds

    except Exception as err:
        _LOGGER.debug("Error computing remaining seconds: %s", type(err).__name__)
        return _REMAINING_UNAVAILABLE


def calculate_remaining_seconds(
    current_soc, target_soc, power_meas, battery_capacity, correction,
) -> Optional[float]:
    """Return charging seconds until target SOC, or None for special/invalid states.

    Returns:
      seconds > 0  — actively charging, ETA known
      0.0          — target already reached
      None         — not charging or inputs invalid (no meaningful ETA)
    """
    result = _remaining_seconds_or_state(
        current_soc, target_soc, power_meas, battery_capacity, correction,
    )
    if isinstance(result, (int, float)):
        return float(result)
    if result == _REMAINING_TARGET_REACHED:
        return 0.0
    return None


def apply_deadband(last: float | None, value, deadband: float):
    """Hold `value` at `last` until it moves by at least `deadband`.

    Home Assistant writes a recorder row on every state change, so a reading
    that dithers by one unit between polls costs one row per poll forever.
    Rounding cannot fix that — a value sitting on a rounding boundary still
    flips every poll — so the comparison is against the LAST PUBLISHED value,
    not against a grid. An exact zero always passes through: "charging
    stopped" must never be hidden behind a deadband.

    The comparison is strict, so a move EQUAL to `deadband` publishes and
    re-anchors on the value it published. A band therefore holds a swing whose
    steps stay strictly inside it, measured from wherever the last publish left
    the anchor -- not necessarily from the middle of the swing.
    """
    if last is None or value is None or value == 0:
        return value
    # Rounded first: 8.2 - 8.0 is 0.19999999999999929 in floats, yet it is a
    # move of exactly 0.2.
    return last if round(abs(value - last), 9) < deadband else value


def calculate_remaining_time(
    current_soc: float | int,
    target_soc: float | int,
    power_meas: float | int,
    battery_capacity: float | int,
    correction: float | int,
    minutes_override: float | None = None,
) -> str:
    """Calculate remaining time as a human-readable string.

    ``minutes_override`` supplies a caller-damped minute count in place of the
    one derived here, so the estimate can be held steady across polls (see
    ``apply_deadband``) while this function stays the only place that snaps it
    to the display grid.
    """
    result = _remaining_seconds_or_state(
        current_soc, target_soc, power_meas, battery_capacity, correction,
    )
    if result == _REMAINING_TARGET_REACHED:
        return "Target reached"
    if result == _REMAINING_NOT_CHARGING:
        return "Not charging"
    if result == _REMAINING_UNAVAILABLE:
        return "unavailable"
    total_minutes = (
        round(result / 60, 0) if minutes_override is None else minutes_override
    )
    if total_minutes < 1:
        return "< 1m"
    # Snap to a 5-minute grid: a minute-granular ETA re-derived from a
    # fluctuating power reading changed on most polls, and no one plans a
    # charge to the minute five hours out. Never rounds down to "0m" — under
    # 5 minutes the sensor still reads 5m until it drops below one minute.
    # The grid alone does NOT stop the churn — an estimate sitting on a bucket
    # edge flips between the two adjacent buckets on every poll — which is why
    # the caller damps the minute count before it gets here.
    total_minutes = max(5, round(total_minutes / 5) * 5)
    return format_duration(int(total_minutes * 60))



_MINUTES_PER_DAY = 1440


def in_window(minute: float, start: int, stop: int) -> bool:
    """Whether a minute of day falls in [start, stop), wrapping past midnight."""
    if start < stop:
        return start <= minute < stop
    return minute >= start or minute < stop


def price_energy_over_tariffs(
    energy_kwh: float,
    power_w: float,
    minute_of_day: float,
    active_index: int,
    rates: tuple[float, float, float],
    windows: dict[int, tuple[int, int]],
) -> float | None:
    """Cost of drawing ``energy_kwh`` at ``power_w`` from ``minute_of_day`` on.

    ``rates`` holds the primary rate and rates 2 and 3 (indexes 0, 1, 2 as in
    ``activeTarif``); ``windows`` maps each ENABLED rate 2/3 to its charger
    start/stop minutes. Outside every window the primary rate applies.

    ``None`` when the model cannot be trusted, so the caller keeps the flat
    active-rate price: no power, overlapping or zero-length windows (the
    firmware's precedence there is unknown), or a model that disagrees with the
    charger's own ``activeTarif`` for the current minute.
    """
    if power_w <= 0:
        return None
    spans = list(windows.values())
    if any(start == stop for start, stop in spans):
        return None
    if len(spans) == 2:
        (a_start, a_stop), (b_start, b_stop) = spans
        if in_window(a_start, b_start, b_stop) or in_window(b_start, a_start, a_stop):
            return None

    def index_at(minute: float) -> int:
        for index, (start, stop) in windows.items():
            if in_window(minute % _MINUTES_PER_DAY, start, stop):
                return index
        return 0

    if index_at(minute_of_day) != active_index:
        return None
    if not spans:
        return energy_kwh * rates[0]
    kwh_per_minute = power_w / 60000
    day_energy = kwh_per_minute * _MINUTES_PER_DAY
    if day_energy == 0:
        return None
    # Every full day has the same price, even when it starts partway through
    # a window. Price those days together; tiny positive readings must not
    # turn an estimate into millions of synchronous day-by-day iterations.
    left = energy_kwh % day_energy
    weighted_rate = _MINUTES_PER_DAY * rates[0] + sum(
        ((stop - start) % _MINUTES_PER_DAY) * (rates[index] - rates[0])
        for index, (start, stop) in windows.items()
    )
    cost = (energy_kwh - left) * weighted_rate / _MINUTES_PER_DAY
    edges = sorted({edge for span in spans for edge in span})
    now = minute_of_day
    while left > 0:
        day, within = divmod(now, _MINUTES_PER_DAY)
        # The next window edge today, or the first one tomorrow.
        edge = next((e for e in edges if e > within), edges[0] + _MINUTES_PER_DAY)
        drawn = min(left, (day * _MINUTES_PER_DAY + edge - now) * kwh_per_minute)
        cost += drawn * rates[index_at(now)]
        left -= drawn
        now = day * _MINUTES_PER_DAY + edge
    return cost



def _schedules_usable(schedules: tuple[tuple[int, int, float], ...]) -> bool:
    """Whether the windows can be modelled: there is one, each has a length, a
    power and minutes of the day, and none overlap (which one's current
    applies then is unknown)."""
    if not schedules:
        return False
    for start, stop, power in schedules:
        if start == stop or power <= 0:
            return False
        if not (0 <= start < _MINUTES_PER_DAY and 0 <= stop < _MINUTES_PER_DAY):
            return False
    for i, (a_start, a_stop, _a) in enumerate(schedules):
        for b_start, b_stop, _b in schedules[i + 1:]:
            if in_window(a_start, b_start, b_stop) or in_window(b_start, a_start, a_stop):
                return False
    return True


def minutes_to_draw_in_schedules(
    energy_kwh: float,
    minute_of_day: float,
    schedules: tuple[tuple[int, int, float], ...],
) -> float | None:
    """Minutes until ``energy_kwh`` is drawn only inside the schedule windows.

    ``schedules`` are (start, stop, power in W) as in
    :func:`price_energy_in_schedules`; ``None`` when they cannot be modelled.
    """
    if not _schedules_usable(schedules):
        return None
    day_energy = sum(
        (stop - start) % _MINUTES_PER_DAY * power for start, stop, power in schedules
    ) / 60000
    days = int(energy_kwh // day_energy)
    left = energy_kwh - days * day_energy
    if days and left <= 0:
        # Whole days exactly: the last of them ends inside its own window.
        days, left = days - 1, day_energy
    # From yesterday's, for a window that crossed midnight and is still open.
    spans = sorted(
        (day * _MINUTES_PER_DAY + start, (stop - start) % _MINUTES_PER_DAY, power)
        for day in (-1, 0, 1, 2)
        for start, stop, power in schedules
    )
    for opens, length, power in spans:
        begin = max(opens, minute_of_day)
        drawn = max(0.0, opens + length - begin) * power / 60000
        if 0 < drawn and left <= drawn:
            return days * _MINUTES_PER_DAY + begin - minute_of_day + left * 60000 / power
        left -= drawn
    return None


def price_energy_in_schedules(
    energy_kwh: float,
    minute_of_day: float,
    active_index: int,
    rates: tuple[float, float, float],
    windows: dict[int, tuple[int, int]],
    schedules: tuple[tuple[int, int, float], ...],
) -> float | None:
    """Cost of drawing ``energy_kwh`` only inside the schedule windows.

    The charger charges while a schedule's window is open, so from
    ``minute_of_day`` on the energy is placed in ``schedules`` (start, stop,
    power in W) and each part priced at the tariff in effect then; ``rates``
    and ``windows`` are as in :func:`price_energy_over_tariffs`.

    ``None`` when the model cannot be trusted, so the caller keeps the flat
    active-rate price: no schedule, a schedule without length or power,
    overlapping schedules (which one's current applies is unknown), or tariff
    windows that :func:`price_energy_over_tariffs` would not trust either.
    """
    if not _schedules_usable(schedules):
        return None
    if any(not 0 <= edge < _MINUTES_PER_DAY for span in windows.values() for edge in span):
        return None
    # The tariff model, checked as for a running charge: an hour at a power
    # high enough to finish there is priced only if the windows are trusted.
    if price_energy_over_tariffs(1.0, 60000.0, minute_of_day, active_index, rates, windows) is None:
        return None

    def rate_at(minute: float) -> float:
        for index, (start, stop) in windows.items():
            if in_window(minute % _MINUTES_PER_DAY, start, stop):
                return rates[index]
        return rates[0]

    def power_at(minute: float) -> float:
        for start, stop, power in schedules:
            if in_window(minute % _MINUTES_PER_DAY, start, stop):
                return power
        return 0.0

    edges = sorted(
        {edge for start, stop, _p in schedules for edge in (start, stop)}
        | {edge for span in windows.values() for edge in span}
    )

    def segments(now: float, until: float):
        """(minutes, power, rate) for each stretch between edges in [now, until)."""
        while now < until:
            day, within = divmod(now, _MINUTES_PER_DAY)
            edge = next((e for e in edges if e > within), edges[0] + _MINUTES_PER_DAY)
            end = min(until, day * _MINUTES_PER_DAY + edge)
            if end <= now:
                return  # Never step backwards or stand still.
            yield end - now, power_at(now), rate_at(now)
            now = end

    # Every full day draws and costs the same; price those together, then walk
    # the rest edge by edge (at most two days of edges).
    day_energy = day_cost = 0.0
    for minutes, power, rate in segments(0.0, _MINUTES_PER_DAY):
        drawn = minutes * power / 60000
        day_energy += drawn
        day_cost += drawn * rate
    days = int(energy_kwh // day_energy)
    left = energy_kwh - days * day_energy
    cost = days * day_cost
    for minutes, power, rate in segments(minute_of_day, minute_of_day + 2 * _MINUTES_PER_DAY):
        if left <= 0:
            break
        drawn = min(left, minutes * power / 60000)
        cost += drawn * rate
        left -= drawn
    return cost


def device_entry_ids(device: Any) -> tuple[str, ...]:
    """The config entries a registry device belongs to. A device belongs to one:
    newer Home Assistant says so in ``config_entry_id`` and deprecates (to stop
    in 2027.10) the ``config_entries`` set that older versions, down to the
    manifest floor, have only."""
    owner = getattr(device, "config_entry_id", None)
    if owner is not None:
        return (owner,)
    return tuple(device.config_entries)
