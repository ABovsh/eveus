"""The low-house-battery blueprint, loaded from the shipped file into a real Home Assistant.

What matters is when the Stop switch is turned on: on the battery %, on the
battery voltage, or on whichever is reached first — and never on a reading that
is missing, nor on a dip shorter than two minutes.
"""
from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path

import pytest
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    async_mock_service,
)

from .blueprint_files import install

BLUEPRINT = (
    Path(__file__).resolve().parents[1]
    / "blueprints" / "automation" / "eveus" / "stop_on_low_house_battery.yaml"
)
SOC, VOLT, STOP = "sensor.house_soc", "sensor.house_voltage", "switch.charger_stop"
HOLD = timedelta(minutes=2)


async def _setup(hass: HomeAssistant, **inputs: object):
    target = Path(hass.config.path("blueprints/automation/eveus"))
    target.mkdir(parents=True, exist_ok=True)
    install(BLUEPRINT, target)
    calls = async_mock_service(hass, "switch", "turn_on")
    hass.states.async_set(STOP, "off")
    assert await async_setup_component(
        hass,
        "automation",
        {"automation": {"use_blueprint": {
            "path": f"eveus/{BLUEPRINT.name}",
            "input": {"stop_switch": STOP, **inputs},
        }}},
    )
    await hass.async_block_till_done()
    return calls


def _stopped(calls) -> list[str]:
    """The switches the blueprint turned on, flattened (the target arrives as a list)."""
    return [e for c in calls for e in ([c.data["entity_id"]] if isinstance(c.data["entity_id"], str) else c.data["entity_id"])]


async def _wait(hass: HomeAssistant, delta: timedelta) -> None:
    await _settle()
    async_fire_time_changed(hass, dt_util.utcnow() + delta)
    await _settle()


async def _settle() -> None:
    """Let pending events run. A blueprint run that waits for a retry is a running
    task, so ``async_block_till_done`` would wait for it as well."""
    for _ in range(30):
        await asyncio.sleep(0)


def _set(hass: HomeAssistant, soc: object = 80, volt: object = 52.0) -> None:
    hass.states.async_set(SOC, str(soc))
    hass.states.async_set(VOLT, str(volt))


# --- an existing automation: only the three original inputs -------------------


async def test_a_blueprint_set_up_before_the_voltage_option_still_stops_on_percent(hass):
    _set(hass)
    calls = await _setup(hass, battery_soc=SOC, threshold=40)
    _set(hass, soc=35)
    await _settle()
    assert calls == []
    await _wait(hass, HOLD + timedelta(seconds=5))
    assert _stopped(calls) == [STOP]


async def test_a_dip_shorter_than_two_minutes_stops_nothing(hass):
    _set(hass)
    calls = await _setup(hass, battery_soc=SOC, threshold=40)
    _set(hass, soc=35)
    await _settle()
    await _wait(hass, timedelta(seconds=90))
    _set(hass, soc=45)
    await _settle()
    await _wait(hass, HOLD + timedelta(minutes=1))
    assert calls == []


@pytest.mark.parametrize("reading", ["unavailable", "unknown"])
async def test_a_missing_reading_stops_nothing(hass, reading):
    _set(hass)
    calls = await _setup(hass, battery_soc=SOC, threshold=40)
    _set(hass, soc=reading)
    await _settle()
    await _wait(hass, HOLD + timedelta(minutes=1))
    assert calls == []


# --- the choice -----------------------------------------------------------------


async def test_voltage_mode_stops_on_voltage_and_ignores_the_percent(hass):
    _set(hass)
    calls = await _setup(
        hass, stop_mode="voltage", battery_voltage=VOLT, voltage_threshold=49,
    )
    _set(hass, soc=5, volt=52.0)  # % drifted to empty, voltage is fine
    await _settle()
    await _wait(hass, HOLD + timedelta(seconds=5))
    assert calls == []
    _set(hass, soc=5, volt=48.5)
    await _settle()
    await _wait(hass, HOLD + timedelta(minutes=1))
    assert _stopped(calls) == [STOP]


async def test_percent_mode_ignores_the_voltage(hass):
    _set(hass)
    calls = await _setup(
        hass, stop_mode="soc", battery_soc=SOC, threshold=40,
        battery_voltage=VOLT, voltage_threshold=49,
    )
    _set(hass, soc=80, volt=47.0)
    await _settle()
    await _wait(hass, HOLD + timedelta(seconds=5))
    assert calls == []


@pytest.mark.parametrize(("soc", "volt"), [(35, 52.0), (80, 48.5)])
async def test_either_mode_stops_on_whichever_is_reached_first(hass, soc, volt):
    _set(hass)
    calls = await _setup(
        hass, stop_mode="either", battery_soc=SOC, threshold=40,
        battery_voltage=VOLT, voltage_threshold=49,
    )
    _set(hass, soc=soc, volt=volt)
    await _settle()
    await _wait(hass, HOLD + timedelta(seconds=5))
    assert _stopped(calls) == [STOP]


async def test_either_mode_stops_once_when_both_are_low(hass):
    _set(hass)
    calls = await _setup(
        hass, stop_mode="either", battery_soc=SOC, threshold=40,
        battery_voltage=VOLT, voltage_threshold=49,
    )
    _set(hass, soc=30, volt=48.0)
    await _settle()
    await _wait(hass, HOLD + timedelta(minutes=1))
    assert len(calls) == 1


async def test_either_mode_with_one_sensor_missing_still_uses_the_other(hass):
    _set(hass)
    calls = await _setup(
        hass, stop_mode="either", battery_soc=SOC, threshold=40,
        battery_voltage=VOLT, voltage_threshold=49,
    )
    _set(hass, soc="unavailable", volt=48.0)
    await _settle()
    await _wait(hass, HOLD + timedelta(seconds=5))
    assert len(calls) == 1


# Audit 2026-11-12 #07: the volt limit holds in any sensor unit.
@pytest.mark.parametrize(
    ("healthy", "low", "unit"),
    [("52000", "46500", "mV"), ("0.052", "0.0465", "kV"), ("52", "46.5", "V")],
)
async def test_low_battery_voltage_is_compared_in_volts(hass: HomeAssistant, healthy, low, unit) -> None:
    attributes = {"unit_of_measurement": unit, "device_class": "voltage"}
    hass.states.async_set(VOLT, healthy, attributes)
    calls = await _setup(hass, stop_mode="voltage", battery_voltage=VOLT, voltage_threshold=48)
    await _wait(hass, timedelta(minutes=2, seconds=5))
    assert _stopped(calls) == []
    hass.states.async_set(VOLT, low, attributes)
    await _settle()
    await _wait(hass, timedelta(minutes=2, seconds=5))
    assert _stopped(calls) == [STOP]


# --- Audit F013: the stop is retried until the charger holds it ---------------

RETRY = timedelta(minutes=5)


async def test_a_stop_the_charger_did_not_take_is_sent_again(hass):
    _set(hass)
    calls = await _setup(hass, battery_soc=SOC, threshold=40)
    _set(hass, soc=35)
    await _wait(hass, HOLD + timedelta(seconds=5))
    assert len(calls) == 1  # the mocked switch stays off
    await _wait(hass, HOLD + RETRY)
    assert len(calls) == 2


async def test_a_stop_the_charger_holds_is_not_repeated(hass):
    _set(hass)
    calls = await _setup(hass, battery_soc=SOC, threshold=40)
    _set(hass, soc=35)
    await _wait(hass, HOLD + timedelta(seconds=5))
    hass.states.async_set(STOP, "on")
    await _wait(hass, HOLD + RETRY * 3)
    assert len(calls) == 1


async def test_a_stop_already_on_is_left_alone(hass):
    _set(hass)
    calls = await _setup(hass, battery_soc=SOC, threshold=40)
    hass.states.async_set(STOP, "on")
    _set(hass, soc=35)
    await _wait(hass, HOLD + timedelta(seconds=5))
    assert calls == []


async def test_retries_end_when_the_battery_recovers(hass):
    _set(hass)
    calls = await _setup(hass, battery_soc=SOC, threshold=40)
    _set(hass, soc=35)
    await _wait(hass, HOLD + timedelta(seconds=5))
    _set(hass, soc=60)
    await _wait(hass, HOLD + RETRY)
    assert len(calls) == 1
    assert hass.states.get("automation.automation_0").attributes["current"] == 0


async def test_a_charger_that_comes_back_still_gets_the_stop(hass):
    _set(hass)
    calls = await _setup(hass, battery_soc=SOC, threshold=40)
    hass.states.async_set(STOP, "unavailable")
    _set(hass, soc=35)
    await _wait(hass, HOLD + timedelta(seconds=5))
    assert calls == []
    hass.states.async_set(STOP, "off")
    await _wait(hass, HOLD + RETRY)
    assert len(calls) == 1


# --- Either: each reading has to hold for two minutes on its own --------------


async def test_either_mode_does_not_chain_two_short_dips_into_one(hass, freezer):
    async def advance(seconds: int) -> None:
        await _settle()  # a state change starts its two minutes before the clock moves
        freezer.tick(timedelta(seconds=seconds))
        async_fire_time_changed(hass, dt_util.utcnow())
        await _settle()

    _set(hass)
    calls = await _setup(
        hass, stop_mode="either", battery_soc=SOC, threshold=40,
        battery_voltage=VOLT, voltage_threshold=49,
    )
    _set(hass, soc=35, volt=52.0)
    await advance(90)
    _set(hass, soc=80, volt=48.5)  # the voltage takes over before the % held for two minutes
    await advance(90)
    assert calls == []
    await advance(40)  # the voltage alone has now held for two minutes
    assert len(calls) == 1


@pytest.mark.parametrize("soc", ["-1", "101", "250"])
async def test_a_percent_outside_zero_to_hundred_is_not_a_reading(hass, soc):
    _set(hass)
    calls = await _setup(hass, battery_soc=SOC, threshold=40)
    _set(hass, soc=soc)
    await _wait(hass, HOLD + timedelta(minutes=1))
    assert calls == []


# --- Audit F062: a missing sensor is reported, not silent ---------------------


def _notifications(hass: HomeAssistant):
    return (
        async_mock_service(hass, "persistent_notification", "create"),
        async_mock_service(hass, "persistent_notification", "dismiss"),
    )


@pytest.mark.parametrize(
    "inputs",
    [
        {"battery_voltage": VOLT},                                 # % mode, no % sensor
        {"stop_mode": "voltage", "battery_soc": SOC},              # voltage mode, no voltage sensor
        {"stop_mode": "either", "battery_soc": SOC},               # half a rule
        {"stop_mode": "either", "battery_voltage": VOLT},
        {},
    ],
)
async def test_a_missing_sensor_is_reported_when_automations_reload(hass, inputs):
    create, dismiss = _notifications(hass)
    await _setup(hass, **inputs)
    hass.bus.async_fire("automation_reloaded")
    await _settle()
    assert len(create) == 1
    assert "sensor" in create[0].data["message"].lower()
    assert dismiss == []


async def test_a_missing_sensor_is_reported_at_start(hass):
    create, _ = _notifications(hass)
    hass.set_state(CoreState.not_running)
    await _setup(hass, battery_voltage=VOLT)
    assert create == []
    # Start the way Home Assistant does: automations are armed by a startup
    # job (2026.10 and later), and a start trigger fires at STARTED.
    await hass.async_start()
    await _settle()
    assert len(create) == 1


@pytest.mark.parametrize(
    "inputs",
    [
        {"battery_soc": SOC},
        {"stop_mode": "voltage", "battery_voltage": VOLT},
        {"stop_mode": "either", "battery_soc": SOC, "battery_voltage": VOLT},
    ],
)
async def test_a_complete_choice_reports_nothing(hass, inputs):
    create, dismiss = _notifications(hass)
    await _setup(hass, **inputs)
    hass.bus.async_fire("automation_reloaded")
    await _settle()
    assert create == []
    assert len(dismiss) == 1  # a notice left from an earlier mistake goes away


# --- a battery already low when the rule is attached --------------------------


async def test_a_battery_already_low_at_start_is_stopped_after_two_minutes(hass):
    _notifications(hass)
    hass.set_state(CoreState.not_running)
    _set(hass, soc=35)
    calls = await _setup(hass, battery_soc=SOC, threshold=40)
    await hass.async_start()
    await _wait(hass, HOLD - timedelta(seconds=10))
    assert calls == []
    await _wait(hass, HOLD + timedelta(seconds=5))
    assert _stopped(calls) == [STOP]


async def test_a_battery_low_at_start_that_recovers_within_two_minutes_stops_nothing(hass):
    _notifications(hass)
    hass.set_state(CoreState.not_running)
    _set(hass, soc=35)
    calls = await _setup(hass, battery_soc=SOC, threshold=40)
    await hass.async_start()
    await _wait(hass, timedelta(seconds=60))
    _set(hass, soc=60)
    await _wait(hass, HOLD + RETRY)
    assert calls == []
    assert hass.states.get("automation.automation_0").attributes["current"] == 0


async def test_a_battery_already_low_when_automations_reload_is_stopped(hass):
    _notifications(hass)
    _set(hass, soc=35)
    calls = await _setup(hass, battery_soc=SOC, threshold=40)
    hass.bus.async_fire("automation_reloaded")
    await _wait(hass, HOLD + timedelta(seconds=5))
    assert _stopped(calls) == [STOP]


async def test_a_stop_you_lifted_stays_off_when_another_automation_reloads(hass, freezer):
    """Saving any other automation fires the same reload event: the rule was
    not attached anew, so the stop the user lifted is left alone."""
    _notifications(hass)
    _set(hass)
    await _setup(hass, battery_soc=SOC, threshold=40)
    calls = []

    async def turn_on(call):  # the charger takes the stop, as a real switch does
        calls.append(call)
        hass.states.async_set(STOP, "on")

    hass.services.async_register("switch", "turn_on", turn_on)
    _set(hass, soc=35)
    await _wait(hass, HOLD + timedelta(seconds=5))
    assert len(calls) == 1
    assert hass.states.get("automation.automation_0").attributes["current"] == 0
    hass.states.async_set(STOP, "off")  # the user lifts it, the battery still low
    freezer.tick(timedelta(minutes=10))
    hass.bus.async_fire("automation_reloaded")
    await _wait(hass, HOLD + timedelta(seconds=5))
    assert len(calls) == 1


@pytest.mark.parametrize("changed", [True, False])
async def test_a_real_reload_acts_only_when_this_rule_was_saved(hass, freezer, changed):
    """Through the reload service: an edited rule is attached anew and checks the
    low battery; an unchanged one keeps running as it was and does nothing."""
    from unittest.mock import patch

    _notifications(hass)
    _set(hass, soc=35)
    calls = await _setup(hass, battery_soc=SOC, threshold=40)
    freezer.tick(timedelta(minutes=10))
    config = {"automation": {"use_blueprint": {
        "path": f"eveus/{BLUEPRINT.name}",
        "input": {"stop_switch": STOP, "battery_soc": SOC, "threshold": 41 if changed else 40},
    }}}
    with patch("homeassistant.config.load_yaml_config_file", return_value=config):
        await hass.services.async_call("automation", "reload", blocking=True)
    await _wait(hass, HOLD + timedelta(seconds=5))
    assert _stopped(calls) == ([STOP] if changed else [])


async def test_a_stop_already_on_when_the_rule_is_saved_stays_off_once_you_lift_it(hass):
    """R-07: the battery is low and Stop is already on when this rule is saved.
    Nothing is left to do, so lifting the stop during the two-minute check
    must not bring it back (README: once on, it is not turned on again)."""
    _notifications(hass)
    _set(hass, soc=35)
    calls = await _setup(hass, battery_soc=SOC, threshold=40)
    hass.states.async_set(STOP, "on")
    hass.bus.async_fire("automation_reloaded")
    await _wait(hass, timedelta(seconds=60))
    hass.states.async_set(STOP, "off")  # the user resumes charging on purpose
    await _wait(hass, HOLD + timedelta(seconds=5))
    assert calls == []
