"""REVE Stop and One Charge share one station field, ``chargingCommand``
(0 charge now, 1 normal, 2 Stop). Home Assistant keeps both flags and writes
the result: Stop first, else One Charge, else normal (F086)."""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from test_reve_graphql_writes import _inputs, _known, _send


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
