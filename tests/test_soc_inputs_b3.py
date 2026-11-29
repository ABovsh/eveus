"""Audit batch B3: Initial SOC, the SOC inputs and the car-sensor choice."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.eveus import number as number_module
from custom_components.eveus.ev_sensors import CachedSOCCalculator
from custom_components.eveus.number import EveusBatteryCapacityNumber, EveusSocCorrectionNumber
from test_soc_autofill import _build, _poll, _reload
from test_soc_number_entities import _EntryHass, _updater


@pytest.fixture(autouse=True)
def _no_dispatcher(monkeypatch):
    monkeypatch.setattr(number_module, "async_dispatcher_send", lambda *a, **k: None)


class _AgedStates:
    """A car sensor whose last report was ``age`` seconds ago."""

    def __init__(self, value, age: float) -> None:
        self.value, self.age = value, age

    def get(self, entity_id):
        reported = datetime.now(UTC) - timedelta(seconds=self.age)
        return SimpleNamespace(
            state=str(self.value), last_updated=reported, last_reported=reported
        )


def _aged(entity, value, age):
    entity.hass = SimpleNamespace(states=_AgedStates(value, age))


# --- F019: a value typed while unplugged is only the fallback ----------------


def test_f019_a_value_typed_while_unplugged_does_not_block_the_car_reading() -> None:
    entity, updater, _ = _build(car_soc=55)
    _poll(entity, updater, 1)  # no car connected
    asyncio.run(entity.async_set_native_value(42))
    assert entity.native_value == 42 and not entity._session_seeded
    _poll(entity, updater, 3)
    _poll(entity, updater, 4, session_energy=0.0)
    assert entity.native_value == 55


def test_f019_a_value_typed_while_unplugged_is_the_fallback_when_the_car_is_silent() -> None:
    entity, updater, _ = _build(car_soc="unavailable")
    _poll(entity, updater, 1)
    asyncio.run(entity.async_set_native_value(42))
    _poll(entity, updater, 3)
    _poll(entity, updater, 4)
    assert entity.native_value == 42


def test_f019_a_value_typed_while_plugged_in_still_wins() -> None:
    entity, updater, _ = _build(car_soc=55)
    _poll(entity, updater, 3)
    asyncio.run(entity.async_set_native_value(42))
    _poll(entity, updater, 4)
    assert entity.native_value == 42


# --- F031: damaged restore data ------------------------------------------------


@pytest.mark.parametrize("seeded", ["false", "true", 1, None, "no"])
def test_f031_a_seeded_flag_that_is_not_a_boolean_is_ignored(monkeypatch, seeded) -> None:
    entity, updater, _ = _build(car_soc=55, seed=20)
    _reload(entity, monkeypatch, restored_value=20, seeded=seeded)
    _poll(entity, updater, 4, session_energy=0.0)
    assert entity.native_value == 55


def test_f031_a_seeded_flag_without_a_usable_value_is_ignored(monkeypatch) -> None:
    entity, updater, _ = _build(car_soc=55, seed=20)
    _reload(entity, monkeypatch, restored_value="junk", seeded=True)
    _poll(entity, updater, 4, session_energy=0.0)
    assert entity.native_value == 55


def test_f031_an_intact_seeded_flag_still_holds(monkeypatch) -> None:
    entity, updater, _ = _build(car_soc=55, seed=42)
    _reload(entity, monkeypatch, restored_value=42, seeded=True)
    _poll(entity, updater, 4, session_energy=10.0)
    assert entity.native_value == 42


# --- F032: a stored false is not a stored 0 ------------------------------------


def test_f032_a_zero_correction_replaces_a_damaged_false_in_the_entry(monkeypatch) -> None:
    updater = _updater()
    updater.config_entry.data = {"soc_correction": False}
    entity = EveusSocCorrectionNumber(updater, CachedSOCCalculator(), seed=0, device_number=1)
    entity.hass = _EntryHass()
    entity.async_write_ha_state = lambda: None
    monkeypatch.setattr(number_module, "async_dispatcher_send", lambda *a, **k: None)
    asyncio.run(entity.async_set_native_value(0))
    assert updater.config_entry.data["soc_correction"] == 0
    assert updater.config_entry.data["soc_correction"] is not False


def test_f032_an_equal_stored_number_is_still_not_rewritten(monkeypatch) -> None:
    updater = _updater()
    updater.config_entry.data = {"battery_capacity": 50}
    entity = EveusBatteryCapacityNumber(updater, CachedSOCCalculator(), seed=50, device_number=1)
    entity.hass = _EntryHass()
    entity.async_write_ha_state = lambda: None
    monkeypatch.setattr(number_module, "async_dispatcher_send", lambda *a, **k: None)
    asyncio.run(entity.async_set_native_value(50))
    assert entity.hass.updates == []


# --- F021: a stale car reading is not an anchor ------------------------------


def test_f021_a_reading_older_than_the_plug_in_is_not_taken() -> None:
    entity, updater, _ = _build(car_soc=55, seed=20)
    _aged(entity, 55, age=3600)  # reported an hour ago
    _poll(entity, updater, 4, session_energy=0.0, session_time=120)
    assert entity.native_value == 20
    assert not entity._session_seeded


def test_f021_the_fresh_reading_replaces_it_when_the_car_reports() -> None:
    entity, updater, _ = _build(car_soc=55, seed=20)
    _aged(entity, 55, age=3600)
    _poll(entity, updater, 4, session_energy=0.0, session_time=120)
    _aged(entity, 61, age=30)  # the car's cloud reported after the plug-in
    _poll(entity, updater, 4, session_energy=0.0, session_time=180)
    assert entity.native_value == 61
    assert entity._session_seeded


def test_f021_a_reading_after_the_plug_in_is_taken_at_once() -> None:
    entity, updater, _ = _build(car_soc=55, seed=20)
    _aged(entity, 55, age=30)
    _poll(entity, updater, 4, session_energy=0.0, session_time=120)
    assert entity.native_value == 55


def test_f021_a_state_without_report_times_is_accepted() -> None:
    entity, updater, _ = _build(car_soc=55, seed=20)  # fake states carry no times
    _poll(entity, updater, 4, session_energy=0.0, session_time=120)
    assert entity.native_value == 55


def test_f021_without_a_session_clock_the_age_is_not_judged() -> None:
    entity, updater, _ = _build(car_soc=55, seed=20)
    _aged(entity, 55, age=3600)
    _poll(entity, updater, 4, session_energy=0.0)
    assert entity.native_value == 55


def test_f021_a_car_that_reports_as_it_is_plugged_in_counts() -> None:
    entity, updater, _ = _build(car_soc=55, seed=20)
    _aged(entity, 55, age=150)  # 30 s before the plug-in, within the tolerance
    _poll(entity, updater, 4, session_energy=0.0, session_time=120)
    assert entity.native_value == 55
