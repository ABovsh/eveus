"""Audit batch B3: the SOC-limit switch against "Disable limits" and restarts."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from conftest import EveusTestUpdater, SnapshotBackedMock, disable_state_writes
from custom_components.eveus import soc_limit, switch as switch_module
from custom_components.eveus.common_base import BaseEveusEntity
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


@pytest.fixture
def master_and_soc(monkeypatch):
    from test_soc_limit import _calc, _make as make_controller

    updater = EveusTestUpdater(
        {"state": 4, "sessionEnergy": 29.99, "evseEnabled": 0, "suspendLimits": 0}
    )
    updater.polls_started = 1
    controller, _, _ = make_controller(_calc(), updater)
    updater.config_entry.runtime_data = SimpleNamespace(soc_limit=controller)
    description = next(d for d in SWITCH_DESCRIPTIONS if d.command == "suspendLimits")
    master = BaseSwitchEntity(updater, description, 1)
    local = EveusSocLimitSwitch(updater, controller)
    monkeypatch.setattr(BaseEveusEntity, "async_added_to_hass", AsyncMock())
    monkeypatch.setattr(switch_module, "async_dispatcher_connect", MagicMock())
    local.async_get_last_state = AsyncMock(return_value=None)
    local.async_get_last_extra_data = AsyncMock(return_value=None)
    for entity in (master, local):
        disable_state_writes(entity)
    asyncio.run(local.async_added_to_hass())
    asyncio.run(local.async_turn_on())
    return updater, controller, master, local


@pytest.mark.parametrize("sample_on", [False, True], ids=["between_polls", "sampled"])
def test_accepted_master_toggle_leaves_soc_off_until_user_enables_it(master_and_soc, sample_on):
    updater, controller, master, local = master_and_soc
    asyncio.run(master.async_turn_on())
    if sample_on:
        updater.polls_started += 1
        updater.data["suspendLimits"] = 1
        local._handle_coordinator_update()
        controller.process()
    asyncio.run(master.async_turn_off())
    assert updater.commands == [("suspendLimits", 1), ("suspendLimits", 0)]

    updater.polls_started += 1
    updater.data.update(suspendLimits=0, sessionEnergy=30)
    local._handle_coordinator_update()
    controller.process()
    assert (local.is_on, controller.enabled, updater.commands[2:]) == (False, False, [])

    asyncio.run(local.async_turn_on())
    controller.process()
    assert local.is_on and controller.enabled
    assert updater.commands[2:] == [("evseEnabled", 1)]



def test_prewrite_sample_cannot_undo_an_explicit_soc_reenable(master_and_soc):
    updater, controller, master, local = master_and_soc
    asyncio.run(master.async_turn_on())
    assert not local.is_on
    asyncio.run(local.async_turn_on())

    # The old off snapshot lands; a later read of on confirms the same write.
    local.async_write_ha_state = MagicMock()
    local._handle_coordinator_update()
    updater.polls_started += 1
    updater.data["suspendLimits"] = 1
    local._handle_coordinator_update()
    assert local.is_on and controller.enabled
    local.async_write_ha_state.assert_not_called()


def test_a_late_reading_after_turning_the_limits_back_on_keeps_the_soc_limit(master_and_soc, monkeypatch):
    """The charger can answer with the flag from before an accepted write for
    a moment. Read as "Disable limits" just switched on, it turned off the SOC
    limit the user had enabled again, and the charge ran past the target."""
    clock = [1000.0]
    monkeypatch.setattr(soc_limit.time, "monotonic", lambda: clock[0])
    updater, controller, master, local = master_and_soc

    def poll(suspended: int, after: float) -> None:
        clock[0] += after
        updater.polls_started += 1
        updater.data["suspendLimits"] = suspended
        local._handle_coordinator_update()
        controller.process()

    asyncio.run(master.async_turn_on())
    poll(1, 30)
    asyncio.run(master.async_turn_off())
    asyncio.run(local.async_turn_on())
    poll(1, 1)
    assert local.is_on
    assert controller.enabled
    poll(0, 3)
    assert local.is_on
    assert controller.enabled
    poll(1, 60)  # switched on in the charger's app
    assert not local.is_on
    assert not controller.enabled


def test_a_contrary_reading_that_stays_is_believed(master_and_soc, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(soc_limit.time, "monotonic", lambda: clock[0])
    updater, controller, master, local = master_and_soc
    asyncio.run(master.async_turn_off())
    updater.polls_started += 1
    updater.data["suspendLimits"] = 1
    clock[0] += soc_limit.MASTER_SETTLE_SECONDS - 0.1
    local._handle_coordinator_update()
    assert local.is_on
    clock[0] += 0.1
    local._handle_coordinator_update()
    assert not local.is_on
    assert not controller.enabled


def test_a_late_reading_after_disabling_the_limits_does_not_let_a_stop_through(master_and_soc, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(soc_limit.time, "monotonic", lambda: clock[0])
    updater, controller, master, local = master_and_soc
    asyncio.run(master.async_turn_on())
    asyncio.run(local.async_turn_on())
    updater.commands.clear()
    updater.polls_started += 1
    clock[0] += 1
    updater.data.update(suspendLimits=0, sessionEnergy=35)
    local._handle_coordinator_update()
    controller.process()
    assert updater.commands == []
