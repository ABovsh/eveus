"""REVE station memory and start time, for troubleshooting the firmware.

REVE_PLUS 1.0.3 reports its free memory and uptime. The Wi-Fi module restarts
when its memory fragments, so these show how close it runs to that. They are
created only for REVE and disabled by default: nobody needs them to charge.
No ``state_class``: a fault is read off recent history, and long-term
statistics would cost rows forever. Memory is published in whole KiB, so the
byte-level churn of every poll does not reach the recorder, and Free Memory,
which wanders by a KiB between polls, holds until it has moved by two (463 rows
a day for 10 distinct values before); the start time moves only when the
station restarts.
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import (
    EntityCategory,
    UnitOfElectricPotential,
    UnitOfInformation,
    UnitOfTemperature,
)
from homeassistant.core import Event, callback
from homeassistant.util.unit_conversion import ElectricPotentialConverter, TemperatureConverter

from .common_base import EveusSensorBase
from .const import (
    DEVICE_STATE_ERROR,
    EVENT_CAR_DISCONNECTED,
    MAX_VALID_TEMPERATURE_C,
    MAX_VOLTAGE_V,
    MIN_VALID_TEMPERATURE_C,
)
from .session_history import _LastSessionSensorBase
from .soc_limit import session_clock_fell_behind

_FREE_MEMORY_KEY = "heap_free"
# KiB. The minimum only falls and the largest block moves in real steps of 2-4
# KiB, so only the free figure, which dithers, is held.
_FREE_MEMORY_DEADBAND = 2

# (name, key in the updater's reve_station_system, icon)
_MEMORY: tuple[tuple[str, str, str], ...] = (
    ("REVE Free Memory", _FREE_MEMORY_KEY, "mdi:memory"),
    ("REVE Min Free Memory", "heap_min_free", "mdi:memory-arrow-down"),
    ("REVE Largest Free Block", "heap_largest_free_block", "mdi:view-grid-outline"),
)


_STARTED_NAME = "REVE Started"
# (name, key in the updater's reve_station_system, icon), REVE_PLUS 1.0.6.
_SESSION_VOLTAGE: tuple[tuple[str, str, str], ...] = (
    ("Session Min Voltage", "session_min_voltage", "mdi:flash-triangle-outline"),
    ("Session Max Voltage", "session_max_voltage", "mdi:flash-triangle"),
)
_SESSION_MAX_TEMP_NAME = "Session Max Box Temperature"
_LAST_SESSION_MAX_TEMP_NAME = "Last Session Max Box Temperature"
_MAX_TEMP_ICON = "mdi:thermometer-high"
# Every name these sensors take, for the translation check.
STATION_SENSOR_NAMES: tuple[str, ...] = (
    *(name for name, _key, _icon in _MEMORY),
    _STARTED_NAME,
    "Last Session Min Voltage",
    "Last Session Max Voltage",
    *(name for name, _key, _icon in _SESSION_VOLTAGE),
    _SESSION_MAX_TEMP_NAME,
    _LAST_SESSION_MAX_TEMP_NAME,
)


class _ReveStationSensor(EveusSensorBase):
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(self, updater, name: str, key: str, icon: str, device_number: int = 1) -> None:
        self.ENTITY_NAME = name
        self._key = key
        self._attr_icon = icon
        super().__init__(updater, device_number)

    def _reading(self) -> Any:
        return self._updater.reve_station_system.get(self._key)

    @property
    def available(self) -> bool:
        """Unavailable while the firmware does not report it, or a ``/main``
        poll left no fresh figure."""
        return super().available and self._reading() is not None


class ReveMemorySensor(_ReveStationSensor):
    _attr_device_class = SensorDeviceClass.DATA_SIZE
    _attr_native_unit_of_measurement = UnitOfInformation.KIBIBYTES
    _attr_suggested_display_precision = 0

    def _get_sensor_value(self) -> int | None:
        value = self._reading()
        return None if value is None else round(value / 1024)


class ReveFreeMemorySensor(ReveMemorySensor):
    _deadband = _FREE_MEMORY_DEADBAND


class ReveStartedSensor(_ReveStationSensor):
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, updater, device_number: int = 1) -> None:
        super().__init__(updater, _STARTED_NAME, "started_at", "mdi:restart", device_number)

    def _get_sensor_value(self) -> datetime | None:
        value = self._reading()
        return None if value is None else datetime.fromtimestamp(value, tz=timezone.utc)


class ReveSessionVoltageSensor(_ReveStationSensor):
    """Lowest or highest mains voltage of the running session, as the station
    measures it (REVE_PLUS 1.0.6; phase A, REVE is one-phase).

    A session reading, like Session Energy: enabled by default and not a
    diagnostic. Whole volts that move only when the session sets a new
    extreme, so a charge writes a handful of rows; no ``state_class``, the
    Last Session sensors keep each session's figures. Unknown while the
    station has no reading (0: no session yet); unavailable on firmware that
    does not report it or while ``/main`` serves the polls.
    """

    _attr_entity_category = None
    _attr_entity_registry_enabled_default = True
    _attr_device_class = SensorDeviceClass.VOLTAGE
    _attr_native_unit_of_measurement = UnitOfElectricPotential.VOLT
    _attr_suggested_display_precision = 0

    @property
    def available(self) -> bool:
        return super(_ReveStationSensor, self).available and self._key in self._updater.reve_station_system

    def _get_sensor_value(self) -> int | None:
        return self._reading()


class ReveSessionTemperatureSensor(_ReveStationSensor):
    """Highest box temperature of the running session, as the station measures
    it (REVE_PLUS 1.0.6; the station's "relay" sensor is Box Temperature's).

    A temperature, so a diagnostic like Box Temperature; enabled by default.
    Whole degrees that move only when the session sets a new high, no
    ``state_class``. Unknown until the station measures the session (0 °C is
    a real reading, so its voltages say when that is).
    """

    _attr_entity_registry_enabled_default = True
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_suggested_display_precision = 0

    def __init__(self, updater, device_number: int = 1) -> None:
        super().__init__(
            updater, _SESSION_MAX_TEMP_NAME, "session_max_box_temperature", _MAX_TEMP_ICON, device_number
        )

    @property
    def available(self) -> bool:
        return super(_ReveStationSensor, self).available and self._key in self._updater.reve_station_system

    def _get_sensor_value(self) -> int | None:
        return self._reading()


def create_reve_session_voltage_sensors(updater, device_number: int = 1) -> list[ReveSessionVoltageSensor]:
    return [
        ReveSessionVoltageSensor(updater, name, key, icon, device_number)
        for name, key, icon in _SESSION_VOLTAGE
    ]


def create_reve_session_sensors(updater, device_number: int = 1) -> list[_ReveStationSensor]:
    """The running session's extremes (REVE_PLUS 1.0.6)."""
    return [
        *create_reve_session_voltage_sensors(updater, device_number),
        ReveSessionTemperatureSensor(updater, device_number),
    ]


# Seconds to wait before each read of the station's session record. After a
# finish the station may not have stored the session yet; a read that finds
# only the one already shown is tried again.
_AFTER_FINISH_DELAYS: tuple[float, ...] = (10.0, 30.0, 60.0)
_AT_START_DELAYS: tuple[float, ...] = (0.0, 30.0, 60.0)
# A burst that ended on a failed read (the API was down) leaves the read owed:
# a later successful poll tries it again, at most this often, until answered.
_OWED_RETRY_SECONDS = 300.0


class _ReveLastSessionRecordSensor(_LastSessionSensorBase):
    """One figure of the last finished session, as the station recorded it.

    Read from the station when this entry starts, after each finish and when
    the car is unplugged, never polled: the record is written once a session
    ends, so the sensor changes once per session and keeps no long-term
    statistics. The station keeps it, so a session that ended while Home
    Assistant was down is still read.

    REVE closes the record at the unplug, not when the charge completes (live
    2026-11-08: Charge Complete 10:02:10, unplug 10:05:31, ``stopAt``
    10:05:26), hence the read at the unplug. The record is stamped by the
    station's clock, which may be minutes off Home Assistant's: a newest
    record other than the one shown is the session that just ended.
    """

    _attr_suggested_display_precision = 0
    _key = ""

    def __init__(self, updater, name: str, key: str, icon: str, device_number: int = 1) -> None:
        self.ENTITY_NAME = name
        self._key = key
        self._attr_icon = icon
        self._read_task: asyncio.Task[None] | None = None
        # ``(shown,)`` while a read is owed; retried from this monotonic time.
        self._owed: tuple[int | None] | None = None
        self._owed_after = 0.0
        self._last_read_failed = False
        # The station's stop time of the session this sensor shows.
        self._shown_stop_at: int | None = None
        # A failed poll or a fault since the last healthy poll: an unplug in that gap
        # fires no event, so the first healthy poll reads the record once.
        self._after_gap = False  # pragma: no mutate - False and None are equally falsy; only `if self._after_gap` reads it
        # The session clock of the last poll with a car plugged in.
        self._session_clock: int | None = None
        self._session_clock_at = 0.0  # pragma: no mutate - read only behind the clock, which is set with it
        super().__init__(updater, device_number)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._cancel_reads)
        self.async_on_remove(
            self.hass.bus.async_listen(EVENT_CAR_DISCONNECTED, self._handle_finished_event)
        )
        self._owed = None
        # A fault setup already found hides the plug from this first read too.
        self._after_gap = self._plug_hidden()
        self._replugged_unseen()  # Keeps the clock of the poll setup has made.
        self._start_reads(_AT_START_DELAYS, None)

    def _plug_hidden(self) -> bool:
        """A fault hides the plug like a failed poll does."""
        return not self._updater.last_update_success or self._updater.snapshot.known_state == DEVICE_STATE_ERROR

    async def _async_restore_state(self, state) -> None:
        await super()._async_restore_state(state)
        # Whatever the value (a session may have no voltage), its stop time
        # says which session is on display.
        try:
            self._shown_stop_at = int(
                datetime.fromisoformat(state.attributes["finished_at"]).timestamp()
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            self._shown_stop_at = None

    @callback
    def _handle_finished_event(self, event: Event) -> None:
        """A finish or an unplug: the station's next session record is due."""
        if event.data.get("device_number") != self._device_number:
            return
        self._owed = None
        self._start_reads(_AFTER_FINISH_DELAYS, self._shown_stop_at)

    @callback
    def _handle_coordinator_update(self) -> None:
        super()._handle_coordinator_update()
        if self._plug_hidden():
            self._after_gap = True
            return
        if self._replugged_unseen():
            self._after_gap = True
        if self._after_gap:
            self._after_gap = False
            if self._read_task is None or self._read_task.done():
                self._owed = None
                self._start_reads((0.0,), self._shown_stop_at)
                return
        self._retry_owed_read()

    def _replugged_unseen(self) -> bool:
        """The car left and came back between two readings: only the session clock,
        which starts over with each plug-in, tells."""
        if not self._updater.session_energy_measured:
            return False
        snapshot = self._updater.snapshot
        before, before_at = self._session_clock, self._session_clock_at
        self._session_clock = clock = snapshot.session_time_s if snapshot.plugged_in else None
        self._session_clock_at = now = time.monotonic()
        return clock is not None and before is not None and (
            clock < before or session_clock_fell_behind(clock, before, now - before_at)
        )

    def _retry_owed_read(self) -> None:
        """One more read after a successful poll, while one is owed."""
        if self._owed is None or not self._updater.last_update_success:
            return
        if self._read_task is not None and not self._read_task.done():
            return
        now = time.monotonic()
        if now < self._owed_after:
            return
        self._owed_after = now + _OWED_RETRY_SECONDS
        self._start_reads((0.0,), self._owed[0])

    @callback
    def _cancel_reads(self) -> None:
        if self._read_task is not None:
            self._read_task.cancel()
            self._read_task = None

    def _start_reads(self, delays: tuple[float, ...], shown: int | None) -> None:
        self._cancel_reads()
        # Background work: an optional historical read with retry sleeps must
        # not hold up Home Assistant's startup. Cancelled on removal/unload.
        self._read_task = self.hass.async_create_background_task(
            self._read_until_taken(delays, shown),
            name=f"eveus last session {self._key}",
        )

    async def _read_until_taken(self, delays: tuple[float, ...], shown: int | None) -> None:
        for delay in delays:
            if delay:
                await asyncio.sleep(delay)
            if await self.async_refresh_from_station(shown):
                self._owed = None
                return
        # The station answered with only the session shown: nothing more to
        # ask (the unplug asks again). A failed read is owed instead, until the
        # API answers again.
        if not self._last_read_failed:
            self._owed = None
            return
        if self._owed is None:
            self._owed_after = time.monotonic()
        self._owed = (shown,)

    async def async_refresh_from_station(self, shown: int | None = None) -> bool:
        """Take the newest session's figure from the station; True once it has
        answered for good. False, with the shown value kept, when the read
        failed or the station's newest session is still ``shown`` (the stop
        time of the session on display), or it has none: the session that just
        ended is not stored yet, worth another try. Without ``shown`` any
        answer, a station with no session too, is final."""
        session = await self._updater.async_read_last_session()
        self._last_read_failed = session is None
        if session is None:
            return False
        if session["stop_at"] is None:
            return shown is None
        if shown is not None and session["stop_at"] == shown:
            return False
        self._shown_stop_at = session["stop_at"]
        value = session[self._key]
        attrs = {"finished_at": datetime.fromtimestamp(session["stop_at"], tz=timezone.utc).isoformat()}
        if value != self._attr_native_value or attrs != self._attr_extra_state_attributes:
            self._attr_native_value = value
            self._attr_extra_state_attributes = attrs
            if self.hass is not None:
                self.async_write_ha_state()
        return True


class _ReveLastSessionVoltageSensor(_ReveLastSessionRecordSensor):
    """Lowest or highest mains voltage of the last finished session (phase A;
    REVE is one-phase)."""

    _max_value = float(MAX_VOLTAGE_V)
    _converter = ElectricPotentialConverter
    _attr_device_class = SensorDeviceClass.VOLTAGE
    _attr_native_unit_of_measurement = UnitOfElectricPotential.VOLT


class _ReveLastSessionTemperatureSensor(_ReveLastSessionRecordSensor):
    """Highest box temperature of the last finished session (the record's
    ``maxRelayTemp``); a diagnostic like Box Temperature."""

    _min_value = MIN_VALID_TEMPERATURE_C
    _max_value = MAX_VALID_TEMPERATURE_C
    _converter = TemperatureConverter
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS


def create_reve_last_session_sensors(updater, device_number: int = 1) -> list[_ReveLastSessionRecordSensor]:
    return [
        _ReveLastSessionVoltageSensor(
            updater, "Last Session Min Voltage", "min", "mdi:flash-triangle-outline", device_number
        ),
        _ReveLastSessionVoltageSensor(
            updater, "Last Session Max Voltage", "max", "mdi:flash-triangle", device_number
        ),
        _ReveLastSessionTemperatureSensor(
            updater, _LAST_SESSION_MAX_TEMP_NAME, "max_temp", _MAX_TEMP_ICON, device_number
        ),
    ]


def create_reve_station_sensors(updater, device_number: int = 1) -> list[_ReveStationSensor]:
    return [
        *(
            (ReveFreeMemorySensor if key == _FREE_MEMORY_KEY else ReveMemorySensor)(
                updater, name, key, icon, device_number
            )
            for name, key, icon in _MEMORY
        ),
        ReveStartedSensor(updater, device_number),
    ]
