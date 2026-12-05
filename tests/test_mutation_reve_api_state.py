"""ReveApi bookkeeping, driven directly with a stand-in updater: the write
epochs, the kept limit values, the noted charging command and the held One
Charge, and what a read that raced a write may replace."""
from __future__ import annotations

import asyncio
from typing import Any

import aiohttp
import pytest

from custom_components.eveus import reve
from custom_components.eveus.client import GraphQLError
from custom_components.eveus.const import DEVICE_STATE_STANDBY


class _Snapshot:
    def __init__(self, **values: Any) -> None:
        self.values = {"state": 4, **values}

    def get(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    def get_int(self, key: str) -> int | None:
        value = self.values.get(key)
        return value if type(value) is int else None


class _Updater:
    def __init__(self, **snapshot: Any) -> None:
        self.snapshot = _Snapshot(**snapshot)
        self.flush_accepts = True
        self.flushes = 0

    async def async_flush_reve_limits(self) -> bool:
        self.flushes += 1
        return self.flush_accepts


def _api(**snapshot: Any) -> reve.ReveApi:
    api = reve.ReveApi(_Updater(**snapshot))
    api.written = []  # type: ignore[attr-defined]

    async def post(operation: str, document: str, variables: Any = None) -> dict[str, Any]:
        if operation == "UpdateStationData":
            api.written.append(variables["input"])  # type: ignore[attr-defined]
            return {"updateStationData": {"success": True}}
        raise AssertionError(operation)

    api._post = post  # type: ignore[method-assign]
    return api


def _extras(**fields: Any) -> reve.ReveExtras:
    return reve.ReveExtras(**{"schedules": (), "base_rate": 1.0, "rates": (), **fields})


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


def _station_says(api: reve.ReveApi, answer: Any) -> None:
    """What the station answers to the session-limits question; an exception
    stands for a station that cannot be asked."""

    async def station(document: str) -> dict[str, Any]:
        if isinstance(answer, BaseException):
            raise answer
        return answer

    api._station = station  # type: ignore[method-assign]


def _limit_session(**session: Any) -> dict[str, Any]:
    return {"session": session}


# -- a fresh interface ----------------------------------------------------


def test_a_fresh_interface_has_read_nothing() -> None:
    api = reve.ReveApi(_Updater())
    assert api.last_source is None
    assert api.answering is None
    assert api.measured_charging_command is None


# -- schedule write epochs ----------------------------------------------------


def test_a_schedule_write_in_between_makes_a_schedule_read_stale() -> None:
    api = _api()
    _run(api._mutate({"scheduleV2": []}))
    mark = api._schedule_mark()
    assert api._schedules_current(mark) is True
    _run(api._mutate({"scheduleV2": []}))
    assert api._schedules_current(mark) is False


def test_a_finished_schedule_write_no_longer_blocks_a_schedule_read() -> None:
    api = _api()
    _run(api._mutate({"scheduleV2": []}))
    assert api._schedule_mark() is not None


def test_a_schedule_write_still_in_flight_blocks_a_schedule_read() -> None:
    api = _api()
    marks: list[Any] = []

    async def post(operation: str, document: str, variables: Any = None) -> dict[str, Any]:
        marks.append(api._schedule_mark())
        return {"updateStationData": True}

    api._post = post  # type: ignore[method-assign]
    _run(api._mutate({"scheduleV2": []}))
    assert marks == [None]


def test_two_overlapping_schedule_writes_block_until_both_finish() -> None:
    api = _api()
    seen: list[Any] = []

    async def scenario() -> None:
        release = asyncio.Event()

        async def post(operation: str, document: str, variables: Any = None) -> dict[str, Any]:
            if variables["input"]["scheduleV2"] == ["slow"]:
                await release.wait()
            else:
                release.set()
            return {"updateStationData": True}

        api._post = post  # type: ignore[method-assign]
        slow = asyncio.create_task(api._mutate({"scheduleV2": ["slow"]}))
        await asyncio.sleep(0)
        await api._mutate({"scheduleV2": ["fast"]})
        seen.append(api._schedule_mark())  # the first write is still in flight
        await slow
        seen.append(api._schedule_mark())

    _run(scenario())
    assert seen[0] is None
    assert seen[1] is not None


def test_a_write_that_is_not_a_schedule_leaves_a_schedule_read_current() -> None:
    api = _api()
    mark = api._schedule_mark()
    _run(api._mutate({"stationCurrent": 16}))
    assert api._schedules_current(mark) is True
    assert api._read_current(api._read_mark()) is True


def test_a_read_that_raced_a_non_schedule_write_still_brings_its_schedules() -> None:
    api = _api()
    api._store(_extras(charging_command=2, schedules=({"slot": "held"},)))
    fresh = _extras(charging_command=1, schedules=({"slot": "read"},))

    async def read() -> reve.ReveExtras:
        await api._mutate({"stationCurrent": 16})
        return fresh

    api._read_extras = read  # type: ignore[method-assign]
    _run(api.refresh())
    stored = api._extras
    assert stored is not None
    assert stored.schedules == ({"slot": "read"},)  # the read's schedules stand
    assert stored.charging_command == 2  # the write's command stands


def test_a_read_that_raced_a_schedule_write_keeps_the_written_schedules() -> None:
    api = _api()
    written = ({"slot": "written"},)
    api._store(_extras(schedules=written))
    fresh = _extras(schedules=({"slot": "older"},))

    async def read() -> reve.ReveExtras:
        await api._mutate({"scheduleV2": [{"slot": "written"}]})
        return fresh

    api._read_extras = read  # type: ignore[method-assign]
    _run(api.refresh())
    assert api._extras is not None
    assert api._extras.schedules == written


def test_the_stale_read_default_keeps_the_held_schedules() -> None:
    api = _api()
    held = ({"slot": "held"},)
    api._store(_extras(schedules=held, charging_command=2))
    kept = api._keep_written(_extras(schedules=({"slot": "read"},), charging_command=1))
    assert kept.schedules == held
    assert kept.charging_command == 2


# -- the held One Charge ----------------------------------------------------


def test_holding_one_charge_is_shown_in_the_settings_read() -> None:
    api = _api()
    api._store(_extras(charging_command=2))
    api._hold_one_charge(True)
    assert api.one_charge_held is True
    assert api.extras is not None and api.extras.one_charge_held is True
    api._hold_one_charge(False)
    assert api.extras is not None and api.extras.one_charge_held is False


def test_holding_one_charge_without_a_settings_read_only_remembers_it() -> None:
    api = _api()
    api._hold_one_charge(True)
    assert api.one_charge_held is True
    assert api.extras is None


def test_storing_a_settings_read_keeps_the_held_one_charge_under_a_stop() -> None:
    api = _api()
    api._hold_one_charge(True)
    api._store(_extras(charging_command=2))
    assert api.one_charge_held is True
    assert api.extras is not None and api.extras.one_charge_held is True


@pytest.mark.parametrize("command", [None, 2])
def test_a_read_that_may_still_be_stopped_keeps_the_held_one_charge(command: int | None) -> None:
    api = _api()
    api._hold_one_charge(True)
    api._store(_extras(charging_command=command))
    assert api.one_charge_held is True


@pytest.mark.parametrize("command", [0, 1])
def test_a_read_with_the_stop_released_drops_the_held_one_charge(command: int) -> None:
    api = _api()
    api._hold_one_charge(True)
    api._store(_extras(charging_command=command))
    assert api.one_charge_held is False
    assert api.extras is not None and api.extras.one_charge_held is False


# -- the noted charging command ----------------------------------------------------


@pytest.mark.parametrize("command", [True, 7, -1, "1", 1.0, None])
def test_an_unusable_charging_command_is_not_noted(command: Any) -> None:
    api = _api()
    api._store(_extras(charging_command=2))
    api._hold_one_charge(True)
    api._note_charging_command(command)
    assert api.charging_command == 2
    assert api.one_charge_held is True


def test_a_noted_command_reaches_the_settings_with_the_held_flag() -> None:
    api = _api()
    api._store(_extras(charging_command=1))
    api._hold_one_charge(True)
    api._note_charging_command(2)
    assert api.extras is not None
    assert api.extras.charging_command == 2
    assert api.extras.one_charge_held is True


def test_a_noted_release_of_the_stop_drops_the_held_one_charge() -> None:
    api = _api()
    api._store(_extras(charging_command=2))
    api._hold_one_charge(True)
    api._note_charging_command(1)
    assert api.one_charge_held is False
    assert api.extras is not None
    assert api.extras.charging_command == 1
    assert api.extras.one_charge_held is False


def test_a_noted_command_stands_without_settings() -> None:
    api = _api()
    api._note_charging_command(0)
    assert api.charging_command == 0


@pytest.mark.parametrize("command", [True, 7, "2", None])
def test_the_charging_command_the_station_reports_must_be_a_known_one(command: Any) -> None:
    api = _api()

    async def station(document: str) -> dict[str, Any]:
        return {"chargingCommand": command}

    api._station = station  # type: ignore[method-assign]
    with pytest.raises(GraphQLError):
        _run(api._fetch_charging_command())


def test_reading_the_charging_command_notes_what_was_read() -> None:
    api = _api()

    async def station(document: str) -> dict[str, Any]:
        return {"chargingCommand": 2}

    api._station = station  # type: ignore[method-assign]
    assert _run(api._read_charging_command()) == 2
    assert api.charging_command == 2


def test_leaving_manual_mode_notes_the_command_the_station_holds() -> None:
    api = _api()
    api.manual_mode.report(True)

    async def station(document: str) -> dict[str, Any]:
        return {"chargingCommand": 2, reve._MANUAL_CONTROL: True}

    api._station = station  # type: ignore[method-assign]
    _run(api._leave_manual_mode())
    assert api.charging_command == 2
    assert api.written == []  # type: ignore[attr-defined]


# -- writing the charging command ----------------------------------------------------


def test_a_charging_command_written_without_a_hold_holds_no_one_charge() -> None:
    api = _api()
    api._hold_one_charge(True)
    _run(api._write_charging_command(reve._COMMAND_STOP))
    assert api.one_charge_held is False


def test_a_one_charge_is_held_only_under_a_stop() -> None:
    api = _api()
    _run(api._write_charging_command(reve._COMMAND_STOP, one_charge_held=True))
    assert api.one_charge_held is True
    _run(api._write_charging_command(reve._COMMAND_START, one_charge_held=True))
    assert api.one_charge_held is False


def test_a_written_command_is_shown_in_the_settings_with_the_held_flag() -> None:
    api = _api()
    api._store(_extras(charging_command=1))
    _run(api._write_charging_command(reve._COMMAND_STOP, one_charge_held=True))
    assert api.extras is not None
    assert api.extras.charging_command == 2
    assert api.extras.one_charge_held is True
    _run(api._write_charging_command(reve._COMMAND_START))
    assert api.extras.charging_command == 1
    assert api.extras.one_charge_held is False


def test_a_written_command_is_passed_on_to_manual_mode() -> None:
    api = _api()
    _run(api._write_charging_command(reve._COMMAND_CHARGE_NOW))
    assert api.manual_mode.on is True
    api2 = _api()
    _run(api2._write_charging_command(reve._COMMAND_START))
    assert api2.manual_mode.on is False


def _lost_reply(api: reve.ReveApi, held: int | BaseException) -> None:
    async def post(operation: str, document: str, variables: Any = None) -> dict[str, Any]:
        raise asyncio.TimeoutError

    async def fetch() -> int:
        if isinstance(held, BaseException):
            raise held
        return held

    api._post = post  # type: ignore[method-assign]
    api._fetch_charging_command = fetch  # type: ignore[method-assign]


def test_a_lost_reply_is_a_done_write_when_the_station_holds_the_command() -> None:
    api = _api()
    _lost_reply(api, reve._COMMAND_STOP)
    _run(api._write_charging_command(reve._COMMAND_STOP))
    assert api.charging_command == reve._COMMAND_STOP


def test_a_lost_reply_stays_an_error_when_the_station_holds_another_command() -> None:
    api = _api()
    _lost_reply(api, reve._COMMAND_START)
    with pytest.raises(asyncio.TimeoutError):
        _run(api._write_charging_command(reve._COMMAND_STOP))
    assert api.manual_mode.on is False


@pytest.mark.parametrize("failure", [aiohttp.ClientError(), asyncio.TimeoutError(), GraphQLError("no")])
def test_a_lost_reply_stays_an_error_when_the_station_cannot_be_asked(failure: BaseException) -> None:
    api = _api()
    _lost_reply(api, failure)
    with pytest.raises(asyncio.TimeoutError):
        _run(api._write_charging_command(reve._COMMAND_STOP))
    assert api.manual_mode.on is False


# -- the limit values ----------------------------------------------------


def test_a_limit_value_written_without_scale_stays_a_whole_number() -> None:
    api = _api(timeLimitS=0)
    _station_says(api, _limit_session(timeLimit=None))
    _run(api.set_limit("timeLimit", "timeLimitS", "timeLimit", 1, 3600))
    assert type(api.limit_values()["timeLimit"]) is int
    assert api.limit_values() == {"timeLimit": 3600}


def test_a_scaled_limit_value_is_kept_in_read_units() -> None:
    api = _api(energyLimitS=0)
    _station_says(api, _limit_session(energyLimit=None))
    _run(api.set_limit("energyLimit", "energyLimitS", "energyLimit", 1000, 20000))
    assert api.limit_values() == {"energyLimit": 20}


def test_a_scale_of_two_still_divides() -> None:
    api = _api(timeLimitS=0)
    _station_says(api, _limit_session(timeLimit=None))
    _run(api.set_limit("timeLimit", "timeLimitS", "timeLimit", 2, 7))
    assert api.limit_values() == {"timeLimit": 3.5}


def test_a_refused_flush_restores_the_value_kept_before() -> None:
    api = _api(timeLimitS=0)
    api._limit_values["timeLimit"] = 1800
    api._updater.flush_accepts = False
    _station_says(api, _limit_session(timeLimit=None))
    calls: list[int] = []
    api.on_limit_values_changed = lambda: calls.append(1)
    with pytest.raises(reve.ReveCommandUnsupported):
        _run(api.set_limit("timeLimit", "timeLimitS", "timeLimit", 1, 3600))
    assert api.limit_values() == {"timeLimit": 1800}
    assert len(calls) == 2  # kept, then put back


def test_a_refused_flush_forgets_a_value_that_was_new() -> None:
    api = _api(timeLimitS=0)
    api._updater.flush_accepts = False
    _station_says(api, _limit_session(timeLimit=None))
    with pytest.raises(reve.ReveCommandUnsupported):
        _run(api.set_limit("timeLimit", "timeLimitS", "timeLimit", 1, 3600))
    assert api.limit_values() == {}


def test_forgetting_a_limit_value_that_was_never_kept_is_harmless() -> None:
    api = _api()
    api._forget_limit_value("timeLimit", None)
    assert api.limit_values() == {}


def test_forgetting_a_limit_value_tells_the_updater_to_save() -> None:
    api = _api()
    calls: list[int] = []
    api.on_limit_values_changed = lambda: calls.append(1)
    api._limit_values["timeLimit"] = 100
    api._forget_limit_value("timeLimit", 50)
    assert api.limit_values() == {"timeLimit": 50}
    api._forget_limit_value("timeLimit", None)
    assert api.limit_values() == {}
    assert len(calls) == 2


def test_the_limit_value_can_be_forgotten_with_nobody_listening() -> None:
    api = _api()
    api._limit_values["timeLimit"] = 100
    api._forget_limit_value("timeLimit", 50)
    assert api.limit_values() == {"timeLimit": 50}


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ({"session": None}, None),
        ({"session": {"timeLimit": 5}}, True),
        ({"session": {"timeLimit": None}}, False),
        ({"session": {"other": 5}}, None),
        ({}, None),
        (aiohttp.ClientError(), None),
        (asyncio.TimeoutError(), None),
        (GraphQLError("no"), None),
    ],
)
def test_the_stations_own_word_on_a_limit(answer: Any, expected: bool | None) -> None:
    api = _api()
    _station_says(api, answer)
    assert _run(api._limit_enabled("timeLimit")) is expected


# -- the limit's on/off when the station cannot be asked ------------------------------


def _silent_station(**snapshot: Any) -> reve.ReveApi:
    api = _api(**snapshot)
    _station_says(api, aiohttp.ClientError())
    return api


@pytest.mark.parametrize(
    ("snapshot_flag", "written", "writes"),
    [
        (1, None, True),
        (0, None, False),
        (None, None, False),
        (2, None, False),
        (0, True, True),
        (1, False, False),
        (None, True, True),
    ],
)
def test_a_limit_the_station_cannot_confirm_follows_what_was_last_written_or_polled(
    snapshot_flag: int | None, written: bool | None, writes: bool
) -> None:
    api = _silent_station(**({} if snapshot_flag is None else {"timeLimitS": snapshot_flag}))
    if written is not None:
        api._written_limit_flags["timeLimitS"] = written
    _run(api.set_limit("timeLimit", "timeLimitS", "timeLimit", 1, 3600))
    assert api.written == ([{"session": {"timeLimit": 3600}}] if writes else [])  # type: ignore[attr-defined]
    assert api.limit_values() == {"timeLimit": 3600}


def test_a_switched_off_limit_is_not_written_by_a_value_set_afterwards() -> None:
    api = _silent_station(timeLimitS=1, timeLimit=1800)
    _run(api.switch_limit("timeLimit", "timeLimitS", "timeLimit", 1, 0))
    api.written.clear()  # type: ignore[attr-defined]
    _run(api.set_limit("timeLimit", "timeLimitS", "timeLimit", 1, 3600))
    assert api.written == []  # type: ignore[attr-defined]


def test_a_switched_on_limit_is_written_by_a_value_set_afterwards() -> None:
    api = _silent_station(timeLimitS=0, timeLimit=1800)
    _run(api.switch_limit("timeLimit", "timeLimitS", "timeLimit", 1, 1))
    api.written.clear()  # type: ignore[attr-defined]
    _run(api.set_limit("timeLimit", "timeLimitS", "timeLimit", 1, 3600))
    assert api.written == [{"session": {"timeLimit": 3600}}]  # type: ignore[attr-defined]


def test_switching_a_limit_off_moves_the_write_epoch_past_a_read_in_between() -> None:
    api = _silent_station(timeLimitS=1, timeLimit=1800)
    _run(api.switch_limit("timeLimit", "timeLimitS", "timeLimit", 1, 0))
    mark = api._read_mark()
    _run(api.switch_limit("timeLimit", "timeLimitS", "timeLimit", 1, 0))
    assert api._read_current(mark) is False


def test_the_route_of_a_limit_value_command_carries_its_flag() -> None:
    api = _api(timeLimitS=1)
    _station_says(api, aiohttp.ClientError())
    write = api.route("timeLimit")
    assert write is not None
    _run(write(3600))
    assert api.written == [{"session": {"timeLimit": 3600}}]  # type: ignore[attr-defined]


# -- the limit readback ----------------------------------------------------


def _readback_api() -> reve.ReveApi:
    api = _api()
    api._last_source = "graphql"
    api._measure_mark = api._read_mark()
    api._written_limit_flags.update({"energyLimitS": True, "timeLimitS": False})
    return api


def test_a_flag_that_is_visible_again_is_retired() -> None:
    api = _readback_api()
    api.publish_limit_readback({"state": 4, "energyLimitS": 1})
    assert api._written_limit_flags == {"timeLimitS": False}


def test_a_flag_that_is_not_visible_yet_stays() -> None:
    api = _readback_api()
    api.publish_limit_readback({"state": 4})
    assert set(api._written_limit_flags) == {"energyLimitS", "timeLimitS"}


def test_an_unplugged_car_drops_every_written_flag() -> None:
    api = _readback_api()
    api.publish_limit_readback({"state": DEVICE_STATE_STANDBY})
    assert api._written_limit_flags == {}


def test_a_poll_without_a_state_does_not_drop_the_flags() -> None:
    api = _readback_api()
    api.publish_limit_readback({})
    assert len(api._written_limit_flags) == 2


def test_the_unplugged_car_drops_the_flags_even_on_a_main_poll() -> None:
    api = _readback_api()
    api._last_source = "main"
    api.publish_limit_readback({"state": DEVICE_STATE_STANDBY, "energyLimitS": 1})
    assert api._written_limit_flags == {}


def test_a_main_poll_retires_nothing() -> None:
    api = _readback_api()
    api._last_source = "main"
    api.publish_limit_readback({"state": 4, "energyLimitS": 1})
    assert len(api._written_limit_flags) == 2


def test_a_read_that_raced_a_write_retires_nothing() -> None:
    api = _readback_api()
    _run(api._mutate({"stationCurrent": 16}))
    api.publish_limit_readback({"state": 4, "energyLimitS": 1})
    assert len(api._written_limit_flags) == 2


def test_a_graphql_poll_with_no_mark_retires_nothing() -> None:
    api = _readback_api()
    api._measure_mark = None
    api.publish_limit_readback({"state": 4, "energyLimitS": 1})
    assert len(api._written_limit_flags) == 2


def test_a_read_that_starts_during_a_charging_write_is_not_the_measured_command() -> None:
    api = _api()
    seen: list[Any] = []

    async def read(document: str, validate: Any) -> tuple[dict[str, Any], dict[str, Any], None]:
        return {"chargingCommand": 1}, {"state": 2}, None

    async def post(operation: str, document: str, variables: Any = None) -> dict[str, Any]:
        api._settings_streak = 1
        api._station_with_leakage = read  # type: ignore[method-assign]
        await api.read_measurements()
        seen.append(api.measured_charging_command)
        return {"updateStationData": True}

    api._post = post  # type: ignore[method-assign]
    _run(api._write_charging_command(reve._COMMAND_STOP))
    assert seen == [None]
    assert api.measured_charging_command is None
