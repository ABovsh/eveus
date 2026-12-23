"""Forecasts during a charge that a schedule will interrupt before the target.

The charger stops when the schedule's window closes, but the forecasts spread
the remaining energy over uninterrupted time: 40 kWh from 01:30 in a
23:00-05:00 window read "done at 06:10" at the day rate, where the charge stops
at 05:00 and ends the next night. During the charge the energy is now placed in
the schedule windows, as it already was before the charge.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from conftest import EveusTestUpdater
from custom_components.eveus import ev_sensors
from custom_components.eveus.ev_sensors import (
    CachedSOCCalculator,
    ChargingFinishTimeSensor,
    CostToTargetSocSensor,
    TimeToTargetSocSensor,
)
from custom_components.eveus.utils import minutes_to_draw_in_schedules
from homeassistant.util import dt as dt_util

KW = 60000  # 1 kWh per minute
NIGHT = (1380, 300)  # 23:00-05:00


@pytest.mark.parametrize(
    ("energy", "minute", "schedules", "minutes"),
    [
        (100, 60, ((*NIGHT, KW),), 100),                               # fits
        (240, 60, ((*NIGHT, KW),), 240),                               # ends as the window closes
        (241, 60, ((*NIGHT, KW),), 1320 + 1),                          # one kWh left for 23:00
        (240 + 360 + 5, 60, ((*NIGHT, KW),), 1440 + 1320 + 5),         # a whole night between
        (360 * 9 + 5, 1380, ((*NIGHT, KW),), 9 * 1440 + 5),            # many nights
        (300, 60, ((*NIGHT, KW), (300, 420, KW)), 300),                # one window runs into the other
        (300, 60, ((*NIGHT, KW), (540, 1080, KW / 2)), 480 + 120),     # by day at half the power
        (10, 1200, ((*NIGHT, KW),), 180 + 10),                         # outside: waits for 23:00
        (360, 1380, ((*NIGHT, KW),), 360),                             # exactly one night ends inside it
        (360.5, 1380, ((*NIGHT, KW),), 1440 + 0.5),                    # half a kWh more waits a day
        (10, 700, ((480, 600, KW),), 1220 + 10),                       # by day, over until tomorrow
        (0.3, 299, ((*NIGHT, KW),), 0.3),                              # under one kWh left in the window
        (10, 1390, ((1380, 0, KW),), 10),                              # a window that closes at midnight
    ],
)
def test_the_energy_is_drawn_only_inside_the_windows(energy, minute, schedules, minutes) -> None:
    assert minutes_to_draw_in_schedules(energy, minute, schedules) == pytest.approx(minutes)


@pytest.mark.parametrize(
    "schedules",
    [(), ((600, 600, KW),), ((*NIGHT, 0),), ((0, 120, KW), (60, 180, KW)), ((0, 1500, KW),), ((-5, 60, KW),), ((1440, 60, KW),)],
)
def test_untrusted_schedules_give_no_answer(schedules) -> None:
    assert minutes_to_draw_in_schedules(10, 30, schedules) is None


_MIDNIGHT = 1790208000  # a charger-clock midnight
_CHARGING = {
    "timeZone": 3, "tarif": 400, "activeTarif": 1,
    "tarifAEnable": 1, "tarifAValue": 200, "tarifAStart": 1380, "tarifAStop": 420, "tarifBEnable": 0, "tarifBValue": 400,
    "state": 4, "sessionEnergy": 0, "currentSet": 16, "voltMeas1": 230, "curMeas1": 16, "powerMeas": 6000,
    "evseEnabled": 0, "oneCharge": 0,
    "sh1Enabled": 1, "sh1Start": 1380, "sh1Stop": 300, "sh1CurrentEnable": 0, "sh1CurrentValue": 16,
    "sh2Enabled": 0, "sh2Start": 540, "sh2Stop": 1080, "sh2CurrentEnable": 0, "sh2CurrentValue": 16,
}
_NOW = dt_util.utc_from_timestamp(_MIDNIGHT)


def _sensors(monkeypatch, *, minute=60, now=_NOW, **changes):
    """80 kWh car, no losses, 20 -> 80 %: 48 kWh, 8 h at 6 kW, from 01:00."""
    updater = EveusTestUpdater({**_CHARGING, "systemTime": _MIDNIGHT + minute * 60, **changes})
    calc = CachedSOCCalculator()
    for key, value in {"initial_soc": 20, "target_soc": 80, "battery_capacity": 80, "soc_correction": 0}.items():
        calc.set_value(key, value)
    monkeypatch.setattr(ev_sensors.dt_util, "utcnow", lambda: now)
    return [cls(updater, 1, calc) for cls in (ChargingFinishTimeSensor, TimeToTargetSocSensor, CostToTargetSocSensor)]


def _values(sensors):
    finish, left, cost = (sensor._get_sensor_value() for sensor in sensors)
    return round((finish - _NOW) / timedelta(hours=1), 1), left, cost


def test_a_charge_the_window_interrupts_ends_in_the_next_window(monkeypatch) -> None:
    # 24 kWh by 05:00, 24 more from 23:00: 03:00 the next night, all at the night rate.
    assert _values(_sensors(monkeypatch)) == (26.0, "1d 02h 00m", 96.0)


def test_a_charge_that_fits_the_window_is_unchanged(monkeypatch) -> None:
    assert _values(_sensors(monkeypatch, sessionEnergy=30)) == (3.0, "3h 00m", 36.0)


@pytest.mark.parametrize(
    "changes",
    [{"oneCharge": 1}, {"sh1Enabled": 0}, {"sh1Stop": 0}, {"sh1Enabled": 1, "sh2Enabled": 1, "sh2Start": 0, "sh2Stop": 300}],
    ids=["one_charge", "no_schedule", "outside_the_window", "overlapping"],
)
def test_a_charge_no_window_holds_runs_on_without_a_break(monkeypatch, changes) -> None:
    # 01:00 + 8 h: six hours to 07:00 at the night rate, two at the day rate.
    assert _values(_sensors(monkeypatch, **changes)) == (8.0, "8h 00m", 36 * 2 + 12 * 4)


def test_manual_mode_and_unmodelled_reve_schedules_run_on(monkeypatch) -> None:
    sensors = _sensors(monkeypatch)
    sensors[0]._updater.reve_manual_mode = True
    assert _values(sensors)[0] == 8.0
    sensors = _sensors(monkeypatch)
    sensors[0]._updater.reve_schedules = lambda: ({"enabled": True, "weekdays": [0, 1]},)
    assert _values(sensors)[0] == 8.0


@pytest.mark.parametrize(
    ("changes", "hours"),
    [
        ({"sh2CurrentEnable": 1, "sh2CurrentValue": 8}, 16.0),              # 09:00-17:00 at half the power
        ({"sh1CurrentEnable": 1, "sh1CurrentValue": 8, "curMeas1": 8, "powerMeas": 3000}, 14.0),  # 12 kWh, then 6 kW
        ({"curMeas1": 10, "powerMeas": 3750, "sh2CurrentEnable": 1, "sh2CurrentValue": 13}, 16.8),  # the car takes 10 A
        ({"curMeas1": None}, 12.0),                                         # no reading: the present power
    ],
    ids=["lower_cap_ahead", "higher_current_ahead", "car_limited", "no_current_reading"],
)
def test_the_other_window_charges_at_its_own_current(monkeypatch, changes, hours) -> None:
    assert _values(_sensors(monkeypatch, sh2Enabled=1, **changes))[0] == pytest.approx(hours, abs=0.1)


def test_a_late_stop_at_the_window_end_does_not_move_the_finish(monkeypatch) -> None:
    # The poll at 05:01 still shows the charge the window has just closed on.
    sensors = _sensors(monkeypatch, minute=301, sessionEnergy=24)
    assert _values(sensors)[0] == pytest.approx(22.0, abs=0.1)


def test_power_noise_at_the_window_edge_does_not_flip_the_finish(monkeypatch) -> None:
    # 24.1 kWh against the 24 the window still holds: the finish sits on the edge.
    sensors = _sensors(monkeypatch, sessionEnergy=23.9)
    updater = sensors[0]._updater
    seen = set()
    for power in (6000, 6060, 5960, 6050, 5970):
        updater.data = {**updater.data, "powerMeas": power}
        seen.add(_values(sensors)[:2])
    assert len(seen) == 1


@pytest.mark.parametrize(
    ("window", "minute", "opens_in"),
    [((480, 600), 601, 1319), ((1380, 0), 1, 1379), ((600, 1439), 0, 600)],
    ids=["by_day", "closed_at_midnight", "closed_before_midnight"],
)
def test_a_poll_just_after_the_close_counts_the_rest_from_the_next_window(monkeypatch, window, minute, opens_in) -> None:
    sensors = _sensors(monkeypatch, minute=minute, sh1Start=window[0], sh1Stop=window[1], sessionEnergy=45)
    assert _values(sensors)[0] == pytest.approx(opens_in / 60 + 0.5, abs=0.1)  # 3 kWh at 6 kW


def test_the_same_current_ahead_keeps_the_measured_power(monkeypatch) -> None:
    # 15 A of 16 is the setting itself: nothing to scale. 24 kWh tonight, 24 from 09:00.
    sensors = _sensors(monkeypatch, sh2Enabled=1, curMeas1=14)
    assert _values(sensors)[0] == pytest.approx(12.0, abs=0.05)


@pytest.mark.parametrize(
    ("before", "after"), [((6000, 23.0), (5000, 24.0)), ((5000, 24.0), (6000, 23.0))], ids=["later", "sooner"]
)
def test_a_finish_outside_the_noise_band_is_not_held(monkeypatch, before, after) -> None:
    # 30 kWh: what does not fit by 05:00 goes to the next night.
    sensors = _sensors(monkeypatch, sessionEnergy=18)
    updater = sensors[0]._updater
    for power, finish in (before, after):
        updater.data = {**updater.data, "powerMeas": power}
        assert _values(sensors)[0] == pytest.approx(finish, abs=0.1)


def test_the_window_is_the_one_open_on_the_charger_clock(monkeypatch) -> None:
    # 23:02: the window opened two minutes ago. 35.8 kWh tonight, 12.2 the next night.
    assert _values(_sensors(monkeypatch, minute=1382))[0] == pytest.approx(26.0, abs=0.1)


@pytest.mark.parametrize(("drawn", "ahead"), [(13.6, 6000 * 14 / 13.6), (13.5, 6000)], ids=["setting", "car"])
def test_the_draw_follows_the_setting_from_85_percent_of_it(monkeypatch, drawn, ahead) -> None:
    sensors = _sensors(monkeypatch, sh2Enabled=1, sh2CurrentEnable=1, sh2CurrentValue=14, curMeas1=drawn)
    _minute, schedules = sensors[0]._schedules_holding_the_charge(6000)
    assert schedules == ((1380, 300, 6000), (540, 1080, pytest.approx(ahead)))


def test_the_wait_is_counted_from_the_charger_clock_to_the_minute(monkeypatch) -> None:
    # 04:10 on the charger, 5 kWh by 05:00 and 1 kWh from 23:00.
    sensors = _sensors(monkeypatch, minute=250, sessionEnergy=42)
    assert (sensors[0]._get_sensor_value() - _NOW) / timedelta(minutes=1) == pytest.approx(1130 + 10, abs=1)
