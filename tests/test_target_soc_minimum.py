"""Target SOC takes 0-100 % as entered; the SOC limit works from 20 %.

A Target SOC below 20 % stopped a charge the moment it began (any real SOC is
already above it) or, at 0 %, never. Rather than rewrite such a value, the
value stays and the SOC limit turns off, saying why (2026-11-30).
The forecasts read "Target reached" for it, as for any target already met.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.exceptions import HomeAssistantError

from conftest import HelperHass, SnapshotBackedMock
from custom_components.eveus.const import SOC_LIMIT_MIN_TARGET, soc_update_signal
from custom_components.eveus.ev_sensors import CachedSOCCalculator
from custom_components.eveus.number import EveusTargetSocNumber
from custom_components.eveus.switch import EveusSocLimitSwitch
from custom_components.eveus.utils import normalize_soc_input
from test_soc_limit import _calc, _make as _make_controller, _updater as _controller_updater
from test_soc_number_entities import _run_added_to_hass, _updater


def test_target_soc_slider_starts_at_zero() -> None:
    number = EveusTargetSocNumber(_updater(), CachedSOCCalculator(), seed=80, device_number=1)
    assert number.native_min_value == 0
    assert number.native_max_value == 100
    assert SOC_LIMIT_MIN_TARGET == 20


@pytest.mark.parametrize("value", [0, 0.0, 5, 9, 19])
def test_a_stored_target_below_the_limit_minimum_is_kept(value) -> None:
    assert normalize_soc_input("target_soc", value, 80) == value


@pytest.mark.parametrize("value", [0, 5])
def test_a_restored_target_below_the_limit_minimum_is_kept(monkeypatch, value) -> None:
    calc = CachedSOCCalculator()
    number = EveusTargetSocNumber(_updater(), calc, seed=80, device_number=1)
    number.hass = HelperHass({})
    _run_added_to_hass(number, value, monkeypatch)
    assert number.native_value == value
    assert calc.target_soc == value


@pytest.mark.parametrize(
    ("target", "below"), [(0, True), (5, True), (19.5, True), (20, False), (80, False)]
)
def test_the_controller_tells_a_target_below_the_limit_minimum(target, below) -> None:
    ctrl, _, _ = _make_controller(_calc(target=target), _controller_updater())
    assert ctrl.target_below_minimum is below


def test_the_controller_has_no_minimum_to_tell_without_a_target() -> None:
    calc = CachedSOCCalculator()
    ctrl, _, _ = _make_controller(calc, _controller_updater())
    assert ctrl.target_below_minimum is False


@pytest.mark.parametrize("target", [5, 15])
def test_no_stop_below_the_limit_minimum_even_while_enabled(target) -> None:
    # 20 % + 30 kWh on 50 kWh is 80 %, far above the target: before, a
    # 1-19 % target stopped this charge at once.
    updater = _controller_updater(state=4, session_energy=30.0, ev=0)
    ctrl, scheduled, _ = _make_controller(_calc(target=target), updater)
    ctrl.set_enabled(True)
    ctrl.process()
    assert scheduled == []
    updater.send_command.assert_not_awaited()


def test_the_stop_at_the_limit_minimum_itself_still_fires() -> None:
    updater = _controller_updater(state=4, session_energy=30.0, ev=0)
    ctrl, scheduled, _ = _make_controller(_calc(target=20), updater)
    ctrl.set_enabled(True)
    ctrl.process()
    assert len(scheduled) == 1


def _switch(*, below: bool, on: bool = False):
    controller = MagicMock()
    controller.target_below_minimum = below
    updater = SnapshotBackedMock()
    updater.config_entry = MagicMock(entry_id="entry1")
    sw = EveusSocLimitSwitch(updater, controller, device_number=1)
    sw.hass = MagicMock()
    sw.entity_id = "switch.eveus_limit_soc_enabled"
    sw.async_write_ha_state = MagicMock()
    sw.async_get_last_state = AsyncMock(return_value=SimpleNamespace(state="on" if on else "off"))
    sw.async_get_last_extra_data = AsyncMock(return_value=None)
    return sw, controller


def _logbook(sw) -> list:
    return [c.args for c in sw.hass.bus.async_fire.call_args_list if c.args[0] == "logbook_entry"]


def test_turning_the_limit_on_below_the_minimum_is_refused() -> None:
    sw, controller = _switch(below=True)
    with pytest.raises(HomeAssistantError, match="Target SOC to 20 % or more"):
        asyncio.run(sw.async_turn_on())
    assert sw.is_on is False
    controller.set_enabled.assert_not_called()
    sw.async_write_ha_state.assert_not_called()


def test_turning_the_limit_on_from_the_minimum_works() -> None:
    sw, controller = _switch(below=False)
    asyncio.run(sw.async_turn_on())
    assert sw.is_on is True
    controller.set_enabled.assert_called_with(True)


def test_a_target_set_below_the_minimum_turns_the_limit_off_and_says_why() -> None:
    sw, controller = _switch(below=False)
    asyncio.run(sw.async_turn_on())
    controller.set_enabled.reset_mock()
    controller.target_below_minimum = True
    controller.target_soc = 5
    sw._on_target_changed()
    assert sw.is_on is False
    controller.set_enabled.assert_called_once_with(False)
    sw.async_write_ha_state.assert_called()
    [(_, data)] = _logbook(sw)
    assert data["entity_id"] == "switch.eveus_limit_soc_enabled"
    assert data["message"] == "turned off: Target SOC 5 % is below 20 %"


def test_a_target_change_leaves_a_limit_that_is_off_alone() -> None:
    sw, controller = _switch(below=True)
    sw._on_target_changed()
    controller.set_enabled.assert_not_called()
    sw.async_write_ha_state.assert_not_called()
    assert _logbook(sw) == []


def test_raising_the_target_again_does_not_turn_the_limit_on() -> None:
    sw, controller = _switch(below=False)
    asyncio.run(sw.async_turn_on())
    controller.target_below_minimum = True
    controller.target_soc = 5
    sw._on_target_changed()
    controller.target_below_minimum = False
    controller.target_soc = 80
    sw._on_target_changed()
    assert sw.is_on is False


def test_a_limit_restored_on_with_a_target_below_the_minimum_turns_off() -> None:
    # An entry upgraded with Target SOC 0 %, which never stopped a charge.
    sw, controller = _switch(below=True, on=True)
    controller.target_soc = 0
    asyncio.run(sw.async_added_to_hass())
    assert sw.is_on is False
    controller.set_enabled.assert_called_with(False)
    [(_, data)] = _logbook(sw)
    assert data["message"] == "turned off: Target SOC 0 % is below 20 %"


def test_a_limit_restored_on_with_a_usable_target_stays_on() -> None:
    sw, controller = _switch(below=False, on=True)
    asyncio.run(sw.async_added_to_hass())
    assert sw.is_on is True
    assert _logbook(sw) == []


def test_the_switch_follows_target_soc_changes(monkeypatch) -> None:
    connected = []
    monkeypatch.setattr(
        "custom_components.eveus.switch.async_dispatcher_connect",
        lambda hass, signal, target: connected.append((signal, target)) or (lambda: None),
    )
    sw, _ = _switch(below=False)
    asyncio.run(sw.async_added_to_hass())
    assert connected == [(soc_update_signal("entry1"), sw._on_target_changed)]
