"""Sensors that keep the summary of the most recent finished charging session.

Values are captured from the coordinator's charging-finished bus event. The
firmware keeps its session counters until the NEXT session starts (reset happens
at session start, not at charge end), but that still means the numbers are gone
the moment a new session begins — capturing them at the finished event keeps
them permanently. RestoreEntity keeps them across HA restarts.
"""
from __future__ import annotations

import math
from typing import Any, Optional

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT
from homeassistant.core import Event, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import (
    BaseUnitConverter,
    DurationConverter,
    EnergyConverter,
)

from .common_base import EveusSensorBase
from .const import (
    EVENT_CHARGING_FINISHED,
    FINISHED_REASONS,
    MAX_COST_VALUE,
    MAX_ENERGY_KWH,
    MAX_SESSION_TIME_SECONDS,
)
from .charge_reason import SUBSTATE_FINISH_REASONS
from .sensor_definitions import ICON_CURRENCY_UAH, UNIT_UAH
from homeassistant.const import UnitOfEnergy, UnitOfTime

# Every reason the coordinator can fire, derived from the same mapping it uses
# plus its own default, so the two can never drift apart.
_KNOWN_FINISH_REASONS: frozenset[str] = (
    frozenset(FINISHED_REASONS.values())
    | frozenset(SUBSTATE_FINISH_REASONS.values())
    | {"stopped"}
)



class _LastSessionSensorBase(EveusSensorBase):
    """Event-driven sensor; ignores coordinator data for its value."""

    _event_field: str = ""
    # Same sanity ceiling as the live sensors reading this field: a captured or
    # restored value outside [0, _max_value] is corrupt and must not latch into
    # this sensor's persistent state.
    _max_value: float = 0.0
    # Lower bound of the same check; below zero only for a temperature.
    _min_value: float = 0.0
    # Converts a restored state from the unit it was shown in; None when the
    # unit cannot be changed (cost).
    _converter: type[BaseUnitConverter] | None = None

    def __init__(self, updater, device_number: int = 1) -> None:
        super().__init__(updater, device_number)
        self._attr_extra_state_attributes = {}

    @property
    def available(self) -> bool:
        """Historical data — meaningful even while the charger is offline."""
        return True

    @property
    def native_value(self) -> Any:
        return self._attr_native_value

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self._attr_extra_state_attributes

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_CHARGING_FINISHED, self._handle_finished_event
            )
        )

    async def _async_restore_state(self, state) -> None:
        await super()._async_restore_state(state)
        try:
            restored = self._native_from_shown(
                float(state.state), state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
            )
        except (TypeError, ValueError, HomeAssistantError):
            return
        # float("inf")/"nan" parse without raising; bound like the event path so
        # a corrupt stored state can't resurrect an out-of-domain value.
        if not math.isfinite(restored) or not self._min_value <= restored <= self._max_value:
            return
        self._attr_native_value = restored
        for attr in ("reason", "finished_at"):
            if attr in state.attributes:
                self._attr_extra_state_attributes[attr] = state.attributes[attr]

    def _native_from_shown(self, value: float, unit: Any) -> float:
        """The saved state in this sensor's own unit.

        Home Assistant saves the state in the unit it is shown in, which the
        user can change in the entity's settings (the README suggests hours
        for the duration). A unit it cannot convert raises.
        """
        native = self._attr_native_unit_of_measurement
        if self._converter is None or unit is None or unit == native:
            return value
        # Rounded like the finished event, so conversion dust is not published.
        return round(self._converter.convert(value, unit, native), 2)

    @callback
    def _handle_finished_event(self, event: Event) -> None:
        if event.data.get("device_number") != self._device_number:
            return
        # State and attributes always describe the same session: an unusable
        # value goes unknown, but the reason and finish time are this event's.
        self._attr_native_value = self._value_from_event(event.data)
        self._attr_extra_state_attributes = {
            "reason": self._reason_from_event(event.data),
            "finished_at": dt_util.now().isoformat(),
        }
        if self.hass is not None:
            self.async_write_ha_state()

    @staticmethod
    def _reason_from_event(data: dict[str, Any]) -> Optional[str]:
        """The finish reason, or None when it is not one the coordinator fires.

        Same reasoning as ``_value_from_event``: the bus event is public, so an
        arbitrary (or arbitrarily large) value must not reach a persisted
        entity attribute.
        """
        reason = data.get("reason")
        # isinstance first: an unhashable value (dict/list) would raise on the
        # set membership test.
        if not isinstance(reason, str) or reason not in _KNOWN_FINISH_REASONS:
            return None
        return reason

    def _value_from_event(self, data: dict[str, Any]) -> Optional[float]:
        # The coordinator already bounds what it fires, but the bus event is
        # public — anything can fire it — so the domain check is repeated here.
        value = data.get(self._event_field)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        # Compare before any float coercion: math.isfinite() raises OverflowError
        # on a bignum an automation can put on the bus. The bound is a finite int,
        # so this check also rejects inf (fails the upper bound) and nan (fails
        # every comparison) -- an explicit isfinite() here would be unreachable.
        if not 0 <= value <= self._max_value:
            return None
        return value


class LastSessionEnergySensor(_LastSessionSensorBase):
    ENTITY_NAME = "Last Session Energy"
    _event_field = "session_energy_kwh"
    _max_value = MAX_ENERGY_KWH
    _converter = EnergyConverter
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:battery-charging-100"


class LastSessionCostSensor(_LastSessionSensorBase):
    ENTITY_NAME = "Last Session Cost"
    _event_field = "session_cost"
    _max_value = MAX_COST_VALUE
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = UNIT_UAH
    _attr_suggested_display_precision = 2
    _attr_icon = ICON_CURRENCY_UAH


class LastSessionDurationSensor(_LastSessionSensorBase):
    ENTITY_NAME = "Last Session Duration"
    _event_field = "session_duration_s"
    _max_value = MAX_SESSION_TIME_SECONDS
    _converter = DurationConverter
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_suggested_display_precision = 0
    _attr_icon = "mdi:timer-outline"


def create_last_session_sensors(
    updater, device_number: int
) -> list[_LastSessionSensorBase]:
    """Build the Last Session sensor set."""
    return [
        LastSessionEnergySensor(updater, device_number),
        LastSessionCostSensor(updater, device_number),
        LastSessionDurationSensor(updater, device_number),
    ]
