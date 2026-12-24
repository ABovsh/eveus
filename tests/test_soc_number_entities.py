"""Native SOC number entities."""
import asyncio

import pytest

from conftest import EveusTestUpdater, HelperHass, disable_state_writes
from custom_components.eveus.const import MODEL_16A, SOC_MODE_ADVANCED
from custom_components.eveus import number as number_module
from custom_components.eveus.ev_sensors import CachedSOCCalculator
from custom_components.eveus.number import (
    EveusBatteryCapacityNumber,
    EveusInitialSocNumber,
    EveusSocCorrectionNumber,
    EveusTargetSocNumber,
    build_soc_numbers,
)


def _updater() -> EveusTestUpdater:
    """Build a fake updater exposing .config_entry.entry_id."""
    return EveusTestUpdater({})


def test_ranges_modes_and_defaults() -> None:
    updater = _updater()
    calc = CachedSOCCalculator()
    n_cap = EveusBatteryCapacityNumber(updater, calc, seed=64, device_number=1)
    assert (n_cap.native_min_value, n_cap.native_max_value) == (10, 160)
    assert n_cap.native_step == 1
    assert n_cap.mode in ("box",) or str(n_cap.mode) == "NumberMode.BOX"
    assert n_cap.native_value == 64

    n_init = EveusInitialSocNumber(updater, calc, seed=20, device_number=1)
    assert (n_init.native_min_value, n_init.native_max_value) == (0, 100)

    n_corr = EveusSocCorrectionNumber(updater, calc, seed=7.5, device_number=1)
    assert (n_corr.native_min_value, n_corr.native_max_value) == (0, 20)

    n_tgt = EveusTargetSocNumber(updater, calc, seed=80, device_number=1)
    assert n_tgt.native_step == 5


def test_set_value_pushes_to_calculator(monkeypatch) -> None:
    updater = _updater()
    calc = CachedSOCCalculator()
    n_cap = EveusBatteryCapacityNumber(updater, calc, seed=50, device_number=1)
    n_cap.hass = HelperHass({})
    disable_state_writes(n_cap)
    monkeypatch.setattr(number_module, "async_dispatcher_send", lambda *a, **k: None)

    asyncio.run(n_cap.async_set_native_value(70))
    assert calc.battery_capacity == 70
    assert n_cap.native_value == 70


def test_set_value_clamps_to_limits(monkeypatch) -> None:
    updater = _updater()
    calc = CachedSOCCalculator()
    n_cap = EveusBatteryCapacityNumber(updater, calc, seed=50, device_number=1)
    n_cap.hass = HelperHass({})
    disable_state_writes(n_cap)
    monkeypatch.setattr(number_module, "async_dispatcher_send", lambda *a, **k: None)

    asyncio.run(n_cap.async_set_native_value(9999))
    assert n_cap.native_value == 160
    asyncio.run(n_cap.async_set_native_value(-5))
    assert n_cap.native_value == 10


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), True, "abc"])
def test_set_value_rejects_non_finite_input(monkeypatch, bad) -> None:
    """SOC inputs must reject NaN/inf/bool/non-numeric instead of silently clamping."""
    from homeassistant.exceptions import HomeAssistantError

    updater = _updater()
    calc = CachedSOCCalculator()
    n_cap = EveusBatteryCapacityNumber(updater, calc, seed=50, device_number=1)
    n_cap.hass = HelperHass({})
    disable_state_writes(n_cap)
    monkeypatch.setattr(number_module, "async_dispatcher_send", lambda *a, **k: None)

    with pytest.raises(HomeAssistantError):
        asyncio.run(n_cap.async_set_native_value(bad))
    # Value untouched by the rejected write.
    assert n_cap.native_value == 50


def test_soc_numbers_suggest_stable_object_ids() -> None:
    # suggested_object_id is what Home Assistant actually uses to derive the
    # entity_id; the base class returns ENTITY_NAME (language-independent), which
    # HA slugifies and device-prefixes into e.g. number.eveus_ev_charger_initial_soc.
    updater = _updater()
    calc = CachedSOCCalculator()

    nums = build_soc_numbers(
        updater,
        calc,
        seeds={
            "initial_soc": 20,
            "target_soc": 80,
            "battery_capacity": 50,
            "soc_correction": 7.5,
        },
        device_number=1,
    )

    assert {n._soc_key: n.suggested_object_id for n in nums} == {
        "initial_soc": "Initial SOC",
        "target_soc": "Target SOC",
        "battery_capacity": "Battery Capacity",
        "soc_correction": "SOC Correction",
    }

    # The device number is carried by unique_id, not suggested_object_id; HA
    # disambiguates the second charger's entity_id from its distinct device name.
    nums_2 = build_soc_numbers(updater, calc, seeds={}, device_number=2)
    assert {n._soc_key: n.suggested_object_id for n in nums_2} == {
        "initial_soc": "Initial SOC",
        "target_soc": "Target SOC",
        "battery_capacity": "Battery Capacity",
        "soc_correction": "SOC Correction",
    }
    assert {n._soc_key: n._attr_unique_id for n in nums_2} == {
        "initial_soc": "eveus2_initial_soc",
        "target_soc": "eveus2_target_soc",
        "battery_capacity": "eveus2_battery_capacity",
        "soc_correction": "eveus2_soc_correction",
    }


def test_distinct_unique_ids() -> None:
    updater = _updater()
    calc = CachedSOCCalculator()
    nums = build_soc_numbers(
        updater,
        calc,
        seeds={
            "initial_soc": 20,
            "target_soc": 80,
            "battery_capacity": 50,
            "soc_correction": 7.5,
        },
        device_number=1,
    )
    uids = {n.unique_id for n in nums}
    assert len(uids) == 4
    for n in nums:
        assert n.entity_category == "config" or str(n.entity_category) == "EntityCategory.CONFIG"


def test_build_soc_numbers_returns_four() -> None:
    updater = _updater()
    calc = CachedSOCCalculator()
    nums = build_soc_numbers(
        updater,
        calc,
        seeds={
            "initial_soc": 20,
            "target_soc": 80,
            "battery_capacity": 50,
            "soc_correction": 7.5,
        },
        device_number=1,
    )
    assert len(nums) == 4


def _run_added_to_hass(entity, restored_value, monkeypatch) -> None:
    """Drive async_added_to_hass with a stubbed restore source."""
    from types import SimpleNamespace

    async def noop_super(self):
        return None

    monkeypatch.setattr(
        number_module.BaseEveusEntity, "async_added_to_hass", noop_super
    )
    monkeypatch.setattr(number_module, "async_dispatcher_send", lambda *a, **k: None)

    async def fake_last(self):
        if restored_value is None:
            return None
        return SimpleNamespace(native_value=restored_value)

    monkeypatch.setattr(
        type(entity), "async_get_last_number_data", fake_last, raising=False
    )
    asyncio.run(number_module.EveusSocConfigNumber.async_added_to_hass(entity))


def test_restore_in_range_value_applied(monkeypatch) -> None:
    updater = _updater()
    calc = CachedSOCCalculator()
    n = EveusBatteryCapacityNumber(updater, calc, seed=50, device_number=1)
    n.hass = HelperHass({})
    _run_added_to_hass(n, 90, monkeypatch)
    assert n.native_value == 90
    assert calc.battery_capacity == 90


def test_restore_out_of_range_value_ignored_keeps_seed(monkeypatch) -> None:
    updater = _updater()
    calc = CachedSOCCalculator()
    n = EveusBatteryCapacityNumber(updater, calc, seed=50, device_number=1)
    n.hass = HelperHass({})
    _run_added_to_hass(n, 9999, monkeypatch)
    assert n.native_value == 50
    assert calc.battery_capacity == 50


def test_restore_none_keeps_seed_and_still_pushes(monkeypatch) -> None:
    updater = _updater()
    calc = CachedSOCCalculator()
    n = EveusBatteryCapacityNumber(updater, calc, seed=50, device_number=1)
    n.hass = HelperHass({})
    _run_added_to_hass(n, None, monkeypatch)
    assert n.native_value == 50
    assert calc.battery_capacity == 50


def test_build_soc_numbers_uses_defaults_when_seed_missing() -> None:
    updater = _updater()
    calc = CachedSOCCalculator()
    nums = build_soc_numbers(updater, calc, seeds={}, device_number=1)
    by_key = {n._soc_key: n for n in nums}
    assert by_key["initial_soc"].native_value == 20
    assert by_key["target_soc"].native_value == 80
    assert by_key["battery_capacity"].native_value == 50
    assert by_key["soc_correction"].native_value == 7.5


def test_soc_config_number_base_class_attrs() -> None:
    updater = _updater()
    calc = CachedSOCCalculator()
    n = EveusBatteryCapacityNumber(updater, calc, seed=50, device_number=1)
    assert n._attr_has_entity_name is True
    assert n._attr_should_poll is False
    assert n.available is True


def test_soc_config_number_restore_rejects_bool_without_crash(monkeypatch) -> None:
    updater = _updater()
    calc = CachedSOCCalculator()
    n = EveusBatteryCapacityNumber(updater, calc, seed=50, device_number=1)
    n.hass = HelperHass({})
    _run_added_to_hass(n, True, monkeypatch)  # bool must be rejected, not treated as 1.0
    assert n.native_value == 50  # seed kept, no crash


def test_soc_config_number_restore_rejects_garbage_string_without_crash(monkeypatch) -> None:
    updater = _updater()
    calc = CachedSOCCalculator()
    n = EveusBatteryCapacityNumber(updater, calc, seed=50, device_number=1)
    n.hass = HelperHass({})
    _run_added_to_hass(n, "not-a-number", monkeypatch)
    assert n.native_value == 50  # seed kept, no crash


def test_soc_config_number_restore_range_boundaries(monkeypatch) -> None:
    updater = _updater()
    calc = CachedSOCCalculator()
    n = EveusBatteryCapacityNumber(updater, calc, seed=50, device_number=1)  # range 10..160
    n.hass = HelperHass({})
    _run_added_to_hass(n, 10, monkeypatch)
    assert n.native_value == 10
    n2 = EveusBatteryCapacityNumber(updater, calc, seed=50, device_number=1)
    n2.hass = HelperHass({})
    _run_added_to_hass(n2, 160, monkeypatch)
    assert n2.native_value == 160


def test_soc_config_number_pushes_dispatcher_signal_only_with_hass() -> None:
    updater = _updater()
    calc = CachedSOCCalculator()
    n = EveusBatteryCapacityNumber(updater, calc, seed=50, device_number=1)
    n.hass = None
    n._push()  # must not raise / must not attempt to dispatch without hass


def test_soc_correction_number_full_contract() -> None:
    updater = _updater()
    calc = CachedSOCCalculator()
    n = EveusSocCorrectionNumber(updater, calc, seed=7.5, device_number=1)
    assert n._attr_icon == "mdi:chart-bell-curve"
    assert n._attr_native_unit_of_measurement == "%"
    assert n._attr_native_step == 0.5
    assert str(n._attr_mode).endswith("box")


def test_number_setup_entry_adds_soc_numbers_in_advanced_mode() -> None:
    added: list[object] = []
    calculator = CachedSOCCalculator()
    entry = type(
        "Entry",
        (),
        {
            "data": {
                "model": MODEL_16A,
                "soc_mode": SOC_MODE_ADVANCED,
                "initial_soc": 25,
                "target_soc": 85,
                "battery_capacity": 70,
                "soc_correction": 5,
            },
            "runtime_data": type(
                "RuntimeData",
                (),
                {
                    "updater": _updater(),
                    "device_number": 2,
                    "soc_calculator": calculator,
                },
            )(),
        },
    )()

    asyncio.run(number_module.async_setup_entry(None, entry, lambda entities: added.extend(entities)))

    assert [entity.name for entity in added] == [
        "Undervoltage threshold",
        "Charging Current",
        "Limit Time",
        "Limit Energy",
        "Limit Cost",
        "Schedule 1 Current limit",
        "Schedule 1 Energy limit",
        "Schedule 2 Current limit",
        "Schedule 2 Energy limit",
        "Initial SOC",
        "Target SOC",
        "Battery Capacity",
        "SOC Correction",
    ]
    assert [entity.unique_id for entity in added] == [
        "eveus2_undervoltage_threshold",
        "eveus2_charging_current",
        "eveus2_limit_time",
        "eveus2_limit_energy",
        "eveus2_limit_cost",
        "eveus2_schedule_1_current_limit",
        "eveus2_schedule_1_energy_limit",
        "eveus2_schedule_2_current_limit",
        "eveus2_schedule_2_energy_limit",
        "eveus2_initial_soc",
        "eveus2_target_soc",
        "eveus2_battery_capacity",
        "eveus2_soc_correction",
    ]
    # SOC numbers follow the charger-backed number controls.
    assert [entity.native_value for entity in added[9:]] == [25, 85, 70, 5]


def test_seed_is_normalized_on_construction() -> None:
    """A bad seed is clamped/defaulted so it can't reach the calculator."""
    updater = _updater()
    calc = CachedSOCCalculator()

    n_high = EveusBatteryCapacityNumber(updater, calc, seed=999, device_number=1)
    assert n_high.native_value == 160  # clamped to max

    n_low = EveusBatteryCapacityNumber(updater, calc, seed=0, device_number=1)
    assert n_low.native_value == 10  # clamped to min

    n_nan = EveusBatteryCapacityNumber(
        updater, calc, seed=float("nan"), device_number=1
    )
    assert n_nan.native_value == 50  # default


# --- the config entry mirrors the live value, so setup can seed from it ------


class _EntryHass(HelperHass):
    """A hass whose config_entries records every entry update."""

    def __init__(self) -> None:
        super().__init__({})
        self.updates: list[dict] = []
        hass = self

        class _ConfigEntries:
            @staticmethod
            def async_update_entry(entry, *, data) -> None:
                entry.data = data
                hass.updates.append(data)

        self.config_entries = _ConfigEntries()


def test_setting_a_soc_input_mirrors_it_into_the_config_entry(monkeypatch) -> None:
    """Setup seeds the calculator from the entry, before any entity exists.

    A disabled SOC input is never added at all, so a value that lives only in
    the entity's restored state leaves that seed permanently stale -- SOC is
    then computed from whatever was last typed into the config flow. Measured
    live 2026-09-21: the entry held initial_soc 76 / target 80 while the
    entities held 25 / 100, and every restart published SOC 95 % and "Target
    reached" before the entities landed.
    """
    updater = _updater()
    updater.config_entry.data = {"battery_capacity": 50}
    calc = CachedSOCCalculator()
    n_cap = EveusBatteryCapacityNumber(updater, calc, seed=50, device_number=1)
    n_cap.hass = _EntryHass()
    disable_state_writes(n_cap)
    monkeypatch.setattr(number_module, "async_dispatcher_send", lambda *a, **k: None)

    asyncio.run(n_cap.async_set_native_value(70))

    assert updater.config_entry.data["battery_capacity"] == 70


def test_a_restored_soc_input_repairs_a_stale_config_entry(monkeypatch) -> None:
    """The divergence already exists in the wild; the first restart fixes it."""
    updater = _updater()
    updater.config_entry.data = {"battery_capacity": 50, "initial_soc": 76}
    calc = CachedSOCCalculator()
    n_cap = EveusBatteryCapacityNumber(updater, calc, seed=50, device_number=1)
    n_cap.hass = _EntryHass()
    disable_state_writes(n_cap)

    _run_added_to_hass(n_cap, 90, monkeypatch)

    assert updater.config_entry.data == {
        "battery_capacity": 90, "initial_soc": 76, "soc_saved": {"battery_capacity": 90},
    }


def test_a_soc_input_that_already_matches_writes_no_config_entry(monkeypatch) -> None:
    """No churn: an unchanged value must not rewrite the entry on every restart."""
    updater = _updater()
    updater.config_entry.data = {"battery_capacity": 50, "soc_saved": {"battery_capacity": 50}}
    calc = CachedSOCCalculator()
    n_cap = EveusBatteryCapacityNumber(updater, calc, seed=50, device_number=1)
    hass = _EntryHass()
    n_cap.hass = hass
    disable_state_writes(n_cap)

    _run_added_to_hass(n_cap, 50, monkeypatch)

    assert hass.updates == []


def test_a_hass_without_config_entries_does_not_break_the_push(monkeypatch) -> None:
    """The hass doubles these entities are built with do not all carry it.

    The mirror is a side effect of pushing the value to the calculator; it must
    never be the reason a push raises.
    """
    from types import SimpleNamespace

    updater = _updater()
    updater.config_entry.data = {"battery_capacity": 50}
    calc = CachedSOCCalculator()
    n_cap = EveusBatteryCapacityNumber(updater, calc, seed=50, device_number=1)
    n_cap.hass = SimpleNamespace(states=None)
    disable_state_writes(n_cap)
    monkeypatch.setattr(number_module, "async_dispatcher_send", lambda *a, **k: None)

    asyncio.run(n_cap.async_set_native_value(70))

    assert n_cap.native_value == 70
    assert calc.battery_capacity == 70
    assert updater.config_entry.data == {"battery_capacity": 50}
