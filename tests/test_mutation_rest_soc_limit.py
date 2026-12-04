"""Mutation-kill tests for the SOC limit controller's latch persistence and counters."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from test_soc_limit import _calc, _confirm, _make, _updater

from custom_components.eveus import soc_limit


class _RecordingStore:
    """``Store`` double: records how it was built, keeps one record per key."""

    files: dict[str, Any] = {}
    built: list[tuple[Any, int, str]] = []
    fail_load = False

    def __init__(self, hass: Any, version: int, key: str) -> None:
        self.key = key
        _RecordingStore.built.append((hass, version, key))

    async def async_load(self) -> Any:
        if _RecordingStore.fail_load:
            raise OSError("disk gone")
        return _RecordingStore.files.get(self.key)

    async def async_save(self, data: Any) -> None:
        _RecordingStore.files[self.key] = dict(data)


@pytest.fixture(autouse=True)
def _store(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(soc_limit, "Store", _RecordingStore)
    monkeypatch.setattr(_RecordingStore, "files", {})
    monkeypatch.setattr(_RecordingStore, "built", [])
    monkeypatch.setattr(_RecordingStore, "fail_load", False)


def _entry(updater):
    updater.config_entry = SimpleNamespace(entry_id="e1")
    return updater


def _restored(stored, *, enabled=True):
    """A controller that loaded ``stored`` from disk and restored its latch."""
    _RecordingStore.files["eveus_soc_limit_e1"] = stored
    updater = _entry(_updater(state=4, session_energy=30.0, ev=0))
    ctrl, scheduled, events = _make(_calc(target=80), updater)
    asyncio.run(ctrl.async_load())
    ctrl.set_enabled(enabled)
    ctrl.restore_latch()
    return ctrl, updater, scheduled, events


def test_the_store_is_built_for_this_hass_and_version():
    updater = _entry(_updater())
    ctrl, _, _ = _make(_calc(), updater)
    asyncio.run(ctrl.async_load())
    [(hass, version, key)] = _RecordingStore.built
    assert hass is ctrl._hass
    assert version == soc_limit.SOC_LIMIT_STORE_VERSION
    assert key == "eveus_soc_limit_e1"


def test_a_failed_load_keeps_the_latch_in_memory_without_crashing_later_saves():
    _RecordingStore.fail_load = True
    updater = _entry(_updater(state=4, session_energy=30.0, ev=0))
    ctrl, _, events = _make(_calc(target=80), updater)
    asyncio.run(ctrl.async_load())
    ctrl.set_enabled(True)
    ctrl.restore_latch()
    ctrl.process()
    _confirm(updater)
    ctrl.process()  # confirming the Stop persists the latch: no store, no write
    assert len(events) == 1
    assert _RecordingStore.files == {}


@pytest.mark.parametrize("target", [1, 1.0, 100, 100.0, 37.5])
def test_the_whole_valid_target_range_is_restored(target):
    ctrl, *_ = _restored({"target": target})
    assert ctrl._confirmed_target == target


def test_restored_counters_come_back_exactly_including_zero():
    ctrl, *_ = _restored({"target": 80, "energy": 12.5, "session_time": 300})
    assert ctrl._pending_energy == 12.5
    assert ctrl._pending_session_time == 300.0
    zero, *_ = _restored({"target": 80, "energy": 0, "session_time": 0.0})
    assert zero._pending_energy == 0.0
    assert zero._pending_session_time == 0.0


@pytest.mark.parametrize("bad", [-1, -0.1, float("inf"), float("-inf"), float("nan"), True, "5", None])
def test_unusable_stored_counters_are_dropped_but_the_latch_survives(bad):
    ctrl, *_ = _restored({"target": 80, "energy": bad, "session_time": bad})
    assert ctrl._confirmed_target == 80
    assert ctrl._pending_energy is None
    assert ctrl._pending_session_time is None


def test_the_persisted_latch_carries_target_energy_and_session_clock(monkeypatch):
    monkeypatch.setattr(soc_limit, "_wall_clock", lambda: 1_000_000.0)
    updater = _entry(_updater(state=4, session_energy=30.0, ev=0))
    updater.data["sessionTime"] = 600
    ctrl, _, events = _make(_calc(target=80), updater)
    asyncio.run(ctrl.async_load())
    ctrl.set_enabled(True)
    ctrl.restore_latch()
    ctrl.process()
    _confirm(updater)
    ctrl.process()
    assert len(events) == 1
    assert _RecordingStore.files["eveus_soc_limit_e1"] == {
        "target": 80,
        "energy": 30.0,
        "session_time": 600,
        "session_time_at": 1_000_000.0,
    }


def test_the_latch_round_trips_through_the_store():
    updater = _entry(_updater(state=4, session_energy=30.0, ev=0))
    updater.data["sessionTime"] = 600
    ctrl, _, _ = _make(_calc(target=80), updater)
    asyncio.run(ctrl.async_load())
    ctrl.set_enabled(True)
    ctrl.restore_latch()
    ctrl.process()
    _confirm(updater)
    ctrl.process()
    again, _, _ = _make(_calc(target=80), updater)
    asyncio.run(again.async_load())
    again.set_enabled(True)
    again.restore_latch()
    assert again._confirmed_target == 80
    assert again._pending_energy == 30.0
    assert again._pending_session_time == 600.0


def test_a_confirmed_stop_reports_a_float_target_as_a_whole_number():
    updater = _updater(state=4, session_energy=30.0, ev=0)
    ctrl, _, events = _make(_calc(target=80.0), updater)
    ctrl.set_enabled(True)
    ctrl.process()
    _confirm(updater)
    ctrl.process()
    [(_, data)] = events
    assert type(data["target_soc"]) is int
    assert data["target_soc"] == 80


def test_a_confirmed_stop_keeps_the_fraction_of_a_fractional_target():
    updater = _updater(state=4, session_energy=30.0, ev=0)
    ctrl, _, events = _make(_calc(target=79.5), updater)
    ctrl.set_enabled(True)
    ctrl.process()
    _confirm(updater)
    ctrl.process()
    [(_, data)] = events
    assert data["target_soc"] == 79.5


def _latched_then_raised(*, energy=33.0, session_time=None):
    """Latched at 80 %, a Stop for the raised 85 % target sent, still charging."""
    ctrl, updater, scheduled, events = _restored(
        {"target": 80, "energy": 30.0, "session_time": 600}
    )
    updater.data = {**updater.data, "sessionEnergy": energy}
    if session_time is not None:
        updater.data["sessionTime"] = session_time
    ctrl._calc.set_value("target_soc", 85)
    ctrl.process()
    assert len(scheduled) == 1
    assert ctrl._pending is not None
    return ctrl, updater, scheduled, events


def test_raising_the_target_drops_the_pending_stop_but_keeps_the_latch():
    ctrl, updater, scheduled, events = _latched_then_raised()
    ctrl._calc.set_value("target_soc", 90)
    ctrl.process()
    assert ctrl._pending is None
    assert ctrl._confirmed_target == 80
    assert len(scheduled) == 1  # 86 % is below the new 90 %: no further Stop


def test_a_late_reply_for_the_old_target_cannot_confirm_a_raised_one():
    ctrl, updater, scheduled, events = _latched_then_raised()
    ctrl._calc.set_value("target_soc", 90)
    ctrl.process()  # the Stop for 85 % is withdrawn before any reply arrives
    _confirm(updater)
    ctrl.process()
    assert events == []


def test_a_pending_stop_follows_the_session_counters():
    ctrl, updater, _, _ = _latched_then_raised()
    ctrl._confirmed_target = None  # an unconfirmed attempt, nothing latched
    updater.data = {**updater.data, "sessionEnergy": 33.5, "sessionTime": 750}
    ctrl.process()
    assert ctrl._pending_energy == 33.5
    assert ctrl._pending_session_time == 750


def test_a_latched_session_follows_the_counters_even_with_no_pending_stop():
    ctrl, updater, _, _ = _restored({"target": 80, "energy": 30.0, "session_time": 600})
    updater.data = {**updater.data, "sessionEnergy": 31.0, "sessionTime": 700, "evseEnabled": 1}
    ctrl.process()
    assert ctrl._pending_energy == 31.0
    assert ctrl._pending_session_time == 700


def test_a_missing_counter_leaves_the_followed_value_alone():
    ctrl, updater, _, _ = _restored({"target": 80, "energy": 30.0, "session_time": 600})
    data = {**updater.data, "evseEnabled": 1}
    del data["sessionEnergy"]
    updater.data = data
    ctrl.process()
    assert ctrl._pending_energy == 30.0
    assert ctrl._pending_session_time == 600
    updater.data = {**data, "sessionEnergy": 31.0}
    ctrl.process()
    assert ctrl._pending_energy == 31.0
    assert ctrl._pending_session_time == 600  # no clock in this poll: keep the old one


def test_unmeasured_counters_are_not_followed():
    ctrl, updater, _, _ = _restored({"target": 80, "energy": 30.0, "session_time": 600})
    updater.session_energy_measured = False  # REVE /main fallback: a stale session
    updater.data = {**updater.data, "sessionEnergy": 5.0, "sessionTime": 50, "evseEnabled": 1}
    ctrl.process()
    assert ctrl._pending_energy == 30.0
    assert ctrl._pending_session_time == 600


def test_nothing_latched_nothing_followed():
    updater = _entry(_updater(state=4, session_energy=10.0, ev=0))
    updater.data["sessionTime"] = 100
    ctrl, _, _ = _make(_calc(target=80), updater)
    ctrl.set_enabled(True)
    ctrl.process()  # below target: no stop, no latch
    assert ctrl._pending_energy is None
    assert ctrl._pending_session_time is None


def _stop_directly(ctrl, *, session_time):
    gen = ctrl._generation
    asyncio.run(ctrl._stop(gen, 86, 85, 33.0, session_time))


def test_a_new_stop_clock_replaces_the_one_of_a_latched_session():
    ctrl, *_ = _restored({"target": 80, "energy": 30.0, "session_time": 600})
    _stop_directly(ctrl, session_time=700)
    assert ctrl._pending_session_time == 700


def test_a_stop_without_a_clock_keeps_the_clock_of_a_latched_session():
    ctrl, *_ = _restored({"target": 80, "energy": 30.0, "session_time": 600})
    _stop_directly(ctrl, session_time=None)
    assert ctrl._pending_session_time == 600


def test_a_first_stop_without_a_clock_records_no_clock():
    updater = _entry(_updater(state=4, session_energy=33.0, ev=0))
    ctrl, _, _ = _make(_calc(target=80), updater)
    ctrl.set_enabled(True)
    _stop_directly(ctrl, session_time=None)
    assert ctrl._pending_session_time is None
    fresh, _, _ = _make(_calc(target=80), updater)
    fresh.set_enabled(True)
    _stop_directly(fresh, session_time=420)
    assert fresh._pending_session_time == 420
