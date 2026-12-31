"""Counter A tells the running session from the next one, whatever the clocks do."""

from __future__ import annotations

import pytest

from custom_components.eveus.session_start import SessionStart


@pytest.mark.parametrize(
    ("counter", "energy", "same"),
    [
        (103.0, 3.0, True),  # began at 100 kWh, as the one noted
        (102.0, 2.0, True),  # nothing taken since
        (103.11, 3.0, True), (102.89, 3.0, True),  # the meters are read a moment apart
        (103.13, 3.0, False), (102.87, 3.0, False),
        (105.0, 3.0, False),  # the next car: it began at 102 kWh
        (101.9, 1.9, False),  # a session does not lose what it took
        (3.0, 3.0, False),  # counter A was reset
        (None, 3.0, False), (103.0, None, False),
    ],
)
def test_the_same_session_began_at_the_same_reading(counter, energy, same) -> None:
    start = SessionStart()
    start.note(102.0, 2.0)
    assert start.continues(counter, energy) is same
    after_restart = SessionStart()
    after_restart.restore(start.counter, start.noted_at, start.energy)
    assert after_restart.continues(counter, energy) is same


@pytest.mark.parametrize(("taken", "same"), [(0.24, False), (0.25, True)])
def test_a_session_that_hardly_began_cannot_be_told_from_the_next(taken, same) -> None:
    start = SessionStart()
    start.note(100.0 + taken, taken)
    assert start.continues(101.0, 1.0) is same


def test_a_counter_reset_at_each_plug_in_starts_every_session_at_the_same_reading(monkeypatch) -> None:
    now = [1000.0]
    monkeypatch.setattr("custom_components.eveus.session_start.time.monotonic", lambda: now[0])
    start = SessionStart()
    start.note(2.0, 2.0)
    now[0] += 300
    assert start.continues(3.0, 3.0) is True, "too short for another car to take as much"
    now[0] += 1
    assert start.continues(3.0, 3.0) is False
    start.restore(0.0, 1.0, 2.0)
    assert start.continues(3.0, 3.0) is False


def test_nothing_noted_tells_nothing() -> None:
    start = SessionStart()
    assert start.continues(103.0, 3.0) is False
    start.restore(100.0, 1.0)  # saved by 4.35.1, without the energy
    assert start.continues(103.0, 3.0) is False
