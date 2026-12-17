"""REVE Stop and One Charge share one station field, ``chargingCommand``
(0 charge now, 1 normal, 2 Stop). Home Assistant keeps both flags and writes
the result: Stop first, else One Charge, else normal (F086)."""
from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any
from unittest.mock import Mock

import pytest
from freezegun import freeze_time

from test_reve_graphql_writes import _inputs, _known, _known_charging, _send


def _poll(updater: Any) -> dict[str, Any]:
    return asyncio.run(updater._async_update_data())


def test_one_charge_does_not_cancel_a_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _known(monkeypatch)
    assert _send(updater, "evseEnabled", 1) is True
    charger.calls.clear()

    assert _send(updater, "oneCharge", 1) is True

    assert _inputs(charger) == []
    assert charger.charging_command == 2
    data = _poll(updater)
    assert data["evseEnabled"] == 1
    assert data["oneCharge"] == 1


def test_releasing_a_stop_resumes_a_remembered_one_charge(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _known(monkeypatch)
    assert _send(updater, "evseEnabled", 1) is True
    assert _send(updater, "oneCharge", 1) is True
    charger.calls.clear()

    assert _send(updater, "evseEnabled", 0) is True

    assert _inputs(charger) == [{"chargingCommand": 0}]
    data = _poll(updater)
    assert data["evseEnabled"] == 0
    assert data["oneCharge"] == 1


def test_a_remembered_one_charge_turned_off_leaves_the_stop_and_releases_to_normal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    charger, updater = _known(monkeypatch)
    assert _send(updater, "evseEnabled", 1) is True
    assert _send(updater, "oneCharge", 1) is True
    charger.calls.clear()

    assert _send(updater, "oneCharge", 0) is True
    assert _inputs(charger) == []
    assert charger.charging_command == 2
    assert _poll(updater)["oneCharge"] == 0

    assert _send(updater, "evseEnabled", 0) is True
    assert _inputs(charger) == [{"chargingCommand": 1}]


def test_a_stop_over_an_active_one_charge_keeps_it_for_the_release(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _known(monkeypatch)
    assert _send(updater, "oneCharge", 1) is True
    assert _poll(updater)["oneCharge"] == 1
    charger.calls.clear()

    assert _send(updater, "evseEnabled", 1) is True
    assert _inputs(charger) == [{"chargingCommand": 2}]
    data = _poll(updater)
    assert (data["evseEnabled"], data["oneCharge"]) == (1, 1)

    assert _send(updater, "evseEnabled", 0) is True
    assert charger.charging_command == 0


def test_a_stop_released_in_the_app_lets_one_charge_start(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _known(monkeypatch)
    charger.charging_command = 2
    _poll(updater)
    # The app's Resume between two polls: HA still believes in the Stop.
    charger.charging_command = 1
    charger.calls.clear()

    assert _send(updater, "oneCharge", 1) is True

    assert _inputs(charger) == [{"chargingCommand": 0}]


def test_a_remembered_one_charge_is_forgotten_when_the_app_changes_the_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    charger, updater = _known(monkeypatch)
    assert _send(updater, "evseEnabled", 1) is True
    assert _send(updater, "oneCharge", 1) is True
    charger.charging_command = 1
    data = _poll(updater)
    assert (data["evseEnabled"], data["oneCharge"]) == (0, 0)


# ---------------------------------------------------------------------------
# F055, F045: One Charge off ends the same way on every path
# ---------------------------------------------------------------------------

import asyncio as _asyncio  # noqa: E402

from custom_components.eveus.common_command import REVE_RELEASE_PARTIAL  # noqa: E402
from test_reve_firmware import _Response  # noqa: E402
from test_reve_manual_mode import _in_manual_mode  # noqa: E402
from test_setup_entry import _patch_issue_registry  # noqa: E402,F401 - autouse fixture


def _graphql_body(kwargs: dict[str, Any]) -> dict[str, Any]:
    import json

    return json.loads(kwargs["data"])


def _fail_manual_exit(charger: Any) -> None:
    """The station answers HTTP 500 to every ``chargingManualControl`` write."""
    real_post = charger.post

    def post(url: str, **kwargs: Any) -> Any:
        if url.endswith("/graphql"):
            body = _graphql_body(kwargs)
            if body["query"].lstrip().startswith("mutation") and (
                "chargingManualControl" in body["variables"]["input"]
            ):
                charger.calls.append(("/graphql", body))
                return _Response(500, "Server has encountered an unexpected error")
        return real_post(url, **kwargs)

    charger.post = post


def test_one_charge_off_already_released_reports_a_failed_manual_mode_exit_as_partial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The app already released the command (1) but the station is still in
    # manual mode: the exit that then fails is the same partial result as the
    # exit after a Start written by Home Assistant.
    charger, updater = _in_manual_mode(monkeypatch, 1)
    _fail_manual_exit(charger)

    assert _send(updater, "oneCharge", 0) is False

    assert updater.last_command_failure == REVE_RELEASE_PARTIAL


def test_one_charge_off_with_a_lost_start_reply_and_a_failed_exit_is_partial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    charger, updater = _in_manual_mode(monkeypatch, 0)
    _fail_manual_exit(charger)
    real_post = charger.post
    lost = []

    def post(url: str, **kwargs: Any) -> Any:
        if url.endswith("/graphql") and not lost:
            body = _graphql_body(kwargs)
            if body["variables"] and body["variables"].get("input") == {"chargingCommand": 1}:
                real_post(url, **kwargs)  # the station takes it, the reply is lost
                lost.append(True)
                raise _asyncio.TimeoutError
        return real_post(url, **kwargs)

    charger.post = post

    assert _send(updater, "oneCharge", 0) is False

    assert lost
    assert charger.charging_command == 1
    assert updater.last_command_failure == REVE_RELEASE_PARTIAL


# ---------------------------------------------------------------------------
# F053, F054, F058, F105: the release re-reads the station, never the latch
# ---------------------------------------------------------------------------


def _manual_exits(charger: Any) -> list[dict[str, Any]]:
    return [change for change in _inputs(charger) if "chargingManualControl" in change]


def test_a_start_with_a_lost_reply_is_confirmed_by_a_read_not_written_twice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # F053: the station took the Start, only the reply was lost. A Pause
    # pressed in the app a moment later must not be overwritten by a repeat.
    charger, updater = _in_manual_mode(monkeypatch, 2)
    real_post = charger.post
    lost = []
    paused = []

    def post(url: str, **kwargs: Any) -> Any:
        body = _graphql_body(kwargs) if url.endswith("/graphql") else {}
        if (body.get("variables") or {}).get("input") == {"chargingCommand": 1} and not lost:
            real_post(url, **kwargs)
            lost.append(True)
            raise _asyncio.TimeoutError
        reply = real_post(url, **kwargs)
        if lost and not paused and url.endswith("/graphql"):
            paused.append(True)
            charger.charging_command = 2  # the app's Pause, right after the read
        return reply

    charger.post = post

    assert _send(updater, "evseEnabled", 0) is True

    starts = [change for change in _inputs(charger) if change.get("chargingCommand") == 1]
    assert len(starts) == 1
    assert charger.charging_command == 2


def test_a_start_that_never_arrived_is_written_again(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _in_manual_mode(monkeypatch, 2)
    real_post = charger.post
    dropped = []

    def post(url: str, **kwargs: Any) -> Any:
        body = _graphql_body(kwargs) if url.endswith("/graphql") else {}
        if (body.get("variables") or {}).get("input") == {"chargingCommand": 1} and not dropped:
            dropped.append(True)
            raise _asyncio.TimeoutError
        return real_post(url, **kwargs)

    charger.post = post

    assert _send(updater, "evseEnabled", 0) is True
    assert charger.charging_command == 1


def test_the_exit_from_manual_mode_is_not_written_after_an_app_pause(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # F054: the exit failed once; during the pause before the retry the app's
    # Pause (or "ignore schedule") changed the command.
    charger, updater = _in_manual_mode(monkeypatch, 2)
    real_post = charger.post
    failures = []

    def post(url: str, **kwargs: Any) -> Any:
        body = _graphql_body(kwargs) if url.endswith("/graphql") else {}
        if "chargingManualControl" in ((body.get("variables") or {}).get("input") or {}):
            charger.calls.append(("/graphql", body))
            failures.append(True)
            charger.charging_command = 2  # the app's Pause
            return _Response(500, "Server has encountered an unexpected error")
        return real_post(url, **kwargs)

    charger.post = post

    _send(updater, "evseEnabled", 0)

    assert len(failures) == 1
    assert charger.station["chargingManualControl"] is True


def test_the_exit_follows_the_station_not_the_latch(monkeypatch: pytest.MonkeyPatch) -> None:
    # F058, F105: the app's Pause then Resume (or "ignore schedule") put the
    # station in manual mode after the last poll; the latch still says normal.
    charger, updater = _in_manual_mode(monkeypatch, 1, flag=False)
    assert updater.reve_manual_mode is False
    charger.station["chargingManualControl"] = True

    assert _send(updater, "evseEnabled", 0) is True

    assert _manual_exits(charger) == [{"chargingManualControl": False}]


def test_a_limit_value_does_not_switch_back_on_a_limit_the_app_just_switched_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # F105: the last poll saw the limit on; the app switched it off since.
    charger, updater = _known_charging(monkeypatch)
    _send(updater, "energyLimit", 5000)
    _send(updater, "energyLimitS", 1)
    _poll(updater)
    charger.station["session"]["energyLimit"] = None
    charger.calls.clear()

    assert _send(updater, "energyLimit", 6000) is True

    assert _inputs(charger) == []


def test_a_limit_value_reaches_a_limit_the_app_just_switched_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # F105: the last poll saw the limit off; the app switched it on since, so
    # a value kept only here would leave the station with its old one.
    charger, updater = _known_charging(monkeypatch)
    _poll(updater)
    charger.station["session"]["energyLimit"] = 7000
    charger.calls.clear()

    assert _send(updater, "energyLimit", 6000) is True

    assert _inputs(charger) == [{"session": {"energyLimit": 6000}}]


# ---------------------------------------------------------------------------
# F010: REVE has no Power adaptive mode
# ---------------------------------------------------------------------------


def test_adaptive_mode_on_reve_does_not_offer_power(monkeypatch: pytest.MonkeyPatch) -> None:
    from custom_components.eveus.select import EveusAdaptiveModeSelect

    _charger, updater = _known(monkeypatch)
    select = EveusAdaptiveModeSelect(updater)

    assert select.options == ["Off", "Voltage", "Auto"]


# ---------------------------------------------------------------------------
# F008: a REVE limit cannot be set to 0
# ---------------------------------------------------------------------------


def _limit_numbers(monkeypatch: pytest.MonkeyPatch, family_updater: str) -> dict[str, Any]:
    from custom_components.eveus.number import async_setup_entry as setup_numbers
    from test_reve_eveus_only_entities import _ClassicUpdater, _ReveUpdater, _setup

    _hass, entry = _setup(monkeypatch, _ReveUpdater if family_updater == "reve" else _ClassicUpdater)
    added: list[Any] = []
    asyncio.run(setup_numbers(None, entry, added.extend))
    keys = ("limit_time", "limit_energy", "limit_cost")
    return {
        entity.entity_description.key: entity
        for entity in added
        if getattr(getattr(entity, "entity_description", None), "key", "") in keys
    }


def test_reve_limit_numbers_start_at_one_step_not_at_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    numbers = _limit_numbers(monkeypatch, "reve")

    assert {key: n.native_min_value for key, n in numbers.items()} == {
        "limit_time": 5, "limit_energy": 1, "limit_cost": 1,
    }
    # A station that reports no limit (0) still shows 0, not "unknown".
    assert all(n._read_min == 0 for n in numbers.values())


def test_other_firmware_limit_numbers_keep_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    numbers = _limit_numbers(monkeypatch, "classic")

    assert {n.native_min_value for n in numbers.values()} == {0}


# ---------------------------------------------------------------------------
# F006: a failed check after a refused clear is the next check, not the end
# ---------------------------------------------------------------------------


def _limit_on_charger(monkeypatch: pytest.MonkeyPatch, answer_checks: Any):
    from custom_components.eveus import reve
    from test_reve_firmware import _reve_main
    from test_reve_graphql_writes import _NullRefusingCharger, _no_sleep

    monkeypatch.setattr(reve.asyncio, "sleep", _no_sleep)
    charger, updater = _known_charging(monkeypatch, _NullRefusingCharger(_reve_main()))
    _send(updater, "energyLimit", 5000)
    _send(updater, "energyLimitS", 1)
    _poll(updater)
    real_post = charger.post
    checks: list[int] = []

    def post(url: str, **kwargs: Any) -> Any:
        body = _graphql_body(kwargs) if url.endswith("/graphql") else {}
        query = body.get("query", "")
        if "timeLimit" in query and "costLimit" in query and "mutation" not in query:
            checks.append(1)
            return answer_checks(len(checks), lambda: real_post(url, **kwargs))
        return real_post(url, **kwargs)

    charger.post = post
    charger.calls.clear()
    return charger, updater, checks


def test_a_clear_whose_first_check_fails_is_settled_by_the_next(monkeypatch: pytest.MonkeyPatch) -> None:
    def answer(n: int, real: Any) -> Any:
        if n == 1:
            return _Response(500, "Server has encountered an unexpected error")
        return real()

    charger, updater, checks = _limit_on_charger(monkeypatch, answer)

    assert _send(updater, "energyLimitS", 0) is True

    assert len(checks) == 2
    assert len([c for c in _inputs(charger) if c == {"session": {"energyLimit": None}}]) == 1


def test_a_clear_whose_checks_all_fail_is_not_written_again(monkeypatch: pytest.MonkeyPatch) -> None:
    # A repeat of the null write would erase a limit set in the app meanwhile.
    def answer(_n: int, _real: Any) -> Any:
        raise _asyncio.TimeoutError

    charger, updater, _checks = _limit_on_charger(monkeypatch, answer)

    assert _send(updater, "energyLimitS", 0) is False

    assert len([c for c in _inputs(charger) if c == {"session": {"energyLimit": None}}]) == 1


# ---------------------------------------------------------------------------
# F052: each REVE write failure says its own cause
# ---------------------------------------------------------------------------


def _stop_on_error(monkeypatch: pytest.MonkeyPatch, reply: Any) -> str:
    from homeassistant.exceptions import HomeAssistantError

    from test_reve_graphql_writes import _stop_switch

    charger, updater = _known(monkeypatch)
    real_post = charger.post

    def post(url: str, **kwargs: Any) -> Any:
        if url.endswith("/graphql"):
            charger.calls.append(("/graphql", kwargs.get("data")))
            return reply
        return real_post(url, **kwargs)

    charger.post = post
    with pytest.raises(HomeAssistantError) as caught:
        asyncio.run(_stop_switch(updater).async_turn_on())
    return str(caught.value)


@pytest.mark.parametrize("body", ["this is not json", "[]", {"nothing": True}])
def test_an_unreadable_reply_is_not_called_a_refusal(monkeypatch: pytest.MonkeyPatch, body: Any) -> None:
    message = _stop_on_error(monkeypatch, _Response(200, body))

    assert "could not be read" in message
    assert "did not accept" not in message
    assert "not answering" not in message


def test_a_permanent_http_error_is_not_called_an_outage(monkeypatch: pytest.MonkeyPatch) -> None:
    message = _stop_on_error(monkeypatch, _Response(404, ""))

    assert "HTTP error" in message
    assert "not answering" not in message
    assert "few minutes" not in message


def test_a_permanent_http_error_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    from custom_components.eveus.common_command import REVE_REQUEST_REFUSED

    charger, updater = _known(monkeypatch)
    charger.graphql_status = 404

    assert _send(updater, "evseEnabled", 1) is False

    assert updater.last_command_failure == REVE_REQUEST_REFUSED
    assert _inputs(charger) == [{"chargingCommand": 2}]


def test_a_refusal_and_an_outage_keep_their_texts(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "not answering" in _stop_on_error(monkeypatch, _Response(503, ""))
    assert "did not accept" in _stop_on_error(
        monkeypatch, _Response(200, {"data": {"updateStationData": {"success": False}}})
    )


@pytest.mark.parametrize("body", ["this is not json", "[]", {"nothing": True}])
def test_an_unreadable_reply_is_checked_like_a_lost_one(monkeypatch: pytest.MonkeyPatch, body: Any) -> None:
    """Review B3: the request reached the charger, so its result is unknown
    and is read back, not treated as never sent."""
    charger, updater = _known(monkeypatch)
    real_post = charger.post

    def post(url: str, **kwargs: Any) -> Any:
        if url.endswith("/graphql") and "mutation" in str(kwargs.get("data")):
            return _Response(200, body)
        return real_post(url, **kwargs)

    charger.post = post
    assert _send(updater, "rstEM1", 1) is False
    assert updater._command_manager.reply_lost is True


def test_a_clear_whose_checks_all_fail_is_an_unknown_outcome(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ultrareview 2026-11-30: no check answered, so REVE may well have dropped
    the limit. That is not a refusal: the charger is read back and the user is
    told the interface is not answering."""
    from custom_components.eveus.common_command import REVE_NOT_ANSWERING

    def answer(_n: int, _real: Any) -> Any:
        raise _asyncio.TimeoutError

    _charger, updater, _checks = _limit_on_charger(monkeypatch, answer)

    assert _send(updater, "energyLimitS", 0) is False

    assert updater._command_manager.reply_lost is True
    assert updater._command_manager.last_failure == REVE_NOT_ANSWERING


def test_a_clear_whose_answered_check_still_shows_the_limit_is_a_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    from custom_components.eveus import reve

    _charger, updater, _checks = _limit_on_charger(monkeypatch, lambda _n, real: real())
    monkeypatch.setattr(reve, "LIMIT_CLEAR_CHECKS", 2)
    calls: list[int] = []

    async def station(_query: str) -> dict:
        calls.append(1)
        if len(calls) == 1:
            return {"session": {"energyLimit": 5000}}  # answered: still set
        raise _asyncio.TimeoutError

    monkeypatch.setattr(updater._reve, "_station", station)

    assert _send(updater, "energyLimitS", 0) is False

    assert calls == [1, 1]
    assert updater._command_manager.reply_lost is False


def test_each_clear_check_waits_the_clear_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    from custom_components.eveus import reve

    _charger, updater, _checks = _limit_on_charger(monkeypatch, lambda _n, real: real())
    waits: list[Any] = []

    async def sleep(delay: Any) -> None:
        waits.append(delay)

    monkeypatch.setattr(reve.asyncio, "sleep", sleep)

    _send(updater, "energyLimitS", 0)

    assert reve.LIMIT_CLEAR_WAIT_SECONDS in waits
    assert None not in waits


@pytest.mark.parametrize("intervening_poll", [False, True], ids=["between_polls", "polled"])
def test_stop_release_does_not_restore_one_charge_cancelled_in_app(monkeypatch, intervening_poll):
    with freeze_time("2026-01-01") as clock:
        charger, updater = _known(monkeypatch)
        charger.charging_command = 0
        assert _poll(updater)["oneCharge"] == 1
        charger.charging_command = 1
        clock.tick(timedelta(seconds=10))
        if intervening_poll:
            assert _poll(updater)["oneCharge"] == 0

        assert _send(updater, "evseEnabled", 1)
        assert charger.charging_command == 2
        clock.tick(timedelta(seconds=5))
        assert _poll(updater)["evseEnabled"] == 1
        charger.calls.clear()

        assert _send(updater, "evseEnabled", 0)
        assert _inputs(charger) == [{"chargingCommand": 1}]


def test_stop_restores_one_charge_started_in_app_between_polls(monkeypatch):
    charger, updater = _known(monkeypatch)
    assert _poll(updater)["oneCharge"] == 0
    charger.charging_command = 0
    assert _send(updater, "evseEnabled", 1)
    assert _send(updater, "evseEnabled", 0)
    assert charger.charging_command == 0


def test_stop_release_leaves_one_charge_started_in_app_after_stop(monkeypatch):
    charger, updater = _known(monkeypatch)
    assert _send(updater, "evseEnabled", 1)
    charger.charging_command = 0
    charger.calls.clear()

    assert _send(updater, "evseEnabled", 0)

    assert _inputs(charger) == []
    assert charger.charging_command == 0


def test_stop_preflight_runs_after_the_charging_command_read(monkeypatch):
    from custom_components.eveus.reve import CHARGING_COMMAND_QUERY

    charger, updater = _known(monkeypatch)
    post = charger.post
    eligible = True

    def lose_eligibility_during_read(url, **kwargs):
        nonlocal eligible
        if url.endswith("/graphql") and _graphql_body(kwargs)["query"] == CHARGING_COMMAND_QUERY:
            eligible = False
        return post(url, **kwargs)

    charger.post = lose_eligibility_during_read
    manager = updater._command_manager
    assert not asyncio.run(manager.send_command("evseEnabled", 1, preflight=lambda: eligible))
    assert [body["query"] for _, body in charger.calls] == [CHARGING_COMMAND_QUERY]
    assert _inputs(charger) == []
    assert manager._last_command_time is None
    assert not manager.reply_lost


def test_stop_still_sends_when_the_charging_command_cannot_be_read(monkeypatch):
    from custom_components.eveus.reve import CHARGING_COMMAND_QUERY

    charger, updater = _known(monkeypatch)
    charger.charging_command = 0
    assert _poll(updater)["oneCharge"] == 1
    post = charger.post

    def fail_read(url, **kwargs):
        if url.endswith("/graphql") and _graphql_body(kwargs)["query"] == CHARGING_COMMAND_QUERY:
            return _Response(200, {"data": {"stationData": {}}})
        return post(url, **kwargs)

    charger.post = fail_read
    assert _send(updater, "evseEnabled", 1)
    assert charger.charging_command == 2
    charger.post = post
    assert _send(updater, "evseEnabled", 0)
    assert charger.charging_command == 1


def test_automatic_stop_does_not_reassert_a_stop_just_set_in_app(monkeypatch):
    charger, updater = _known(monkeypatch)
    charger.charging_command = 2
    preflight = Mock(return_value=True)
    assert not asyncio.run(
        updater._command_manager.send_command("evseEnabled", 1, preflight=preflight)
    )
    preflight.assert_not_called()
    assert _inputs(charger) == []
