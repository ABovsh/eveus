"""Which session a reading belongs to, by counter A and the session clock."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.eveus import session_start
from custom_components.eveus.session_start import SessionStart, stored_start


@pytest.fixture
def clock(monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr(session_start.time, "time", lambda: now[0])
    monkeypatch.setattr(session_start.time, "monotonic", lambda: now[0])
    return now


@pytest.mark.parametrize("restarted", [False, True], ids=["running", "restored"])
@pytest.mark.parametrize(
    ("counter", "energy", "session_time", "moved"),
    [
        (107.0, 7.0, 9600, 0.0),  # The same session, an hour later.
        (107.5, 7.0, 9600, 0.0),  # Its meters ran apart: the clock is older than the gap.
        (107.0, 2.0, 3500, 5.0),  # Another one, which began in the gap.
        (107.0, 2.0, None, 5.0),  # No clock: the meters alone decide.
        (None, 2.0, 3500, None),  # Nothing can be told.
        (3.0, 2.0, 3500, None),  # Counter A was reset.
    ],
)
def test_a_session_is_told_by_counter_a_and_its_clock(
    clock, restarted, counter, energy, session_time, moved
):
    start = SessionStart(None)
    start.note(105.0, 5.0)
    if restarted:
        noted = start
        start = SessionStart(None)
        start.restore(noted.counter, noted.noted_at)
    clock[0] += 3600
    assert start.moved(counter, energy, session_time) == moved


@pytest.mark.parametrize(
    ("total", "delivered"), [(5009.0, 7.0), (5002.0, 0.0), (4990.0, None), (None, None)]
)
def test_the_lifetime_meter_stands_in_for_a_reset_counter(clock, total, delivered):
    start = SessionStart(None)
    start.note(105.0, 5.0, 5005.0)
    clock[0] += 3600
    assert start.delivered(3.0, 2.0, total) == delivered
    assert start.moved(3.0, 2.0, 3500, total) == delivered


@pytest.mark.parametrize(
    ("saved", "start"),
    [(-2.5, -2.5), (100, 100.0), (None, None), (True, None), ("5", None),
     (float("nan"), None), (float("inf"), None), (10**400, None)],
)
def test_only_a_real_number_is_taken_for_a_saved_start(saved, start):
    assert stored_start(saved) == start


@pytest.mark.parametrize(
    ("total", "energy", "moved"),
    [
        (5006.27, 5.5, 0.0),  # 1.33: the lifetime meter took 14 % more, one session.
        (5006.7, 1.0, 5.7),  # Another one began after 5.7 kWh.
    ],
)
def test_a_lifetime_meter_running_ahead_is_no_new_session(clock, total, energy, moved):
    start = SessionStart(SimpleNamespace(is_legacy_firmware=True))
    start.note(100.5, 0.5, 5000.5)
    clock[0] += 5000
    assert start.moved(energy, energy, 4990, total) == pytest.approx(moved)
