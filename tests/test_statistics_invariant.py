"""Published meter states must add exactly the energy or cost delivered."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from conftest import PayloadUpdater, TEST_HOST
from homeassistant.components.sensor import SensorStateClass
from test_meter_publication import make_meter, poll

from custom_components.eveus import sensor_definitions as sd
from custom_components.eveus.const import (
    DEVICE_STATE_CHARGING,
    DEVICE_STATE_COMPLETE,
    DEVICE_STATE_STANDBY,
)
from custom_components.eveus.reve import FAMILY_CLASSIC, FAMILY_REVE

TOTAL = SensorStateClass.TOTAL
TOTAL_INCREASING = SensorStateClass.TOTAL_INCREASING
TARIFF_UAH_PER_KWH = 4.32


def _summed_sensors():
    """Discover the shared classic/REVE specs through the platform's factory."""
    for family, phases in ((FAMILY_CLASSIC, 1), (FAMILY_CLASSIC, 3), (FAMILY_REVE, 1)):
        specs = [
            spec
            for spec in sd.get_sensor_specifications(phases=phases)
            if spec.state_class in (TOTAL, TOTAL_INCREASING)
        ]
        if not specs:
            raise AssertionError(
                f"No sensors with a statistics sum for {family}, {phases} phase(s)"
            )
        for spec in specs:
            yield pytest.param(family, spec, id=f"{family}-{phases}p-{spec.key}")


def _recorder_sum(state_class: SensorStateClass, readings: list[tuple[float, str | None]]) -> float:
    """Emulate the sum loop in HA sensor/recorder.py's compile_statistics."""
    assert state_class in (TOTAL, TOTAL_INCREASING)
    # HA sets the zero point to the first valid reading, even with last_reset.
    cycle_start, cycle_reset = readings[0]
    previous = cycle_start
    total = 0.0
    for value, last_reset in readings[1:]:
        if state_class == TOTAL:
            # An explicit new marker starts a cycle. With no marker, signed
            # deltas telescope to the final value minus the cycle start.
            reset = last_reset is not None and last_reset != cycle_reset
        else:
            # reset_detected in HA 2026.2.3 tolerates dips of up to 10%.
            reset = value < 0.9 * previous
        if reset:
            total += previous - cycle_start
            cycle_start = 0.0
            cycle_reset = last_reset
        previous = value
    return total + (previous - cycle_start)


@pytest.mark.parametrize(
    "state_class,readings,expected",
    [
        pytest.param(TOTAL, [(100, None), (105, None), (102, None)], 2, id="signed-deltas"),
        pytest.param(
            TOTAL,
            [(100, "old"), (105, "old"), (110, "new"), (111, "new")],
            116,
            id="explicit-reset-with-rising-value",
        ),
        pytest.param(
            TOTAL_INCREASING,
            [(100, None), (120, None), (114, None), (5, None), (8, None)],
            22,
            id="small-dip-then-meter-reset",
        ),
    ],
)
def test_recorder_sum(state_class, readings, expected):
    assert _recorder_sum(state_class, readings) == expected


@dataclass(frozen=True)
class Poll:
    at: int
    delivered_kwh: float = 0.0
    session_seconds: int = 0
    session_start_kwh: float = 0.0
    state: int = DEVICE_STATE_CHARGING
    clear_counter: str | None = None
    offline_for: int | None = None


# All scenarios begin at a known zero for the session and nonzero lifetime/IEM
# readings. The 0.06 kWh tail at 210 s is below the meter publication band.
FIRST_SESSION = (Poll(0), Poll(180, 0.12, 180), Poll(210, 0.18, 210))
SCENARIOS = {
    "steady_charging": (
        Poll(270, 0.30, 270),
        Poll(300, 0.36, 300),
        Poll(305, 0.36, 305, state=DEVICE_STATE_COMPLETE),
    ),
    "replug": (
        Poll(215, 0.18, 215, state=DEVICE_STATE_STANDBY),
        Poll(240, 0.18, 0, session_start_kwh=0.18),
        Poll(300, 0.30, 60, session_start_kwh=0.18),
    ),
    "charger_reboot": (
        Poll(215, offline_for=0),
        Poll(280, offline_for=65),  # Listener wakeup after availability grace.
        Poll(330, 0.18, 0, session_start_kwh=0.18, state=DEVICE_STATE_STANDBY),
        Poll(390, 0.30, 60, session_start_kwh=0.18),
    ),
    "missed_replug": (
        # The new session already has 0.30 kWh vs. the old one's 0.18 kWh.
        # Only the restarted clock identifies the boundary.
        Poll(390, 0.48, 150, session_start_kwh=0.18),
        Poll(450, 0.60, 210, session_start_kwh=0.18),
    ),
    "manual_counter_a_reset": (
        Poll(215, 0.18, 215, clear_counter="IEM1"),
        Poll(275, 0.30, 275),
    ),
    "manual_counter_b_reset": (
        Poll(215, 0.18, 215, clear_counter="IEM2"),
        Poll(275, 0.30, 275),
    ),
    "brief_offline_gap": (
        Poll(215, offline_for=0),
        Poll(235, 0.23, 235),
        Poll(275, 0.31, 275),
        # Let the resumed charge cross the publication band before checking sum.
        Poll(305, 0.37, 305),
    ),
}


def _meter_payload(sample: Poll, counter_origins: dict[str, tuple[float, float]]) -> dict:
    """Build normalised charger readings from independently supplied delivery."""
    if sample.clear_counter is not None:
        counter_origins[sample.clear_counter] = (sample.delivered_kwh, 0.0)
    session_energy = sample.delivered_kwh - sample.session_start_kwh
    data = {
        "state": sample.state,
        "evseEnabled": 0,
        "sessionTime": sample.session_seconds,
        "sessionEnergy": round(session_energy, 2),
        "sessionMoney": round(session_energy * TARIFF_UAH_PER_KWH, 2),
        "totalEnergy": round(6500.0 + sample.delivered_kwh, 2),
    }
    for counter, (origin_kwh, opening_kwh) in counter_origins.items():
        energy = opening_kwh + sample.delivered_kwh - origin_kwh
        data[counter] = round(energy, 2)
        data[f"{counter}_money"] = round(energy * TARIFF_UAH_PER_KWH, 2)
    return data


@pytest.mark.parametrize("family,spec", list(_summed_sensors()))
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_published_statistics_sum(monkeypatch, family, spec, scenario):
    clock = [120.0]
    monkeypatch.setattr(
        sd.dt_util, "utcnow", lambda: datetime.fromtimestamp(clock[0], timezone.utc)
    )
    updater = PayloadUpdater({}, host=TEST_HOST, firmware_family=family)
    entity = sd.create_sensor(spec, updater, 1)
    readings: list[tuple[float, str | None]] = []

    def record_write():
        # The unit-test entity has no HA platform for unit conversion.
        # native_value already hides unavailable states from the sum.
        if (value := entity.native_value) is not None:
            attrs = entity.state_attributes or {}
            readings.append((float(value), attrs.get("last_reset")))

    entity.async_write_ha_state = record_write
    counter_origins = {"IEM1": (0.0, 835.0), "IEM2": (0.0, 3067.59)}
    baseline, *samples = FIRST_SESSION + SCENARIOS[scenario]
    poll(entity, updater, clock, 120 + baseline.at, **_meter_payload(baseline, counter_origins))
    assert readings, (
        f"{spec.key} published no baseline. Supply its meter field in the poll fixture."
    )

    for sample in samples:
        updater.available = updater.last_update_success = sample.offline_for is None
        if sample.offline_for is None:
            data = _meter_payload(sample, counter_origins)
        else:
            # A failed poll retains the last successful payload and snapshot.
            updater.seconds_unavailable = sample.offline_for
            data = {}
        poll(entity, updater, clock, 120 + sample.at, **data)

    units = {"kWh": 1.0, "UAH": TARIFF_UAH_PER_KWH}
    unit = entity.native_unit_of_measurement
    assert unit in units, f"Supply an expected delivery conversion for {spec.key} ({unit})"
    expected = samples[-1].delivered_kwh * units[unit]
    assert _recorder_sum(entity.state_class, readings) == pytest.approx(expected, abs=0.01), (
        f"{spec.key} published (value, last_reset) rows: {readings}"
    )


@pytest.mark.parametrize(
    ("key", "expected"), [("session_cost", 6.48), ("counter_a_cost", 4.32), ("counter_b_cost", 4.32)],
)
def test_restored_cost_statistics_after_a_missed_reve_replug(monkeypatch, key, expected):
    old, updater, clock, field = make_meter(monkeypatch, key)
    updater.firmware_family = FAMILY_REVE
    poll(old, updater, clock, 120, sessionTime=600, sessionEnergy=0.5, **{field: 2.16})
    stored = old.extra_restore_state_data.as_dict()
    previous = (old.native_value, old.last_reset.isoformat())

    sensor, updater, clock, field = make_meter(monkeypatch, key)
    updater.firmware_family = FAMILY_REVE
    sensor.async_get_last_extra_data = AsyncMock(return_value=SimpleNamespace(as_dict=lambda: stored))
    state = SimpleNamespace(state=str(previous[0]), attributes={"last_reset": previous[1]})
    asyncio.run(sensor._async_restore_state(state))
    poll(sensor, updater, clock, 7320, sessionTime=1800, sessionEnergy=1.5, **{field: 6.48})

    readings = [previous, (sensor.native_value, sensor.last_reset.isoformat())]
    assert _recorder_sum(sensor.state_class, readings) == pytest.approx(expected)
