"""The no-grid and grid-return blueprints, loaded from the shipped files into a real Home Assistant.

Stop Charging is what matters: turned on only once the grid has been gone for
five minutes, turned off only once it has been back for five minutes, and never
touched while One Charge is on. A real charger's Stop switch is exercised at the
end, so the blueprints are proven against the integration's own entities.
"""
from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    async_mock_service,
)

from .blueprint_files import install
from .conftest import _REAL_MAIN, _entry, _mock_charger

BLUEPRINT_DIR = Path(__file__).resolve().parents[1] / "blueprints" / "automation" / "eveus"
STOP_BLUEPRINT = "stop_on_no_grid.yaml"
RESUME_BLUEPRINT = "resume_on_grid_return.yaml"
VOLTAGE, STOP, ONE_CHARGE = "sensor.grid_voltage", "switch.charger_stop", "switch.charger_one_charge"
HOLD = timedelta(minutes=5)
JUST_UNDER = HOLD - timedelta(seconds=10)
JUST_OVER = HOLD + timedelta(seconds=5)
GRID_GONE_READINGS = ["0", "6", "99.9", "unavailable", "unknown", "no reading"]


def _use(name: str, **inputs: object) -> dict:
    return {"use_blueprint": {
        "path": f"eveus/{name}",
        "input": {
            "voltage_sensor": VOLTAGE,
            "stop_switch": STOP,
            "one_charge_switch": ONE_CHARGE,
            **inputs,
        },
    }}


async def _setup(hass: HomeAssistant, *automations: dict):
    target = Path(hass.config.path("blueprints/automation/eveus"))
    target.mkdir(parents=True, exist_ok=True)
    for name in (STOP_BLUEPRINT, RESUME_BLUEPRINT):
        install(BLUEPRINT_DIR / name, target)
    if not hass.services.has_service("persistent_notification", "create"):
        assert await async_setup_component(hass, "persistent_notification", {})
    async_mock_service(hass, "persistent_notification", "dismiss")
    assert await async_setup_component(hass, "automation", {"automation": list(automations)})
    await hass.async_block_till_done()


def _services(hass: HomeAssistant) -> tuple[list, list]:
    return async_mock_service(hass, "switch", "turn_on"), async_mock_service(hass, "switch", "turn_off")


def _targets(calls) -> list[str]:
    return [
        entity
        for call in calls
        for entity in (
            [call.data["entity_id"]]
            if isinstance(call.data["entity_id"], str)
            else call.data["entity_id"]
        )
    ]


async def _settle(hass: HomeAssistant) -> None:
    """Let pending events run. A blueprint run that waits for the grid is a running
    task, so ``async_block_till_done`` would wait for it as well."""
    for _ in range(30):
        await asyncio.sleep(0)


async def _set(hass: HomeAssistant, entity: str, state: object) -> None:
    hass.states.async_set(entity, str(state))
    await _settle(hass)


async def _state(hass: HomeAssistant, *, volt: object = 230, stop: str = "off", one_charge: str = "off") -> None:
    await _set(hass, VOLTAGE, volt)
    await _set(hass, STOP, stop)
    await _set(hass, ONE_CHARGE, one_charge)


async def _stop_in_outage(hass: HomeAssistant, reading: object = 0) -> None:
    """The grid goes and the Stop switch comes on, as the no-grid blueprint would do it."""
    await _set(hass, VOLTAGE, reading)
    await _set(hass, STOP, "on")


class _Clock:
    """Moves the frozen clock, so a timer started after a step counts from that step."""

    def __init__(self, freezer: FrozenDateTimeFactory) -> None:
        self._freezer = freezer

    async def advance(self, hass: HomeAssistant, delta: timedelta) -> None:
        self._freezer.tick(delta)
        async_fire_time_changed(hass, dt_util.utcnow())
        await _settle(hass)


@pytest.fixture
def clock(freezer: FrozenDateTimeFactory) -> _Clock:
    return _Clock(freezer)


# --- Stop on no grid ------------------------------------------------------------


@pytest.mark.parametrize("reading", GRID_GONE_READINGS)
async def test_stop_turns_on_stop_charging_after_five_minutes_without_grid(hass, clock, reading):
    on, off = _services(hass)
    await _state(hass)
    await _setup(hass, _use(STOP_BLUEPRINT))
    await _set(hass, VOLTAGE, reading)
    await clock.advance(hass, JUST_UNDER)
    assert on == []
    await clock.advance(hass, timedelta(seconds=15))
    assert _targets(on) == [STOP]
    assert off == []


@pytest.mark.parametrize("reading", ["100", "100.1", "150", "189", "230"])
async def test_stop_ignores_a_low_grid_that_is_still_a_grid(hass, clock, reading):
    on, _ = _services(hass)
    await _state(hass)
    await _setup(hass, _use(STOP_BLUEPRINT))
    await _set(hass, VOLTAGE, reading)
    await clock.advance(hass, HOLD * 2)
    assert on == []


async def test_stop_threshold_is_configurable(hass, clock):
    on, _ = _services(hass)
    await _state(hass)
    await _setup(hass, _use(STOP_BLUEPRINT, threshold=150))
    await _set(hass, VOLTAGE, 149)
    await clock.advance(hass, JUST_OVER)
    assert _targets(on) == [STOP]


async def test_stop_a_short_outage_restarts_the_five_minutes(hass, clock):
    on, _ = _services(hass)
    await _state(hass)
    await _setup(hass, _use(STOP_BLUEPRINT))
    await _set(hass, VOLTAGE, "unavailable")
    await clock.advance(hass, JUST_UNDER)
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, timedelta(seconds=30))
    await _set(hass, VOLTAGE, "unavailable")
    await clock.advance(hass, JUST_UNDER)
    assert on == []
    await clock.advance(hass, timedelta(seconds=15))
    assert _targets(on) == [STOP]


async def test_stop_leaves_a_deliberate_one_charge_alone(hass, clock):
    on, off = _services(hass)
    await _state(hass, one_charge="on")
    await _setup(hass, _use(STOP_BLUEPRINT))
    await _set(hass, VOLTAGE, 0)
    await clock.advance(hass, JUST_OVER)
    assert on == []
    assert off == []


@pytest.mark.parametrize(
    ("stop", "one_charge"),
    [("on", "off"), ("unavailable", "off"), ("off", "unavailable"), ("unavailable", "unavailable")],
)
async def test_stop_sends_nothing_when_stopped_already_or_the_charger_is_away(
    hass, clock, stop, one_charge,
):
    on, _ = _services(hass)
    await _state(hass, stop=stop, one_charge=one_charge)
    await _setup(hass, _use(STOP_BLUEPRINT))
    await _set(hass, VOLTAGE, 0)
    await clock.advance(hass, JUST_OVER)
    assert on == []


async def test_stop_fires_for_each_outage(hass, clock):
    on, _ = _services(hass)
    await _state(hass)
    await _setup(hass, _use(STOP_BLUEPRINT))
    for expected in (1, 2):
        await _set(hass, VOLTAGE, 0)
        await clock.advance(hass, JUST_OVER)
        assert len(on) == expected
        await _set(hass, VOLTAGE, 230)
        await clock.advance(hass, JUST_OVER)


async def test_stop_does_not_fire_for_a_sensor_already_missing_at_startup(hass, clock):
    """A restart with the sensor not loaded yet must not stop a running charge."""
    on, _ = _services(hass)
    await _state(hass, volt="unavailable")
    await _setup(hass, _use(STOP_BLUEPRINT))
    await clock.advance(hass, HOLD * 2)
    assert on == []


# --- Audit F013: the stop is retried while the grid stays gone ---------------


RETRY = timedelta(minutes=5)


async def test_stop_follows_a_one_charge_that_is_turned_off_during_the_outage(hass, clock):
    """One Charge was on when the five minutes ended; it goes off, the outage goes on."""
    on, _ = _services(hass)
    await _state(hass, one_charge="on")
    await _setup(hass, _use(STOP_BLUEPRINT))
    await _set(hass, VOLTAGE, 0)
    await clock.advance(hass, JUST_OVER)
    assert on == []
    await _set(hass, ONE_CHARGE, "off")
    await clock.advance(hass, RETRY)
    assert _targets(on) == [STOP]


async def test_stop_follows_a_charger_that_comes_back_during_the_outage(hass, clock):
    on, _ = _services(hass)
    await _state(hass, stop="unavailable")
    await _setup(hass, _use(STOP_BLUEPRINT))
    await _set(hass, VOLTAGE, 0)
    await clock.advance(hass, JUST_OVER)
    assert on == []
    await _set(hass, STOP, "off")
    await clock.advance(hass, RETRY)
    assert _targets(on) == [STOP]


async def test_stop_that_was_on_before_the_outage_and_is_lifted_during_it_is_set_again(hass, clock):
    """A manual stop swallowed the transition; lifting it mid-outage must not drain the battery."""
    on, _ = _services(hass)
    await _state(hass, stop="on")
    await _setup(hass, _use(STOP_BLUEPRINT))
    await _set(hass, VOLTAGE, 0)
    await clock.advance(hass, JUST_OVER)
    assert on == []
    await _set(hass, STOP, "off")
    await clock.advance(hass, RETRY)
    assert _targets(on) == [STOP]


async def test_stop_is_sent_again_when_the_charger_did_not_take_it(hass, clock):
    on, _ = _services(hass)
    await _state(hass)
    await _setup(hass, _use(STOP_BLUEPRINT))
    await _set(hass, VOLTAGE, 0)
    await clock.advance(hass, JUST_OVER)
    assert len(on) == 1
    await clock.advance(hass, RETRY)  # the switch is still off
    assert len(on) == 2


async def test_stop_is_not_repeated_once_the_charger_holds_it(hass, clock):
    on, _ = _services(hass)
    await _state(hass)
    await _setup(hass, _use(STOP_BLUEPRINT))
    await _set(hass, VOLTAGE, 0)
    await clock.advance(hass, JUST_OVER)
    await _set(hass, STOP, "on")
    await clock.advance(hass, RETRY * 3)
    assert len(on) == 1


async def test_stop_retries_end_when_the_grid_returns(hass, clock):
    on, _ = _services(hass)
    await _state(hass)
    await _setup(hass, _use(STOP_BLUEPRINT))
    await _set(hass, VOLTAGE, 0)
    await clock.advance(hass, JUST_OVER)
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, RETRY * 3)
    assert len(on) == 1
    assert hass.states.get("automation.automation_0").attributes["current"] == 0


async def test_stop_a_second_outage_waits_its_own_five_minutes(hass, clock):
    """The retry of the first outage must not shorten the hold of the next one."""
    on, _ = _services(hass)
    await _state(hass)
    await _setup(hass, _use(STOP_BLUEPRINT))
    await _set(hass, VOLTAGE, 0)
    await clock.advance(hass, JUST_OVER)
    await _set(hass, STOP, "on")
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, timedelta(minutes=1))
    await _set(hass, STOP, "off")
    await _set(hass, VOLTAGE, "unavailable")
    await clock.advance(hass, JUST_UNDER)
    assert len(on) == 1
    await clock.advance(hass, timedelta(seconds=15))
    assert len(on) == 2


async def _start_home_assistant(hass: HomeAssistant, *automations: dict) -> None:
    hass.set_state(CoreState.not_running)  # automations wait for the start to finish
    await _setup(hass, *automations)
    # Start the way Home Assistant does: automations are armed by a startup
    # job (2026.10 and later), and a start trigger fires at STARTED.
    await hass.async_start()
    await _settle(hass)


async def test_stop_follows_a_restart_in_the_middle_of_an_outage(hass, clock):
    """The trigger connects already true after a restart and never arms; the start covers it."""
    on, _ = _services(hass)
    await _state(hass, volt=0)
    await _start_home_assistant(hass, _use(STOP_BLUEPRINT))
    await clock.advance(hass, timedelta(seconds=1))
    assert _targets(on) == [STOP]


async def test_stop_after_a_restart_waits_for_a_sensor_that_is_not_loaded_yet(hass, clock):
    on, _ = _services(hass)
    await _state(hass, volt="unavailable")
    await _start_home_assistant(hass, _use(STOP_BLUEPRINT))
    await clock.advance(hass, HOLD * 2)
    assert on == []


async def test_stop_after_a_restart_follows_a_sensor_that_loads_into_an_outage(hass, clock):
    on, _ = _services(hass)
    await _state(hass, volt="unavailable")
    await _start_home_assistant(hass, _use(STOP_BLUEPRINT))
    await _set(hass, VOLTAGE, 0)
    await clock.advance(hass, JUST_UNDER)
    assert on == []
    await clock.advance(hass, timedelta(seconds=15))
    assert _targets(on) == [STOP]


async def test_stop_after_a_restart_with_the_grid_present_does_nothing(hass, clock):
    on, _ = _services(hass)
    await _state(hass)
    await _start_home_assistant(hass, _use(STOP_BLUEPRINT))
    await clock.advance(hass, HOLD * 2)
    assert on == []


# --- Resume on grid return ------------------------------------------------------


@pytest.mark.parametrize("reading", ["190.1", "230", "253"])
async def test_resume_turns_off_stop_charging_after_five_minutes_of_grid(hass, clock, reading):
    on, off = _services(hass)
    await _state(hass)
    await _setup(hass, _use(RESUME_BLUEPRINT))
    await _stop_in_outage(hass)
    await _set(hass, VOLTAGE, reading)
    await clock.advance(hass, JUST_UNDER)
    assert off == []
    await clock.advance(hass, timedelta(seconds=15))
    assert _targets(off) == [STOP]
    assert on == []


@pytest.mark.parametrize("reading", ["0", "150", "190", "unavailable", "unknown", "no reading"])
async def test_resume_needs_a_voltage_above_the_threshold(hass, clock, reading):
    _, off = _services(hass)
    await _state(hass)
    await _setup(hass, _use(RESUME_BLUEPRINT))
    await _stop_in_outage(hass)
    await _set(hass, VOLTAGE, reading)
    await clock.advance(hass, HOLD * 2)
    assert off == []


async def test_resume_threshold_is_configurable(hass, clock):
    _, off = _services(hass)
    await _state(hass)
    await _setup(hass, _use(RESUME_BLUEPRINT, threshold=210))
    await _stop_in_outage(hass)
    await _set(hass, VOLTAGE, 205)
    await clock.advance(hass, JUST_OVER)
    assert off == []
    await _set(hass, VOLTAGE, 215)
    await clock.advance(hass, JUST_OVER)
    assert _targets(off) == [STOP]


@pytest.mark.parametrize("dip", ["0", "150", "unavailable"])
async def test_resume_a_dip_restarts_the_five_minutes(hass, clock, dip):
    _, off = _services(hass)
    await _state(hass)
    await _setup(hass, _use(RESUME_BLUEPRINT))
    await _stop_in_outage(hass)
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, JUST_UNDER)
    await _set(hass, VOLTAGE, dip)
    await clock.advance(hass, timedelta(seconds=30))
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, JUST_UNDER)
    assert off == []
    await clock.advance(hass, timedelta(seconds=15))
    assert _targets(off) == [STOP]


async def test_resume_leaves_stop_on_while_one_charge_is_on(hass, clock):
    on, off = _services(hass)
    await _state(hass, one_charge="on")
    await _setup(hass, _use(RESUME_BLUEPRINT))
    await _stop_in_outage(hass)
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, JUST_OVER)
    assert on == []
    assert off == []


@pytest.mark.parametrize(
    ("stop", "one_charge"),
    [("off", "off"), ("unavailable", "off"), ("on", "unavailable"), ("unavailable", "unavailable")],
)
async def test_resume_sends_nothing_when_not_stopped_or_the_charger_is_away(
    hass, clock, stop, one_charge,
):
    _, off = _services(hass)
    await _state(hass, volt=0, one_charge=one_charge)
    await _setup(hass, _use(RESUME_BLUEPRINT))
    await _set(hass, STOP, stop)
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, JUST_OVER)
    assert off == []


async def _charger_away_across_the_deadline(hass, clock) -> list:
    """S2-03: the grid is back, but the charger is unreachable when the five minutes end."""
    _, off = _services(hass)
    await _state(hass)
    await _setup(hass, _use(RESUME_BLUEPRINT))
    await _stop_in_outage(hass)
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, timedelta(seconds=120))
    await _set(hass, STOP, "unavailable")
    await _set(hass, ONE_CHARGE, "unavailable")
    await clock.advance(hass, timedelta(seconds=190))
    assert off == []
    return off


async def test_resume_lifts_the_stop_when_a_charger_away_at_the_deadline_returns(hass, clock):
    off = await _charger_away_across_the_deadline(hass, clock)
    await _set(hass, ONE_CHARGE, "off")
    await _set(hass, STOP, "on")
    await clock.advance(hass, timedelta(seconds=1))
    assert _targets(off) == [STOP]


async def test_resume_keeps_the_stop_when_the_charger_returns_without_grid(hass, clock):
    off = await _charger_away_across_the_deadline(hass, clock)
    await _set(hass, VOLTAGE, 0)
    await _set(hass, ONE_CHARGE, "off")
    await _set(hass, STOP, "on")
    await clock.advance(hass, HOLD)
    assert off == []


async def test_resume_keeps_the_stop_when_the_charger_returns_with_one_charge_on(hass, clock):
    off = await _charger_away_across_the_deadline(hass, clock)
    await _set(hass, ONE_CHARGE, "on")
    await _set(hass, STOP, "on")
    await clock.advance(hass, HOLD)
    assert off == []


async def test_resume_gives_up_on_a_charger_away_for_an_hour(hass, clock):
    off = await _charger_away_across_the_deadline(hass, clock)
    await clock.advance(hass, timedelta(minutes=61))
    await _set(hass, ONE_CHARGE, "off")
    await _set(hass, STOP, "on")
    await clock.advance(hass, HOLD)
    assert off == []


async def test_resume_a_dip_while_waiting_for_the_charger_restarts_the_five_minutes(hass, clock):
    """R-08: the grid dips while the charger is still away; it must hold five
    minutes again before the stop is lifted, not seconds."""
    off = await _charger_away_across_the_deadline(hass, clock)
    await _set(hass, VOLTAGE, 0)
    await clock.advance(hass, timedelta(seconds=60))
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, timedelta(seconds=5))
    await _set(hass, ONE_CHARGE, "off")
    await _set(hass, STOP, "on")
    await clock.advance(hass, timedelta(seconds=1))
    assert off == []
    await clock.advance(hass, JUST_UNDER - timedelta(seconds=6))
    assert off == []
    await clock.advance(hass, timedelta(seconds=15))
    assert _targets(off) == [STOP]


async def test_resume_retries_a_release_the_charger_missed(hass, clock):
    """R-09: the charger drops out just before the deadline while its switches
    still show their last state, so the release fails; when it comes back with
    the stop still on, the release is sent again."""
    from homeassistant.exceptions import HomeAssistantError

    calls = []

    async def turn_off(call):
        calls.append(call)
        if len(calls) == 1:
            raise HomeAssistantError("charger unreachable")
        hass.states.async_set(STOP, "off")

    async_mock_service(hass, "switch", "turn_on")
    hass.services.async_register("switch", "turn_off", turn_off)
    await _state(hass)
    await _setup(hass, _use(RESUME_BLUEPRINT))
    await _stop_in_outage(hass)
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, JUST_OVER)
    assert len(calls) == 1
    await _set(hass, STOP, "unavailable")
    await _set(hass, ONE_CHARGE, "unavailable")
    await clock.advance(hass, timedelta(minutes=3))
    await _set(hass, ONE_CHARGE, "off")
    await _set(hass, STOP, "on")
    await clock.advance(hass, timedelta(seconds=1))
    assert len(calls) == 2
    assert hass.states.get(STOP).state == "off"


async def test_resume_does_not_lift_a_stop_on_a_restart_with_the_grid_present(hass, clock):
    _, off = _services(hass)
    await _state(hass, stop="on")
    await _setup(hass, _use(RESUME_BLUEPRINT))
    await clock.advance(hass, HOLD * 2)
    assert off == []


async def test_resume_does_not_lift_a_stop_turned_on_while_the_grid_is_present(hass, clock):
    _, off = _services(hass)
    await _state(hass)
    await _setup(hass, _use(RESUME_BLUEPRINT))
    await _set(hass, STOP, "on")
    await clock.advance(hass, HOLD * 2)
    assert off == []


@pytest.mark.parametrize("blip", ["unavailable", "unknown", "no reading"])
async def test_resume_does_not_lift_a_stop_after_a_sensor_blip(hass, clock, blip):
    """Audit F012: the sensor dropping out is not a grid outage, so nothing it
    lifts may be a stop someone else turned on (by hand, low battery, SOC)."""
    _, off = _services(hass)
    await _state(hass, stop="on")
    await _setup(hass, _use(RESUME_BLUEPRINT))
    await _set(hass, VOLTAGE, blip)
    await clock.advance(hass, timedelta(seconds=30))
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, HOLD * 2)
    assert off == []


async def test_resume_does_not_lift_a_stop_when_the_sensor_comes_up_after_a_restart(hass, clock):
    """Audit F012: the sensor had no number while Home Assistant started."""
    _, off = _services(hass)
    await _state(hass, volt="unavailable", stop="on")
    await _setup(hass, _use(RESUME_BLUEPRINT))
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, HOLD * 2)
    assert off == []


async def test_resume_does_not_lift_a_stop_that_was_on_before_the_outage(hass, clock):
    """Audit F012/F064: a stop someone set earlier stays through an outage."""
    _, off = _services(hass)
    await _state(hass, stop="on")
    await _setup(hass, _use(RESUME_BLUEPRINT))
    await _set(hass, VOLTAGE, 0)
    await clock.advance(hass, JUST_OVER)
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, HOLD * 2)
    assert off == []


async def test_resume_does_not_lift_a_stop_set_with_the_grid_present_before_an_outage(hass, clock):
    """Audit F064: a low-battery or SOC stop is not the grid's stop."""
    _, off = _services(hass)
    await _state(hass)
    await _setup(hass, _use(RESUME_BLUEPRINT))
    await _set(hass, STOP, "on")
    await _set(hass, VOLTAGE, 0)
    await clock.advance(hass, JUST_OVER)
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, HOLD * 2)
    assert off == []


async def test_resume_lifts_a_stop_turned_on_while_the_sensor_was_offline(hass, clock):
    """An offline grid sensor counts as no grid, as in the no-grid blueprint."""
    _, off = _services(hass)
    await _state(hass)
    await _setup(hass, _use(RESUME_BLUEPRINT))
    await _stop_in_outage(hass, "unavailable")
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, JUST_OVER)
    assert _targets(off) == [STOP]


async def test_resume_does_not_lift_a_deliberate_stop_made_after_the_grid_returned(hass, clock):
    _, off = _services(hass)
    await _state(hass)
    await _setup(hass, _use(RESUME_BLUEPRINT))
    await _stop_in_outage(hass)
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, timedelta(minutes=1))
    await _set(hass, STOP, "off")
    await _set(hass, STOP, "on")
    await clock.advance(hass, HOLD * 2)
    assert off == []


@pytest.mark.parametrize("loading", [None, VOLTAGE, STOP], ids=["ready", "voltage", "stop"])
async def test_resume_leaves_a_pre_outage_stop_on_after_a_restart(hass, clock, loading):
    _, off = _services(hass)
    await _state(hass, volt=230, stop="on")  # Manual or SOC Stop with the grid present.
    await _set(hass, VOLTAGE, 0)
    if loading is not None:
        await _set(hass, loading, "unavailable")
    await _start_home_assistant(hass, _use(RESUME_BLUEPRINT))
    if loading is not None:
        await _set(hass, loading, 0 if loading == VOLTAGE else "on")
        await clock.advance(hass, timedelta(minutes=2))
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, JUST_OVER)
    assert off == []


@pytest.mark.parametrize("sag", ["185", "120", "100"])
async def test_resume_does_not_lift_a_stop_made_while_a_loaded_grid_sags(hass, clock, sag):
    """A SOC, low-battery or manual Stop while the car's load pulls a weak grid
    under "Grid is back above" is not an outage stop: only "No grid below" is."""
    _, off = _services(hass)
    await _state(hass)
    await _setup(hass, _use(RESUME_BLUEPRINT))
    await _set(hass, VOLTAGE, sag)
    await _set(hass, STOP, "on")
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, HOLD * 2)
    assert off == []


async def test_resume_no_grid_threshold_is_configurable(hass, clock):
    _, off = _services(hass)
    await _state(hass)
    await _setup(hass, _use(RESUME_BLUEPRINT, no_grid_threshold=160))
    await _stop_in_outage(hass, 150)
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, JUST_OVER)
    assert _targets(off) == [STOP]


async def test_resume_after_a_restart_with_a_sagging_grid_leaves_the_stop(hass, clock):
    _, off = _services(hass)
    await _state(hass, volt=150, stop="on")
    await _start_home_assistant(hass, _use(RESUME_BLUEPRINT))
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, HOLD * 2)
    assert off == []


async def test_resume_lifts_a_stop_that_turns_on_during_an_outage_after_startup(hass, clock):
    _, off = _services(hass)
    await _state(hass, volt="unavailable", stop="unavailable")
    await _start_home_assistant(hass, _use(RESUME_BLUEPRINT))
    await _set(hass, STOP, "off")
    await _set(hass, STOP, "on")
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, JUST_OVER)
    assert _targets(off) == [STOP]


async def test_resume_after_a_restart_leaves_a_stop_whose_sensor_loads_with_grid(hass, clock):
    _, off = _services(hass)
    await _state(hass, volt="unavailable", stop="on")
    await _start_home_assistant(hass, _use(RESUME_BLUEPRINT))
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, HOLD * 2)
    assert off == []


# --- Both together --------------------------------------------------------------


async def test_a_full_outage_stops_and_resumes_exactly_once(hass, clock):
    on, off = _services(hass)
    await _state(hass)
    await _setup(hass, _use(STOP_BLUEPRINT), _use(RESUME_BLUEPRINT))
    await _set(hass, VOLTAGE, "unavailable")
    await clock.advance(hass, JUST_OVER)
    assert (_targets(on), off) == ([STOP], [])
    await _set(hass, STOP, "on")
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, JUST_OVER)
    assert (_targets(on), _targets(off)) == ([STOP], [STOP])
    await _set(hass, STOP, "off")
    await clock.advance(hass, HOLD * 2)
    assert (len(on), len(off)) == (1, 1)


async def test_the_voltage_sag_of_a_resumed_charge_does_not_start_a_stop_cycle(hass, clock):
    """Why the two thresholds differ: the car's own load may pull the line below 190 V."""
    on, off = _services(hass)
    await _state(hass)
    await _setup(hass, _use(STOP_BLUEPRINT), _use(RESUME_BLUEPRINT))
    await _stop_in_outage(hass)
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, JUST_OVER)
    assert _targets(off) == [STOP]
    await _set(hass, STOP, "off")
    await _set(hass, VOLTAGE, 165)
    await clock.advance(hass, HOLD * 2)
    assert on == []
    assert len(off) == 1


# --- The integration's real switches --------------------------------------------


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_blueprints_drive_the_real_stop_charging_switch(hass, clock, aioclient_mock):
    host = "10.0.0.50"
    entry = _entry(hass, host)
    _mock_charger(aioclient_mock, host, json=dict(_REAL_MAIN, evseEnabled=0, oneCharge=0))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    stop = "switch.eveus_ev_charger_stop_charging"
    one_charge = "switch.eveus_ev_charger_one_charge"
    assert hass.states.get(stop).state == "off"
    assert hass.states.get(one_charge).state == "off"

    await _set(hass, VOLTAGE, 230)
    await _setup(
        hass,
        _use(STOP_BLUEPRINT, stop_switch=stop, one_charge_switch=one_charge),
        _use(RESUME_BLUEPRINT, stop_switch=stop, one_charge_switch=one_charge),
    )

    def commands() -> list[dict]:
        return [
            parse_qs(data)
            for method, url, data, _ in aioclient_mock.mock_calls
            if str(url).endswith("/pageEvent")
        ]

    aioclient_mock.mock_calls.clear()
    await _set(hass, VOLTAGE, "unavailable")
    await clock.advance(hass, JUST_OVER)
    assert commands() == [{"pageevent": ["evseEnabled"], "evseEnabled": ["1"]}]
    assert hass.states.get(stop).state == "on"

    # The charger now reports the stop, or the next poll would correct the switch.
    aioclient_mock.clear_requests()
    _mock_charger(aioclient_mock, host, json=dict(_REAL_MAIN, evseEnabled=1, oneCharge=0))
    await entry.runtime_data.updater.async_refresh()
    await _settle(hass)
    assert hass.states.get(stop).state == "on"

    aioclient_mock.mock_calls.clear()
    await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, JUST_OVER)
    assert commands() == [{"pageevent": ["evseEnabled"], "evseEnabled": ["0"]}]


# ---------------------------------------------------------------------------
# Audit 2026-11-12 #07: the threshold is in volts whatever unit the sensor
# displays. A missing unit stays volts; an unsupported unit has no number.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("blueprint", "reading", "unit", "acts"),
    [
        (STOP_BLUEPRINT, 0.230, "kV", False),     # healthy grid in kV
        (STOP_BLUEPRINT, 230000, "mV", False),    # healthy grid in mV
        (STOP_BLUEPRINT, 0.006, "kV", True),      # 6 V: no grid
        (STOP_BLUEPRINT, 230, None, False),       # unitless template sensor = V
        (STOP_BLUEPRINT, 230, "W", True),         # not a voltage: no number
        (RESUME_BLUEPRINT, 6000, "mV", False),    # 6 V must not lift Stop
        (RESUME_BLUEPRINT, 0.230, "kV", True),    # grid back, in kV
        (RESUME_BLUEPRINT, 230, None, True),
        (RESUME_BLUEPRINT, 230, "W", False),
    ],
)
async def test_grid_threshold_is_volts_in_any_sensor_unit(hass, freezer, blueprint, reading, unit, acts):
    on, off = _services(hass)
    stopping = blueprint == STOP_BLUEPRINT
    await _state(hass)
    await _setup(hass, _use(blueprint))
    if not stopping:
        await _stop_in_outage(hass)
    attributes = {"device_class": "voltage"}
    if unit is not None:
        attributes["unit_of_measurement"] = unit
    hass.states.async_set(VOLTAGE, str(reading), attributes)
    await _settle(hass)
    await _Clock(freezer).advance(hass, JUST_OVER)
    acted = (on if stopping else off)
    assert bool(acted) is acts
    assert (off if stopping else on) == []


# --- Audit F063: the two switches must belong to one charger -------------------


def _register_switches(hass: HomeAssistant, stop_device: str, one_charge_device: str) -> None:
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    entry = MockConfigEntry(domain="test")
    entry.add_to_hass(hass)
    devices = dr.async_get(hass)
    registry = er.async_get(hass)
    for name, entity, device in (
        ("stop", STOP, stop_device),
        ("one_charge", ONE_CHARGE, one_charge_device),
    ):
        device_id = devices.async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={("test", device)}
        ).id
        registry.async_get_or_create(
            "switch", "test", name, suggested_object_id=entity.split(".")[1],
            config_entry=entry, device_id=device_id,
        )


@pytest.mark.parametrize("blueprint", [STOP_BLUEPRINT, RESUME_BLUEPRINT])
async def test_switches_of_two_chargers_are_reported(hass, clock, blueprint):
    create = async_mock_service(hass, "persistent_notification", "create")
    on, off = _services(hass)
    _register_switches(hass, "charger-a", "charger-b")
    await _state(hass)
    await _setup(hass, _use(blueprint))
    if blueprint == STOP_BLUEPRINT:
        await _set(hass, VOLTAGE, 0)
    else:
        await _stop_in_outage(hass)
        await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, JUST_OVER)
    assert len(create) == 1
    assert "One Charge" in create[0].data["message"]
    assert (_targets(on) if blueprint == STOP_BLUEPRINT else _targets(off)).count(STOP) >= 1


@pytest.mark.parametrize("blueprint", [STOP_BLUEPRINT, RESUME_BLUEPRINT])
async def test_switches_of_one_charger_are_not_reported(hass, clock, blueprint):
    create = async_mock_service(hass, "persistent_notification", "create")
    _services(hass)
    _register_switches(hass, "charger-a", "charger-a")
    await _state(hass)
    await _setup(hass, _use(blueprint))
    if blueprint == STOP_BLUEPRINT:
        await _set(hass, VOLTAGE, 0)
    else:
        await _stop_in_outage(hass)
        await _set(hass, VOLTAGE, 230)
    await clock.advance(hass, JUST_OVER)
    assert create == []
