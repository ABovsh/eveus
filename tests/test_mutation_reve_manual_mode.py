"""ManualMode: the restored age, the station's flag and the command latch."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.eveus import reve


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    now = [1000.0]
    monkeypatch.setattr(reve, "time", SimpleNamespace(time=lambda: now[0]))
    return now


def _payload(**fields: Any) -> dict[str, Any]:
    return {"state": 4, **fields}


def test_a_flag_that_is_not_a_boolean_is_no_flag() -> None:
    manual = reve.ManualMode()
    manual.report(1)
    manual.report("yes")
    assert manual.supported is False


def test_a_boolean_flag_marks_the_station_as_supporting_it() -> None:
    manual = reve.ManualMode()
    manual.report(False)
    assert manual.supported is True


def test_a_command_written_from_home_assistant_hides_the_stations_old_flag() -> None:
    manual = reve.ManualMode()
    manual.report(False)
    manual.command(reve._COMMAND_STOP)
    # No station word stands any more, so a saved start time is still taken.
    manual.restore_started_at(500.0, now=1000.0)
    assert manual.started_at == 500.0


def test_leaving_manual_mode_hides_the_stations_old_flag(clock: list[float]) -> None:
    manual = reve.ManualMode()
    manual.report(True)
    manual.left()
    manual.restore_started_at(500.0, now=1000.0)
    assert manual.on is True
    assert manual.started_at == 500.0


def test_a_restore_without_age_starts_the_latch_now(clock: list[float]) -> None:
    manual = reve.ManualMode()
    manual.restore(on_for=0)
    assert manual.started_at == 1000.0


def test_a_negative_saved_age_counts_as_zero(clock: list[float]) -> None:
    manual = reve.ManualMode()
    manual.restore(on_for=-30)
    assert manual.started_at == 1000.0


def test_the_age_of_a_command_start_is_trusted_from_then_on(clock: list[float]) -> None:
    manual = reve.ManualMode()
    manual.command(reve._COMMAND_STOP)
    clock[0] = 5000.0
    manual.observe(_payload(sessionTime=100))
    assert manual.on is True
    assert manual.started_at == 1000.0


def test_restoring_the_same_start_again_keeps_the_age_trusted(clock: list[float]) -> None:
    manual = reve.ManualMode()
    manual.command(reve._COMMAND_STOP)
    manual.restore_started_at(1000.0, now=1000.0)
    clock[0] = 5000.0
    manual.observe(_payload(sessionTime=10))
    assert manual.on is True


def test_the_restored_age_is_checked_once_then_trusted(clock: list[float]) -> None:
    manual = reve.ManualMode()
    manual.restore_started_at(900.0, now=1000.0)
    manual.observe(_payload(sessionTime=150))
    assert manual.on is True
    clock[0] = 5000.0
    manual.observe(_payload(sessionTime=200))
    assert manual.on is True


def test_a_restored_age_the_session_has_not_reached_is_dropped(clock: list[float]) -> None:
    manual = reve.ManualMode()
    manual.restore_started_at(0.0, now=1000.0)
    manual.observe(_payload(sessionTime=100))
    assert manual.on is False


def test_a_session_just_inside_the_restored_age_is_kept(clock: list[float]) -> None:
    # age 160 s, session 100 s: 100 + slack is exactly the age.
    manual = reve.ManualMode()
    manual.restore_started_at(1000.0 - (100 + reve._RESTORE_SLACK_SECONDS), now=1000.0)
    manual.observe(_payload(sessionTime=100))
    assert manual.on is True


def test_a_session_just_outside_the_restored_age_is_dropped(clock: list[float]) -> None:
    manual = reve.ManualMode()
    manual.restore_started_at(1000.0 - (101 + reve._RESTORE_SLACK_SECONDS), now=1000.0)
    manual.observe(_payload(sessionTime=100))
    assert manual.on is False


def test_the_slack_is_added_to_the_session_not_taken_from_it(clock: list[float]) -> None:
    # age 100 s, session 100 s: with the slack added the age is within reach.
    manual = reve.ManualMode()
    manual.restore_started_at(900.0, now=1000.0)
    manual.observe(_payload(sessionTime=100))
    assert manual.on is True
