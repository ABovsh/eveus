"""Audit batch B3: the SOC-limit switch against "Disable limits" and restarts."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from conftest import SnapshotBackedMock
from custom_components.eveus.soc_limit import SocLimitController
from custom_components.eveus.switch import BaseSwitchEntity, EveusSocLimitSwitch, SWITCH_DESCRIPTIONS


def _make(*, on: bool, was_suspended=None, suspend_limits=None):
    controller = MagicMock()
    updater = SnapshotBackedMock()
    updater.config_entry = MagicMock()
    updater.data = {} if suspend_limits is None else {"suspendLimits": suspend_limits}
    sw = EveusSocLimitSwitch(updater, controller, device_number=1)
    sw.hass = MagicMock()
    sw.async_write_ha_state = MagicMock()
    sw.async_get_last_state = AsyncMock(
        return_value=SimpleNamespace(state="on" if on else "off")
    )
    extra = (
        None
        if was_suspended is None
        else SimpleNamespace(as_dict=lambda: {"was_suspended": was_suspended})
    )
    sw.async_get_last_extra_data = AsyncMock(return_value=extra)
    return sw, controller


def test_f078_a_limit_turned_on_again_survives_a_restart_with_disable_all_on():
    # Disable all was on before the restart and still is: nothing changed, so
    # the SOC limit the user turned on again stays on.
    sw, controller = _make(on=True, was_suspended=True, suspend_limits=1)
    asyncio.run(sw.async_added_to_hass())
    sw._handle_coordinator_update()
    assert sw.is_on is True
    controller.set_enabled.assert_called_with(True)


def test_f078_first_reading_after_a_start_without_memory_does_not_switch_off():
    # No remembered state (first start after an update): the first reading only
    # seeds the memory, also when the poll arrives after the entity was added.
    sw, _ = _make(on=True)
    asyncio.run(sw.async_added_to_hass())
    sw._updater.data = {"suspendLimits": 1}
    sw._handle_coordinator_update()
    assert sw.is_on is True
    assert sw._was_suspended is True


def test_f078_disable_all_turned_on_while_home_assistant_was_away_turns_the_limit_off():
    sw, controller = _make(on=True, was_suspended=False, suspend_limits=1)
    asyncio.run(sw.async_added_to_hass())
    assert sw.is_on is False
    controller.set_enabled.assert_called_with(False)


def test_f078_the_master_state_is_kept_with_the_restore_data():
    sw, _ = _make(on=True, suspend_limits=0)
    asyncio.run(sw.async_added_to_hass())
    assert sw.extra_restore_state_data.as_dict() == {"was_suspended": False}


def test_f018_the_switch_hands_the_stored_latch_to_the_controller_after_enabling():
    sw, controller = _make(on=True)
    calls = []
    controller.set_enabled.side_effect = lambda value: calls.append(("set_enabled", value))
    controller.restore_latch.side_effect = lambda: calls.append(("restore_latch",))
    asyncio.run(sw.async_added_to_hass())
    assert calls == [("set_enabled", True), ("restore_latch",)]


def test_f034_an_accepted_disable_limits_write_reaches_the_soc_limit():
    controller = MagicMock(spec=SocLimitController)
    updater = SnapshotBackedMock()
    updater.config_entry = SimpleNamespace(
        entry_id="e1", runtime_data=SimpleNamespace(soc_limit=controller)
    )
    description = next(d for d in SWITCH_DESCRIPTIONS if d.command == "suspendLimits")
    switch = BaseSwitchEntity(updater, description, 1)
    switch._set_optimistic_value(True)
    controller.note_limits_suspended.assert_called_once_with(True)
    switch._set_optimistic_value(False)
    controller.note_limits_suspended.assert_called_with(False)


def test_f034_other_switches_do_not_touch_the_soc_limit():
    controller = MagicMock(spec=SocLimitController)
    updater = SnapshotBackedMock()
    updater.config_entry = SimpleNamespace(
        entry_id="e1", runtime_data=SimpleNamespace(soc_limit=controller)
    )
    description = next(d for d in SWITCH_DESCRIPTIONS if d.command == "groundCtrl")
    BaseSwitchEntity(updater, description, 1)._set_optimistic_value(True)
    controller.note_limits_suspended.assert_not_called()
