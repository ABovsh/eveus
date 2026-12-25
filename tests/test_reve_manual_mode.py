"""REVE manual mode: the station ignores schedules and every limit from the
moment the app's "ignore schedule" Start (``chargingCommand`` 0) or any Stop
(2) is given until the car is unplugged. The station reports no flag for it,
so the integration latches it: on at a 0 or 2, off when the car is
unplugged or the session counters start over (a station restart).
"""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from custom_components.eveus import reve
from test_reve_firmware import _Charger, _binary_setup, _classic_main, _reve_main, _updater
from test_reve_graphql_writes import _WritableCharger, _known, _send


def _payload(**fields: Any) -> dict[str, Any]:
    return {"state": 4, "sessionTime": 100, **fields}


def test_a_session_starts_in_normal_mode() -> None:
    manual = reve.ManualMode()
    manual.observe(_payload())
    assert manual.on is False


@pytest.mark.parametrize("command", [reve._COMMAND_CHARGE_NOW, reve._COMMAND_STOP])
def test_charge_now_or_stop_latches_manual_mode(command: int) -> None:
    manual = reve.ManualMode()
    manual.observe(_payload(), charging_command=command)
    assert manual.on is True


def test_releasing_the_command_does_not_leave_manual_mode() -> None:
    manual = reve.ManualMode()
    manual.observe(_payload(), charging_command=reve._COMMAND_CHARGE_NOW)
    manual.observe(_payload(sessionTime=160))
    assert manual.on is True


@pytest.mark.parametrize("state", [3, 4, 5, 6, 7])
def test_manual_mode_lasts_through_every_state_with_the_car_plugged_in(state: int) -> None:
    manual = reve.ManualMode()
    manual.observe(_payload(), charging_command=reve._COMMAND_CHARGE_NOW)
    manual.observe(_payload(state=state, sessionTime=160))
    assert manual.on is True


@pytest.mark.parametrize("state", [0, 1, 2])
def test_unplugging_the_car_ends_manual_mode(state: int) -> None:
    manual = reve.ManualMode()
    manual.observe(_payload(), charging_command=reve._COMMAND_CHARGE_NOW)
    manual.observe(_payload(state=state, sessionTime=0))
    assert manual.on is False


def test_a_command_seen_while_unplugged_does_not_latch() -> None:
    manual = reve.ManualMode()
    manual.observe(_payload(state=2), charging_command=reve._COMMAND_STOP)
    assert manual.on is False


def test_session_counters_starting_over_end_manual_mode() -> None:
    # A station restart under a plugged-in car: sessionTime goes back to 0
    # and chargingCommand to 1; the station is in normal mode again.
    manual = reve.ManualMode()
    manual.observe(_payload(sessionTime=2000), charging_command=reve._COMMAND_CHARGE_NOW)
    manual.observe(_payload(sessionTime=5))
    assert manual.on is False


def test_a_missing_session_time_or_state_changes_nothing() -> None:
    manual = reve.ManualMode()
    manual.observe(_payload(), charging_command=reve._COMMAND_CHARGE_NOW)
    manual.observe({})
    manual.observe({"sessionTime": None, "state": None})
    assert manual.on is True


def test_the_next_session_starts_clean_after_an_unplug() -> None:
    manual = reve.ManualMode()
    manual.observe(_payload(sessionTime=900), charging_command=reve._COMMAND_STOP)
    manual.observe(_payload(state=2, sessionTime=0))
    manual.observe(_payload(state=3, sessionTime=0))
    manual.observe(_payload(sessionTime=30))
    assert manual.on is False


def test_a_command_written_from_home_assistant_latches_at_once() -> None:
    manual = reve.ManualMode()
    manual.command(reve._COMMAND_START)
    assert manual.on is False
    manual.command(reve._COMMAND_CHARGE_NOW)
    assert manual.on is True


def test_a_restored_manual_mode_is_kept_until_the_car_is_unplugged() -> None:
    manual = reve.ManualMode()
    manual.restore()
    manual.observe(_payload())
    assert manual.on is True
    manual.observe(_payload(state=2, sessionTime=0))
    assert manual.on is False



def test_a_restore_after_the_connector_was_pulled_out_is_dropped() -> None:
    """The sensor is added after the first poll; a car gone by then is not
    put back into manual mode until the next poll."""
    manual = reve.ManualMode()
    manual.observe(_payload(state=2, sessionTime=0))
    manual.restore(on_for=600)
    assert manual.on is False


def test_a_restore_into_a_session_younger_than_manual_mode_is_dropped() -> None:
    """Replugged while Home Assistant was down: the new session has not been
    in manual mode, and nothing else would end it before the next unplug."""
    manual = reve.ManualMode()
    manual.observe(_payload(sessionTime=300))
    manual.restore(on_for=3600)
    assert manual.on is False


def test_a_restore_into_the_same_session_is_kept() -> None:
    manual = reve.ManualMode()
    manual.observe(_payload(sessionTime=7200))
    manual.restore(on_for=3600)
    assert manual.on is True
    manual = reve.ManualMode()
    manual.observe(_payload(sessionTime=3590))
    manual.restore(on_for=3600)
    assert manual.on is True, "a few seconds of clock skew are not a new session"
    manual = reve.ManualMode()
    manual.observe({"state": 4})
    manual.restore(on_for=3600)
    assert manual.on is True, "an unknown session age keeps the restored state"

# ---------------------------------------------------------------------------
# Through the coordinator and the entity
# ---------------------------------------------------------------------------


def _plugged(charger: _Charger, state: int = 4, session_time: int = 600) -> None:
    charger.station["stationState"] = state
    charger.station["session"] = {**charger.station["session"], "sessionTime": session_time}


def test_the_coordinator_latches_a_command_it_reads_and_a_one_charge_it_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    charger, updater = _known(monkeypatch)
    _plugged(charger)
    asyncio.run(updater._async_update_data())
    assert updater.reve_manual_mode is False

    assert _send(updater, "oneCharge", 1) is True
    assert updater.reve_manual_mode is True

    assert _send(updater, "oneCharge", 0) is True
    asyncio.run(updater._async_update_data())
    assert updater.reve_manual_mode is True


def test_an_app_stop_read_from_the_station_latches(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _known(monkeypatch)
    _plugged(charger)
    charger.charging_command = 2
    asyncio.run(updater._async_update_data())
    assert updater.reve_manual_mode is True

    _plugged(charger, state=2, session_time=0)
    charger.charging_command = 1
    asyncio.run(updater._async_update_data())
    assert updater.reve_manual_mode is False


def test_classic_firmware_has_no_manual_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_classic_main())
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    assert updater.reve_manual_mode is None
    added, _ = _binary_setup(updater)
    assert "eveus_manual_mode" not in {e.unique_id for e in added}


def test_the_manual_mode_sensor_follows_the_latch(monkeypatch: pytest.MonkeyPatch) -> None:
    from conftest import disable_state_writes  # noqa: PLC0415

    charger = _WritableCharger(_reve_main())
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    added, _ = _binary_setup(updater)
    sensor = next(e for e in added if e.unique_id == "eveus_manual_mode")
    disable_state_writes(sensor)
    sensor._maybe_finalize_device_info = lambda: None

    assert sensor.available is True
    assert sensor.is_on is False
    assert sensor.entity_category is None
    assert sensor.device_class is None

    _plugged(charger)
    asyncio.run(updater._async_update_data())
    assert _send(updater, "evseEnabled", 1) is True
    assert sensor.is_on is True


def test_the_manual_mode_sensor_restores_its_last_state(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    charger = _WritableCharger(_reve_main())
    _plugged(charger, state=5)
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    added, _ = _binary_setup(updater)
    sensor = next(e for e in added if e.unique_id == "eveus_manual_mode")

    asyncio.run(sensor._async_restore_state(SimpleNamespace(state="unavailable")))
    assert updater.reve_manual_mode is False
    asyncio.run(sensor._async_restore_state(SimpleNamespace(state="on")))
    assert updater.reve_manual_mode is True


def test_the_manual_mode_sensor_passes_how_long_it_was_on(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import timedelta
    from types import SimpleNamespace

    from homeassistant.util import dt as dt_util

    charger = _WritableCharger(_reve_main())
    _plugged(charger, state=5, session_time=300)
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    added, _ = _binary_setup(updater)
    sensor = next(e for e in added if e.unique_id == "eveus_manual_mode")
    on_since = dt_util.utcnow() - timedelta(hours=2)
    asyncio.run(sensor._async_restore_state(SimpleNamespace(state="on", last_changed=on_since)))
    assert updater.reve_manual_mode is False


def test_a_restore_exactly_at_the_slack_is_kept() -> None:
    manual = reve.ManualMode()
    manual.observe(_payload(sessionTime=3600 - reve._RESTORE_SLACK_SECONDS))
    manual.restore(on_for=3600)
    assert manual.on is True


# ---------------------------------------------------------------------------
# REVE_PLUS 1.0.3 reports the mode itself: stationData.chargingManualControl
# ---------------------------------------------------------------------------


def test_the_station_flag_overrides_the_latch_both_ways() -> None:
    manual = reve.ManualMode()
    manual.observe(_payload(), charging_command=reve._COMMAND_STOP)
    manual.report(False)
    manual.observe(_payload(), charging_command=reve._COMMAND_STOP)
    assert manual.on is False, "the station says it left manual mode"
    manual.report(True)
    manual.observe(_payload())
    assert manual.on is True


def test_without_the_flag_the_latch_carries_on_from_the_last_flag() -> None:
    manual = reve.ManualMode()
    manual.report(False)
    manual.observe(_payload(), charging_command=reve._COMMAND_STOP)
    manual.report(None)
    manual.observe(_payload(sessionTime=160))
    assert manual.on is False, "a /main poll keeps the station's last word"


@pytest.mark.parametrize("value", [None, 0, 1, "true"])
def test_anything_but_a_boolean_is_no_flag(value: Any) -> None:
    manual = reve.ManualMode()
    manual.observe(_payload(), charging_command=reve._COMMAND_CHARGE_NOW)
    manual.report(value)
    manual.observe(_payload(sessionTime=160))
    assert manual.on is True


def test_a_command_from_home_assistant_shows_until_the_next_read() -> None:
    manual = reve.ManualMode()
    manual.report(False)
    manual.observe(_payload())
    manual.command(reve._COMMAND_STOP)
    assert manual.on is True
    manual.report(False)
    manual.observe(_payload())
    assert manual.on is False


def test_a_restore_after_the_station_reported_is_ignored() -> None:
    manual = reve.ManualMode()
    manual.report(False)
    manual.observe(_payload())
    manual.restore()
    assert manual.on is False


def test_the_coordinator_reads_the_station_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _known(monkeypatch)
    _plugged(charger)
    charger.charging_command = 2
    charger.station["chargingManualControl"] = False
    asyncio.run(updater._async_update_data())
    assert updater.reve_manual_mode is False

    charger.charging_command = 1
    charger.station["chargingManualControl"] = True
    asyncio.run(updater._async_update_data())
    assert updater.reve_manual_mode is True


def test_the_measurements_read_asks_for_the_flag_but_does_not_require_it() -> None:
    assert "chargingManualControl" in reve.MEASUREMENTS_QUERY
    assert ("chargingManualControl",) not in reve._EXPECTED_PATHS


# ---------------------------------------------------------------------------
# Leaving manual mode (REVE_PLUS 1.0.3: write chargingManualControl false)
# when Home Assistant turns Stop or One Charge off and both end up off
# ---------------------------------------------------------------------------

from test_reve_graphql_writes import _inputs  # noqa: E402


def _in_manual_mode(monkeypatch: pytest.MonkeyPatch, command: int, flag: Any = True):
    charger, updater = _known(monkeypatch)
    _plugged(charger)
    charger.charging_command = command
    if flag is not None:
        charger.station["chargingManualControl"] = flag
    asyncio.run(updater._async_update_data())
    charger.calls.clear()
    return charger, updater


def test_releasing_stop_leaves_manual_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _in_manual_mode(monkeypatch, reve._COMMAND_STOP)
    assert updater.reve_manual_mode is True
    assert _send(updater, "evseEnabled", 0) is True
    assert _inputs(charger) == [{"chargingCommand": 1}, {"chargingManualControl": False}]
    assert updater.reve_manual_mode is False
    asyncio.run(updater._async_update_data())
    assert updater.reve_manual_mode is False


def test_turning_one_charge_off_leaves_manual_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _in_manual_mode(monkeypatch, reve._COMMAND_CHARGE_NOW)
    assert _send(updater, "oneCharge", 0) is True
    assert _inputs(charger) == [{"chargingCommand": 1}, {"chargingManualControl": False}]
    assert updater.reve_manual_mode is False


def test_one_charge_off_while_stopped_stays_in_manual_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _in_manual_mode(monkeypatch, reve._COMMAND_STOP)
    assert _send(updater, "oneCharge", 0) is True
    assert _inputs(charger) == []
    assert updater.reve_manual_mode is True


def test_stopping_does_not_leave_manual_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _in_manual_mode(monkeypatch, reve._COMMAND_START)
    assert _send(updater, "evseEnabled", 1) is True
    assert _inputs(charger) == [{"chargingCommand": 2}]


def test_older_reve_is_not_told_to_leave(monkeypatch: pytest.MonkeyPatch) -> None:
    """REVE_PLUS 1.0.0 reports no flag: only the command, as before."""
    charger, updater = _in_manual_mode(monkeypatch, reve._COMMAND_STOP, flag=None)
    assert _send(updater, "evseEnabled", 0) is True
    assert _inputs(charger) == [{"chargingCommand": 1}]
    assert updater.reve_manual_mode is True


def test_outside_manual_mode_nothing_more_is_written(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _in_manual_mode(monkeypatch, reve._COMMAND_START, flag=False)
    assert _send(updater, "evseEnabled", 0) is True
    assert _inputs(charger) == []


def test_a_read_alone_never_leaves_manual_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """The app's Pause then Resume: both off, the station still in manual mode."""
    charger, updater = _in_manual_mode(monkeypatch, reve._COMMAND_START)
    asyncio.run(updater._async_update_data())
    assert _inputs(charger) == []
    assert updater.reve_manual_mode is True


def test_the_station_refusing_to_leave_shows_on_the_next_read(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _in_manual_mode(monkeypatch, reve._COMMAND_STOP)
    assert _send(updater, "evseEnabled", 0) is True
    charger.station["chargingManualControl"] = True
    asyncio.run(updater._async_update_data())
    assert updater.reve_manual_mode is True


def test_manual_control_is_supported_once_the_station_reports_it() -> None:
    manual = reve.ManualMode()
    assert manual.supported is False
    manual.report(None)
    assert manual.supported is False
    manual.report(False)
    manual.report(None)
    assert manual.supported is True


def test_a_stop_keeps_the_station_rate(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _known(monkeypatch)
    charger.rates["activeRate"] = 0
    asyncio.run(updater._async_update_data())
    assert _send(updater, "evseEnabled", 1) is True
    assert updater._reve.extras.active_rate == 0


def test_the_manual_mode_sensor_says_when_it_can_be_turned_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """The card offers Turn off only where the station leaves manual mode on a release."""
    from conftest import disable_state_writes  # noqa: PLC0415

    charger, updater = _in_manual_mode(monkeypatch, reve._COMMAND_STOP, flag=None)
    added, _ = _binary_setup(updater)
    sensor = next(e for e in added if e.unique_id == "eveus_manual_mode")
    writes: list[Any] = []
    disable_state_writes(sensor)
    sensor.async_write_ha_state = lambda: writes.append(sensor.extra_state_attributes)
    sensor._maybe_finalize_device_info = lambda: None
    sensor._handle_coordinator_update()
    assert sensor.extra_state_attributes == {}

    charger.station["chargingManualControl"] = True
    asyncio.run(updater._async_update_data())
    sensor._handle_coordinator_update()
    assert sensor.extra_state_attributes == {"can_turn_off": True}
    assert writes[-1] == {"can_turn_off": True}, "the new attribute is written though the state stayed on"


async def test_cached_stop_cannot_latch_manual_mode_after_main_replug(monkeypatch):
    now = 1000.0
    monkeypatch.setattr(reve.time, "monotonic", lambda: now)
    charger = _WritableCharger(_reve_main())
    charger.station.pop("chargingManualControl", None)
    updater = _updater(monkeypatch, charger)
    _plugged(charger)
    charger.charging_command = 2
    await updater._async_update_data()
    assert updater.reve_manual_mode

    charger.measurements_status = 503
    charger.main["state"] = 2
    await updater._async_update_data()
    assert not updater.reve_manual_mode
    charger.main["state"] = 4
    await updater._async_update_data()

    now += reve.MEASUREMENTS_RETRY_SECONDS
    charger.measurements_status = 200
    charger.charging_command = 1
    _plugged(charger, session_time=60)
    await updater._async_update_data()
    assert not updater.reve_manual_mode, "the previous session's Stop latched Manual Mode again"
    assert updater.command_refusal("energyLimit") is None


def test_stop_and_one_charge_without_a_car_leave_the_manual_mode_they_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F087: on REVE_PLUS 1.0.5 a Stop with no car plugged in puts the station
    in manual mode (live 28.11). Turning Stop and One Charge off again must tell
    it to leave, although Home Assistant's latch says nothing while unplugged."""
    charger, updater = _known(monkeypatch)
    charger.station["stationState"] = 1  # Standby: no car
    asyncio.run(updater._async_update_data())
    charger.calls.clear()

    assert _send(updater, "evseEnabled", 1) is True
    charger.station["chargingManualControl"] = True  # what the station did
    asyncio.run(updater._async_update_data())
    assert _send(updater, "oneCharge", 1) is True
    assert _send(updater, "oneCharge", 0) is True
    charger.calls.clear()

    assert _send(updater, "evseEnabled", 0) is True

    assert _inputs(charger) == [{"chargingCommand": 1}, {"chargingManualControl": False}]


def test_a_poll_gap_checks_the_session_age_on_the_next_reading(monkeypatch: pytest.MonkeyPatch) -> None:
    """S3-02: an outage can hide an unplug and the next plug-in; a session
    clock too young for the time since the latch then ends manual mode."""
    now = [1000.0]
    monkeypatch.setattr(reve.time, "time", lambda: now[0])
    manual = reve.ManualMode()
    manual.observe(_payload(sessionTime=90), charging_command=2)
    assert manual.on is True
    manual.poll_gap()
    now[0] += 1800
    manual.observe(_payload(sessionTime=400), charging_command=1)
    assert manual.on is False

    now[0] = 1000.0
    manual = reve.ManualMode()
    manual.observe(_payload(sessionTime=90), charging_command=2)
    manual.poll_gap()
    now[0] += 1800
    manual.observe(_payload(sessionTime=1890), charging_command=1)
    assert manual.on is True, "a clock that ran through the gap is the same session"
    now[0] += 60
    manual.observe(_payload(sessionTime=1950), charging_command=1)
    assert manual.on is True


def _manual_mode_across_an_outage(monkeypatch: pytest.MonkeyPatch, recovered_clock: int) -> tuple[bool, bool]:
    from custom_components.eveus import common_network

    offset = [0.0]
    wall, mono = reve.time.time, reve.time.monotonic
    monkeypatch.setattr(reve.time, "time", lambda: wall() + offset[0])
    monkeypatch.setattr(reve.time, "monotonic", lambda: mono() + offset[0])
    charger, updater = _known(monkeypatch)
    assert "chargingManualControl" not in charger.station

    def poll() -> None:
        updater.data = asyncio.run(updater._async_update_data())

    charger.station.update(isOneChargeEnabled=False, isSessionStarted=True)
    charger.charging_command = 2
    _plugged(charger, state=5, session_time=90)
    charger.station["stationSubState"] = 9
    poll()
    offset[0] = 10
    charger.charging_command = 1
    charger.station["stationSubState"] = 0
    charger.station["measurements"].update(curMeasurement1=7, powerMeasurement=1589)
    _plugged(charger, state=4, session_time=100)
    poll()
    assert updater.reve_manual_mode is True
    offset[0] = 20
    charger.graphql_status = charger.main_status = 503
    with pytest.raises(common_network.UpdateFailed):
        poll()
    charger.graphql_status = charger.main_status = 200
    offset[0] = 1810
    _plugged(charger, state=4, session_time=recovered_clock)
    poll()
    offset[0] += 60
    _plugged(charger, state=4, session_time=recovered_clock + 60)
    poll()
    return updater.reve_manual_mode, updater.command_refusal("energyLimit") is not None


def test_a_new_session_found_after_an_outage_leaves_manual_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """S3-02 through the coordinator: older REVE, Stop then Start, then a link
    outage across an unplug and the next plug-in."""
    assert _manual_mode_across_an_outage(monkeypatch, 400) == (False, False)


def test_the_same_session_after_an_outage_keeps_manual_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _manual_mode_across_an_outage(monkeypatch, 1900) == (True, True)


def test_main_fallback_keeps_manual_mode_during_a_continuing_session(monkeypatch):
    from custom_components.eveus import common_network

    offset = [0.0]
    wall, mono = reve.time.time, reve.time.monotonic
    monkeypatch.setattr(reve.time, "time", lambda: wall() + offset[0])
    monkeypatch.setattr(reve.time, "monotonic", lambda: mono() + offset[0])
    charger, updater = _in_manual_mode(monkeypatch, reve._COMMAND_STOP, flag=None)

    def poll():
        updater.data = asyncio.run(updater._async_update_data())

    _plugged(charger, session_time=1190)
    charger.main["state"] = 4
    charger.charging_command = 1
    offset[0] = 590
    poll()
    assert updater.snapshot.session_time_s == 1190
    assert updater.reve_manual_mode is True
    charger.graphql_status = charger.main_status = 503
    for elapsed in (30, 15):
        offset[0] += elapsed
        with pytest.raises(common_network.UpdateFailed):
            poll()
    charger.main_status = 200  # GraphQL stays silent for one more poll.
    offset[0] += 30
    _plugged(charger, session_time=1265)
    poll()
    assert updater.session_energy_measured is False
    assert updater.snapshot.known_state == 4
    assert updater.snapshot.session_time_s == 1190
    assert updater.reve_manual_mode is True
    assert updater.command_refusal("energyLimit") is not None

    charger.graphql_status = 200
    offset[0] += 60
    _plugged(charger, session_time=1325)
    poll()
    assert updater.session_energy_measured is True
    assert updater.reve_manual_mode is True
    assert updater.command_refusal("energyLimit") is not None


@pytest.mark.parametrize("state", [2, 4], ids=["observed_unplug", "still_connected"])
def test_main_fallback_leaves_the_age_check_for_a_measured_clock(monkeypatch, state):
    now = [1000.0]
    monkeypatch.setattr(reve.time, "time", lambda: now[0])
    manual = reve.ManualMode()
    manual.observe(_payload(sessionTime=600), charging_command=2)
    manual.poll_gap()
    now[0] += 3600

    manual.observe(_payload(state=state, sessionTime=600), session_measured=False)
    assert manual.on is (state == 4)

    manual.observe(_payload(sessionTime=650), charging_command=1)
    assert manual.on is False
