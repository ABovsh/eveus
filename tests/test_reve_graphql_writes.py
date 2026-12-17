"""REVE: settings written through GraphQL ``updateStationData``.

The input field and value type of every write come from the charger maker's
own apps (the local web app the charger serves, and my.ladergy.com): a toggle
sends 0/1 (PE control), a list its
number (adaptive mode 0 off, 1 on, 2 percent), the time settings and session
limits nested objects. Session limits have no on/off flag on REVE: a limit is
on while it has a value and off when it is ``null``.

Counter A resets as the app does it, ``{iem: {IEM1: 1}}`` (checked live
2026-10-17). Still on ``/pageEvent`` until decided: "disable all limits", OCPP
and the Counter B reset (irreversible, not tried live).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.eveus import reve
from test_reve_firmware import _Charger, _Response, _no_sleep, _reve_main, _updater


class _WritableCharger(_Charger):
    """Applies every mutation to the GraphQL station it answers with."""

    def post(self, url: str, **kwargs: Any) -> Any:
        import json

        if url.endswith("/graphql"):
            body = json.loads(kwargs["data"])
            if body["query"].lstrip().startswith("mutation"):
                _merge(self.station, body["variables"]["input"])
        return super().post(url, **kwargs)


class _NullRefusingCharger(_WritableCharger):
    """Like the real REVE: answers a limit's ``null`` with ``success: false``,
    and (``drops_limit``) drops the limit anyway."""

    drops_limit = True

    def post(self, url: str, **kwargs: Any) -> Any:
        import json

        if url.endswith("/graphql"):
            body = json.loads(kwargs["data"])
            if body["query"].lstrip().startswith("mutation"):
                change = body["variables"]["input"]
                if None in (change.get("session") or {}).values():
                    self.calls.append(("/graphql", body))
                    if self.drops_limit:
                        _merge(self.station, change)
                    return _Response(200, {"data": {"updateStationData": {
                        "__typename": "UpdateStationData", "success": False}}})
        return super().post(url, **kwargs)


def _merge(target: dict[str, Any], change: dict[str, Any]) -> None:
    for key, value in change.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        else:
            target[key] = value


def _known(monkeypatch: pytest.MonkeyPatch, charger: _Charger | None = None):
    charger = charger or _WritableCharger(_reve_main())
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    charger.calls.clear()
    return charger, updater


def _known_charging(monkeypatch: pytest.MonkeyPatch, charger: _Charger | None = None):
    """A known REVE charger whose car is charging (state 4), the only time a limit can be switched on."""
    charger, updater = _known(monkeypatch, charger)
    _set_state(charger, updater, 4)
    return charger, updater


def _set_state(charger: _Charger, updater: Any, state: int) -> None:
    charger.station["stationState"] = state
    asyncio.run(updater._async_update_data())
    charger.calls.clear()


def _send(updater: Any, command: str, value: Any) -> bool:
    return asyncio.run(updater._command_manager.send_command(command, value))


def _inputs(charger: _Charger) -> list[dict[str, Any]]:
    return [
        body["variables"]["input"]
        for path, body in charger.calls
        if path == "/graphql" and body["query"].lstrip().startswith("mutation")
    ]


@pytest.mark.parametrize(
    ("command", "value", "written"),
    [
        ("aiMode", 0, {"adaptiveModeStatus": 0}),
        ("aiMode", 1, {"adaptiveModeStatus": 1}),
        ("aiMode", 2, {"adaptiveModeStatus": 2}),
        ("aiVoltage", 215.0, {"voltageThreshold": 215}),
        ("minVoltage", 180, {"minVoltage": 180}),
        ("timeZone", 3, {"timeSettings": {"timeZone": 3}}),
        ("timeZone", -5, {"timeSettings": {"timeZone": -5}}),
        ("groundCtrl", 1, {"isGroundConnected": 1}),
        ("groundCtrl", 0, {"isGroundConnected": 0}),
        ("rstEM1", 0, {"iem": {"IEM1": 1}}),
        ("rstEM2", 0, {"iem": {"IEM2": 1}}),
    ],
)
def test_each_setting_is_one_graphql_write_in_the_apps_own_shape(
    monkeypatch: pytest.MonkeyPatch, command: str, value: Any, written: dict[str, Any]
) -> None:
    charger, updater = _known(monkeypatch)

    assert _send(updater, command, value) is True

    assert charger.paths() == ["/graphql"]
    assert _inputs(charger) == [written]


def test_one_charge_is_the_apps_start_command_that_ignores_the_schedule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # REVE's app "Start" outside a schedule window writes chargingCommand 0
    # (verified live 2026-10-17); the isOneChargeEnabled flag is not used.
    charger, updater = _known(monkeypatch)

    assert _send(updater, "oneCharge", 1) is True
    assert _send(updater, "oneCharge", 0) is True

    # Each switch reads the command first: Stop outranks One Charge, and the
    # app may have changed the command since the last poll.
    assert charger.paths() == ["/graphql"] * 4
    assert [body["query"] for _, body in charger.calls][::2] == [reve.CHARGING_COMMAND_QUERY] * 2
    assert _inputs(charger) == [{"chargingCommand": 0}, {"chargingCommand": 1}]


def test_one_charge_off_does_not_release_a_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    # Stop and One Charge share chargingCommand: releasing "One Charge" with
    # the command at 2 would also resume a stopped charge.
    charger, updater = _known(monkeypatch)
    assert _send(updater, "evseEnabled", 1) is True
    charger.calls.clear()

    assert _send(updater, "oneCharge", 0) is True

    assert [body["query"] for _, body in charger.calls] == [reve.CHARGING_COMMAND_QUERY]


def test_one_charge_off_writes_nothing_when_the_command_is_unknown_to_be_0(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    charger, updater = _known(monkeypatch)

    assert _send(updater, "oneCharge", 0) is True

    assert [body["query"] for _, body in charger.calls] == [reve.CHARGING_COMMAND_QUERY]


def test_one_charge_shows_at_once_after_it_is_written(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _known(monkeypatch)
    assert _send(updater, "oneCharge", 1) is True
    charger.calls.clear()

    data = asyncio.run(updater._async_update_data())

    assert data["oneCharge"] == 1
    assert data["evseEnabled"] == 0


def test_time_sync_sends_the_utc_instant_as_iso_text(
    monkeypatch: pytest.MonkeyPatch, kyiv_process_zone: None
) -> None:
    charger, updater = _known(monkeypatch)
    instant = int(datetime(2026, 10, 16, 19, 30, 5, tzinfo=timezone.utc).timestamp())

    assert _send(updater, "systemTime", lambda: instant) is True

    assert _inputs(charger) == [{"timeSettings": {"systemTime": "2026-10-16T19:30:05Z"}}]


def test_the_power_adaptive_mode_reve_does_not_have_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _known(monkeypatch)

    assert _send(updater, "aiMode", 3) is False

    assert charger.calls == []


@pytest.mark.parametrize(
    ("command", "value"),
    [("aiMode", -1), ("aiVoltage", 215.5), ("minVoltage", -10), ("timeZone", 3.5), ("oneCharge", 2)],
)
def test_impossible_values_are_refused_without_a_request(
    monkeypatch: pytest.MonkeyPatch, command: str, value: Any
) -> None:
    charger, updater = _known(monkeypatch)

    assert _send(updater, command, value) is False

    assert charger.calls == []


# ---------------------------------------------------------------------------
# Session limits: on while they have a value, off when null
# ---------------------------------------------------------------------------

# (number command, its switch, GraphQL session field, a written value, the
# value the next poll reads back in /main units)
_LIMITS = [
    ("energyLimit", "energyLimitS", "energyLimit", 5000, 5.0),
    ("timeLimit", "timeLimitS", "timeLimit", 3600, 3600),
    ("moneyLimit", "moneyLimitS", "costLimit", 50, 50),
]


@pytest.mark.parametrize(("command", "switch", "field", "value", "read"), _LIMITS)
def test_a_limit_switched_on_writes_its_value(
    monkeypatch: pytest.MonkeyPatch, command: str, switch: str, field: str, value: Any, read: Any
) -> None:
    charger, updater = _known_charging(monkeypatch)
    assert _send(updater, command, value) is True  # off: kept, not written
    assert _inputs(charger) == []

    assert _send(updater, switch, 1) is True

    assert _inputs(charger) == [{"session": {field: value}}]
    data = asyncio.run(updater._async_update_data())
    assert data[switch] == 1
    assert data[command] == read


@pytest.mark.parametrize(("command", "switch", "field", "value", "read"), _LIMITS)
def test_a_limit_value_changed_while_on_is_written(
    monkeypatch: pytest.MonkeyPatch, command: str, switch: str, field: str, value: Any, read: Any
) -> None:
    charger, updater = _known_charging(monkeypatch)
    _send(updater, command, value)
    _send(updater, switch, 1)
    asyncio.run(updater._async_update_data())
    charger.calls.clear()

    assert _send(updater, command, value * 2) is True

    assert _inputs(charger) == [{"session": {field: value * 2}}]


@pytest.mark.parametrize(("command", "switch", "field", "value", "read"), _LIMITS)
def test_a_limit_switched_off_is_null_and_its_value_still_shows(
    monkeypatch: pytest.MonkeyPatch, command: str, switch: str, field: str, value: Any, read: Any
) -> None:
    charger, updater = _known_charging(monkeypatch)
    _send(updater, command, value)
    _send(updater, switch, 1)
    asyncio.run(updater._async_update_data())
    charger.calls.clear()

    assert _send(updater, switch, 0) is True

    assert _inputs(charger) == [{"session": {field: None}}]
    data = asyncio.run(updater._async_update_data())
    assert data[switch] == 0
    # The number keeps showing the limit it would switch back on with.
    assert data[command] == read


@pytest.mark.parametrize(("command", "switch", "field", "value", "read"), _LIMITS)
def test_a_limit_reve_refuses_to_clear_but_drops_counts_as_switched_off(
    monkeypatch: pytest.MonkeyPatch, command: str, switch: str, field: str, value: Any, read: Any
) -> None:
    # Measured on hardware 16.10: null answers success:false, the limit goes.
    monkeypatch.setattr(reve.asyncio, "sleep", _no_sleep)
    charger, updater = _known_charging(monkeypatch, _NullRefusingCharger(_reve_main()))
    _send(updater, command, value)
    _send(updater, switch, 1)
    asyncio.run(updater._async_update_data())

    assert _send(updater, switch, 0) is True

    assert asyncio.run(updater._async_update_data())[switch] == 0


@pytest.mark.parametrize(("command", "switch", "field", "value", "read"), _LIMITS)
def test_a_limit_that_stays_after_a_refused_clear_is_a_failed_command(
    monkeypatch: pytest.MonkeyPatch, command: str, switch: str, field: str, value: Any, read: Any
) -> None:
    monkeypatch.setattr(reve.asyncio, "sleep", _no_sleep)
    charger = _NullRefusingCharger(_reve_main())
    charger.drops_limit = False
    charger, updater = _known_charging(monkeypatch, charger)
    _send(updater, command, value)
    _send(updater, switch, 1)
    asyncio.run(updater._async_update_data())

    assert _send(updater, switch, 0) is False


@pytest.mark.parametrize(("command", "switch", "field", "value", "read"), _LIMITS)
def test_a_value_kept_while_off_is_shown_until_switched_on(
    monkeypatch: pytest.MonkeyPatch, command: str, switch: str, field: str, value: Any, read: Any
) -> None:
    charger, updater = _known_charging(monkeypatch)

    _send(updater, command, value)
    data = asyncio.run(updater._async_update_data())

    assert data[switch] == 0
    assert data[command] == read


@pytest.mark.parametrize(("command", "switch", "field", "value", "read"), _LIMITS)
def test_switching_on_a_limit_without_a_value_is_refused(
    monkeypatch: pytest.MonkeyPatch, command: str, switch: str, field: str, value: Any, read: Any
) -> None:
    # /main reports 0 for every limit here: a zero limit would stop at once.
    charger, updater = _known_charging(monkeypatch)

    assert _send(updater, switch, 1) is False

    assert charger.calls == []


def test_a_limit_set_in_the_app_is_switched_back_on_with_its_own_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    charger, updater = _known_charging(monkeypatch)
    charger.station["session"]["energyLimit"] = 7000  # set in the vendor app
    asyncio.run(updater._async_update_data())
    _send(updater, "energyLimitS", 0)
    charger.calls.clear()

    assert _send(updater, "energyLimitS", 1) is True

    assert _inputs(charger) == [{"session": {"energyLimit": 7000}}]


@pytest.mark.parametrize(("command", "switch", "field", "value", "read"), _LIMITS)
@pytest.mark.parametrize("state", [2, 3, 5, 6, 7])
def test_a_limit_is_set_or_switched_on_only_while_charging(
    monkeypatch: pytest.MonkeyPatch, command: str, switch: str, field: str, value: Any, read: Any, state: int
) -> None:
    charger, updater = _known_charging(monkeypatch)
    _send(updater, command, value)
    _set_state(charger, updater, state)

    assert _send(updater, command, value * 2) is False
    assert _send(updater, switch, 1) is False

    assert charger.calls == []
    assert asyncio.run(updater._async_update_data())[command] == read, "the refused value is not kept either"


@pytest.mark.parametrize(("command", "switch", "field", "value", "read"), _LIMITS)
@pytest.mark.parametrize("stopper", ["oneCharge", "evseEnabled"])
def test_a_limit_is_not_set_or_switched_on_in_manual_mode_even_while_charging(
    monkeypatch: pytest.MonkeyPatch, command: str, switch: str, field: str, value: Any, read: Any, stopper: str
) -> None:
    charger, updater = _known_charging(monkeypatch)
    _send(updater, command, value)
    assert _send(updater, stopper, 1) is True
    _set_state(charger, updater, 4)

    assert updater.reve_manual_mode is True
    assert _send(updater, command, value * 2) is False
    assert _send(updater, switch, 1) is False

    assert charger.calls == []


@pytest.mark.parametrize(("command", "switch", "field", "value", "read"), _LIMITS)
@pytest.mark.parametrize("manual", [False, True])
def test_a_limit_that_is_on_is_locked_outside_a_charge_too(
    monkeypatch: pytest.MonkeyPatch, command: str, switch: str, field: str, value: Any, read: Any, manual: bool
) -> None:
    # Outside a charge that no limit stopped (here: the car finished), and in
    # manual mode, no limit can be touched (2026-10-18).
    charger, updater = _known_charging(monkeypatch)
    _send(updater, command, value)
    _send(updater, switch, 1)
    asyncio.run(updater._async_update_data())
    if manual:
        _send(updater, "evseEnabled", 1)
    _set_state(charger, updater, 5)
    assert updater.reve_manual_mode is manual

    assert _send(updater, command, value * 2) is False
    assert _send(updater, switch, 0) is False

    assert charger.calls == []


def test_the_refusal_names_the_reason() -> None:
    charging = SimpleNamespace(state=4)
    manual = reve.ManualMode()
    assert reve.limit_refusal("energyLimit", 4, manual) is None
    assert reve.limit_refusal("currentSet", 2, manual) is None
    assert "only while the car is charging" in reve.limit_refusal("timeLimitS", 5, manual)
    assert reve.limit_refusal("timeLimitS", 5, manual, limit_reached=True) is None
    manual.restore()
    assert "unplug the connector from the car" in reve.limit_refusal("moneyLimit", charging.state, manual)
    assert "unplug the connector from the car" in reve.limit_refusal("moneyLimit", 5, manual, limit_reached=True)


def test_the_manual_mode_refusal_names_the_way_out_the_firmware_has() -> None:
    # F106: REVE_PLUS 1.0.3 reports the mode and leaves it when Stop and One
    # Charge go off; older firmware only when the car is unplugged.
    older = reve.ManualMode()
    older.restore()
    assert "turn off" not in reve.limit_refusal("moneyLimit", 4, older)
    newer = reve.ManualMode()
    newer.report(True)
    newer.command(2)
    reason = reve.limit_refusal("moneyLimit", 4, newer)
    assert "turn off Stop and One Charge" in reason
    assert "unplug the connector from the car" in reason


# The session figure REVE reports for each limit field, in the same units.
_SESSION_FIGURE = {"energyLimit": "sessionEnergy", "timeLimit": "sessionTime", "costLimit": "sessionCost"}


@pytest.mark.parametrize(("command", "switch", "field", "value", "read"), _LIMITS)
def test_a_limit_that_stopped_the_charge_can_be_raised_or_switched_off(
    monkeypatch: pytest.MonkeyPatch, command: str, switch: str, field: str, value: Any, read: Any
) -> None:
    # Measured 17.10 12:55 and 18.10: a limit stop is no manual mode;
    # raising the limit resumes charging until the new value (vendor: only a
    # user's pause starts manual mode).
    charger, updater = _known_charging(monkeypatch)
    _send(updater, command, value)
    _send(updater, switch, 1)
    asyncio.run(updater._async_update_data())
    charger.station["session"][_SESSION_FIGURE[field]] = charger.station["session"][field]
    charger.station["stationSubState"] = 9
    _set_state(charger, updater, 5)
    assert updater.reve_manual_mode is False

    assert updater.command_refusal(command) is None
    assert _send(updater, command, value * 2) is True
    assert _send(updater, switch, 0) is True


@pytest.mark.parametrize(("command", "switch", "field", "value", "read"), _LIMITS)
def test_a_raised_limit_stays_open_until_the_charge_resumes(
    monkeypatch: pytest.MonkeyPatch, command: str, switch: str, field: str, value: Any, read: Any
) -> None:
    # Seen 18.10 10:08: after the raise REVE holds 5/9 with the limit no longer
    # reached for ~10 s, or for good when the car takes no current. The limit
    # must still be changeable there, or a raise could not be undone.
    charger, updater = _known_charging(monkeypatch)
    _send(updater, command, value)
    _send(updater, switch, 1)
    asyncio.run(updater._async_update_data())
    charger.station["stationSubState"] = 9
    _set_state(charger, updater, 5)
    assert updater.reve_manual_mode is False

    assert updater.command_refusal(command) is None
    assert _send(updater, command, value * 2) is True
    assert _send(updater, switch, 0) is True


def test_a_limit_entity_refuses_with_that_reason_and_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    from homeassistant.exceptions import HomeAssistantError

    charger, updater = _known(monkeypatch)
    switch = next(e for e in _switches(updater) if e._command == "energyLimitS")

    with pytest.raises(HomeAssistantError, match="only while the car is charging"):
        asyncio.run(switch.async_turn_on())

    assert charger.calls == []


def test_classic_firmware_has_no_limit_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    from test_reve_firmware import _classic_main

    updater = _updater(monkeypatch, _Charger(_classic_main()))
    asyncio.run(updater._async_update_data())

    assert updater.command_refusal("energyLimitS") is None


def _switches(updater: Any) -> list[Any]:
    from custom_components.eveus.switch import SWITCH_DESCRIPTIONS, BaseSwitchEntity

    switches = [BaseSwitchEntity(updater, description, 1) for description in SWITCH_DESCRIPTIONS]
    for entity in switches:
        entity.async_write_ha_state = lambda: None
    return switches


@pytest.mark.parametrize(("command", "switch", "field", "value", "read"), _LIMITS)
def test_classic_firmware_switches_a_limit_on_in_any_state(
    monkeypatch: pytest.MonkeyPatch, command: str, switch: str, field: str, value: Any, read: Any
) -> None:
    from test_reve_firmware import _classic_main

    charger = _Charger(_classic_main())
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    charger.calls.clear()

    assert _send(updater, switch, 1) is True

    assert charger.paths() == ["/pageEvent"]


# ---------------------------------------------------------------------------
# What stays on /pageEvent, and classic firmware
# ---------------------------------------------------------------------------


def test_disable_all_is_refused_on_reve_and_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    # Measured 18.10: REVE drops suspendLimits within seconds of the write.
    charger, updater = _known(monkeypatch)

    assert _send(updater, "suspendLimits", 1) is False

    assert charger.calls == []


@pytest.mark.parametrize(("command", "value"), [
    ("ocppEnabled", 1),
])
def test_undecided_commands_stay_on_page_event(
    monkeypatch: pytest.MonkeyPatch, command: str, value: Any
) -> None:
    charger, updater = _known(monkeypatch)

    assert _send(updater, command, value) is True

    assert charger.paths() == ["/pageEvent"]


@pytest.mark.parametrize(("command", "value"), [
    ("oneCharge", 1), ("aiMode", 3), ("energyLimit", 5000), ("energyLimitS", 1),
    ("timeZone", 3), ("groundCtrl", 0), ("systemTime", 1792026414), ("rstEM1", 0), ("rstEM2", 0),
])
def test_classic_firmware_writes_every_setting_through_page_event(
    monkeypatch: pytest.MonkeyPatch, command: str, value: Any
) -> None:
    from test_reve_firmware import _classic_main

    charger = _Charger(_classic_main())
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    charger.calls.clear()

    assert _send(updater, command, value) is True

    assert charger.paths() == ["/pageEvent"]


def test_every_command_an_entity_sends_has_a_decided_route() -> None:
    api = reve.ReveApi(object())
    routed = {
        "currentSet", "evseEnabled", "oneCharge", "aiMode", "aiVoltage", "minVoltage",
        "timeZone", "systemTime", "groundCtrl", "rstEM1", "rstEM2",
        "energyLimit", "energyLimitS", "timeLimit", "timeLimitS", "moneyLimit", "moneyLimitS",
        "suspendLimits",
    }
    for command in routed:
        assert api.route(command) is not None, command
    for command in reve.PAGE_EVENT_COMMANDS:
        assert api.route(command) is None, command
    assert reve.PAGE_EVENT_COMMANDS == frozenset({"ocppEnabled"})


def test_no_refusal_while_charging_outside_manual_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    _charger, updater = _known_charging(monkeypatch)

    for command in reve.LIMIT_COMMANDS:
        assert updater.command_refusal(command) is None, command


def test_a_limit_known_only_from_main_is_switched_on_with_that_value(monkeypatch: pytest.MonkeyPatch) -> None:
    # After a restart nothing is kept yet; /main still reports the last value.
    charger = _WritableCharger({**_reve_main(), "energyLimit": 1, "energyLimitS": 0})
    charger.station["stationState"] = 4
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    charger.calls.clear()

    assert _send(updater, "energyLimitS", 1) is True

    assert _inputs(charger) == [{"session": {"energyLimit": 1000}}]


def test_a_limit_switched_off_while_graphql_was_silent_keeps_its_value(monkeypatch: pytest.MonkeyPatch) -> None:
    from test_reve_firmware import _clock

    now = _clock(monkeypatch)
    charger = _WritableCharger({**_reve_main(), "state": 4, "energyLimit": 5, "energyLimitS": 1})
    charger.station["stationState"] = 4
    charger.measurements_status = 500
    updater = _updater(monkeypatch, charger)
    assert asyncio.run(updater._async_update_data())["energyLimit"] == 5  # from /main

    assert _send(updater, "energyLimitS", 0) is True
    charger.measurements_status = 200
    now[0] += reve.MEASUREMENTS_RETRY_SECONDS
    data = asyncio.run(updater._async_update_data())

    assert data["energyLimitS"] == 0
    assert data["energyLimit"] == 5, "the number still shows what switching it on would apply"


def test_the_reve_sensors_of_a_second_charger_have_their_own_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    from custom_components.eveus.binary_sensor import EveusManualModeBinarySensor, EveusReveApiBinarySensor
    from custom_components.eveus.utils import get_device_suffix

    _charger, updater = _known(monkeypatch)
    for cls in (EveusReveApiBinarySensor, EveusManualModeBinarySensor):
        first, second = cls(updater, 1).unique_id, cls(updater, 2).unique_id
        assert second == first.replace("eveus", f"eveus{get_device_suffix(2)}", 1) != first


# ---------------------------------------------------------------------------
# A write REVE's interface does not answer
# ---------------------------------------------------------------------------


def _stop_switch(updater: Any) -> Any:
    return next(e for e in _switches(updater) if e._command == "evseEnabled")


def test_an_unanswered_write_says_the_reve_interface_is_not_answering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # REVE's GraphQL server returns HTTP 500 for up to ~18 minutes after a
    # Wi-Fi reconnect: the charger refused nothing, so "did not accept" was
    # the wrong thing to tell the user.
    from homeassistant.exceptions import HomeAssistantError

    charger, updater = _known(monkeypatch)
    charger.graphql_status = 500

    with pytest.raises(HomeAssistantError, match="REVE interface is not answering") as caught:
        asyncio.run(_stop_switch(updater).async_turn_on())

    assert "did not accept" not in str(caught.value)
    # The usual retries were made before giving up.
    assert _inputs(charger) == [{"chargingCommand": 2}] * 3
    assert updater.last_command_failure == "reve_not_answering"


def test_a_write_reve_answers_with_a_refusal_still_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    from homeassistant.exceptions import HomeAssistantError

    charger, updater = _known(monkeypatch)
    real_post = charger.post

    def _refuse(url: str, **kwargs: Any) -> _Response:
        if url.endswith("/graphql"):
            charger.calls.append(("/graphql", kwargs.get("data")))
            return _Response(200, {"data": {"updateStationData": {"success": False}}})
        return real_post(url, **kwargs)

    charger.post = _refuse
    with pytest.raises(HomeAssistantError, match="did not accept"):
        asyncio.run(_stop_switch(updater).async_turn_on())
    assert updater.last_command_failure is None


def test_the_next_write_forgets_the_last_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _known(monkeypatch)
    charger.graphql_status = 500
    assert _send(updater, "evseEnabled", 1) is False
    assert updater.last_command_failure == "reve_not_answering"

    charger.graphql_status = 200
    assert _send(updater, "evseEnabled", 1) is True
    assert updater.last_command_failure is None


def test_a_classic_page_event_failure_is_not_blamed_on_reve(monkeypatch: pytest.MonkeyPatch) -> None:
    from test_reve_firmware import _classic_main

    charger = _Charger(_classic_main())
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    real_post = charger.post

    def _down(url: str, **kwargs: Any) -> _Response:
        if url.endswith("/pageEvent"):
            return _Response(500, "")
        return real_post(url, **kwargs)

    charger.post = _down
    assert _send(updater, "evseEnabled", 1) is False
    assert updater.last_command_failure is None


def _press_or_select(entity: Any) -> None:
    entity.async_write_ha_state = lambda: None
    if hasattr(entity, "async_press"):
        asyncio.run(entity.async_press())
    else:
        asyncio.run(entity.async_select_option(entity.options[1]))


@pytest.mark.parametrize("which", ["reset_a", "sync_time", "time_zone", "adaptive_mode"])
def test_buttons_and_selects_say_the_reve_interface_is_not_answering(
    monkeypatch: pytest.MonkeyPatch, which: str,
) -> None:
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.eveus.button import EveusResetCounterAButton, EveusSyncTimeButton
    from custom_components.eveus.select import EveusAdaptiveModeSelect, EveusTimeZoneSelect

    charger, updater = _known(monkeypatch)
    charger.graphql_status = 500
    entity = {
        "reset_a": EveusResetCounterAButton,
        "sync_time": EveusSyncTimeButton,
        "time_zone": EveusTimeZoneSelect,
        "adaptive_mode": EveusAdaptiveModeSelect,
    }[which](updater, 1)

    with pytest.raises(HomeAssistantError, match="REVE interface is not answering"):
        _press_or_select(entity)


def test_no_mutation_starts_once_the_updater_shuts_down(monkeypatch: pytest.MonkeyPatch) -> None:
    """Audit 2026-11-12 #10: the one boundary every REVE write passes."""
    from custom_components.eveus.reve import ReveCommandAbandoned

    charger, updater = _known(monkeypatch)
    charger.calls.clear()
    updater._shutting_down = True
    with pytest.raises(ReveCommandAbandoned):
        asyncio.run(updater._reve._mutate({"stationCurrent": 10}))
    assert _inputs(charger) == []


def test_a_limit_value_saved_while_off_survives_a_main_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """/main does not carry a value saved while its limit is off; a poll that
    falls back to it still shows the value switching the limit on applies."""
    from test_reve_firmware import _clock

    now = _clock(monkeypatch)
    charger = _WritableCharger({**_reve_main(), "state": 4, "energyLimit": 0, "energyLimitS": 0})
    charger, updater = _known_charging(monkeypatch, charger)
    assert _send(updater, "energyLimit", 12000) is True  # the command carries Wh
    data = asyncio.run(updater._async_update_data())
    assert data["energyLimitS"] == 0
    assert data["energyLimit"] == 12

    charger.measurements_status = 500
    now[0] += reve.MEASUREMENTS_RETRY_SECONDS
    data = asyncio.run(updater._async_update_data())
    assert data["energyLimitS"] == 0
    assert data["energyLimit"] == 12, "the number keeps the value switching it on would apply"

    charger.calls.clear()
    assert _send(updater, "energyLimitS", 1) is True
    assert {"session": {"energyLimit": 12000}} in _inputs(charger)
