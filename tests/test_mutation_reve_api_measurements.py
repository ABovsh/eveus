"""ReveApi.read_measurements: which charging command a read stands for, and
when the settings it carried replace the ones held."""
from __future__ import annotations

import asyncio
import copy
from typing import Any

import pytest

from custom_components.eveus import reve
from test_reve_firmware import _reve_extras_body
from test_mutation_reve_api_state import _Updater, _extras


def _read(
    station: dict[str, Any],
    *,
    state: int = 4,
    held: reve.ReveExtras | None = None,
    with_settings: bool = False,
    fetched: Any = 1,
) -> tuple[reve.ReveApi, list[str]]:
    api = reve.ReveApi(_Updater())
    fetches: list[str] = []
    if held is not None:
        api._store(held)
    if with_settings:
        api._fetched_at = None  # the settings are due
    else:
        api._settings_streak = 1

    async def read(document: str, validate: Any) -> tuple[dict[str, Any], dict[str, Any], None]:
        return station, {"state": state}, None

    async def fetch() -> int:
        fetches.append("fetch")
        return fetched

    api._station_with_leakage = read  # type: ignore[method-assign]
    api._fetch_charging_command = fetch  # type: ignore[method-assign]
    asyncio.run(api.read_measurements())
    return api, fetches


@pytest.mark.parametrize("command", [7, -1, True, "1", 1.0])
def test_a_charging_command_the_station_does_not_know_is_no_command(command: Any) -> None:
    api, _ = _read({"chargingCommand": command}, state=2)
    assert api.measured_charging_command is None


@pytest.mark.parametrize("command", [0, 1, 2])
def test_a_known_charging_command_is_the_measured_one(command: int) -> None:
    api, fetches = _read({"chargingCommand": command}, held=_extras(charging_command=2))
    assert api.measured_charging_command == command
    assert fetches == []


def test_a_missing_command_is_no_command_while_nothing_is_held() -> None:
    api, fetches = _read({}, state=2)
    assert api.measured_charging_command is None
    assert fetches == []


def test_a_charging_car_under_a_held_stop_asks_for_the_missing_command() -> None:
    api, fetches = _read({}, held=_extras(charging_command=reve._COMMAND_STOP), fetched=1)
    assert fetches == ["fetch"]
    assert api.measured_charging_command == 1


def test_a_car_that_is_not_charging_does_not_ask_under_a_held_stop() -> None:
    api, fetches = _read({}, state=2, held=_extras(charging_command=reve._COMMAND_STOP))
    assert fetches == []
    assert api.measured_charging_command is None


def test_a_charging_car_without_a_held_stop_does_not_ask() -> None:
    api, fetches = _read({}, held=_extras(charging_command=reve._COMMAND_START))
    assert fetches == []
    assert api.measured_charging_command is None


def test_a_charging_car_with_no_settings_held_does_not_ask() -> None:
    api, fetches = _read({}, held=None)
    assert fetches == []
    assert api.measured_charging_command is None


def test_a_standing_car_with_no_settings_held_does_not_fail() -> None:
    api, fetches = _read({}, state=2, held=None)
    assert fetches == []
    assert api.measured_charging_command is None


def test_settings_read_with_the_measurements_replace_the_held_ones() -> None:
    station = copy.deepcopy(_reve_extras_body()["data"]["stationData"])
    station["chargingCommand"] = 1
    api, _ = _read(
        station, held=_extras(charging_command=2, schedules=({"held": 1},)), with_settings=True
    )
    assert api.extras is not None
    assert api.extras.charging_command == 1
    assert api.extras.schedules == reve.parse_extras({"stationData": station}).schedules
    assert api.extras.base_rate == reve.parse_extras({"stationData": station}).base_rate
    assert api.extras.base_rate != 1.0


def test_settings_read_across_a_write_keep_what_the_write_set() -> None:
    station = copy.deepcopy(_reve_extras_body()["data"]["stationData"])
    station["chargingCommand"] = 1
    api = reve.ReveApi(_Updater())
    api._store(_extras(charging_command=2, schedules=({"held": 1},)))
    api._fetched_at = None  # the settings are due

    async def read(document: str, validate: Any) -> tuple[dict[str, Any], dict[str, Any], None]:
        await api._mutate({"stationCurrent": 16})
        return station, {"state": 2}, None

    async def post(operation: str, document: str, variables: Any = None) -> dict[str, Any]:
        return {"updateStationData": True}

    api._post = post  # type: ignore[method-assign]
    api._station_with_leakage = read  # type: ignore[method-assign]
    asyncio.run(api.read_measurements())
    assert api.extras is not None
    assert api.extras.charging_command == 2
    assert api.extras.base_rate == reve.parse_extras({"stationData": station}).base_rate
    assert api.extras.schedules == reve.parse_extras({"stationData": station}).schedules


def test_settings_read_without_a_command_replace_the_held_command_too() -> None:
    station = copy.deepcopy(_reve_extras_body()["data"]["stationData"])
    station.pop("chargingCommand", None)
    api, _ = _read(station, state=2, held=_extras(charging_command=2), with_settings=True)
    assert api.extras is not None
    assert api.extras.charging_command is None
