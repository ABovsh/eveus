"""Audit batch B3: the SOC stop's latch, confirmation and event."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from custom_components.eveus import number, soc_limit
from conftest import HelperHass
from test_soc_autofill import CAR_SOC, _build, _reload
from test_soc_limit import _calc, _confirm, _make, _updater


class _SharedStore:
    """Home Assistant's ``Store``: one file per key, shared by every instance."""

    files: dict[str, Any] = {}

    def __init__(self, hass: Any, version: int, key: str) -> None:
        self.key = key

    async def async_load(self) -> Any:
        return _SharedStore.files.get(self.key)

    async def async_save(self, data: Any) -> None:
        _SharedStore.files[self.key] = dict(data)

    async def async_remove(self) -> None:
        _SharedStore.files.pop(self.key, None)


@pytest.fixture(autouse=True)
def _store(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(soc_limit, "Store", _SharedStore)
    monkeypatch.setattr(_SharedStore, "files", {})


def _with_entry(updater):
    updater.config_entry = SimpleNamespace(entry_id="e1")
    return updater


def _stopped_and_latched(updater):
    """A controller whose Stop was confirmed at 80 % with the latch stored."""
    ctrl, scheduled, events = _make(_calc(target=80, initial=20, cap=50, corr=0), updater)
    asyncio.run(ctrl.async_load())
    ctrl.set_enabled(True)
    ctrl.restore_latch()
    ctrl.process()
    _confirm(updater)
    ctrl.process()
    assert len(events) == 1
    return ctrl, scheduled, events


def _reloaded(updater, *, enabled=True):
    ctrl, scheduled, events = _make(_calc(target=80, initial=20, cap=50, corr=0), updater)
    asyncio.run(ctrl.async_load())
    ctrl.set_enabled(enabled)
    ctrl.restore_latch()
    return ctrl, scheduled, events


def test_f018_a_resumed_charge_is_not_stopped_again_after_a_reload():
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    ctrl, _, _ = _stopped_and_latched(updater)
    asyncio.run(ctrl.async_shutdown())  # the reload tears the controller down
    updater.data = {**updater.data, "evseEnabled": 0, "sessionEnergy": 31.0, "sessionTime": 900}
    new, scheduled, events = _reloaded(updater)
    new.process()
    new.process()
    assert scheduled == []
    assert events == []
    assert updater.send_command.await_count == 1


def test_f018_a_higher_target_after_a_reload_still_stops():
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    ctrl, _, _ = _stopped_and_latched(updater)
    asyncio.run(ctrl.async_shutdown())
    updater.data = {**updater.data, "evseEnabled": 0, "sessionEnergy": 34.5}
    new, scheduled, _ = _reloaded(updater)
    new._calc.set_value("target_soc", 85)
    new.process()
    assert len(scheduled) == 1


def test_f018_unplugging_forgets_the_stored_latch():
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    ctrl, _, _ = _stopped_and_latched(updater)
    assert _SharedStore.files
    updater.data = {"state": 1, "sessionEnergy": 0.0, "evseEnabled": 0, "suspendLimits": 0}
    ctrl.process()
    assert not any(record.get("target") for record in _SharedStore.files.values())


def test_f018_turning_the_limit_off_forgets_the_stored_latch():
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    ctrl, _, _ = _stopped_and_latched(updater)
    ctrl.set_enabled(False)
    assert not any(record.get("target") for record in _SharedStore.files.values())


def test_f018_a_switch_restored_off_discards_the_stored_latch():
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    _stopped_and_latched(updater)
    new, _, _ = _reloaded(updater, enabled=False)
    assert not any(record.get("target") for record in _SharedStore.files.values())
    assert new._confirmed_target is None


def test_f018_a_new_session_while_home_assistant_was_down_stops_again():
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    updater.data["sessionTime"] = 600
    _stopped_and_latched(updater)
    # Home Assistant was down over an unplug and a new plug-in: counters restart.
    updater.data = {**updater.data, "evseEnabled": 0, "sessionEnergy": 29.0, "sessionTime": 30}
    new, scheduled, _ = _reloaded(updater)
    new.process()  # the counters went down against the stored ones: a new session
    assert new._confirmed_target is None
    assert scheduled == []
    updater.data = {**updater.data, "sessionEnergy": 30.0}
    new.process()  # the target again
    assert len(scheduled) == 1
    assert updater.send_command.await_count == 2


@pytest.mark.parametrize(
    "stored", ["junk", {"target": "80"}, {"target": True}, {"target": float("nan")}, {"target": 0}, {"target": 101}]
)
def test_f018_a_damaged_stored_latch_is_ignored(stored):
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    _SharedStore.files["eveus_soc_limit_e1"] = stored
    new, _, _ = _reloaded(updater)
    assert new._confirmed_target is None


def test_f018_unloading_keeps_the_stored_latch():
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    ctrl, _, _ = _stopped_and_latched(updater)
    asyncio.run(ctrl.async_shutdown())
    assert _SharedStore.files["eveus_soc_limit_e1"]["target"] == 80


def test_home_assistant_stopping_saves_the_last_session_clock():
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    ctrl, _, _ = _stopped_and_latched(updater)
    updater.data = {**updater.data, "sessionTime": 5000}
    ctrl.process()
    asyncio.run(ctrl.async_save_at_stop())
    assert _SharedStore.files["eveus_soc_limit_e1"]["session_time"] == 5000


@pytest.mark.parametrize("save", ["async_save_at_stop", "async_shutdown"])
def test_a_stop_that_was_only_queued_is_not_saved(save):
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    ctrl, _, _ = _make(_calc(target=80, initial=20, cap=50, corr=0), updater)
    asyncio.run(ctrl.async_load())
    ctrl._pending = (80, 80.0)
    asyncio.run(getattr(ctrl, save)())
    assert _SharedStore.files == {}


def _lost_reply_updater():
    """send_command that retries after a timeout, then gives up unanswered."""
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))

    async def send(_cmd, _val, *, preflight=None, **_kw):
        for _attempt in range(2):
            if preflight is not None and not preflight():
                return False
        updater.command_reply_lost = True
        return False

    updater.send_command = AsyncMock(side_effect=send)
    return updater


def test_a_stop_whose_retry_is_vetoed_after_a_lost_reply_is_kept_for_confirmation():
    """Ultrareview 2026-11-30: the first attempt went out and timed out, the
    retry was vetoed (a poll failed meanwhile). The Stop may have taken effect,
    as the command manager's reply_lost says: keep it for the next poll."""
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))

    async def send(_cmd, _val, *, preflight=None, **_kw):
        assert preflight()  # first attempt goes out, no reply
        updater.last_update_success = False
        assert preflight() is False  # the retry is vetoed
        updater.last_update_success = True
        updater.command_reply_lost = True
        return False

    updater.send_command = AsyncMock(side_effect=send)
    ctrl, _, events = _make(_calc(target=80, initial=20, cap=50, corr=0), updater)
    ctrl.set_enabled(True)
    ctrl.process()
    assert ctrl._pending is not None
    _confirm(updater)
    ctrl.process()
    assert [data["target_soc"] for _, data in events] == [80]


def test_a_stop_answered_with_server_errors_to_the_end_is_kept_like_a_lost_reply():
    """The command manager counts a 5xx to the end of the retries as unknown."""
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))

    async def send(_cmd, _val, *, preflight=None, **_kw):
        assert preflight()
        updater.command_reply_lost = True
        return False

    updater.send_command = AsyncMock(side_effect=send)
    ctrl, _, _events = _make(_calc(target=80, initial=20, cap=50, corr=0), updater)
    ctrl.set_enabled(True)
    ctrl.process()
    assert ctrl._pending is not None


def test_f104_a_stop_with_a_lost_reply_is_reported_when_the_poll_shows_it_took_effect():
    updater = _lost_reply_updater()
    ctrl, _, events = _make(_calc(target=80, initial=20, cap=50, corr=0), updater)
    ctrl.set_enabled(True)
    ctrl.process()  # the Stop went out, the reply never came
    assert ctrl._pending is not None
    _confirm(updater)
    ctrl.process()
    assert [data["target_soc"] for _, data in events] == [80]
    assert ctrl._confirmed_target == 80


def test_f104_an_unanswered_stop_is_sent_again_while_the_charger_keeps_charging():
    updater = _lost_reply_updater()
    ctrl, scheduled, events = _make(_calc(target=80, initial=20, cap=50, corr=0), updater)
    ctrl.set_enabled(True)
    ctrl.process()
    ctrl.process()
    assert len(scheduled) == 2
    assert events == []


def test_f104_a_stop_refused_outright_is_not_kept_for_confirmation():
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))

    async def refused(_cmd, _val, *, preflight=None, **_kw):
        assert preflight()  # one attempt, answered with an HTTP 4xx
        assert preflight()  # even a second pass is no lost reply
        updater.command_reply_lost = False
        return False

    updater.send_command = AsyncMock(side_effect=refused)
    ctrl, _, events = _make(_calc(target=80, initial=20, cap=50, corr=0), updater)
    ctrl.set_enabled(True)
    ctrl.process()
    assert ctrl._pending is None
    _confirm(updater)  # the user stops it from the app
    ctrl.process()
    assert events == []


def test_f027_a_stop_vetoed_before_the_wire_is_not_credited_to_the_limit():
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))

    async def vetoed(_cmd, _val, *, preflight=None, **_kw):
        updater.data = {**updater.data, "evseEnabled": 1}  # stopped from the app
        assert preflight() is False
        return False

    updater.send_command = AsyncMock(side_effect=vetoed)
    ctrl, _, events = _make(_calc(target=80, initial=20, cap=50, corr=0), updater)
    ctrl.set_enabled(True)
    ctrl.process()
    ctrl.process()
    assert events == []
    assert ctrl._confirmed_target is None


def test_f026_raising_the_target_after_the_stop_took_effect_still_reports_it():
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    calc = _calc(target=80, initial=20, cap=50, corr=0)
    ctrl, _, events = _make(calc, updater)
    ctrl.set_enabled(True)
    ctrl.process()
    calc.set_value("target_soc", 90)
    _confirm(updater)
    ctrl.process()
    assert [data["target_soc"] for _, data in events] == [80]


def test_f039_the_event_reports_the_exact_target():
    updater = _with_entry(_updater(state=4, session_energy=32.5, ev=0))
    ctrl, _, events = _make(_calc(target=82.5, initial=20, cap=50, corr=0), updater)
    ctrl.set_enabled(True)
    ctrl.process()
    _confirm(updater)
    ctrl.process()
    assert events[0][1]["target_soc"] == 82.5


def test_f034_an_accepted_disable_limits_write_holds_back_a_queued_stop():
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    ctrl, _, _ = _make(_calc(target=80, initial=20, cap=50, corr=0), updater)
    ctrl.set_enabled(True)
    generation = ctrl._generation
    assert ctrl._stop_still_due(generation) is True
    updater.polls_started = 7
    ctrl.note_limits_suspended(True)  # accepted, the next poll has not shown it
    assert ctrl._stop_still_due(generation) is False
    updater.polls_started = 8
    updater.data["suspendLimits"] = 1
    ctrl.process()  # the poll that shows it ends the interim hold
    assert ctrl._suspend_write_accepted is False


def test_review_b6_a_poll_already_running_at_the_write_keeps_the_hold():
    """A poll that started before the accepted write read the charger before
    it: its snapshot still says the limits are on, so it must not end the hold
    and let the SOC stop through."""
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    ctrl, _, _ = _make(_calc(target=80, initial=20, cap=50, corr=0), updater)
    ctrl.set_enabled(True)
    generation = ctrl._generation
    updater.polls_started = 7  # poll 7 is in flight
    ctrl.note_limits_suspended(True)
    ctrl.process()  # poll 7 lands, read before the write
    assert ctrl._suspend_write_accepted is True
    assert ctrl._stop_still_due(generation) is False
    updater.polls_started = 8
    updater.data["suspendLimits"] = 1
    ctrl.process()
    assert ctrl._suspend_write_accepted is False


def test_f023_a_replug_missed_after_an_early_stop_is_a_new_plug_in():
    # Stop at once: the car is already at the target when the session starts.
    updater = _with_entry(_updater(state=4, session_energy=0.05, ev=0))
    updater.data["sessionTime"] = 20
    ctrl, scheduled, events = _make(_calc(target=80, initial=80, cap=50, corr=0), updater)
    ctrl.set_enabled(True)
    ctrl.process()
    _confirm(updater)
    ctrl.process()
    assert len(events) == 1
    # The user resumes and charges on; the counters keep growing.
    updater.data = {**updater.data, "evseEnabled": 0, "sessionEnergy": 3.0, "sessionTime": 900}
    ctrl.process()
    # Unplug and plug-in fall between two polls: a new session at 60 s / 0.1 kWh.
    updater.data = {**updater.data, "sessionEnergy": 0.1, "sessionTime": 60}
    ctrl.process()
    assert len(scheduled) == 2


def test_f018_forgetting_the_latch_writes_an_empty_record_rather_than_removing_the_file(monkeypatch):
    """A removal is not ordered behind a save still on its way to the disk."""
    removed = []

    async def _remove(self):
        removed.append(self.key)

    monkeypatch.setattr(_SharedStore, "async_remove", _remove)
    updater = _with_entry(_updater())
    ctrl, _, _ = _stopped_and_latched(updater)
    ctrl.set_enabled(False)
    asyncio.run(asyncio.sleep(0))
    assert removed == []
    assert not any(record.get("target") for record in _SharedStore.files.values())



def test_the_updater_reports_the_command_managers_lost_reply() -> None:
    """The SOC stop reads this property; it must mirror the command manager."""
    from custom_components.eveus.common_network import EveusUpdater

    manager = SimpleNamespace(reply_lost=True)
    fake = SimpleNamespace(_command_manager=manager)
    assert EveusUpdater.command_reply_lost.fget(fake) is True
    manager.reply_lost = False
    assert EveusUpdater.command_reply_lost.fget(fake) is False


# C1: a latch must not outlive its plug-in when the unplug went unseen. REVE's
# session clock runs on through a Stop (live 2026-12-04: 105 s of Stop, +105 s),
# so after a gap in the samples it must have advanced by the time that passed.


@pytest.fixture
def _wall(monkeypatch: pytest.MonkeyPatch):
    now = [1_000_000.0]
    monkeypatch.setattr(soc_limit, "_wall_clock", lambda: now[0])
    monkeypatch.setattr(soc_limit, "time", SimpleNamespace(monotonic=lambda: now[0]))
    return now


def _reve(updater):
    updater.firmware_family = soc_limit.FAMILY_REVE
    return updater


def test_c1_a_new_plug_in_during_an_outage_is_stopped_on_reve(_wall):
    updater = _reve(_with_entry(_updater(state=4, session_energy=30.0, ev=0)))
    updater.data["sessionTime"] = 600
    ctrl, scheduled, _ = _stopped_and_latched(updater)
    # Two hours without a reading; meanwhile another plug-in charged further
    # than the last one, so neither counter went down.
    _wall[0] += 7200
    updater.data = {**updater.data, "evseEnabled": 0, "sessionEnergy": 34.0, "sessionTime": 900}
    ctrl.process()
    assert ctrl._confirmed_target is None
    assert updater.send_command.await_count == 2


def test_c1_the_same_plug_in_after_an_outage_keeps_the_latch_on_reve(_wall):
    updater = _reve(_with_entry(_updater(state=4, session_energy=30.0, ev=0)))
    updater.data["sessionTime"] = 600
    ctrl, scheduled, _ = _stopped_and_latched(updater)
    _wall[0] += 7200
    updater.data = {**updater.data, "evseEnabled": 0, "sessionEnergy": 34.0, "sessionTime": 600 + 7200}
    ctrl.process()
    assert ctrl._confirmed_target == 80
    assert updater.send_command.await_count == 1


def test_c1_a_forward_wall_clock_step_does_not_rearm_the_same_plug_in(_wall, monkeypatch):
    elapsed = [100.0]
    monkeypatch.setattr(soc_limit.time, 'monotonic', lambda: elapsed[0])
    updater = _reve(_with_entry(_updater(state=4, session_energy=30.0, ev=0)))
    updater.data['sessionTime'] = 600
    ctrl, _, _ = _stopped_and_latched(updater)

    _wall[0] += 600
    elapsed[0] += 30
    updater.data.update(evseEnabled=0, sessionEnergy=31.0, sessionTime=630)
    ctrl.process()

    updater.send_command.assert_awaited_once()
    assert ctrl._confirmed_target == 80


def test_c1_short_gaps_are_left_to_the_counters(_wall):
    updater = _reve(_with_entry(_updater(state=4, session_energy=30.0, ev=0)))
    updater.data["sessionTime"] = 600
    ctrl, scheduled, _ = _stopped_and_latched(updater)
    _wall[0] += 240  # a few missed polls; the session clock is not checked
    updater.data = {**updater.data, "evseEnabled": 0, "sessionEnergy": 31.0, "sessionTime": 620}
    ctrl.process()
    assert ctrl._confirmed_target == 80


def test_c1_classic_chargers_keep_the_latch(_wall):
    """Whether a classic charger's clock runs through a Stop is not known."""
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    updater.data["sessionTime"] = 600
    ctrl, scheduled, _ = _stopped_and_latched(updater)
    _wall[0] += 7200
    updater.data = {**updater.data, "evseEnabled": 0, "sessionEnergy": 34.0, "sessionTime": 900}
    ctrl.process()
    assert ctrl._confirmed_target == 80
    assert updater.send_command.await_count == 1


def test_c1_a_new_plug_in_while_home_assistant_was_down_is_stopped_on_reve(_wall):
    updater = _reve(_with_entry(_updater(state=4, session_energy=30.0, ev=0)))
    updater.data["sessionTime"] = 600
    ctrl, _, _ = _stopped_and_latched(updater)
    asyncio.run(ctrl.async_shutdown())
    _wall[0] += 7200
    updater.data = {**updater.data, "evseEnabled": 0, "sessionEnergy": 34.0, "sessionTime": 900}
    new, scheduled, _ = _reloaded(updater)
    new.process()
    assert new._confirmed_target is None
    assert updater.send_command.await_count == 2  # the first plug-in's, then this one's


def test_c1_the_same_plug_in_after_a_restart_keeps_the_latch_on_reve(_wall):
    updater = _reve(_with_entry(_updater(state=4, session_energy=30.0, ev=0)))
    updater.data["sessionTime"] = 600
    ctrl, _, _ = _stopped_and_latched(updater)
    asyncio.run(ctrl.async_shutdown())
    _wall[0] += 7200
    updater.data = {**updater.data, "evseEnabled": 0, "sessionEnergy": 34.0, "sessionTime": 600 + 7190}
    new, scheduled, _ = _reloaded(updater)
    new.process()
    assert new._confirmed_target == 80
    assert updater.send_command.await_count == 1


def test_c1_a_latch_stored_before_the_clock_stamp_is_kept(_wall):
    """A latch written by the previous version has no stamp: no check."""
    updater = _reve(_with_entry(_updater(state=4, session_energy=30.0, ev=0)))
    _SharedStore.files["eveus_soc_limit_e1"] = {"target": 80, "energy": 30.0, "session_time": 600}
    updater.data = {**updater.data, "evseEnabled": 0, "sessionEnergy": 34.0, "sessionTime": 900}
    new, scheduled, _ = _reloaded(updater)
    new.process()
    assert new._confirmed_target == 80


def _clock_ctrl(_wall, *, pending=600.0):
    """A REVE controller holding a live session-clock sample stamped now."""
    updater = _reve(_with_entry(_updater(state=4, session_energy=30.0, ev=0)))
    ctrl, _, _ = _make(_calc(target=80), updater)
    ctrl._remember_session_time(pending)
    return ctrl


@pytest.mark.parametrize(
    ("gap", "advance", "fell_behind"),
    [
        (300, 0, False),  # the gap check starts above 5 minutes
        (301, 0, True),
        (3000, 2730, False),  # 3000 s less 120 s and 5 % of the gap
        (3000, 2729, True),
        (3000, 2800, False),  # the slack grows with the gap, not against it
    ],
)
def test_c1_the_session_clock_must_keep_up_with_the_gap(_wall, gap, advance, fell_behind):
    ctrl = _clock_ctrl(_wall)
    _wall[0] += gap
    assert ctrl._clock_fell_behind(600.0 + advance) is fell_behind


@pytest.mark.parametrize(
    ("gap", "advance", "fell_behind"),
    [
        (60, 0, False),
        (61, 0, True),
        (1000, 920, False),  # 1000 s less 30 s and 5 % of the gap
        (1000, 919, True),
    ],
)
def test_c1_after_a_restart_a_short_gap_already_tells(_wall, gap, advance, fell_behind):
    """The stored clock is that of the Stop, so the counters alone can miss a new session."""
    ctrl = _clock_ctrl(_wall)
    ctrl._session_time_monotonic = None  # as restored from storage
    _wall[0] += gap
    assert ctrl._clock_fell_behind(600.0 + advance) is fell_behind


def test_c1_only_the_clock_advance_counts_not_its_reading(_wall):
    ctrl = _clock_ctrl(_wall, pending=5000.0)
    _wall[0] += 3000
    assert ctrl._clock_fell_behind(5010.0) is True


def test_c1_a_poll_without_a_clock_proves_nothing(_wall):
    ctrl = _clock_ctrl(_wall)
    _wall[0] += 7200
    assert ctrl._clock_fell_behind(None) is False


def test_c1_clearing_the_sample_clears_its_stamps(_wall):
    ctrl = _clock_ctrl(_wall)
    ctrl._remember_session_time(None)
    assert (ctrl._pending_session_time, ctrl._session_time_at, ctrl._session_time_monotonic) == (None, None, None)


def _reve_poll(updater, clock, energy, *, state=4):
    """Feed the same decoded GraphQL measurements used by a REVE poll."""
    from custom_components.eveus.reve import normalize_reve_payload
    from custom_components.eveus.reve_fields import station_to_main

    fixture = Path(__file__).with_name("fixtures") / "reve_graphql_station.json"
    station = json.loads(fixture.read_text(encoding="utf-8"))["data"]["stationData"]
    station.update(stationState=state, stationSubState=0, chargingCommand=2 if state == 3 else 1)
    station["session"].update(sessionTime=clock, sessionEnergy=energy)
    updater.firmware_family = soc_limit.FAMILY_REVE
    updater.session_energy_measured = True
    updater.stop_readback = True
    updater.data, updater.unsupported_fields = normalize_reve_payload(
        station_to_main(station), None, charging_command=station["chargingCommand"],
    )


def _load_car_controller(updater, calc):
    calc.set_value("target_soc", 80)
    controller, _, events = _make(calc, updater)
    updater.config_entry.runtime_data = SimpleNamespace(soc_limit=controller)
    asyncio.run(controller.async_load())
    controller.set_enabled(True)
    controller.restore_latch()
    return controller, events


@pytest.mark.parametrize(
    ("clock", "reseed"),
    [(620, True), (590, True), (7805, False)],
    ids=["missed_replug", "clock_rollback", "continuing"],
)
def test_restored_reve_session_reads_car_before_enforcing_soc(_wall, monkeypatch, clock, reseed):
    monkeypatch.setattr(number.BaseEveusEntity, "_maybe_finalize_device_info", lambda self: None)
    monkeypatch.setattr(number, "async_dispatcher_send", lambda *args: None)
    initial, updater, calc = _build(car_soc=80, capacity=50, correction=0)
    _reve_poll(updater, 600, 0.5)
    initial._handle_coordinator_update()
    controller, events = _load_car_controller(updater, calc)
    controller.process()
    assert updater.commands == [("evseEnabled", 1)]
    _reve_poll(updater, 605, 0.5, state=3)
    initial._handle_coordinator_update()
    controller.process()
    assert len(events) == 1
    stored = initial.extra_restore_state_data.as_dict()
    asyncio.run(controller.async_shutdown())

    _wall[0] += 7200
    restored, updater, calc = _build(car_soc=55, capacity=50, correction=0)
    _reve_poll(updater, clock, 0.5)
    controller, _ = _load_car_controller(updater, calc)
    _reload(
        restored, monkeypatch, restored_value=stored["native_value"], seeded=stored["seeded"],
        session_time=stored["session_time"], session_energy=stored["session_energy"],
    )
    assert controller._confirmed_target == 80
    controller.process()

    assert (restored.native_value, updater.commands) == (54 if reseed else 79, [])
    assert controller._confirmed_target == (None if reseed else 80)


@pytest.mark.parametrize("fallback_first", [False, True], ids=["measured_start", "fallback_start"])
def test_restored_reve_session_without_a_stop_latch_reseeds_soc(_wall, monkeypatch, fallback_first):
    monkeypatch.setattr(number, "time", SimpleNamespace(time=lambda: _wall[0], monotonic=time.monotonic))
    monkeypatch.setattr(number.BaseEveusEntity, "_maybe_finalize_device_info", lambda self: None)
    monkeypatch.setattr(number, "async_dispatcher_send", lambda *args: None)
    initial, updater, calc = _build(car_soc=79, capacity=50, correction=0)
    _reve_poll(updater, 600, 0.5)
    initial._handle_coordinator_update()
    controller, _ = _load_car_controller(updater, calc)
    controller.process()
    assert initial.native_value == 78
    assert updater.commands == []
    assert not _SharedStore.files
    stored = initial.extra_restore_state_data.as_dict()
    asyncio.run(controller.async_shutdown())

    _wall[0] += 7200
    restored, updater, calc = _build(car_soc=45, capacity=50, correction=0)
    _reve_poll(updater, 600 if fallback_first else 1800, 0.5 if fallback_first else 1.5)
    updater.session_energy_measured = not fallback_first
    controller, _ = _load_car_controller(updater, calc)
    _reload(
        restored, monkeypatch, restored_value=stored["native_value"], seeded=stored["seeded"],
        session_time=stored["session_time"], session_energy=stored["session_energy"],
        session_time_at=stored.get("session_time_at"),
    )
    if fallback_first:
        assert restored.native_value == 78
        assert restored.extra_restore_state_data.as_dict()["session_time_at"] == stored["session_time_at"]
        controller.process()
        assert updater.commands == []
        _wall[0] += 60
        _reve_poll(updater, 1860, 1.5)
        restored._handle_coordinator_update()
    controller.process()

    assert (restored.native_value, calc.get_soc_percent_exact(1.5), updater.commands) == (42, 45, [])


@pytest.mark.parametrize("boundary", ["continuing", "counter_reset", "unplug"])
def test_reve_soc_stop_across_a_session_boundary(_wall, monkeypatch, boundary):
    monkeypatch.setattr(number.BaseEveusEntity, "_maybe_finalize_device_info", lambda self: None)
    monkeypatch.setattr(number, "async_dispatcher_send", lambda *args: None)
    initial, updater, calc = _build(car_soc=80, capacity=50, correction=0)
    controller, events = _load_car_controller(updater, calc)

    def poll(clock, energy, *, state=4):
        _reve_poll(updater, clock, energy, state=state)
        initial._handle_coordinator_update()
        controller.process()

    poll(600, 0.5)
    poll(605, 0.5, state=3)
    assert len(events) == 1
    poll(810, 0.7)
    assert updater.commands == [("evseEnabled", 1)]

    if boundary == "unplug":
        poll(0, 0, state=2)
        initial.hass = HelperHass({CAR_SOC: 55})
        poll(5, 0)
        assert initial.native_value == 55
        assert updater.commands == [("evseEnabled", 1)]
        poll(400, 12.5)
    elif boundary == "counter_reset":
        # A reset can also be a replug that happened while polls failed.
        updater.available = updater.last_update_success = False
        initial._handle_coordinator_update()
        controller.process()
        updater.available = updater.last_update_success = True
        poll(5, 0)
    else:
        poll(850, 0.7)

    assert updater.commands == [("evseEnabled", 1)] * (1 if boundary == "continuing" else 2)


def _stop_accepted(updater):
    """SOC limit whose Stop the charger accepted; no poll has shown it yet."""
    ctrl, scheduled, events = _make(_calc(target=80, initial=20, cap=50, corr=0), updater)
    asyncio.run(ctrl.async_load())
    ctrl.set_enabled(True)
    ctrl.restore_latch()
    ctrl.process()
    assert ctrl._pending is not None
    assert events == []
    return ctrl, scheduled, events


def _latch_file():
    return _SharedStore.files[soc_limit.soc_limit_store_key("e1")]


def test_a_reload_before_the_stop_is_confirmed_still_reports_it_and_respects_a_resume():
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    ctrl, _, _ = _stop_accepted(updater)
    asyncio.run(ctrl.async_shutdown())
    _confirm(updater)  # the charger obeyed while the entry reloaded
    new, scheduled, events = _reloaded(updater)
    new.process()
    new.process()
    assert [event[1]["target_soc"] for event in events] == [80]
    updater.data = {**updater.data, "state": 4, "evseEnabled": 0, "sessionEnergy": 31.0}
    new.process()
    assert scheduled == []
    assert updater.send_command.await_count == 1
    assert "pending" not in _latch_file()
    assert _latch_file()["target"] == 80


def test_a_restart_before_the_stop_is_confirmed_remembers_it_without_a_shutdown():
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    _stop_accepted(updater)  # the process dies here
    _confirm(updater)
    new, _, events = _reloaded(updater)
    new.process()
    assert len(events) == 1


def test_a_replug_during_the_reload_drops_the_unconfirmed_stop():
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    ctrl, _, _ = _stop_accepted(updater)
    asyncio.run(ctrl.async_shutdown())
    _confirm(updater)
    updater.data = {**updater.data, "sessionEnergy": 0.1}
    new, scheduled, events = _reloaded(updater)
    new.process()
    assert events == []
    assert scheduled == []
    assert _latch_file() == {}


def test_turning_the_limit_off_forgets_an_unconfirmed_stop():
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    ctrl, _, _ = _stop_accepted(updater)
    ctrl.set_enabled(False)
    assert _latch_file() == {}


def test_a_stop_repeated_on_every_poll_is_saved_once(monkeypatch):
    saves = []
    save = _SharedStore.async_save

    async def async_save(self, data):
        saves.append(dict(data))
        await save(self, data)

    monkeypatch.setattr(_SharedStore, "async_save", async_save)
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    ctrl, _, events = _stop_accepted(updater)
    for _ in range(5):  # the charger accepts and keeps charging
        ctrl.process()
    assert updater.send_command.await_count == 6
    assert events == []
    assert len(saves) == 1


@pytest.mark.parametrize("pending", [None, [], [80], ["80", 80], [80, 0], [80, 101], [True, 80], {"a": 1}, [80, 80, 80]])
def test_a_damaged_unconfirmed_stop_is_dropped(pending):
    updater = _with_entry(_updater(state=3, session_energy=30.0, ev=1))
    _SharedStore.files[soc_limit.soc_limit_store_key("e1")] = {"target": None, "pending": pending}
    new, _, events = _reloaded(updater)
    new.process()
    assert events == []
    assert _latch_file() == {}


def test_a_reload_while_the_stop_is_on_the_wire_remembers_it():
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))

    async def reload_mid_flight(_cmd, _value, *, preflight):
        assert preflight()
        await ctrl.async_shutdown()
        return True

    updater.send_command.side_effect = reload_mid_flight
    ctrl, _, _ = _make(_calc(target=80, initial=20, cap=50, corr=0), updater)
    asyncio.run(ctrl.async_load())
    ctrl.set_enabled(True)
    ctrl.restore_latch()
    ctrl.process()
    _confirm(updater)
    new, _, events = _reloaded(updater)
    new.process()
    assert len(events) == 1


def test_unloading_waits_for_the_stop_it_is_saving(monkeypatch):
    # Removing the charger deletes the file right after the unload: a save
    # still running then would land later and leave the file behind.
    done = []

    async def async_save(self, data):
        await asyncio.sleep(0.01)
        done.append(dict(data))

    monkeypatch.setattr(_SharedStore, "async_save", async_save)
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))

    async def scenario():
        hass = SimpleNamespace(async_create_task=asyncio.get_running_loop().create_task)
        ctrl = soc_limit.SocLimitController(hass, updater, _calc(target=80, initial=20, cap=50, corr=0))
        await ctrl.async_load()
        ctrl.set_enabled(True)
        ctrl.process()
        await asyncio.sleep(0.005)  # accepted, its save has begun
        await ctrl.async_shutdown()
        return list(done)

    # The accepted Stop, and the same one with the last session clock.
    assert [record["pending"] for record in asyncio.run(scenario())] == [[80, 80]] * 2


def test_a_repeated_stop_the_charger_refuses_forgets_the_saved_one():
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    ctrl, _, _ = _stop_accepted(updater)
    assert _latch_file()["pending"] == [80, 80]
    updater.send_command.return_value = False
    updater.command_reply_lost = False
    ctrl.process()
    assert _latch_file() == {}


@pytest.mark.parametrize("rearmed", [False, True], ids=["first", "after_off_and_on"])
def test_unloading_before_the_stop_is_sent_saves_nothing(rearmed):
    # Still waiting behind another command: kept, it would claim someone else's Stop.
    updater = _with_entry(_updater(state=4, session_energy=30.0, ev=0))
    held = []

    async def unloaded_in_the_queue(_cmd, _value, *, preflight):
        held.append(ctrl._pending)
        await ctrl.async_shutdown()
        return preflight()

    updater.send_command.side_effect = unloaded_in_the_queue
    updater.command_reply_lost = False
    ctrl, _, _ = _make(_calc(target=80, initial=20, cap=50, corr=0), updater)
    asyncio.run(ctrl.async_load())
    ctrl.set_enabled(True)
    if rearmed:
        ctrl.set_enabled(False)
        ctrl.set_enabled(True)
    ctrl.restore_latch()
    ctrl.process()
    assert held == [(80, 80)]
    assert _SharedStore.files.get(soc_limit.soc_limit_store_key("e1"), {}) == {}


@pytest.mark.parametrize("target", [1, 100])
def test_an_unconfirmed_stop_at_the_ends_of_the_target_range_is_kept(target):
    assert soc_limit._stored_pending([80, target]) == (80, target)
