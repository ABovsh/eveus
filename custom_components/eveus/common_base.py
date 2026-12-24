"""Base entity classes for Eveus integration."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any, Callable, Generic, TypeVar

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import State, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from .const import (
    AVAILABILITY_GRACE_PERIOD,
    CONF_SOC_SAVED,
    CONTROL_GRACE_PERIOD,
    ERROR_LOG_RATE_LIMIT,
    OPTIMISTIC_CONTROL_TTL,
)
from .utils import RateLog, apply_deadband, get_device_info, get_device_suffix

if TYPE_CHECKING:
    from .common_network import EveusUpdater

_LOGGER = logging.getLogger(__name__)
T = TypeVar("T")


_METADATA_FALLBACKS = {"model": "Eveus EV Charger", "manufacturer": "Eveus"}


def _preserve_finalized_metadata(old: dict, new: dict) -> dict:
    """Keep real device metadata when a partial payload degrades to fallbacks.

    A successful /main that omits optional fields (model, manufacturer,
    serial) would otherwise count as "metadata drift" and overwrite the real
    values already finalized in the device registry with generic strings.
    """
    merged = dict(new)
    for key, fallback in _METADATA_FALLBACKS.items():
        if merged.get(key) == fallback and old.get(key) not in (None, fallback):
            merged[key] = old[key]
    if "serial_number" not in merged and old.get("serial_number"):
        merged["serial_number"] = old["serial_number"]
    return merged


def saved_soc_inputs(entry: Any) -> dict[str, Any]:
    """The local SOC settings the config entry keeps, saved on every change."""
    saved = (getattr(entry, "data", None) or {}).get(CONF_SOC_SAVED)
    return dict(saved) if isinstance(saved, dict) else {}


def save_soc_inputs(hass: Any, entry: Any, record: dict[str, Any], **data: Any) -> None:
    """Keep ``record`` in the config entry, which is on disk a second later.

    Home Assistant writes restore data every 15 minutes: after a crash a
    setting changed since would be back at its old value.
    """
    # getattr-guarded: a real HomeAssistant always has this, but the hass
    # doubles these entities are built with in tests do not all carry it.
    config_entries = getattr(hass, "config_entries", None)
    if config_entries is None:
        return
    config_entries.async_update_entry(
        entry, data={**entry.data, **data, CONF_SOC_SAVED: {**saved_soc_inputs(entry), **record}}
    )


class BaseEveusEntity(CoordinatorEntity["EveusUpdater"], RestoreEntity):
    """Base implementation for Eveus entities with state persistence."""

    ENTITY_NAME: str | None = None
    _attr_has_entity_name = True
    _attr_should_poll = False
    # How long this entity stays visible through an outage. The clock itself
    # belongs to the coordinator; see `EveusUpdater.visible_within`.
    _grace_period: int = AVAILABILITY_GRACE_PERIOD
    # Controls drop a pending optimistic value when they go unavailable.
    _clear_optimistic_on_unavailable = False
    _availability_label = "Entity"
    # The payload fields this entity's value comes from. When the charger's
    # firmware provides none of them at all (see `EveusSnapshot.unsupported`),
    # the entity is unavailable instead of blank. Empty = not charger-backed,
    # or derived from many fields.
    _firmware_source_keys: tuple[str, ...] = ()

    def __init__(self, updater: "EveusUpdater", device_number: int = 1) -> None:
        """Initialize the entity."""
        super().__init__(updater)
        self._updater = updater
        self._device_number = device_number

        self._state_restored = False
        self._availability_log = RateLog()
        self._last_known_available = True

        if self.ENTITY_NAME is None:
            raise NotImplementedError("ENTITY_NAME must be defined in child class")

        device_suffix = get_device_suffix(device_number)
        entity_key = slugify(self.ENTITY_NAME)
        self._attr_unique_id = f"eveus{device_suffix}_{entity_key}"
        # Localized display name comes from translations[entity.<platform>.<key>.name].
        # Do not set _attr_name here: Home Assistant gives _attr_name precedence
        # over translation_key and would otherwise keep every entity name English.
        self._attr_translation_key = entity_key
        self._attr_device_info = self._build_device_info()
        self._device_info_finalized = self._device_info_has_firmware()

    @property
    def available(self) -> bool:
        """Visible while the coordinator's outage is inside this grace period."""
        return (
            self._updater.visible_within(self._grace_period)
            and self._firmware_provides_source
        )

    def _source_keys(self) -> tuple[str, ...]:
        """The payload fields this entity reads; see `_firmware_source_keys`."""
        return self._firmware_source_keys

    @property
    def _firmware_provides_source(self) -> bool:
        """False only when the firmware supports none of this entity's fields.

        Every firmware that reports its full ``/main`` marks nothing
        unsupported, so for it this is always True and availability is exactly
        the grace-period rule above.
        """
        keys = self._source_keys()
        if not keys:
            return True
        snapshot = getattr(self._updater, "snapshot", None)
        if snapshot is None:
            return True
        return any(snapshot.supports(key) for key in keys)

    @property
    def name(self) -> str | None:
        """Return translated HA name, or the English fallback before HA binds a platform."""
        # Use ``platform`` (stable since well before our minimum HA 2025.1) rather
        # than ``platform_data`` (added later, absent on 2025.1) to detect binding.
        # Both flip from None together in add_to_platform_start, so this is an
        # exact equivalent that also runs on the minimum supported HA version.
        if self.platform is None:
            return self.ENTITY_NAME
        return super().name

    @property
    def suggested_object_id(self) -> str | None:
        """Return stable English object id seed regardless of frontend language."""
        return self.ENTITY_NAME

    @property
    def _in_availability_grace(self) -> bool:
        """True while this entity is still visible on a poll the charger missed.

        The grace window exists so ONE failed poll does not flap every entity
        to `unavailable` and back. That is only worth having if the entity keeps
        showing what it last read: an entity that stays available and blank
        publishes `unknown`, which is strictly worse than `unavailable` for a
        consumer — `unavailable` is skipped by helpers and statistics, while
        `unknown` is ingested as a real, invalid state. A charger timeout on
        2026-09-05 blanked 36 entities for 60 s and two `utility_meter` helpers
        logged "received an invalid new state ... : unknown" before the entities
        honestly went unavailable.
        """
        # The base window, not `self.available`: subclasses narrow `available`
        # (and some read this property to do so).
        return not self._updater.available and self._updater.visible_within(
            self._grace_period
        )

    def _update_availability_state(self) -> bool:
        """Record the visible availability; True when it changed since last call.

        The coordinator owns the clock and wakes its listeners when a grace
        window closes, so this only compares against what was last seen.
        """
        available_now = self.available
        if available_now == self._last_known_available:
            return False
        self._last_known_available = available_now
        if self._should_log_availability():
            if available_now:
                _LOGGER.debug("%s %s connection restored", self._availability_label, self.unique_id)
            else:
                _LOGGER.debug("%s %s unavailable after grace period", self._availability_label, self.unique_id)
        if not available_now and self._clear_optimistic_on_unavailable:
            clear = getattr(self, "_clear_optimistic_state", None)
            if callable(clear):
                clear()
        return True

    def _should_log_availability(self) -> bool:
        """Rate limit availability logging."""
        return self._availability_log.should_log(ERROR_LOG_RATE_LIMIT)

    def get_cached_data_value(self, key: str, default: Any = None) -> Any:
        """Get a value from the current coordinator payload."""
        data = self._updater.data
        if data is not None:
            value = data.get(key)
            if value is not None:
                return value
        return default

    def _build_device_info(self) -> dict[str, Any]:
        """Build device information from the latest available snapshot.

        Every entity asks on every poll, so the result is kept on the updater
        for as long as the payload object and the inputs are the same: one build
        per snapshot instead of one per entity. Callers get their own copy.
        """
        data = self._updater.data if isinstance(self._updater.data, dict) else None
        inputs = (
            self._updater.host,
            self._device_number,
            getattr(self._updater, "scheme", "http"),
            getattr(self._updater, "_init_fw_fallback", None),
        )
        cached = getattr(self._updater, "_device_info_snapshot", None)
        if (
            isinstance(cached, tuple)
            and cached[0] is data
            and cached[1] == inputs
        ):
            return dict(cached[2])
        info = get_device_info(
            inputs[0],
            data or {},
            inputs[1],
            scheme=inputs[2],
            init_fw_fallback=inputs[3],
        )
        if not data and not inputs[3]:
            # The charger has not answered yet (HA restarted while it is off):
            # these would be placeholders, and Home Assistant writes what it is
            # given over what the device registry already holds.
            for key in ("sw_version", "model", "manufacturer"):
                info.pop(key, None)
        if info.get("sw_version") == "Unknown":
            # An answer without a version yet (1.x reports it only in /init).
            info.pop("sw_version")
        if data is not None:
            self._updater._device_info_snapshot = (data, inputs, info)
        return dict(info)

    def _device_info_has_firmware(self) -> bool:
        """Whether the cached device_info already carries real firmware."""
        info = self._attr_device_info or {}
        sw = info.get("sw_version")
        return bool(sw) and sw != "Unknown"

    def _maybe_finalize_device_info(self) -> None:
        """Refresh device_info once firmware first becomes known.

        device_info is built once in __init__ for performance, but if the very
        first refresh returned an empty payload (charger offline at HA boot),
        sw_version stays "Unknown" forever. Once a real firmware string lands
        in coordinator data, rebuild and propagate it to the device registry.

        Re-runs when already-finalized metadata drifts (a firmware OTA upgrade,
        or a serial number that only appeared in a later payload), so the
        Devices page doesn't show stale values until the next restart.
        """
        if not self._updater.data:
            return

        new_info = self._build_device_info()
        if not new_info.get("sw_version") or new_info["sw_version"] == "Unknown":
            return
        if self._device_info_finalized:
            new_info = _preserve_finalized_metadata(
                self._attr_device_info or {}, new_info
            )

        if self._device_info_finalized:
            if new_info == self._attr_device_info:
                # Even with unchanged metadata the registry write must happen
                # once per runtime: it clears the legacy hw_version that older
                # releases stored (Wi-Fi firmware is not a hardware revision).
                if getattr(self._updater, "_device_registry_finalized", False):  # pragma: no mutate - equivalent: the unmutated guard at line ~291 independently re-checks the real key and produces the identical skip/write outcome either way
                    return
            else:
                # Metadata drifted after finalization: allow one registry refresh.
                self._updater._device_registry_finalized = False  # pragma: no mutate - equivalent: only consumer is a truthiness check, so any falsy sentinel (None, 0, "") behaves identically

        self._attr_device_info = new_info
        self._device_info_finalized = True

        if self.hass is None:
            return
        if not getattr(self._updater, "_device_registry_finalized", False):
            registry = dr.async_get(self.hass)
            # Malformed device_info must not reach the registry at all.
            if not new_info.get("identifiers"):
                return
            # HA binds the device to the entity in async_add_entities, before
            # async_added_to_hass, so this is always set by the time a coordinator
            # update lands here. Reusing that binding writes to the device this
            # entity actually belongs to, rather than to whichever device happens
            # to carry a matching identifier -- including a stale one left behind
            # by a removed entry.
            device = self.device_entry
            if device is None:
                return
            update_kwargs: dict[str, Any] = {
                "sw_version": new_info["sw_version"],
                "model": new_info.get("model"),
                "manufacturer": new_info.get("manufacturer"),
            }
            # hw_version is always cleared: earlier releases wrote the Wi-Fi
            # module firmware there, which is not a hardware revision.
            update_kwargs["hw_version"] = None
            if new_info.get("serial_number"):
                update_kwargs["serial_number"] = new_info["serial_number"]
            registry.async_update_device(device.id, **update_kwargs)
            self._updater._device_registry_finalized = True

    async def async_added_to_hass(self) -> None:
        """Handle entity addition with state restoration."""
        await super().async_added_to_hass()

        try:
            state = await self.async_get_last_state()
            if state:
                _LOGGER.debug("Restoring state for %s: %s", self.unique_id, state.state)
                await self._async_restore_state(state)
                self._state_restored = True
        except Exception as err:
            _LOGGER.debug(
                "Could not restore state for %s: %s",
                self.unique_id,
                type(err).__name__,
            )

    async def _async_restore_state(self, state: State) -> None:
        """Restore previous state - overridden by child classes."""

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self._maybe_finalize_device_info()
        if self._update_availability_state():
            self.async_write_ha_state()


class ControlEntityMixin:
    """Availability behavior for command-capable entities: a shorter grace."""

    _grace_period = CONTROL_GRACE_PERIOD
    _clear_optimistic_on_unavailable = True
    _control_entity_label = "Entity"

    @property
    def _availability_label(self) -> str:
        return self._control_entity_label


class OptimisticControlMixin(Generic[T]):
    """Shared optimistic-state reconciliation for command-capable controls."""

    def _may_hold_last_device_value(self, current_time: float) -> bool:
        """Whether the last reading from the charger may still be published.

        Two windows, and they are NOT the same window measured twice:

        - `_in_availability_grace` — the charger is missing polls and this
          entity is still visible. A visible control must never resolve to
          blank, so the last reading stands for exactly as long as the entity
          does. This has to be anchored to the FIRST FAILED poll, the way
          availability is: the old wall-clock window ran from the last
          SUCCESSFUL read instead, and the gap between the two is one poll
          interval — so at the idle cadence (minutes between polls) the hold had
          always expired before anything went wrong, and every control published
          `unknown` for 30 seconds before honestly going `unavailable`. Measured
          live 2026-09-05 22:39:53: 30 switches, numbers, selects and times did
          exactly that. The same charger dropping out at 17:09:03, while a
          session held it on the fast cadence, showed none of it.
        - the `CONTROL_GRACE_PERIOD` window from the last successful read — the
          charger is ANSWERING but has stopped carrying this key. That is a data
          problem the user should eventually see, so it still times out.
        """
        if self._last_device_value is None:
            return False  # pragma: no mutate - equivalent: the only caller then returns _last_device_value, which is None either way; the guard exists so the elapsed-time arithmetic below never runs without a reading
        if self._in_availability_grace:  # type: ignore[attr-defined]
            return True
        # Monotonic elapsed time, so a wall-clock step cannot move this window;
        # 0 <= age still rejects a stamp from a different clock base.
        return 0 <= current_time - self._last_successful_read < CONTROL_GRACE_PERIOD

    def _keep_setup_reading(self, device_value: T | None) -> None:
        """Hold what setup just read, not the value restored from the last run.

        The setting may have changed while Home Assistant was away, and the next
        poll may fail: the control would then go back to the old value.
        """
        if device_value is not None:
            self._last_device_value = device_value
            self._last_successful_read = time.monotonic()

    def _resolve_held_value(self, device_value: T | None) -> T | None:
        """The one display precedence every control shares.

        A still-valid optimistic value, else the valid device reading, else the
        last reading while it may be held (``_may_hold_last_device_value``),
        else nothing. Callers pass the device value read once for this
        resolution and format the result for their platform.
        """
        current_time = time.monotonic()
        if self._optimistic_value_is_valid(current_time, OPTIMISTIC_CONTROL_TTL):
            return self._optimistic_value
        if device_value is not None:
            return device_value
        if self._may_hold_last_device_value(current_time):
            return self._last_device_value
        return None

    def _init_optimistic_control(self) -> None:
        """Initialize common optimistic-control state."""
        self._optimistic_value: T | None = None
        self._optimistic_value_time = 0.0
        self._last_device_value: T | None = None
        self._last_successful_read = 0.0
        # Serialize rapid repeated commands on the SAME control. The command
        # manager serializes HTTP at the coordinator level, but the per-entity
        # pending/optimistic bookkeeping runs around that await; without this an
        # older command finishing could briefly publish a stale value over a
        # newer one still in flight (e.g. dragging the Charging Current slider).
        self._command_lock = asyncio.Lock()

    def _clear_optimistic_state(self) -> None:
        """Clear optimistic state when the device is offline."""
        self._optimistic_value = None

    def _set_optimistic_value(self, value: T) -> None:
        """Store an optimistic value after a successful command."""
        self._optimistic_value = value
        self._optimistic_value_time = time.monotonic()

    def _optimistic_value_is_valid(self, current_time: float, ttl: float) -> bool:
        """Return whether the optimistic value should still be trusted.

        Measured on the monotonic clock, so a wall-clock step neither expires
        nor extends it. A negative age can only come from a stamp on another
        clock base; treat it as expired instead of "valid forever".
        """
        if self._optimistic_value is None:
            return False
        age = current_time - self._optimistic_value_time
        return 0 <= age < ttl

    def _expire_optimistic_value(self, current_time: float, ttl: float) -> None:
        """Expire optimistic state after its monotonic TTL (or a foreign stamp)."""
        if self._optimistic_value is None:
            return
        age = current_time - self._optimistic_value_time
        if not 0 <= age < ttl:
            self._optimistic_value = None

    def _reconcile_with_device(
        self,
        new_value: T,
        current_time: float,
        confirm_fn: Callable[[T, T], bool],
        *,
        # 16 s, not 10 s: the charger's contactor can take 5-15 s to close and
        # POST_COMMAND_REFRESH_DELAYS polls at 3/10/20 s. A 10 s TTL expired on
        # the middle poll (which lands a round-trip after its nominal delay), so
        # a still-stale reading cleared the optimistic value and the control
        # visibly snapped back until the 20 s poll. 16 s clears the firmware's
        # worst case and that poll while still resolving before the last one.
        mismatch_ttl: float = 16.0,
    ) -> None:
        """Record a device value and clear optimistic state when reconciled."""
        self._last_device_value = new_value
        self._last_successful_read = current_time

        if self._optimistic_value is None:
            return
        age = current_time - self._optimistic_value_time
        if (
            confirm_fn(self._optimistic_value, new_value)
            or age > mismatch_ttl
            or age < 0
        ):
            self._optimistic_value = None


_UNSET: Any = object()


class WriteOnChangeMixin:
    """Push HA state only when the visible value or availability actually changes.

    Why: DataUpdateCoordinator swaps `updater.data` BEFORE notifying listeners,
    so any "previous = self.<prop>" comparison inside `_handle_coordinator_update`
    reads the *new* data and always matches the current value — masking real
    transitions and emitting redundant state_changed events on every poll.
    The mixin tracks the value we actually pushed to HA last time instead.
    """

    def _init_write_on_change(self) -> None:
        """Initialize change-detection state. Call from __init__."""
        self._last_written_value: Any = _UNSET
        self._last_written_available: bool | None = None  # pragma: no mutate - equivalent: `available` is always bool, so any non-bool sentinel (None, "") is indistinguishable on first comparison

    def _write_if_changed(self, value: Any) -> bool:
        """Push HA state if value or availability changed since last write."""
        available_now = self.available  # type: ignore[attr-defined]
        if (
            value == self._last_written_value
            and available_now == self._last_written_available
        ):
            return False
        self._last_written_value = value
        self._last_written_available = available_now
        self.async_write_ha_state()  # type: ignore[attr-defined]
        return True

    def _write_availability_only(self) -> bool:
        """Push HA state for an availability change without touching the value.

        Used while a command is in flight: the displayed value must stay pinned
        to the optimistic/pending value, but an availability transition (e.g. the
        charger going offline mid-command) must still reach HA.
        """
        available_now = self.available  # type: ignore[attr-defined]
        if available_now == self._last_written_available:
            return False
        self._last_written_available = available_now
        self.async_write_ha_state()  # type: ignore[attr-defined]
        return True


class EveusSensorBase(BaseEveusEntity, SensorEntity):
    """Base sensor entity."""

    # Optional churn damping for sensors whose reading dithers between polls:
    # the published value is held until it moves this far. Set on the subclass;
    # None leaves every reading published verbatim. (Spec-driven sensors damp
    # inside their getter instead — see _make_value_getter's `deadband`.)
    # pragma: no mutate on the assignment below, and NOT because it is only an
    # annotation -- `_update_native_value` really does read it. It stands
    # because every value a mutant can leave here is already accounted for: a
    # non-numeric one (mutmut turns None into "") is caught by the deadband
    # tests, and a zero-width band publishes every reading verbatim, which is
    # exactly what None means.
    _deadband: float | None = None

    def __init__(self, updater: "EveusUpdater", device_number: int = 1) -> None:
        """Initialize the sensor."""
        super().__init__(updater, device_number)
        self._attr_native_value = None
        self._last_error_log = 0.0

    async def async_added_to_hass(self) -> None:
        """Initialize cached sensor state after Home Assistant adds the entity."""
        await super().async_added_to_hass()
        self._update_availability_state()
        self._update_native_value()
        self._update_extra_state_attributes()

    @property
    def available(self) -> bool:
        """Return if the sensor is available with the base grace period."""
        return super().available

    @property
    def native_value(self) -> Any:
        """Return cached sensor value without side effects."""
        if not self.available:
            return None
        return self._attr_native_value

    def _update_native_value(self) -> bool:
        """Refresh sensor value from coordinator data.

        Returns True when the visible value changed.
        """
        previous_value = self._attr_native_value
        if not self.available:
            self._attr_native_value = None
            return previous_value != self._attr_native_value

        try:
            value = self._get_sensor_value()
            if self._deadband is not None:
                value = apply_deadband(previous_value, value, self._deadband)
        except Exception as err:
            current_time = time.time()
            if current_time - self._last_error_log > ERROR_LOG_RATE_LIMIT:
                self._last_error_log = current_time
                _LOGGER.debug(
                    "Error getting sensor value for %s: %s",
                    self.unique_id,
                    type(err).__name__,
                )
            value = None
        if value is None and self._in_availability_grace:
            # Every charger-backed getter returns None while the updater is
            # offline (`_get_data_value` gates on it), so a missed poll would
            # blank this entity while it is still available — see
            # `_in_availability_grace`. Keep the last reading instead. This is
            # the rule the SOC sensors already follow by skipping the whole
            # recompute on a failed poll; it now holds for every sensor.
            # Scoped to a value that went away: a sensor that can still compute
            # something real while polls fail (Connection Quality) publishes it.
            return False
        self._attr_native_value = value
        return previous_value != self._attr_native_value

    def _get_sensor_value(self) -> Any:
        """Get sensor value - overridden by subclasses."""
        return self._attr_native_value

    def _update_extra_state_attributes(self) -> bool:
        """Refresh extra attributes. Subclasses may override."""
        return False

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self._maybe_finalize_device_info()
        availability_changed = self._update_availability_state()
        value_changed = self._update_native_value()
        attributes_changed = self._update_extra_state_attributes()
        if availability_changed or value_changed or attributes_changed:
            self.async_write_ha_state()


class EveusDiagnosticSensor(EveusSensorBase):
    """Base diagnostic sensor for backward compatibility."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:information"
