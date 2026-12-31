"""A charger that is still starting reports its lifetime meters as 0.

REVE_PLUS 1.0.3 did on 2026-10-23 22:42:39: one poll with Total Energy,
Counter A/B energy and Counter B cost all at 0, then the real values again. A
``total_increasing`` sensor reads that dip as a meter reset, so Home
Assistant's statistics and every utility meter on top counted the whole
lifetime again (5440 kWh in one day). A drop is therefore held until it
repeats, or until Home Assistant itself reset that counter.
"""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from custom_components.eveus import meter_guard
from custom_components.eveus.meter_guard import METER_DROP_CONFIRM_POLLS, MeterGuard
from test_reve_firmware import _Charger, _classic_main, _updater

_METERS = {"totalEnergy": 5440.86, "IEM1": 49.16, "IEM2": 3845.51, "IEM1_money": 0, "IEM2_money": 12983.09}


def test_a_one_poll_dip_to_zero_is_held() -> None:
    guard = MeterGuard()
    assert guard.apply(dict(_METERS)) == _METERS
    zero = guard.apply({key: 0 for key in _METERS} | {"state": 3})
    assert zero == _METERS | {"state": 3}
    assert guard.apply(dict(_METERS)) == _METERS


def test_growth_passes_through() -> None:
    guard = MeterGuard()
    guard.apply({"totalEnergy": 10.0})
    assert guard.apply({"totalEnergy": 10.5}) == {"totalEnergy": 10.5}


def test_a_drop_that_repeats_is_accepted() -> None:
    """A counter reset in the charger's app, or a replaced board."""
    guard = MeterGuard()
    guard.apply({"IEM1": 49.16})
    for _ in range(METER_DROP_CONFIRM_POLLS - 1):
        assert guard.apply({"IEM1": 0})["IEM1"] == 49.16
    assert guard.apply({"IEM1": 0})["IEM1"] == 0
    assert guard.apply({"IEM1": 0.2})["IEM1"] == 0.2


def test_the_count_starts_over_when_the_real_value_returns() -> None:
    guard = MeterGuard()
    guard.apply({"IEM1": 49.16})
    for _ in range(METER_DROP_CONFIRM_POLLS - 1):
        guard.apply({"IEM1": 0})
    guard.apply({"IEM1": 49.2})
    assert guard.apply({"IEM1": 0})["IEM1"] == 49.2


def test_a_reset_from_home_assistant_shows_at_once() -> None:
    guard = MeterGuard()
    guard.apply({"IEM1": 49.16, "IEM1_money": 120.0, "IEM2": 3845.51})
    guard.expect_reset("rstEM1")
    out = guard.apply({"IEM1": 0, "IEM1_money": 0, "IEM2": 0})
    assert out == {"IEM1": 0, "IEM1_money": 0, "IEM2": 3845.51}
    assert guard.apply({"IEM1": 49.16})["IEM1"] == 49.16, "the reset was taken once"
    assert guard.apply({"IEM1": 0})["IEM1"] == 49.16


def _reset_out_of_reach(monkeypatch: pytest.MonkeyPatch, seconds: float, **reading: float) -> tuple[MeterGuard, dict]:
    """Counter A reset at 1.6 kWh, and the first reply that many seconds later."""
    clock = [1000.0]
    monkeypatch.setattr(meter_guard.time, "monotonic", lambda: clock[0])
    guard = MeterGuard()
    guard.apply({"IEM1": 1.6, "IEM1_money": 7.0, "IEM2": 50.0})
    guard.expect_reset("rstEM1")
    clock[0] += seconds
    return guard, guard.apply({"IEM1": 1.8, "IEM1_money": 7.8, "IEM2": 51.8} | reading)


@pytest.mark.parametrize("seconds", [30, 1800])
def test_a_reset_the_counter_has_outgrown_is_told_by_the_other_counter(
    monkeypatch: pytest.MonkeyPatch, seconds: float
) -> None:
    guard, out = _reset_out_of_reach(monkeypatch, seconds)
    assert out == {"IEM1": 0, "IEM1_money": 0, "IEM2": 51.8}
    assert guard.held == {"IEM1", "IEM1_money"}, "a zero that is not what the charger tells now"
    assert guard.reset_at("IEM1") and guard.reset_at("IEM1_money") and not guard.reset_at("IEM2")
    reading = {"IEM1": 1.81, "IEM1_money": 7.85, "IEM2": 51.81}
    assert guard.apply(reading) == reading
    assert guard.held == frozenset()


@pytest.mark.parametrize(("energy", "shown"), [(1.5, 0), (1.2, 1.2), (0.3, 0.3)])
def test_a_drop_the_statistics_would_not_take_for_a_reset_is_shown_as_zero(
    monkeypatch: pytest.MonkeyPatch, energy: float, shown: float
) -> None:
    guard, out = _reset_out_of_reach(monkeypatch, 1800, IEM1=energy)
    assert out["IEM1"] == shown
    assert guard.apply({"IEM1": energy, "IEM2": 51.8})["IEM1"] == energy
    assert guard.reset_at("IEM1")


@pytest.mark.parametrize("reading", [{"IEM2": 50.2}, {"IEM2": 50.31}, {"IEM2": 0}, {"IEM2": None}])
def test_a_reset_the_charger_ignored_leaves_the_counter(
    monkeypatch: pytest.MonkeyPatch, reading: dict
) -> None:
    """Both counters grew by the same, give or take their rounding, or the other tells nothing."""
    guard, out = _reset_out_of_reach(monkeypatch, 1800, **reading)
    assert (out["IEM1"], out["IEM1_money"]) == (1.8, 7.8)
    assert guard.held <= {"IEM2"} and guard.reset_at("IEM1") is None
    guard.apply({"IEM1": 1.8, "IEM1_money": 7.8, "IEM2": 60.0})
    assert guard.reset_at("IEM1") is None, "the reset was asked about once"


@pytest.mark.parametrize("value", [None, "x", True, float("nan"), float("inf")])
def test_what_is_not_a_number_is_left_to_the_payload_rules(value: Any) -> None:
    guard = MeterGuard()
    guard.apply({"totalEnergy": 10.0})
    assert guard.apply({"totalEnergy": value}) == {"totalEnergy": value}
    assert guard.apply({}) == {}
    assert guard.apply({"totalEnergy": 9.0})["totalEnergy"] == 10.0


def test_the_coordinator_holds_a_boot_dip(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_classic_main())
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    before = updater.snapshot.get("totalEnergy")
    assert before
    charger.main = {**charger.main, "totalEnergy": 0, "IEM1": 0, "IEM2": 0}
    asyncio.run(updater._async_update_data())
    assert updater.snapshot.get("totalEnergy") == before


def test_a_counter_reset_sent_from_home_assistant_is_not_held(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_classic_main())
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    assert updater.snapshot.get("IEM1")
    assert asyncio.run(updater.send_command("rstEM1", 0, retry=False)) is True
    charger.main = {**charger.main, "IEM1": 0}
    asyncio.run(updater._async_update_data())
    assert updater.snapshot.get("IEM1") == 0


def test_a_stored_reading_is_marked_until_the_charger_gives_its_own() -> None:
    """Shown in place of a boot zero, it can be older than what the entity
    published before the restart, so it proves nothing about a reset."""
    guard = MeterGuard()
    guard.apply({"IEM2": 7.0})
    guard.seed({"IEM1": 49.16, "IEM2": 5.0, "IEM1_money": 406.9})
    assert guard.stored == {"IEM1", "IEM1_money"}

    with guard.stage() as staged:
        staged.apply({"IEM1": 49.2, "IEM1_money": 0})
        assert guard.stored == {"IEM1", "IEM1_money"}, "the poll has not committed"
    assert guard.stored == {"IEM1_money"}
    guard.forget_pending_drops()
    assert guard.stored == {"IEM1_money"}, "a missed poll reads nothing"

    for _ in range(METER_DROP_CONFIRM_POLLS):
        guard.apply({"IEM1_money": 0})
    assert guard.stored == frozenset()


def test_the_moment_of_a_reset_comes_back_from_storage_unchanged() -> None:
    """Another moment, even by a microsecond, is a second reset to the statistics."""
    guard = MeterGuard()
    guard.seed({"IEM1_money": 400.0})
    assert guard.reset_at("IEM1_money") is None
    guard.expect_reset("rstEM1")
    with guard.stage() as staged:
        staged.apply({"IEM1_money": 2.5})
    restored = MeterGuard()
    restored.seed(guard.record())
    assert guard.reset_at("IEM1_money") is not None
    assert restored.reset_at("IEM1_money") == guard.reset_at("IEM1_money")
    assert restored.baseline() == {"IEM1_money": 2.5}


def test_a_reset_not_read_yet_outlives_a_restart(monkeypatch: pytest.MonkeyPatch) -> None:
    guard = MeterGuard()
    guard.apply({"IEM1": 1.6, "IEM2": 50.0})
    guard.expect_reset("rstEM1")
    for ends_at, shown in ((51.8, 0), (50.2, 1.8)):
        restored = MeterGuard()
        restored.seed(guard.record())
        assert restored.apply({"IEM1": 1.8, "IEM2": ends_at})["IEM1"] == shown
        assert "awaited" not in restored.record(), "asked about once"


@pytest.mark.parametrize("awaited", [None, 5, "IEM1", ["totalEnergy", 7, None], {"IEM1": 1}, ["IEM1_money"]])
def test_an_unusable_awaited_reset_from_storage_is_ignored(awaited: Any) -> None:
    guard = MeterGuard()
    guard.seed({"IEM1": 1.6, "IEM2": 50.0, "awaited": awaited})
    assert guard.record() == {"IEM1": 1.6, "IEM2": 50.0}


def test_a_drop_the_sensors_do_not_show_is_no_reset() -> None:
    guard = MeterGuard()
    guard.apply({"IEM1_money": 400.004})
    for _ in range(METER_DROP_CONFIRM_POLLS):
        guard.apply({"IEM1_money": 400.001})
    assert guard.baseline() == {"IEM1_money": 400.001}
    assert "reset_at" not in guard.record()


@pytest.mark.parametrize(
    "resets", [None, "soon", {"IEM1_money": 5}, {"IEM1_money": "never"}, {"IEM1_money": "2026-12-24T10:00:00"},
               {"other": "2026-12-24T10:00:00+00:00"}],
)
def test_an_unusable_moment_from_storage_is_ignored(resets: Any) -> None:
    guard = MeterGuard()
    guard.seed({"IEM1_money": 400.0, "reset_at": resets})
    assert guard.record() == {"IEM1_money": 400.0}
