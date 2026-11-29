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
