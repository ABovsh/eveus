"""REVE: the highest box temperature of a session.

The station calls it ``maxRelayTemp``; it is the same sensor as Box Temperature
(``temperature1``): both recorded sessions of 2026-12-04/06 started and peaked
at exactly Box Temperature's values. Each finished session's record
(``listSessions``) has it on every REVE_PLUS that keeps records; REVE_PLUS
1.0.6 also reports it for the running session (``stationData.session``).

0 °C is a real winter reading, so the running session's figure counts only once
the station measures the session at all: its voltage extremes read 0 until then.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import EntityCategory, UnitOfTemperature

from custom_components.eveus import reve
from test_reve_firmware import _reve_main
from test_reve_graphql_writes import _known
from test_reve_last_session_voltage import _ITEM, _station
from test_reve_session_voltage import _poll, _setup_ids

_MEASURED = {"minVoltageA": 223, "maxVoltageA": 230}


def _live(updater: Any) -> Any:
    from conftest import disable_state_writes  # noqa: PLC0415
    from custom_components.eveus import reve_sensors

    sensors = reve_sensors.create_reve_session_sensors(updater)
    for entity in sensors:
        disable_state_writes(entity)
        entity._maybe_finalize_device_info = lambda: None
    return {e.unique_id.removeprefix("eveus_"): e for e in sensors}


# -- the running session (REVE_PLUS 1.0.6) ------------------------------------

def test_the_measurements_ask_for_it_without_expecting_it() -> None:
    assert "maxRelayTemp" in reve.MEASUREMENTS_QUERY
    assert ("session", "maxRelayTemp") not in reve._EXPECTED_PATHS


def test_the_running_session_shows_its_highest_box_temperature(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _known(monkeypatch)
    sensors = _live(updater)
    _poll(updater, charger, sensors, maxRelayTemp=23, **_MEASURED)
    sensor = sensors["session_max_box_temperature"]
    assert sensor.available is True
    assert sensor.native_value == 23


@pytest.mark.parametrize("temp", [0, -3])
def test_zero_and_frost_are_readings_once_the_session_is_measured(
    monkeypatch: pytest.MonkeyPatch, temp: int
) -> None:
    charger, updater = _known(monkeypatch)
    sensors = _live(updater)
    _poll(updater, charger, sensors, maxRelayTemp=temp, **_MEASURED)
    assert sensors["session_max_box_temperature"].native_value == temp


@pytest.mark.parametrize("volts", [{"minVoltageA": 0, "maxVoltageA": 0}, {}])
def test_before_the_station_measures_the_session_it_is_unknown(
    monkeypatch: pytest.MonkeyPatch, volts: dict[str, int]
) -> None:
    charger, updater = _known(monkeypatch)
    charger.station.setdefault("session", {})
    for field in ("minVoltageA", "maxVoltageA"):
        charger.station["session"].pop(field, None)
    sensors = _live(updater)
    _poll(updater, charger, sensors, maxRelayTemp=0, **volts)
    sensor = sensors["session_max_box_temperature"]
    assert sensor.available is True
    assert sensor.native_value is None


@pytest.mark.parametrize("temp", [-41, 151, True, "23", 23.6, None])
def test_junk_is_no_reading_and_a_fraction_is_whole_degrees(
    monkeypatch: pytest.MonkeyPatch, temp: Any
) -> None:
    charger, updater = _known(monkeypatch)
    sensors = _live(updater)
    _poll(updater, charger, sensors, maxRelayTemp=temp, **_MEASURED)
    assert sensors["session_max_box_temperature"].native_value == (24 if temp == 23.6 else None)


def test_firmware_without_it_and_a_main_poll_leave_it_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _known(monkeypatch)
    charger.station.setdefault("session", {}).pop("maxRelayTemp", None)
    sensors = _live(updater)
    _poll(updater, charger, sensors, **_MEASURED)
    assert sensors["session_max_box_temperature"].available is False
    _poll(updater, charger, sensors, maxRelayTemp=23)
    assert sensors["session_max_box_temperature"].available is True
    updater._reve.from_main(_reve_main(), fallback=True)
    sensors["session_max_box_temperature"]._handle_coordinator_update()
    assert sensors["session_max_box_temperature"].available is False


def test_the_live_sensor_is_a_diagnostic_temperature_without_statistics(monkeypatch: pytest.MonkeyPatch) -> None:
    _charger, updater = _known(monkeypatch)
    sensor = _live(updater)["session_max_box_temperature"]
    assert sensor.entity_category == EntityCategory.DIAGNOSTIC
    assert sensor.entity_registry_enabled_default is True
    assert sensor.device_class == SensorDeviceClass.TEMPERATURE
    assert sensor.native_unit_of_measurement == UnitOfTemperature.CELSIUS
    assert getattr(sensor, "_attr_state_class", None) is None
    assert sensor.icon == "mdi:thermometer-high"
    assert "eveus_session_max_box_temperature" in _setup_ids(updater)


# -- the last finished session (station record) -------------------------------

def test_the_record_is_read_with_its_highest_box_temperature() -> None:
    assert "maxRelayTemp" in reve.LAST_SESSION_QUERY
    assert reve.parse_last_session_voltage([{**_ITEM, "maxRelayTemp": 20}])["max_temp"] == 20
    assert reve.NO_SESSION["max_temp"] is None


@pytest.mark.parametrize(
    ("temp", "want"),
    [(0, 0), (-5, -5), (20.4, 20), (-40, -40), (150, 150), (-41, None), (151, None), (True, None), (None, None)],
)
def test_the_record_keeps_any_plausible_temperature(temp: Any, want: Any) -> None:
    item = {**_ITEM, "maxRelayTemp": temp}
    assert reve.parse_last_session_voltage([item])["max_temp"] == want
    assert reve.parse_last_session_voltage([_ITEM])["max_temp"] is None


def _last(updater: Any, **data: Any) -> Any:
    from conftest import disable_state_writes  # noqa: PLC0415
    from custom_components.eveus import EveusRuntimeData
    from custom_components.eveus.sensor import async_setup_entry

    updater._schedule_refresh = lambda: None
    added: list[Any] = []
    entry = SimpleNamespace(
        entry_id="e1", data={"soc_mode": "basic", "firmware_family": updater.firmware_family, **data},
        runtime_data=EveusRuntimeData(
            updater=updater, device_number=1, title="Eveus Charger",
            soc_calculator=None, soc_limit=None, phases=1,
        ),
        async_on_unload=lambda _f: None,
    )
    asyncio.run(async_setup_entry(None, entry, lambda entities, **_kw: added.extend(entities)))
    found = [e for e in added if e.unique_id == "eveus_last_session_max_box_temperature"]
    assert len(found) == 1
    disable_state_writes(found[0])
    found[0]._maybe_finalize_device_info = lambda: None
    return found[0]


def test_the_last_session_sensor_takes_the_station_record(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _known(monkeypatch)
    _station(charger, {**_ITEM, "maxRelayTemp": 20})
    sensor = _last(updater)
    assert asyncio.run(sensor.async_refresh_from_station()) is True
    assert sensor.native_value == 20
    assert sensor.extra_state_attributes["finished_at"].startswith("2026-")
    assert sensor.entity_category == EntityCategory.DIAGNOSTIC
    assert sensor.entity_registry_enabled_default is True
    assert sensor.device_class == SensorDeviceClass.TEMPERATURE
    assert sensor.native_unit_of_measurement == UnitOfTemperature.CELSIUS
    assert sensor.state_class is None
    assert sensor.icon == "mdi:thermometer-high"


def test_the_last_session_sensor_exists_with_the_station_off(monkeypatch: pytest.MonkeyPatch) -> None:
    from test_reve_firmware import _Charger, _updater

    updater = _updater(monkeypatch, _Charger(_reve_main()))
    _last(updater, firmware_family="reve")


@pytest.mark.parametrize(("shown", "unit", "want"), [("-3", "°C", -3.0), ("68", "°F", 20.0), ("-41", "°C", None)])
def test_a_restored_temperature_may_be_below_zero_and_in_fahrenheit(
    monkeypatch: pytest.MonkeyPatch, shown: str, unit: str, want: Any
) -> None:
    _charger, updater = _known(monkeypatch)
    sensor = _last(updater)
    asyncio.run(sensor._async_restore_state(
        SimpleNamespace(state=shown, attributes={"unit_of_measurement": unit, "finished_at": "2026-12-06T11:52:25+00:00"})
    ))
    assert sensor.native_value == want


def test_the_names_are_checked_for_translations() -> None:
    from custom_components.eveus import reve_sensors

    assert {"Session Max Box Temperature", "Last Session Max Box Temperature"} <= set(
        reve_sensors.STATION_SENSOR_NAMES
    )


@pytest.mark.parametrize("volts", [{"minVoltageA": 223, "maxVoltageA": 0}, {"minVoltageA": 0, "maxVoltageA": 230}])
def test_either_voltage_alone_says_the_session_is_measured(
    monkeypatch: pytest.MonkeyPatch, volts: dict[str, int]
) -> None:
    charger, updater = _known(monkeypatch)
    sensors = _live(updater)
    _poll(updater, charger, sensors, maxRelayTemp=23, **volts)
    assert sensors["session_max_box_temperature"].native_value == 23


def test_every_session_sensor_belongs_to_its_charger(monkeypatch: pytest.MonkeyPatch) -> None:
    from custom_components.eveus import reve_sensors

    _, updater = _known(monkeypatch)
    second = reve_sensors.create_reve_session_sensors(updater, 2)
    assert [e.unique_id.startswith("eveus2_") for e in second] == [True] * len(second)
    alone = reve_sensors.ReveSessionTemperatureSensor(updater)
    assert alone.unique_id == "eveus_session_max_box_temperature"
