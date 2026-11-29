"""F097: a schedule minute outside the day never reaches the cost loop."""
from __future__ import annotations

import pytest

from custom_components.eveus.snapshot import EveusSnapshot
from custom_components.eveus.utils import price_energy_in_schedules

RATES = (2.0, 3.0, 4.0)
KW = 7000.0


@pytest.mark.parametrize("key", ["sh1Start", "sh1Stop", "sh2Start", "sh2Stop"])
@pytest.mark.parametrize("minute", [-1, -60, 1440, 5000])
def test_snapshot_drops_a_schedule_minute_outside_the_day(key: str, minute: int) -> None:
    snapshot = EveusSnapshot.parse({key: minute})
    assert snapshot.get(key) is None


@pytest.mark.parametrize("key", ["sh1Start", "sh2Stop"])
@pytest.mark.parametrize("minute", [0, 1, 1439])
def test_snapshot_keeps_a_schedule_minute_inside_the_day(key: str, minute: int) -> None:
    assert EveusSnapshot.parse({key: minute}).get(key) == minute


@pytest.mark.parametrize("window", [(-30, 420), (1380, -5), (1380, 1440), (-60, 1500)])
@pytest.mark.timeout(5)
def test_a_window_outside_the_day_is_not_priced(window: tuple[int, int]) -> None:
    schedules = ((window[0], window[1], KW),)
    assert price_energy_in_schedules(10, 1140, 0, RATES, {}, schedules) is None
