"""Mutation-kill tests for small boundaries: utils, snapshot, safety, meter guard, manual mode, device info."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.helpers.restore_state import RestoredExtraData
from test_entities import _Updater
from test_safety import _install_fake_issue_registry, _issue, _manager  # noqa: F401 (autouse fixture)

from conftest import EveusTestUpdater
from custom_components.eveus import binary_sensor as binary_sensor_mod
from custom_components.eveus import common_base, meter_guard
from custom_components.eveus.binary_sensor import EveusManualModeBinarySensor
from custom_components.eveus.common_base import BaseEveusEntity
from custom_components.eveus.const import MAX_ENERGY_KWH
from custom_components.eveus.meter_guard import _RESET_CONFIRM_SECONDS, MeterGuard
from custom_components.eveus.snapshot import EveusSnapshot
from custom_components.eveus.utils import apply_deadband, price_energy_in_schedules

# ---------------------------------------------------------------------------
# utils
# ---------------------------------------------------------------------------


def test_a_move_a_hair_below_the_band_still_publishes() -> None:
    # 0.2 less 4e-10 rounds to the band at nine decimals: a publish, not a hold.
    assert apply_deadband(10.0, 10.1999999996, 0.2) == 10.1999999996
    assert apply_deadband(10.0, 10.19, 0.2) == 10.0


def test_a_schedule_that_starts_at_midnight_is_priced() -> None:
    rates = (4.0, 2.0, 1.0)
    kw = 60000  # 1 kWh per minute
    assert price_energy_in_schedules(100, 1140, 0, rates, {}, ((0, 360, kw),)) == pytest.approx(400)
    assert price_energy_in_schedules(100, 1140, 0, rates, {1: (0, 420)}, ((1380, 420, kw),)) is not None


# ---------------------------------------------------------------------------
# snapshot
# ---------------------------------------------------------------------------


def test_an_ambiguous_state_hides_both_state_fields() -> None:
    payload = {"state": 4, "subState": 2}
    snapshot = EveusSnapshot.parse(payload, None, state_ambiguous=True)
    assert snapshot.get("state") is None
    assert snapshot.get("subState") is None
    kept = EveusSnapshot.parse(payload, None)
    assert kept.get("state") == 4
    assert kept.get("subState") == 2


def test_an_ambiguous_state_hides_the_stop_flag() -> None:
    payload = {"state": 3, "evseEnabled": 1, "currentSet": 16}
    hidden = EveusSnapshot.parse(payload, None, state_ambiguous=True)
    assert hidden.has("evseEnabled")  # still sent: the Stop switch reads unknown, not off
    assert hidden.get_int("evseEnabled") is None
    assert hidden.get("currentSet") == 16
    assert EveusSnapshot.parse(payload, None).get_int("evseEnabled") == 1


def test_an_ambiguous_state_with_no_state_fields_is_harmless() -> None:
    snapshot = EveusSnapshot.parse({"currentSet": 16}, None, state_ambiguous=True)
    assert snapshot.get("state") is None
    assert snapshot.get("subState") is None
    assert snapshot.get("currentSet") == 16


# ---------------------------------------------------------------------------
# safety: a repeated poll still reconciles a fault the firmware discovery resolved
# ---------------------------------------------------------------------------


def test_a_repeated_poll_still_raises_the_fault_it_newly_identifies() -> None:
    hass, entry, updater, manager = _manager({"state": 7})  # an error, no code yet
    updater.poll_sequence = 1
    manager.process()
    assert _issue(hass, entry, "relay_fault") is None

    updater.data = {"state": 7, "subState": 3}  # the same poll, now identified
    manager.process()
    assert _issue(hass, entry, "relay_fault") is not None


def test_a_repeated_poll_does_not_advance_a_debounce() -> None:
    hass, entry, updater, manager = _manager({"state": 2, "ground": 0})
    updater.poll_sequence = 1
    for _ in range(10):
        manager.process()  # one poll seen ten times counts once
    assert _issue(hass, entry, "ground_missing") is None


# ---------------------------------------------------------------------------
# meter guard
# ---------------------------------------------------------------------------


def test_a_reading_at_the_maximum_is_a_meter_value() -> None:
    guard = MeterGuard()
    guard.apply({"totalEnergy": 10.0})
    assert guard.apply({"totalEnergy": MAX_ENERGY_KWH}) == {"totalEnergy": MAX_ENERGY_KWH}
    assert guard.baseline()["totalEnergy"] == MAX_ENERGY_KWH
    guard.apply({"totalEnergy": MAX_ENERGY_KWH + 1})
    assert guard.baseline()["totalEnergy"] == MAX_ENERGY_KWH


def test_a_reset_expires_exactly_at_its_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(meter_guard.time, "monotonic", lambda: clock[0])
    guard = MeterGuard()
    guard.apply({"IEM1": 49.16})
    guard.expect_reset("rstEM1")
    clock[0] += _RESET_CONFIRM_SECONDS  # exactly at the deadline: expired
    assert guard.apply({"IEM1": 0})["IEM1"] == 49.16


def test_a_reset_is_still_open_just_before_its_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(meter_guard.time, "monotonic", lambda: clock[0])
    guard = MeterGuard()
    guard.apply({"IEM1": 49.16})
    guard.expect_reset("rstEM1")
    clock[0] += _RESET_CONFIRM_SECONDS - 1
    assert guard.apply({"IEM1": 0})["IEM1"] == 0


def test_a_reset_read_back_as_zero_is_taken_once_even_when_the_meter_was_already_zero() -> None:
    guard = MeterGuard()
    guard.apply({"IEM1": 0.0})
    guard.expect_reset("rstEM1")
    assert guard.apply({"IEM1": 0})["IEM1"] == 0
    guard.apply({"IEM1": 5.0})
    assert guard.apply({"IEM1": 3.0})["IEM1"] == 5.0, "the reset was used up by the zero"


def test_a_reset_read_back_as_a_small_value_is_taken_once() -> None:
    guard = MeterGuard()
    guard.apply({"IEM1": 49.16})
    guard.expect_reset("rstEM1")
    assert guard.apply({"IEM1": 0.2})["IEM1"] == 0.2
    guard.apply({"IEM1": 5.0})
    assert guard.apply({"IEM1": 3.0})["IEM1"] == 5.0, "the reset was used up by the drop"


# ---------------------------------------------------------------------------
# REVE manual mode: what a restart takes from the stored start
# ---------------------------------------------------------------------------


def _restored_manual_mode(monkeypatch, started_at, state="off"):
    monkeypatch.setattr(binary_sensor_mod.time, "time", lambda: 1000.0)
    updater = EveusTestUpdater({})
    calls: list[float | None] = []
    updater.reve_restore_manual_mode = calls.append
    sensor = EveusManualModeBinarySensor(updater)
    extra = RestoredExtraData({"manual_mode_started_at": started_at})
    sensor.async_get_last_extra_data = AsyncMock(return_value=extra)
    asyncio.run(sensor._async_restore_state(SimpleNamespace(state=state)))
    return calls


@pytest.mark.parametrize(
    ("started_at", "elapsed"),
    [(900.0, 100.0), (1000.0, 0.0), (0.5, 999.5), (1, 999.0), (999, 1.0)],
)
def test_a_stored_manual_mode_start_inside_the_past_is_restored(monkeypatch, started_at, elapsed) -> None:
    assert _restored_manual_mode(monkeypatch, started_at) == [elapsed]


@pytest.mark.parametrize("started_at", [0, 0.0, -5.0, 1000.5, 2000.0, "900", None, True, [900.0]])
def test_an_unusable_stored_manual_mode_start_is_ignored(monkeypatch, started_at) -> None:
    assert _restored_manual_mode(monkeypatch, started_at) == []


# ---------------------------------------------------------------------------
# device info
# ---------------------------------------------------------------------------


def test_the_second_charger_gets_its_own_device_identity() -> None:
    updater = _Updater()

    class Probe(BaseEveusEntity):
        ENTITY_NAME = "Probe Device"

    second = Probe(updater, 2)
    assert second._build_device_info()["identifiers"] == {("eveus", f"{updater.host}_2")}
    assert second._build_device_info()["name"].endswith("2")


def test_a_device_info_without_placeholder_fields_is_not_an_error_before_an_answer(monkeypatch) -> None:
    monkeypatch.setattr(
        common_base, "get_device_info", lambda *args, **kwargs: {"identifiers": {("eveus", "h")}}
    )
    updater = _Updater()
    updater.data = {}

    class Probe(BaseEveusEntity):
        ENTITY_NAME = "Probe Device"

    assert Probe(updater)._build_device_info() == {"identifiers": {("eveus", "h")}}


@pytest.mark.parametrize(
    ("info", "has"),
    [
        ({"sw_version": "1.2.3"}, True),
        ({"sw_version": "Unknown"}, False),
        ({"sw_version": ""}, False),
        ({}, False),
    ],
)
def test_only_a_real_firmware_string_counts_as_known(info, has) -> None:
    class Probe(BaseEveusEntity):
        ENTITY_NAME = "Probe Device"

    entity = Probe(_Updater())
    entity._attr_device_info = info
    assert entity._device_info_has_firmware() is has
