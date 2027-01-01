"""Support for Eveus number entities with optimistic UI and safety."""
from __future__ import annotations

import asyncio
import logging
import math
import time
from datetime import datetime
from functools import partial
from typing import Any, Final

import dataclasses

from homeassistant.components.number import (
    NumberEntity,
    NumberMode,
    NumberDeviceClass,
    NumberEntityDescription,
    NumberExtraStoredData,
    RestoreNumber,
)
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.storage import Store
from homeassistant.const import (
    UnitOfElectricCurrent,
)

from . import EveusConfigEntry
from .const import (
    CONF_FIRMWARE_FAMILY,
    EVEUS_FIRMWARE_ONLY_ENTITIES,
    MODEL_MAX_CURRENT,
    MIN_CURRENT,
    ADAPTER_KEY,
    MIN_VOLTAGE_OPTIONS,
    CONF_MODEL,
    SOC_INPUT_LIMITS,
    UNUSABLE_RESTORED_STATES,
    DEFAULT_INITIAL_SOC,
    DEFAULT_TARGET_SOC,
    DEFAULT_BATTERY_CAPACITY,
    DEFAULT_SOC_CORRECTION,
    soc_update_signal,
    get_soc_mode,
    SOC_MODE_ADVANCED,
    CONF_INITIAL_SOC,
    CONF_TARGET_SOC,
    CONF_BATTERY_CAPACITY,
    CONF_SOC_CORRECTION,
    CONF_EXTERNAL_SOC_ENTITY,
    CONNECTED_STATES,
    MAX_ENERGY_KWH,
    MAX_SESSION_TIME_SECONDS,
    DEVICE_STATE_CHARGING,
    SESSION_ACTIVE_STATES,
)
from .common_base import (
    BaseEveusEntity,
    ControlEntityMixin,
    WriteOnChangeMixin,
    save_soc_inputs,
    saved_soc_inputs,
)
from .control_base import CommandBackedEntity
from .reve import FAMILY_REVE
from .session_start import SessionStart, counter_a, stored_start
from .soc_limit import (
    CLOCK_CHECK_GAP_S,
    running_clock_fell_behind,
    session_clock_fell_behind,
    stored_nonnegative_number,
)
from .utils import normalize_soc_input

_LOGGER = logging.getLogger(__name__)

# Outcome of a setpoint write that a newer value of the same entity replaced.
_REPLACED = object()


def _validate_finite_number(value, label: str) -> float:
    """Reject NaN/inf/bool from service-call input before clamping."""
    if isinstance(value, bool):
        raise HomeAssistantError(f"{label}: boolean value not accepted")  # pragma: no mutate - pure exception-message text, label VALUE unchanged
    try:
        raw = float(value)
    except (TypeError, ValueError) as err:
        raise HomeAssistantError(f"{label}: not a number") from err  # pragma: no mutate - pure exception-message text, label VALUE unchanged
    if not math.isfinite(raw):
        raise HomeAssistantError(f"{label}: NaN or infinity not accepted")  # pragma: no mutate - pure exception-message text, label VALUE unchanged
    return raw

_CHARGING_CURRENT_NAME = "Charging Current"


class EveusSetpointNumberDescription(NumberEntityDescription, frozen_or_thawed=True):
    """Declarative description for a charger-backed setpoint number."""

    command: str
    state_key: str
    # Independent scales: a device read is multiplied by ``device_to_ha`` to get
    # HA units; an HA value is multiplied by ``ha_to_device`` for the write. They
    # differ for the global energy limit (reads kWh 1:1, writes Wh-thousandths).
    device_to_ha: float = 1.0
    ha_to_device: float = 1.0
    # Scale for controls that take fractional writes on confirmed pre-R3.
    legacy_ha_to_device: float | None = None
    legacy_native_step: float | None = None
    legacy_native_max_value: float | None = None
    # Decimals to round the displayed value to (None = no rounding). The charger
    # reports float noise (e.g. ``energyLimit`` 56.00899); this trims the tail so
    # HA shows what the charger's own web UI shows.
    display_precision: int | None = None
    # Lower bound for ACCEPTING a device-reported/restored value, when it differs
    # from the writable minimum. The firmware accepts current setpoints below its
    # advertised minimum verbatim (delivery floors at the IEC 61851 6 A), so a
    # sub-minimum reading is a legitimate state, not corruption — same contract
    # as EveusCurrentNumber._READ_MIN. None = use native_min_value.
    read_min_value: float | None = None


CHARGING_CURRENT_DESCRIPTION = EveusSetpointNumberDescription(
    key="charging_current",
    name=_CHARGING_CURRENT_NAME,
    icon="mdi:current-ac",
    entity_category=EntityCategory.CONFIG,
    native_step=1.0,
    mode=NumberMode.SLIDER,
    native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
    device_class=NumberDeviceClass.CURRENT,
    command="currentSet",
    state_key="currentSet",
    # The write floor and the model maximum are applied per entity.
    read_min_value=0.0,
)

GLOBAL_LIMIT_NUMBERS: tuple[EveusSetpointNumberDescription, ...] = (
    EveusSetpointNumberDescription(
        key="limit_time",
        name="Limit Time",
        icon="mdi:timer-sand",
        entity_category=EntityCategory.CONFIG,
        command="timeLimit",
        state_key="timeLimit",
        device_to_ha=1 / 60,
        ha_to_device=60.0,
        legacy_native_step=1,
        legacy_native_max_value=5760,
        native_min_value=0,
        native_max_value=1440,
        native_step=5,
        native_unit_of_measurement="min",
        device_class=NumberDeviceClass.DURATION,
        mode=NumberMode.BOX,
        display_precision=0,
    ),
    EveusSetpointNumberDescription(
        key="limit_energy",
        name="Limit Energy",
        icon="mdi:lightning-bolt",
        entity_category=EntityCategory.CONFIG,
        command="energyLimit",
        state_key="energyLimit",
        device_to_ha=1.0,
        ha_to_device=1000.0,
        # The 1.x page posts kWh (js/scriptUA.js: slider / 10).
        legacy_ha_to_device=1.0,
        legacy_native_step=0.5,
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        native_unit_of_measurement="kWh",
        device_class=NumberDeviceClass.ENERGY,
        mode=NumberMode.BOX,
        display_precision=3,
    ),
    EveusSetpointNumberDescription(
        key="limit_cost",
        name="Limit Cost",
        icon="mdi:cash",
        entity_category=EntityCategory.CONFIG,
        command="moneyLimit",
        state_key="moneyLimit",
        legacy_ha_to_device=1.0,
        # Keep fractional edits available where the legacy form posts value / 10.
        legacy_native_step=0.1,
        native_min_value=0,
        native_max_value=10000,
        native_step=1,
        native_unit_of_measurement="UAH",
        mode=NumberMode.BOX,
    ),
)

# Float view of the shared firmware-supported Minimum voltage list (see
# const.MIN_VOLTAGE_OPTIONS). The undervoltage floor (minVoltage + 10) is only
# derived from one of these; a malformed or off-list minVoltage (e.g. -1000) must
# not be trusted to widen the writable threshold below the safe static floor.
_VALID_MIN_VOLTAGES = frozenset(float(v) for v in MIN_VOLTAGE_OPTIONS)

UNDERVOLTAGE_THRESHOLD_NUMBER = EveusSetpointNumberDescription(
    key="undervoltage_threshold",
    name="Undervoltage threshold",
    icon="mdi:flash-alert",
    entity_category=EntityCategory.CONFIG,
    command="aiVoltage",
    state_key="aiVoltage",
    native_min_value=210,
    native_max_value=220,
    native_step=1,
    native_unit_of_measurement="V",
    device_class=NumberDeviceClass.VOLTAGE,
    mode=NumberMode.SLIDER,
    # The charger legitimately reports an aiVoltage BELOW the current write floor
    # (minVoltage=200 with a stored aiVoltage=190 from an earlier config), so the
    # displayed value is not gated on the dynamic write minimum: accept any
    # non-negative voltage up to the max.
    read_min_value=0.0,
)


def _schedule_current(n: int) -> EveusSetpointNumberDescription:
    return EveusSetpointNumberDescription(
        key=f"schedule_{n}_current_limit",
        name=f"Schedule {n} Current limit",
        icon="mdi:current-ac",
        entity_category=EntityCategory.CONFIG,
        command=f"sh{n}CurrentValue",
        state_key=f"sh{n}CurrentValue",
        native_min_value=MIN_CURRENT,
        native_max_value=32,  # overridden per-model at setup
        # Probe-verified 2026-07-10: firmware stores and reports a sub-7 A
        # schedule setpoint verbatim (sh1CurrentValue=6), like currentSet.
        read_min_value=0.0,
        native_step=1,
        native_unit_of_measurement="A",
        device_class=NumberDeviceClass.CURRENT,
        mode=NumberMode.BOX,
    )


def _schedule_energy(n: int) -> EveusSetpointNumberDescription:
    return EveusSetpointNumberDescription(
        key=f"schedule_{n}_energy_limit",
        name=f"Schedule {n} Energy limit",
        icon="mdi:lightning-bolt",
        entity_category=EntityCategory.CONFIG,
        command=f"sh{n}EnergyValue",
        state_key=f"sh{n}EnergyValue",
        device_to_ha=1.0,
        ha_to_device=1.0,  # schedule energy is 1:1 — NOT ×1000
        legacy_ha_to_device=1.0,  # pragma: no mutate - built at import, so a mutant never activates; the legacy round-trip tests cover the value
        legacy_native_step=0.1,  # pragma: no mutate - descriptions are built at import; the fractional limit tests check the published step
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        native_unit_of_measurement="kWh",
        device_class=NumberDeviceClass.ENERGY,
        mode=NumberMode.BOX,
        display_precision=3,  # trim firmware float noise (e.g. 76.371002 -> 76.371)
    )


SCHEDULE_LIMIT_NUMBERS: tuple[EveusSetpointNumberDescription, ...] = (
    _schedule_current(1), _schedule_energy(1),
    _schedule_current(2), _schedule_energy(2),
)


class EveusNumberEntity(
    WriteOnChangeMixin,
    ControlEntityMixin,
    CommandBackedEntity[float],
    NumberEntity,
):
    """Base number entity with responsive UI and safety."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _control_entity_label = "Number"

    def __init__(
        self,
        updater,
        entity_description: NumberEntityDescription,
        device_number: int = 1,
    ) -> None:
        """Initialize the entity."""
        self.entity_description = entity_description
        self.ENTITY_NAME = entity_description.name
        super().__init__(updater, device_number)

        self._pending_value: float | None = None
        self._init_optimistic_control()
        self._init_write_on_change()

    def _set_pending(self, value: float | None) -> None:
        self._pending_value = value

    async def async_added_to_hass(self) -> None:
        """Restore the previous HA value, then prefer fresh coordinator data.

        ``RestoreEntity`` seeds the previous HA state, but the setup first-refresh
        has usually already populated a fresh ``/main`` value. Re-resolving here
        means a charger-backed number shows current device data immediately
        instead of the restored value until the next poll. (Switches/time/sensors
        already do this; charger-backed numbers used not to.)
        """
        await super().async_added_to_hass()
        self._keep_setup_reading(self._read_device_value())
        self._set_display_value(self._resolve_display_value())


class EveusSetpointNumber(EveusNumberEntity):
    """Charger-backed optimistic setpoint number, scaled per description."""

    def __init__(
        self,
        updater,
        description: EveusSetpointNumberDescription,
        device_number: int = 1,
        *,
        min_value: float | None = None,
        max_value: float | None = None,
    ) -> None:
        super().__init__(updater, description, device_number)
        self._command = description.command
        self._state_key_value = description.state_key
        self._device_to_ha = description.device_to_ha
        self._ha_to_device = description.ha_to_device
        self._legacy_ha_to_device = description.legacy_ha_to_device
        self._display_precision = description.display_precision
        self._attr_native_min_value = (
            description.native_min_value if min_value is None else min_value
        )
        self._attr_native_max_value = (
            description.native_max_value if max_value is None else max_value
        )
        self._read_min = (
            description.read_min_value
            if description.read_min_value is not None
            else self._attr_native_min_value
        )
        self._attr_native_step = description.native_step
        self._attr_native_value = self._resolve_value()

    @property
    def native_value(self) -> float | None:
        return self._attr_native_value

    @property
    def _legacy_firmware(self) -> bool:
        return getattr(self._updater, "is_legacy_firmware", False) is True  # pragma: no mutate - only test doubles lack the property; any default that is not True reads the same

    @property
    def native_step(self) -> float:
        step = self.entity_description.legacy_native_step
        if step is not None and self._legacy_firmware:
            return step
        return self._attr_native_step

    @property
    def native_max_value(self) -> float:
        return self._read_max()

    def _write_if_changed(self, value: float | None) -> bool:
        if self.entity_description.legacy_native_step is not None:
            return super()._write_if_changed((value, self.native_step, self.native_max_value))
        return super()._write_if_changed(value)

    @property
    def _state_key(self) -> str:
        return self._state_key_value

    def _read_device_value(self) -> float | None:
        """The charger's setpoint in HA units, or None when it cannot be read.

        Presence comes from the raw payload and the value from the shared
        parse: "the charger stopped sending this setpoint" and "it sent
        something unusable" are different answers to the optimistic-write
        lifecycle. The range check that remains is this ENTITY's, not a
        physical one — the writable/readable span of the control.
        """
        snapshot = self._updater.snapshot
        if not (self._updater.available and snapshot.has(self._state_key_value)):
            return None
        raw = snapshot.get(self._state_key_value)
        if raw is None:
            return None
        value = raw * self._device_to_ha
        if self._display_precision is not None:
            value = round(value, self._display_precision)
        if self._read_min <= value <= self._read_max():
            return float(value)
        return None

    def _read_max(self) -> float:
        maximum = self.entity_description.legacy_native_max_value
        if maximum is not None and self._legacy_firmware:
            return maximum
        return self._attr_native_max_value

    def _values_equal(self, optimistic: float, device: float) -> bool:
        # The slider step is a UI increment. A device read within that step
        # can still be the old setting. Allow only floating-point read noise.
        return math.isclose(optimistic, device, rel_tol=1e-7)

    def _resolve_display_value(self) -> float | None:
        return self._resolve_value()

    def _set_display_value(self, value: float | None) -> None:
        self._attr_native_value = value

    def _get_pending(self) -> float | None:
        return self._pending_value

    def _resolve_value(self) -> float | None:
        return self._resolve_held_value(self._read_device_value())

    def _normalize_write(self, value: float) -> float:
        """Hook: adjust a validated HA value before it is clamped and sent."""
        return value

    def _write_label(self, value: float | None = None) -> str:
        """Hook: how a write is named in the errors a user sees."""
        return self.ENTITY_NAME if value is None else f"{self.ENTITY_NAME} = {value}"

    def _pre_send_refresh(self) -> None:
        """Hook: refresh dynamic bounds just before clamping a queued write.

        No-op for static-bound numbers; overridden where the min/max can shift
        while a command waits for ``_command_lock``.
        """

    async def async_set_native_value(self, value: float) -> None:
        raw = self._normalize_write(_validate_finite_number(value, self.ENTITY_NAME))
        # Each write's token is settled once, by this call only: None when the
        # value was applied, the error when it failed, or _REPLACED when a newer
        # value of this entity took its place. A replaced call then reports the
        # result of the write that replaced it, so no call reports success for
        # a value that was never sent.
        token: asyncio.Future = asyncio.get_running_loop().create_future()
        self._latest_write = token
        try:
            async with self._command_lock:
                # Absolute settings can replace unsent settings of this entity;
                # reset buttons and stateful toggles never enter this path.
                if self._latest_write is token:
                    await self._send_latest_write(raw, token)
        except BaseException as err:
            token.set_result(err if self._latest_write is token else _REPLACED)
            raise
        outcome = None if self._latest_write is token else _REPLACED
        token.set_result(outcome)
        while outcome is _REPLACED:
            # Waited on outside the lock: the newer write needs it to send.
            outcome = await asyncio.shield(self._latest_write)
        if isinstance(outcome, HomeAssistantError):
            raise HomeAssistantError(str(outcome)) from outcome
        if outcome is not None:
            raise HomeAssistantError(
                f"Failed to set {self._write_label()}: replaced by a newer value "
                "that was not applied"
            ) from outcome

    def _write_scale(self) -> float:
        if self._legacy_ha_to_device is not None and self._legacy_firmware:
            return self._legacy_ha_to_device
        if self._command == "energyLimit":
            if getattr(self._updater, "wifi_firmware", None) == "R3.01.8":
                # This Wi-Fi build's web UI posts tenths of a kWh.
                return 10.0
        return self._ha_to_device

    def _encode_write(self, value: float, scale: float) -> int | float:
        scaled = value * scale
        if self._legacy_ha_to_device is not None and self._legacy_firmware:
            return int(scaled) if scaled.is_integer() else scaled
        return round(scaled)

    async def _send_latest_write(self, raw: float, token: asyncio.Future) -> None:
        # Clamp INSIDE the lock against a freshly refreshed bound: a write
        # queued behind another command must honour a dynamic min/max that
        # shifted while it waited, not the bound captured at enqueue time.
        self._pre_send_refresh()
        clamped = max(
            self._attr_native_min_value, min(self.native_max_value, raw)
        )
        # The command queue is shared: the value waits behind other entities'
        # commands, and a poll can meanwhile identify pre-R3 firmware (other
        # units) or lower the maximum (socket mode). Such a write is not sent.
        legacy = self._legacy_firmware
        scale = self._write_scale()
        encoded = self._encode_write(clamped, scale)
        shown = encoded / scale
        if self._display_precision is not None:
            shown = round(shown, self._display_precision)

        def still_valid() -> bool:
            return (
                self._legacy_firmware == legacy
                and self._write_scale() == scale
                and clamped <= self.native_max_value
            )

        await self._send_pinned_command(
            device_value=encoded,
            pending=shown,
            shown=shown,
            accepted=shown,
            rejected_message=f"Eveus charger did not accept {self._write_label(clamped)}",
            failure_prefix=f"Failed to set {self._write_label()}",
            preflight=lambda: self._latest_write is token,
            still_valid=still_valid,
            stale_message=(
                f"{self._write_label(clamped)} not sent: the charger's firmware "
                "or maximum changed while it waited. Try again."
            ),
        )

    async def _async_restore_state(self, state: State) -> None:
        try:
            if state and state.state not in UNUSABLE_RESTORED_STATES:
                restored = float(state.state)
                if self._read_min <= restored <= self._read_max():
                    self._last_device_value = restored
                    self._last_successful_read = time.monotonic()
                    self._attr_native_value = restored
        except (TypeError, ValueError) as err:
            _LOGGER.debug("Could not restore %s: %s", self.ENTITY_NAME, type(err).__name__)


class EveusSocketLimitedCurrentNumber(EveusSetpointNumber):
    """Current setpoint with a writable maximum that follows the socket mode."""

    @property
    def native_max_value(self) -> float:
        """Apply the socket limit to writes while preserving stored setpoints.

        Pre-R3 firmware also limits these controls to 16 A while its 16 A
        adapter is reported, as the charger's own page does.
        """
        if self._legacy_firmware and (
            self._updater.legacy_socket_limited
            or self._updater.snapshot.get_int(ADAPTER_KEY) == 16
        ):
            return min(self._attr_native_max_value, 16)
        return self._attr_native_max_value

    def _write_if_changed(self, value: float | None) -> bool:
        return super()._write_if_changed((value, self.native_max_value))


class EveusCurrentNumber(EveusSocketLimitedCurrentNumber):
    """Charging Current: a whole-amp setpoint bounded by the charger model.

    Reads accept any non-negative device-reported setpoint up to the model max;
    the firmware legitimately reports 1..6 A when configured directly on the
    charger. HA WRITES are still clamped to MIN_CURRENT (7 A).
    """

    def __init__(self, updater, model: str, device_number: int = 1) -> None:
        """Initialize the current control."""
        super().__init__(
            updater,
            CHARGING_CURRENT_DESCRIPTION,
            device_number,
            min_value=float(MIN_CURRENT),
            max_value=float(MODEL_MAX_CURRENT[model]),
        )

    def _normalize_write(self, value: float) -> float:
        return float(round(value))

    def _write_label(self, value: float | None = None) -> str:
        if value is None:
            return "charging current"
        return f"charging current = {int(value)}A"


class EveusUndervoltageThresholdNumber(EveusSetpointNumber):
    """Voltage-mode threshold whose lower bound tracks Minimum voltage.

    The 1.x web page uses a fixed 150–220 V range in 5 V steps. On later
    firmware the lower bound follows the live ``minVoltage`` + 10, with a
    static fallback when the charger does not report it.
    """

    _MIN_VOLTAGE_KEY = "minVoltage"
    _MIN_OFFSET = 10.0

    def __init__(self, updater, description, device_number: int = 1) -> None:
        super().__init__(updater, description, device_number)
        # Static floor used whenever the charger hasn't reported minVoltage yet.
        self._floor_min_value = self._attr_native_min_value
        self._refresh_min_bound()
        # Re-resolve now that read-acceptance is decoupled from the write floor.
        self._attr_native_value = self._resolve_value()

    def _refresh_min_bound(self) -> None:
        """Refresh the firmware-specific lower bound and step."""
        if getattr(self._updater, "is_legacy_firmware", False) is True:  # pragma: no mutate - only test doubles lack the property; any default that is not True reads the same
            self._attr_native_min_value = 150
            self._attr_native_step = 5
            return
        self._attr_native_step = self.entity_description.native_step
        dynamic: float | None = None
        if self._updater.available:
            raw = self._updater.snapshot.get(self._MIN_VOLTAGE_KEY)
            # Only trust a firmware-supported minVoltage. A malformed or off-list
            # value (negative, or outside the curated option set) must not derive
            # a writable floor below the safe static minimum.
            if raw is not None and raw in _VALID_MIN_VOLTAGES:
                dynamic = raw + self._MIN_OFFSET
        new_min = dynamic if dynamic is not None else self._floor_min_value
        # Never cross the upper bound — a nonsense minVoltage must not invert the
        # slider range.
        self._attr_native_min_value = min(new_min, self._attr_native_max_value)

    def _pre_send_refresh(self) -> None:
        """Re-derive the dynamic floor before a queued write is clamped/sent."""
        self._refresh_min_bound()

    def _handle_coordinator_update(self) -> None:
        previous_min = self._attr_native_min_value
        previous_step = self._attr_native_step
        self._refresh_min_bound()
        super()._handle_coordinator_update()
        # The base handler only writes HA state when value/availability/attributes
        # change. Publish changes to the slider range or step even when its
        # value stays the same.
        if (self._attr_native_min_value, self._attr_native_step) != (previous_min, previous_step):
            self.async_write_ha_state()


def _usable_soc_input(key: str, value: Any) -> bool:
    """Whether a stored SOC input is a number inside its range."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    low, high = SOC_INPUT_LIMITS[key]
    return low <= value <= high


class EveusSocConfigNumber(
    WriteOnChangeMixin,
    BaseEveusEntity,
    RestoreNumber,
    NumberEntity,
):
    """Local SOC-input number: holds a value, pushes it to the SOC calculator.

    Sends nothing to the charger. Persists across restarts via RestoreNumber.
    """

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.CONFIG
    _soc_key: str = ""

    def __init__(self, updater, soc_calculator, seed, device_number: int = 1) -> None:
        """Initialize the SOC-input number entity."""
        super().__init__(updater, device_number)
        self._soc_calculator = soc_calculator
        default = _SOC_DEFAULTS[self._soc_key]
        self._attr_native_value = normalize_soc_input(self._soc_key, seed, default)
        # Whether the value now held came back from storage in a usable form.
        self._value_restored = False
        self._init_write_on_change()

    @property
    def native_value(self) -> float | None:
        """Return cached value without side effects."""
        return self._attr_native_value

    @property
    def available(self) -> bool:
        """Config inputs are always available regardless of charger state."""
        return True

    async def async_added_to_hass(self) -> None:
        """Restore last value (falling back to the seed), then push it."""
        await super().async_added_to_hass()
        entry = self._updater.config_entry
        saved = saved_soc_inputs(entry).get(self._soc_key)
        if _usable_soc_input(self._soc_key, saved) and saved == entry.data.get(self._soc_key):
            # Written a second after each change. The restore data is written
            # every 15 minutes, so after a crash it can be the value before.
            # The two copies differ once an older version changed only one.
            self._attr_native_value = float(saved)
            self._value_restored = True
            self._push()
            return
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            # HA restores native_value without type coercion, so a corrupt
            # stored state must not raise during entity setup. bool is an int
            # subclass (float(False) == 0.0 with no exception raised), so it
            # must be rejected explicitly before it silently passes as a real
            # in-range value — enforced everywhere else this pattern is used.
            if isinstance(last.native_value, bool):
                restored = None
            else:
                try:
                    restored = float(last.native_value)
                except (TypeError, ValueError, OverflowError):
                    restored = None
            lo, hi = SOC_INPUT_LIMITS[self._soc_key]
            if restored is not None and lo <= restored <= hi:
                self._attr_native_value = restored
                self._value_restored = True
        self._push()

    def _saved_record(self) -> dict[str, Any]:
        """What the config entry keeps of this input."""
        return {self._soc_key: self._attr_native_value}

    def _push(self) -> None:
        """Push the current value into the calculator and notify SOC sensors."""
        self._soc_calculator.set_value(self._soc_key, self._attr_native_value)
        self._mirror_into_config_entry()
        if self.hass is not None:
            async_dispatcher_send(
                self.hass, soc_update_signal(self._updater.config_entry.entry_id)
            )

    def _mirror_into_config_entry(self) -> None:
        """Keep the entry's copy equal to the live value.

        Setup seeds the calculator from ``entry.data`` because a disabled SOC
        input is never added to Home Assistant at all, so its
        ``async_added_to_hass`` never runs and nothing would push a value
        (see ``async_setup_entry``). That seed is only as good as the entry:
        these values are edited on the entity, and the entry otherwise keeps
        whatever the config flow last wrote. Live 2026-09-21 the entry still
        held initial_soc 76 / target_soc 80 while the entities held 25 / 100,
        so every restart published SOC 95 % and "Target reached" until the
        entities landed -- and a SOC limit evaluated in that window would
        have stopped the charge.

        Written only on a real change, so a restart that restores the same
        value writes nothing. No update listener is registered for this entry
        (see ``_finish_setup``), so this cannot trigger a reload.
        """
        hass = self.hass
        if hass is None:
            return
        entry = self._updater.config_entry
        value = self._attr_native_value
        stored, saved = entry.data.get(self._soc_key), saved_soc_inputs(entry)
        # A damaged ``False`` compares equal to 0.0 but is not a stored value.
        if all(not isinstance(copy, bool) and copy == value for copy in (stored, saved.get(self._soc_key))):
            return
        save_soc_inputs(hass, entry, self._saved_record(), **{self._soc_key: value})

    def _apply_value(self, value: float) -> None:
        """Clamp, store, persist, and push a SOC-input value."""
        raw = _validate_finite_number(value, self.ENTITY_NAME)
        lo, hi = self.native_min_value, self.native_max_value
        clamped = max(lo, min(hi, raw))
        self._attr_native_value = clamped
        self._write_if_changed(clamped)
        self._push()

    async def async_set_native_value(self, value: float) -> None:
        """Clamp, store, persist, and push a new SOC-input value."""
        self._apply_value(value)


# What 22 kW deliver between two saves of the restore data (15 minutes).
_UNSAVED_ENERGY_MAX_KWH: Final = 5.5
# A session older than this at the first reading after a gap is rather a car that
# came back than a charger that restarted with it, unless it began right after the
# last reading: nobody swaps a car in that moment, but a power cut fits.
_JUST_RESTARTED_SECONDS: Final = 900
_BEGAN_AT_ONCE_SECONDS: Final = 180
# After a crash the last reading is the last one saved.
_SAVED_EVERY_SECONDS: Final = 900
# What 22 kW deliver between two polls: so much may go before a schedule holds
# the charge back.
_UNTOUCHED_KWH: Final = 0.4
# The session record kept in the config entry beside Initial SOC.
_SOC_CYCLE: Final = "initial_soc_cycle"
_SOC_CYCLE_KEYS: Final = (
    "seeded", "session_time", "session_time_at", "session_energy", "total_energy",
    "session_start", "noted_at", "untouched_soc", "untouched_kwh", "carried_soc",
    "seen_soc", "car_was_out",
)


@dataclasses.dataclass
class _InitialSocStoredData(NumberExtraStoredData):
    """Stored number state plus whether this plug-in cycle was already seeded.

    ``NumberExtraStoredData.from_dict`` reads its own five keys and ignores the
    extra one, so the restored native value is unaffected by carrying it.
    """

    # No default: extra_restore_state_data always passes it explicitly, so a
    # default would be unreachable code that no test could ever pin.
    seeded: bool
    # The charger's session clock last seen in this plug-in cycle (seconds).
    session_time: int | None
    session_time_at: float | None
    # The session energy last measured in this plug-in cycle (kWh), so a
    # charger restart across an HA restart can still carry the estimate.
    session_energy: float | None
    # The charger's lifetime energy meter at that same reading (kWh).
    total_energy: float | None
    # Counter A as this session began, and when it was last checked.
    session_start: float | None
    noted_at: float | None
    # What the car's sensor showed before anything was delivered (%).
    untouched_soc: float | None
    # What was already delivered then (kWh).
    untouched_kwh: float
    # What it showed when energy was carried over a restart of the charger.
    carried_soc: float | None
    # What it showed at the last reading of the session.
    seen_soc: float | None
    # No car was connected when the charger last told.
    car_was_out: bool


def _stored_session_clock(value: Any) -> int | None:
    """A session clock read back from storage, or None when unusable."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 <= value <= MAX_SESSION_TIME_SECONDS else None


def _stored_session_energy(value: Any) -> float | None:
    """A session energy read back from storage, or None when unusable."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if 0 <= value <= MAX_ENERGY_KWH else None


class EveusInitialSocNumber(EveusSocConfigNumber):
    """Initial state of charge (%), optionally seeded from an external sensor.

    When the entry names a car SOC sensor, its reading is copied here once per
    plug-in cycle, at the moment a charging session starts. Nothing downstream
    changes: every SOC figure is still computed by the integration from this
    value plus the charger's own session-energy meter. The external sensor only
    replaces the manual slider move a user would otherwise make before charging.
    """

    _soc_key = "initial_soc"
    ENTITY_NAME = "Initial SOC"
    _attr_icon = "mdi:battery-charging-40"
    _attr_native_unit_of_measurement = "%"
    _attr_native_min_value, _attr_native_max_value = SOC_INPUT_LIMITS["initial_soc"]
    _attr_native_step = 1
    _attr_mode = NumberMode.SLIDER

    def __init__(self, updater, soc_calculator, seed, device_number: int = 1) -> None:
        """Initialize the Initial SOC entity and its session tracking."""
        super().__init__(updater, soc_calculator, seed, device_number)
        self._session_seeded = False
        self._seed_warned = False  # pragma: no mutate - False and None are equally falsy here; the flag is only ever read for truthiness
        # The charger's session clock as last seen in this plug-in cycle. It
        # only runs on within a cycle and starts over with the next, so a lower
        # reading proves a plug-in nobody saw (the charger was switched off).
        self._cycle_session_time: int | None = None
        self._cycle_session_time_at: float | None = None
        # The same moment on a clock nobody corrects; None for a reading from
        # before a restart. And whether the car was charging then.
        self._clock_read_at: float | None = None
        self._clock_in_charge = False
        # The session energy last measured in this plug-in cycle, and whether
        # the clock started over since: a charger restart with the car still
        # plugged in zeroes the meter, and this is what it had counted.
        self._cycle_session_energy: float | None = None
        self._clock_restarted = False  # pragma: no mutate - False and None are equally falsy here; the flag is only ever read for truthiness
        # The lifetime meter at that reading: of two saved records it tells the
        # later one.
        self._cycle_total_energy: float | None = None
        # The session before a restart, and its energy already carried: what came
        # after that reading is still missing. The meters survive the restart.
        self._carried_from: tuple[SessionStart, float] | None = None
        self._session_start = SessionStart()
        # No car was connected when the charger last told.
        self._car_was_out = False
        # The config entry already knows the session that is running, as read
        # after the last reset of counter A.
        self._cycle_saved = False
        self._cycle_saved_reset: datetime | None = None
        # What the car's sensor showed when next to nothing was delivered yet, and
        # how much that was (kWh). Only the same value tells that the car has not
        # spoken since: its other details and a restart renew the timestamps.
        self._untouched_soc: float | None = None
        self._untouched_kwh = 0.0
        # What the car's sensor showed as the session was last read, and whether
        # the plug was out of sight since. Energy carried over that is newer than
        # a reading that has not changed; ``_carried_soc`` keeps such a reading.
        self._seen_soc: float | None = None
        self._plug_hidden = True
        self._carried_soc: float | None = None

    @property
    def extra_restore_state_data(self) -> _InitialSocStoredData:
        """Persist the seeded flag and session clock with the value."""
        base = super().extra_restore_state_data
        return _InitialSocStoredData(
            **dataclasses.asdict(base),
            seeded=self._session_seeded,
            session_time=self._cycle_session_time,
            session_time_at=self._cycle_session_time_at,
            session_energy=self._cycle_session_energy,
            total_energy=self._cycle_total_energy,
            session_start=self._session_start.counter,
            noted_at=self._session_start.noted_at,
            untouched_soc=self._untouched_soc,
            untouched_kwh=self._untouched_kwh,
            carried_soc=self._carried_soc,
            seen_soc=self._seen_soc,
            car_was_out=self._car_was_out,
        )

    def _saved_record(self) -> dict[str, Any]:
        """The value with the session it was set in: a restart reads both."""
        return {**super()._saved_record(), **self._cycle_record()}

    def _cycle_record(self) -> dict[str, Any]:
        cycle = self.extra_restore_state_data.as_dict()
        return {_SOC_CYCLE: {key: cycle[key] for key in _SOC_CYCLE_KEYS}}

    def _save_cycle_once(self) -> None:
        """Keep the first full reading of a session, for a crash soon after it.

        Later readings come with the restore data, every 15 minutes. The first
        one after a reset of counter A is kept too: the counter no longer tells
        the next session from this one, only a clock saved since then does.
        """
        known = getattr(self._updater, "meter_reset_at", None)
        reset = known("IEM1") if known else None
        if (
            (not self._cycle_saved or reset != self._cycle_saved_reset)
            and self._cycle_session_energy is not None
            and self._cycle_total_energy is not None
        ):
            self._cycle_saved, self._cycle_saved_reset = True, reset
            save_soc_inputs(self.hass, self._updater.config_entry, self._cycle_record())

    async def async_added_to_hass(self) -> None:
        """Restore the value, and whether this plug-in cycle already seeded it.

        A config entry is reloaded whenever options are saved, which happens
        routinely mid-charge. Without the flag the rebuilt entity would look
        unseeded, re-anchor from the car on its first poll and silently discard
        a value the user had corrected by hand. A cycle that never managed to
        seed still keeps retrying after a reload.
        """
        data = saved_soc_inputs(self._updater.config_entry).get(_SOC_CYCLE)
        await super().async_added_to_hass()
        stored = await self.async_get_last_extra_data()
        if stored is not None and (
            not isinstance(data, dict)
            or (
                stored.as_dict().get("native_value") == self._attr_native_value
                # Of two records of the same value the later one counts.
                and (_stored_session_energy(stored.as_dict().get("total_energy")) or 0)
                >= (_stored_session_energy(data.get("total_energy")) or 0)
            )
        ):
            data = stored.as_dict()
        # HA can load the entry while the charger is still off, before it can
        # identify the firmware. A checkpoint was already scoped at the write.
        if (make_store := self._soc_calculator.reset_checkpoint) is not None:
            store = make_store()
            checkpoint = await store.async_load()
            if isinstance(checkpoint, dict) and self._newer_reset_checkpoint(checkpoint, data):
                data = checkpoint
            self._soc_calculator.checkpoint_initial_soc = partial(self._checkpoint_before_reset, store)
        if isinstance(data, dict):
            # Only a real ``true`` next to a usable restored value counts: a
            # damaged record must not switch the car reading off for the cycle.
            self._session_seeded = data.get("seeded") is True and self._value_restored
            self._cycle_session_time = _stored_session_clock(data.get("session_time"))
            self._cycle_session_time_at = stored_nonnegative_number(data.get("session_time_at"))
            self._cycle_session_energy = _stored_session_energy(data.get("session_energy"))
            self._cycle_total_energy = _stored_session_energy(data.get("total_energy"))
            self._untouched_soc = stored_nonnegative_number(data.get("untouched_soc"))
            self._untouched_kwh = stored_nonnegative_number(data.get("untouched_kwh")) or 0.0
            self._carried_soc = stored_nonnegative_number(data.get("carried_soc"))
            self._seen_soc = stored_nonnegative_number(data.get("seen_soc"))
            self._car_was_out = data.get("car_was_out") is True
            self._session_start.restore(
                stored_start(data.get("session_start")),
                stored_nonnegative_number(data.get("noted_at")), self._cycle_session_energy,
            )
        # Setup polls before entities restore. Reconcile that snapshot too:
        # an observed unplug ends the restored cycle, and an active unseeded
        # cycle must use the car's SOC before limit enforcement starts.
        self._maybe_seed_from_external_soc()
        self._soc_calculator.settle_initial_soc = self._maybe_seed_from_external_soc
        self.async_on_remove(self._leave_calculator)
        if self._external_soc_entity_id():
            runtime_data = getattr(self._updater.config_entry, "runtime_data", None)
            if runtime_data is not None:
                self.async_on_remove(
                    runtime_data.soc_limit.listen_for_clock_gap(self._reseed_after_clock_gap)
                )

    def _leave_calculator(self) -> None:
        self._soc_calculator.settle_initial_soc = None
        self._soc_calculator.checkpoint_initial_soc = None

    def _newer_reset_checkpoint(self, checkpoint: dict, current: Any) -> bool:
        total = _stored_session_energy(checkpoint.get("total_energy"))
        noted = stored_nonnegative_number(checkpoint.get("noted_at"))
        previous = _stored_session_energy(current.get("total_energy")) if isinstance(current, dict) else None
        return (
            checkpoint.get("native_value") == self._attr_native_value
            and total is not None and (previous is None or total > previous)
            and noted is not None and 0 <= time.time() - noted <= _SAVED_EVERY_SECONDS
        )

    async def _checkpoint_before_reset(self, store: Store[dict[str, Any]]) -> None:
        """Keep a measured session anchor before Counter A can lose its history."""
        if (self._updater.is_legacy_firmware is True and self._cycle_session_energy is not None
                and self._session_start.counter is not None):
            await store.async_save(self.extra_restore_state_data.as_dict())

    def _reseed_after_clock_gap(self) -> None:
        """Read the car when the SOC controller detects a missed replug."""
        self._forget_seed()
        self._maybe_seed_from_external_soc()

    def _forget_seed(self) -> None:
        self._session_seeded = False
        self._seed_warned = False
        self._untouched_soc = None
        if not self._plug_hidden:
            self._carried_soc = None
        self._soc_calculator.last_seed = {}

    @callback
    def _handle_coordinator_update(self) -> None:
        super()._handle_coordinator_update()
        self._maybe_seed_from_external_soc()

    def _external_soc_entity_id(self) -> str | None:
        """Entity id of the configured car SOC sensor, if any."""
        entry = getattr(self._updater, "config_entry", None)
        return (getattr(entry, "data", None) or {}).get(CONF_EXTERNAL_SOC_ENTITY) or None

    async def async_set_native_value(self, value: float) -> None:
        """Keep an explicit correction even if the car has not answered yet."""
        value = _validate_finite_number(value, self.ENTITY_NAME)
        # Set before _apply_value publishes the value and its restore data.
        # While no car is connected the value is only the fallback: the car
        # sensor is still read when the next plug-in starts a session.
        # Error, and an unclear pilot on 1.x, hide the plug: what was seen before counts.
        hidden = self._updater.snapshot.plugged_in is None
        if not (self._car_unplugged() or hidden and self._car_was_out):
            self._session_seeded = True
        # The value is the user's from here on: a charger restart seen next must
        # not add energy counted before it. A poll of a session that is still
        # running notes its energy again, so a mid-session correction is
        # carried as usual.
        self._cycle_session_energy = None
        self._carried_from = None
        self._session_start.forget()
        self._apply_value(value)

    def _car_unplugged(self) -> bool:
        """Whether the charger reports no car connected (unknown is not that)."""
        return self._updater.snapshot.plugged_in is False

    def _maybe_seed_from_external_soc(self) -> None:
        """Copy the car's SOC into this entity while a session is running."""
        if not self._updater.last_update_success:
            # A failed refresh leaves the previous payload in place, so the
            # meter reading is stale while the car sensor is live; rebasing one
            # against the other would skew the anchor. Nothing is forgotten —
            # the next successful poll retries.
            self._plug_hidden = True
            return
        # known_state, like every other plug consumer: a code the map cannot
        # name says nothing about the plug, so it must not re-arm seeding.
        state = self._updater.snapshot.known_state
        if state is None:
            return
        self._plug_hidden = self._plug_hidden or self._updater.snapshot.plugged_in is None
        if self._car_unplugged():
            self._car_was_out, self._plug_hidden = True, False
            # Car unplugged: the next plug-in is a new session and seeds again.
            # Pause, manual stop, Charge Complete and a
            # recovered fault all leave that counter running, so re-anchoring
            # on any of them would subtract energy that is still on the meter.
            # Error is excluded because it hides the plug status rather than
            # reporting it, and must not re-arm seeding mid-session.
            self._forget_seed()
            # The next plug-in has no energy to carry or elapsed gap to check.
            self._cycle_session_energy = None
            self._carried_from = None
            self._session_start.forget()
            self._cycle_session_time_at = None
            return
        if not getattr(self._updater, "session_energy_measured", True):
            # REVE's /main fallback holds the last GraphQL session: rebasing a
            # live car reading against that older energy would bias the anchor
            # for the rest of the session. Seeding stays armed for the next
            # poll that measures it.
            return
        if state in CONNECTED_STATES:
            self._car_was_out = False
            if self._cycle_session_energy is None:
                self._cycle_saved = False
            self._note_session_clock(self._updater.snapshot.session_time_s)
            self._note_session_energy()
            self._note_early_reading(self._cycle_session_energy)
            self._save_cycle_once()
        if self._session_seeded or state not in SESSION_ACTIVE_STATES:
            return
        entity_id = self._external_soc_entity_id()
        if not entity_id or self.hass is None:
            return
        if self._carried_soc is not None and self._car_reading() == self._carried_soc:
            return  # The car has not spoken since; it is asked again every poll.
        anchor = self._external_soc_anchor(entity_id)
        if isinstance(anchor, str):
            # Nothing usable this poll. The attempt repeats on every poll for
            # the rest of the plug-in cycle, so a car that is still asleep at
            # the start of a scheduled charge is picked up as soon as it wakes,
            # and the value stays as the user last set it until then. The
            # complaint is logged once per cycle, not once per poll.
            if not self._seed_warned:
                self._seed_warned = True
                # Recorded once per cycle, like the log line below it, because
                # SOC Percent publishes this text as its `soc_anchor`
                # attribute: a reason that quotes the rebased percentage reads
                # differently on every poll of a running session, which is a
                # recorder row per poll for the rest of the cycle.
                self._soc_calculator.last_seed = {"seeded": False, "detail": anchor}
                _LOGGER.warning(
                    "Initial SOC not seeded from %s: %s. Keeping the value you "
                    "set last and retrying every poll until the reading becomes "
                    "usable; set it by hand if it looks wrong.",
                    entity_id,
                    anchor,
                )
            return
        self._session_seeded = True
        # The car's own reading already holds whatever a restart hid.
        self._carried_from = self._carried_soc = None
        if counter_a(self._updater) is None:
            # Still the start of the session before that restart.
            self._session_start.forget()
        self._apply_value(anchor)
        self._soc_calculator.last_seed = {
            "seeded": True,
            "detail": f"{anchor:.1f}% from {entity_id}",
        }
        _LOGGER.info("Initial SOC seeded from %s: %.1f%%", entity_id, anchor)

    def _note_session_clock(self, clock: int | None) -> None:
        """Re-arm seeding when the session clock started over.

        That happens at a plug-in this integration did not see (the charger
        was off over the unplug) and when a charger restart zeroed the session
        meter: either way the old anchor no longer matches the energy counted
        from now on. The SOC limit reads the same signal for a new session.
        """
        if clock is None:
            return
        last = self._cycle_session_time
        last_at = self._cycle_session_time_at
        is_reve = getattr(self._updater, "firmware_family", None) == FAMILY_REVE
        observed_at, read_at = time.time() if is_reve else None, time.monotonic()
        elapsed = None
        if observed_at is not None and last_at is not None:
            # The server's clock can be corrected in a charge: it counts only
            # over a restart, when there is no other.
            elapsed = observed_at - last_at if self._clock_read_at is None else read_at - self._clock_read_at
        in_charge = self._updater.snapshot.known_state == DEVICE_STATE_CHARGING
        steady, self._clock_in_charge = self._clock_in_charge and in_charge, in_charge
        if last is not None and clock < last:
            self._clock_restarted = True
            self._forget_seed()
        elif (
            elapsed is not None
            and (
                session_clock_fell_behind(clock, last, elapsed)
                # Another car within seconds, and a missed reply: its clock is
                # already past the last one. Between two readings of a charge
                # so close together the clock has no reason to stand still.
                or steady and elapsed <= CLOCK_CHECK_GAP_S
                and running_clock_fell_behind(clock, last, elapsed)
            )
            and not self._session_start.continues(
                counter_a(self._updater), self._updater.snapshot.session_energy_kwh
            )
        ):
            self._forget_seed()
        self._cycle_session_time = clock
        self._cycle_session_time_at, self._clock_read_at = observed_at, read_at

    def _note_session_energy(self) -> None:
        """Carry the SOC estimate over a charger restart, then note the meter.

        A charger that restarts with the car still plugged in starts a new
        session at 0 kWh while the battery keeps what it took. Left alone, SOC
        falls back to Initial SOC and the SOC limit lets the car charge past its
        target. A restart is a session clock that started over AND a meter that
        fell: the old session's energy then moves into Initial SOC, exactly as
        a user would have moved it. Only measured readings count (REVE's /main
        fallback holds the old figure), and a value the user set since the last
        reading is kept, because it may describe a car that came back after the
        charger was switched off. A car sensor, when configured, still replaces
        the carried value once the new session charges.
        """
        energy = self._updater.snapshot.session_energy_kwh
        if energy is None:
            return
        counter = counter_a(self._updater)
        before = self._cycle_session_energy
        # Noted first: a carried value is saved together with this reading.
        self._cycle_session_energy = energy
        self._cycle_total_energy = self._updater.snapshot.get("totalEnergy")
        if self._clock_restarted and (before is None or energy < before):
            # The clock has shown the new session: counter A, back a few polls
            # after a boot, must not announce it a second time.
            last, self._session_start = self._session_start, SessionStart()
            # Saved with the carried value, or a crash would carry it again.
            self._session_start.note(counter, energy)
            if before is not None:
                missed = 0.0
                if counter is None:
                    self._carried_from = (last, before)
                else:
                    missed = (last.delivered(counter, energy) or 0.0) - before
                self._carry_over_restart(
                    before + (missed if 0 < missed <= _UNSAVED_ENERGY_MAX_KWH else 0.0)
                )
        else:
            self._find_unseen_session(before, energy, counter)
        self._clock_restarted = False  # pragma: no mutate - False and None are equally falsy here; the flag is only ever read for truthiness
        if self._carried_from is not None and counter is not None:
            last, carried = self._carried_from
            self._carry_unsaved((last.delivered(counter, energy) or 0.0) - carried)
        self._session_start.note(counter, energy)
        self._seen_soc = self._car_reading()
        self._plug_hidden = self._updater.snapshot.plugged_in is None

    def _tell_soc_limit(self) -> None:
        """A stop it remembers belongs to the session before this one."""
        runtime_data = getattr(self._updater.config_entry, "runtime_data", None)
        if runtime_data is not None:
            runtime_data.soc_limit.note_new_session()

    def _find_unseen_session(
        self, before: float | None, energy: float, counter: float | None
    ) -> None:
        """Notice a new session that the clock or the session meter cannot show."""
        latest = _BEGAN_AT_ONCE_SECONDS + (
            _SAVED_EVERY_SECONDS if self._session_start.restored else 0
        )
        moved = self._session_start.moved(counter, energy, self._updater.snapshot.session_time_s)
        if moved is None:
            if self._session_start.restored and self._car_reading() != self._seen_soc:
                # Home Assistant and the charger have both just started, and the
                # meters are not back yet. The car can be read now; without it
                # the energy is carried once they are.
                self._forget_seed()
            return
        if not moved:
            return
        self._forget_seed()
        self._tell_soc_limit()
        clock = self._updater.snapshot.session_time_s
        if before is None or clock is None or moved - before > _UNSAVED_ENERGY_MAX_KWH:
            return
        pause = self._session_start.began_after(clock)
        # Saved with the carried value, or a crash would carry it again.
        self._session_start.note(counter, energy)
        reading = self._car_reading()
        if clock <= _JUST_RESTARTED_SECONDS or (
            pause is not None and pause <= latest
        ) or (
            # The same car, asleep since: its old level is not today's.
            reading is not None and reading == self._seen_soc
        ):
            self._carry_over_restart(moved)

    def _carry_unsaved(self, energy: float) -> None:
        """Carry what the charger delivered after the last noted reading too.

        Home Assistant saves its restore data every 15 minutes, so a crash
        together with the charger's restart loses the energy since. The first
        polls after a boot can come without counter A, hence a step of its own.
        More than one save interval can hold is not this charge.
        """
        self._carried_from = None
        if 0 < energy <= _UNSAVED_ENERGY_MAX_KWH:
            self._carry_over_restart(energy)

    def _carry_over_restart(self, energy: float) -> None:
        """Add ``energy`` (grid kWh) to Initial SOC through the SOC correction."""
        calc = self._soc_calculator
        capacity, correction, initial = calc.battery_capacity, calc.soc_correction, self.native_value
        if not capacity or initial is None or not 0 <= correction < 100:
            return
        carried = round(initial + energy * (1 - correction / 100) / capacity * 100, 1)
        if self._car_reading() == self._seen_soc:
            # The car has not spoken since. Between two polls in a row, too: that
            # is a blink of the power or the same car plugged in again.
            self._carried_soc = self._seen_soc
        self._apply_value(carried)
        calc.last_seed = {
            "seeded": False,
            "detail": f"carried over a charger restart: {initial:g}% + {energy:g} kWh",
        }
        _LOGGER.info(
            "Charger restarted with the car plugged in: Initial SOC %.1f%% -> %.1f%% "
            "(%.2f kWh counted before the restart)",
            initial, self.native_value, energy,
        )

    def _external_soc_anchor(self, entity_id: str) -> float | str:
        """Car SOC rebased to the start of this session, or why it is unusable.

        The reading is taken whenever the session start is observed, which is
        not always the instant it began — a restored session or a resume after
        a pause already has energy on the meter. Subtracting what the battery
        has taken since gives the value this entity is defined to hold, so a
        late reading anchors exactly like an immediate one.
        """
        external = self._read_external_soc(entity_id)
        if isinstance(external, str):
            return external
        snapshot = self._updater.snapshot
        if not snapshot.has("sessionEnergy"):
            # This runs only once a session is already active, where an absent
            # field is anomalous telemetry rather than "nothing delivered yet" —
            # the same rule the SOC sensors follow. Reading it as zero would
            # copy the car's SOC in un-rebased and overstate every SOC figure
            # for the rest of the session.
            return "the charger did not report session energy"  # pragma: no mutate - human-facing diagnostic prose; tests pin the substantive parts (the entity id, the value, the failing field), not the wording
        delivered = snapshot.session_energy_kwh
        if delivered is None:
            return f"the charger reported an unusable session energy ({snapshot.raw['sessionEnergy']!r})"
        reading = external
        if external == self._untouched_soc:
            # The car last spoke before the charge began: the charger was out of
            # reach for the start of a scheduled charge while the car slept.
            delivered = self._untouched_kwh
        if delivered:
            capacity = self._soc_calculator.battery_capacity
            correction = self._soc_calculator.soc_correction
            if not capacity:
                return "the battery capacity helper is not set"  # pragma: no mutate - human-facing diagnostic prose; tests pin the substantive parts (the entity id, the value, the failing field), not the wording
            if not 0 <= correction < 100:
                return f"the SOC correction helper is out of range ({correction})"
            external -= delivered * (1 - correction / 100) / capacity * 100
        # A negative anchor means the rebase produced nonsense (a stale or wrong
        # car reading). Clamping it to 0 would publish a plausible-looking wrong
        # anchor; refusing leaves the user's own value in the slider. Only the
        # lower bound is checked: the reading is already capped at 100% and the
        # rebase only subtracts, so an anchor above 100 cannot occur -- and
        # re-checking it here would mask the cap's own upper bound from tests.
        if external < 0:
            if self._untouched_soc is None:
                # The start of this charge was missed, and more was delivered since
                # than the car shows: it last spoke before the charge.
                return reading
            return f"the rebased anchor {external:.1f}% is below 0%"
        return external

    def _note_early_reading(self, energy: float | None) -> None:
        """Remember what had been delivered when the car's reading was first seen."""
        if energy is None or energy > _UNTOUCHED_KWH:
            return
        reading = self._car_reading()
        if reading != self._untouched_soc:
            if not energy:
                self._cycle_saved = False  # Worth keeping through a crash.
        elif energy and energy != self._untouched_kwh and reading is not None:
            return  # Not a new one, though the charge has gone on since.
        self._untouched_soc, self._untouched_kwh = reading, energy

    def _car_reading(self) -> float | None:
        """What the car's sensor shows now, if there is a usable one."""
        entity_id = self._external_soc_entity_id()
        reading = self._read_external_soc(entity_id) if entity_id and self.hass else None
        return reading if isinstance(reading, float) else None

    def _read_external_soc(self, entity_id: str) -> float | str:
        """Current car SOC as a plausible percentage, or why it is unusable."""
        state = self.hass.states.get(entity_id)
        if state is None:
            return "the sensor does not exist"  # pragma: no mutate - human-facing diagnostic prose; tests pin the substantive parts (the entity id, the value, the failing field), not the wording
        try:
            value = float(state.state)
        except (TypeError, ValueError):
            # Covers "unknown", "unavailable", an empty state and any sensor
            # that does not report a bare number.
            return f"the sensor reads {state.state!r}"
        # Rejects NaN and both infinities along with out-of-range readings.
        if not 0 <= value <= 100:
            return f"the sensor reads {value}, outside 0-100%"
        return value


class EveusTargetSocNumber(EveusSocConfigNumber):
    """Target state of charge (%)."""

    _soc_key = "target_soc"
    ENTITY_NAME = "Target SOC"
    _attr_icon = "mdi:battery-charging-high"
    _attr_native_unit_of_measurement = "%"
    _attr_native_min_value, _attr_native_max_value = SOC_INPUT_LIMITS["target_soc"]
    _attr_native_step = 5
    _attr_mode = NumberMode.SLIDER


class EveusBatteryCapacityNumber(EveusSocConfigNumber):
    """Battery capacity (kWh)."""

    _soc_key = "battery_capacity"
    ENTITY_NAME = "Battery Capacity"
    _attr_icon = "mdi:car-battery"
    _attr_native_unit_of_measurement = "kWh"
    _attr_native_min_value, _attr_native_max_value = SOC_INPUT_LIMITS["battery_capacity"]
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX


class EveusSocCorrectionNumber(EveusSocConfigNumber):
    """SOC charging-loss correction (%)."""

    _soc_key = "soc_correction"
    ENTITY_NAME = "SOC Correction"
    _attr_icon = "mdi:chart-bell-curve"
    _attr_native_unit_of_measurement = "%"
    _attr_native_min_value, _attr_native_max_value = SOC_INPUT_LIMITS["soc_correction"]
    _attr_native_step = 0.5
    _attr_mode = NumberMode.BOX


_SOC_NUMBER_CLASSES = (
    EveusInitialSocNumber,
    EveusTargetSocNumber,
    EveusBatteryCapacityNumber,
    EveusSocCorrectionNumber,
)

_SOC_DEFAULTS = {
    "initial_soc": DEFAULT_INITIAL_SOC,
    "target_soc": DEFAULT_TARGET_SOC,
    "battery_capacity": DEFAULT_BATTERY_CAPACITY,
    "soc_correction": DEFAULT_SOC_CORRECTION,
}


def build_soc_numbers(
    updater, soc_calculator, seeds: dict, device_number: int = 1
) -> list:
    """Build the four SOC config-number entities seeded from `seeds`/defaults."""
    out = []
    for cls in _SOC_NUMBER_CLASSES:
        key = cls._soc_key
        seed = seeds.get(key, _SOC_DEFAULTS[key])
        out.append(cls(updater, soc_calculator, seed, device_number))
    return out


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: EveusConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Eveus number entities."""
    runtime_data = entry.runtime_data
    updater = runtime_data.updater
    device_number = runtime_data.device_number

    model = entry.data.get(CONF_MODEL)
    entities = [
        EveusUndervoltageThresholdNumber(
            updater, UNDERVOLTAGE_THRESHOLD_NUMBER, device_number
        )
    ]
    if model:
        entities.append(EveusCurrentNumber(updater, model, device_number))
        reve = entry.data.get(CONF_FIRMWARE_FAMILY) == FAMILY_REVE
        # REVE cannot switch on a limit of 0 (it has no value to apply), so its
        # numbers start at one step; a station that reports none still reads 0.
        entities += [
            EveusSetpointNumber(
                updater,
                dataclasses.replace(desc, native_min_value=desc.native_step, read_min_value=0.0)
                if reve
                else desc,
                device_number,
            )
            for desc in GLOBAL_LIMIT_NUMBERS
        ]
        model_max = float(MODEL_MAX_CURRENT[model])
        skipped = (
            {key for platform, key in EVEUS_FIRMWARE_ONLY_ENTITIES if platform == "number"}
            if reve
            else set()
        )
        for desc in SCHEDULE_LIMIT_NUMBERS:
            if desc.key in skipped:
                continue
            if desc.native_unit_of_measurement == "A":
                entities.append(
                    EveusSocketLimitedCurrentNumber(
                        updater, desc, device_number, max_value=model_max
                    )
                )
            else:
                entities.append(EveusSetpointNumber(updater, desc, device_number))
    else:
        _LOGGER.debug("No model specified in config")

    if get_soc_mode(entry) == SOC_MODE_ADVANCED:
        seeds = {
            "initial_soc": entry.data.get(CONF_INITIAL_SOC),
            "target_soc": entry.data.get(CONF_TARGET_SOC),
            "battery_capacity": entry.data.get(CONF_BATTERY_CAPACITY),
            "soc_correction": entry.data.get(CONF_SOC_CORRECTION),
        }
        seeds = {k: v for k, v in seeds.items() if v is not None}
        entities += build_soc_numbers(
            updater, runtime_data.soc_calculator, seeds, device_number
        )

    if entities:
        async_add_entities(entities)
