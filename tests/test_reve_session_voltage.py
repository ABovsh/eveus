"""REVE: the running session's lowest and highest mains voltage.

REVE_PLUS 1.0.6 reports in ``stationData.session`` the same per-session
extremes it stores in each session record (phase A; REVE is one-phase). 0 is
the station's "no reading yet" (no session, or a session that has only just
begun). Older firmware answers the fields with nothing, so they are asked for
but never expected.
"""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from custom_components.eveus import reve
from test_reve_firmware import _reve_main
from test_reve_graphql_writes import _known

_KEYS = ("session_min_voltage", "session_max_voltage")


def _session_sensors(updater: Any) -> dict[str, Any]:
    from conftest import disable_state_writes  # noqa: PLC0415
    from custom_components.eveus import reve_sensors

    sensors = reve_sensors.create_reve_session_voltage_sensors(updater)
    for entity in sensors:
        disable_state_writes(entity)
        entity._maybe_finalize_device_info = lambda: None
    return {e.unique_id.removeprefix("eveus_"): e for e in sensors}


def _poll(updater: Any, charger: Any, sensors: dict[str, Any], **session: Any) -> dict[str, Any]:
    charger.station.setdefault("session", {}).update(session)
    asyncio.run(updater._async_update_data())
    for entity in sensors.values():
        entity._handle_coordinator_update()
    return sensors


def test_the_measurements_ask_for_the_session_voltages_without_expecting_them() -> None:
    for field in ("minVoltageA", "maxVoltageA"):
        assert field in reve.MEASUREMENTS_QUERY
        assert field in reve.MEASUREMENTS_AND_SETTINGS_QUERY
        assert ("session", field) not in reve._EXPECTED_PATHS


def test_the_sensors_show_the_running_session_extremes(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _known(monkeypatch)
    sensors = _session_sensors(updater)
    _poll(updater, charger, sensors, minVoltageA=223, maxVoltageA=231)
    assert sensors["session_min_voltage"].native_value == 223
    assert sensors["session_max_voltage"].native_value == 231
    assert all(e.available for e in sensors.values())


def test_zero_is_no_reading_yet_not_an_outage(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _known(monkeypatch)
    sensors = _session_sensors(updater)
    _poll(updater, charger, sensors, minVoltageA=0, maxVoltageA=0)
    for entity in sensors.values():
        assert entity.available is True
        assert entity.native_value is None


@pytest.mark.parametrize(
    ("low", "high", "expected"),
    [
        (999, 0, (None, None)),
        (240, 230, (None, None)),
        (226.6, 230.2, (227, 230)),
        (True, 230, (None, 230)),
        ("223", 230, (None, 230)),
        (None, 230, (None, 230)),
    ],
)
def test_placeholders_and_junk_are_no_reading(
    monkeypatch: pytest.MonkeyPatch, low: Any, high: Any, expected: tuple[Any, Any]
) -> None:
    charger, updater = _known(monkeypatch)
    sensors = _session_sensors(updater)
    _poll(updater, charger, sensors, minVoltageA=low, maxVoltageA=high)
    assert (sensors["session_min_voltage"].native_value, sensors["session_max_voltage"].native_value) == expected


def test_firmware_without_the_fields_leaves_them_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _known(monkeypatch)
    charger.station.setdefault("session", {})
    for field in ("minVoltageA", "maxVoltageA"):
        charger.station["session"].pop(field, None)
    sensors = _session_sensors(updater)
    _poll(updater, charger, sensors)
    assert all(e.available is False for e in sensors.values())


def test_a_main_poll_leaves_them_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _known(monkeypatch)
    sensors = _session_sensors(updater)
    _poll(updater, charger, sensors, minVoltageA=223, maxVoltageA=231)
    updater._reve.from_main(_reve_main(), fallback=True)
    for entity in sensors.values():
        entity._handle_coordinator_update()
        assert entity.available is False


def test_they_are_session_readings_enabled_by_default_without_statistics(monkeypatch: pytest.MonkeyPatch) -> None:
    from homeassistant.components.sensor import SensorDeviceClass

    _charger, updater = _known(monkeypatch)
    for entity in _session_sensors(updater).values():
        assert entity.entity_category is None
        assert entity.entity_registry_enabled_default is True
        assert entity.device_class == SensorDeviceClass.VOLTAGE
        assert entity.native_unit_of_measurement == "V"
        assert getattr(entity, "_attr_state_class", None) is None
    icons = [e.icon for e in _session_sensors(updater).values()]
    assert icons == ["mdi:flash-triangle-outline", "mdi:flash-triangle"]


def _setup_ids(updater: Any) -> list[str]:
    from types import SimpleNamespace

    from custom_components.eveus import EveusRuntimeData
    from custom_components.eveus.sensor import async_setup_entry

    updater._schedule_refresh = lambda: None
    added: list[Any] = []
    entry = SimpleNamespace(
        entry_id="e1", data={"soc_mode": "basic", "firmware_family": updater.firmware_family},
        runtime_data=EveusRuntimeData(
            updater=updater, device_number=1, title="Eveus Charger",
            soc_calculator=None, soc_limit=None, phases=1,
        ),
        async_on_unload=lambda _f: None,
    )
    asyncio.run(async_setup_entry(None, entry, lambda entities, **_kw: added.extend(entities)))
    return [e.unique_id for e in added]


def test_they_appear_with_the_station_sensors_for_reve_only(monkeypatch: pytest.MonkeyPatch) -> None:
    _charger, updater = _known(monkeypatch)
    ids = _setup_ids(updater)
    assert all(ids.count(f"eveus_{key}") == 1 for key in _KEYS)


def test_classic_chargers_get_no_session_voltage_sensors(monkeypatch: pytest.MonkeyPatch) -> None:
    from test_reve_firmware import _Charger, _classic_main, _updater

    updater = _updater(monkeypatch, _Charger(_classic_main()))
    asyncio.run(updater._async_update_data())
    assert not {f"eveus_{key}" for key in _KEYS} & set(_setup_ids(updater))


def test_their_names_are_checked_for_translations() -> None:
    from custom_components.eveus import reve_sensors

    assert {"Session Min Voltage", "Session Max Voltage"} <= set(reve_sensors.STATION_SENSOR_NAMES)


def test_equal_extremes_are_a_reading(monkeypatch: pytest.MonkeyPatch) -> None:
    """The first sample of a session is both its lowest and its highest."""
    charger, updater = _known(monkeypatch)
    sensors = _session_sensors(updater)
    _poll(updater, charger, sensors, minVoltageA=225, maxVoltageA=225)
    assert [e.native_value for e in sensors.values()] == [225, 225]
