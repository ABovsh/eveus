"""F005: Stop and One Charge come from every poll's measurements.

The charging command rides along with each GraphQL measurement read. The
schedule and tariff cache only decides the schedule and tariff fields: a read
of the settings that fails (for an hour, or from the start) must not take Stop
and One Charge away.
"""
from __future__ import annotations

import asyncio
import time

from custom_components.eveus.reve import normalize_reve_payload
from test_reve_firmware import _reve_main
from test_reve_graphql_writes import _WritableCharger, _known


def _poll(updater):
    data = asyncio.run(updater._async_update_data())
    return data, updater.snapshot


def test_stop_survives_an_hour_without_settings(monkeypatch) -> None:
    charger, updater = _known(monkeypatch)
    api = updater._reve
    # The settings read has been failing for over an hour.
    api._fetched_at = time.monotonic() - 4000
    api._retry_at = time.monotonic() + 1000
    assert api.extras is None
    charger.charging_command = 2
    data, snapshot = _poll(updater)
    assert data["evseEnabled"] == 1
    assert data["oneCharge"] == 0
    assert snapshot.supports("evseEnabled") is True
    assert snapshot.supports("oneCharge") is True
    charger.charging_command = 0
    data, _ = _poll(updater)
    assert data["evseEnabled"] == 0
    assert data["oneCharge"] == 1


def test_stop_is_known_when_the_first_settings_read_failed(monkeypatch) -> None:
    charger = _WritableCharger(_reve_main())
    charger.schedules = [{"name": "broken"}]  # not a schedule: the settings read fails
    charger.charging_command = 2
    _, updater = _known(monkeypatch, charger)
    assert updater._reve.extras is None
    data, snapshot = _poll(updater)
    assert data["evseEnabled"] == 1
    assert snapshot.supports("evseEnabled") is True
    assert snapshot.supports("oneCharge") is True


def test_normalize_prefers_a_measured_command_to_the_cached_one() -> None:
    payload, unsupported = normalize_reve_payload(_reve_main(), None, charging_command=2)
    assert payload["evseEnabled"] == 1
    assert "evseEnabled" not in unsupported


def test_force_refresh_tries_graphql_inside_the_pause_after_a_failed_read(monkeypatch) -> None:
    # F067: the 60 s pause is for scheduled polls; a forced one asks again.
    charger, updater = _known(monkeypatch)
    charger.measurements_status = 500
    asyncio.run(updater._async_update_data())
    assert updater._reve.last_source == "main"
    charger.measurements_status = 200
    asyncio.run(updater._async_update_data())
    assert updater._reve.last_source == "main"  # still paused
    asyncio.run(updater.async_force_refresh())
    assert updater._reve.last_source == "graphql"


# --- Review B1: Stop outranks One Charge without the settings cache too --------


def _known_without_settings(monkeypatch):
    from test_reve_graphql_writes import _WritableCharger
    charger = _WritableCharger(_reve_main())
    charger.schedules = [{"name": "broken"}]  # the settings read fails from the start
    charger, updater = _known(monkeypatch, charger)
    assert updater._reve.extras is None
    return charger, updater


def test_a_stop_over_one_charge_keeps_it_without_settings(monkeypatch) -> None:
    from test_reve_graphql_writes import _send
    charger, updater = _known_without_settings(monkeypatch)
    assert _send(updater, "oneCharge", 1) is True
    assert _poll(updater)[0]["oneCharge"] == 1
    assert _send(updater, "evseEnabled", 1) is True
    data, _ = _poll(updater)
    assert (data["evseEnabled"], data["oneCharge"]) == (1, 1)
    assert _send(updater, "evseEnabled", 0) is True
    assert charger.charging_command == 0


def test_one_charge_asked_during_a_stop_shows_on_without_settings(monkeypatch) -> None:
    from test_reve_graphql_writes import _send
    charger, updater = _known_without_settings(monkeypatch)
    assert _send(updater, "evseEnabled", 1) is True
    assert _send(updater, "oneCharge", 1) is True
    data, _ = _poll(updater)
    assert (data["evseEnabled"], data["oneCharge"]) == (1, 1)
    assert _send(updater, "evseEnabled", 0) is True
    assert charger.charging_command == 0


def test_review_r1_one_charge_then_stop_without_a_poll_keeps_it(monkeypatch) -> None:
    from test_reve_graphql_writes import _send
    charger, updater = _known_without_settings(monkeypatch)
    assert _send(updater, "oneCharge", 1) is True
    assert _send(updater, "evseEnabled", 1) is True
    assert _send(updater, "evseEnabled", 0) is True
    assert charger.charging_command == 0


def test_review_r1_one_charge_off_then_stop_releases_to_normal(monkeypatch) -> None:
    from test_reve_graphql_writes import _send
    charger, updater = _known_without_settings(monkeypatch)
    assert _send(updater, "oneCharge", 1) is True
    _poll(updater)
    assert _send(updater, "oneCharge", 0) is True
    assert _send(updater, "evseEnabled", 1) is True
    assert _send(updater, "evseEnabled", 0) is True
    assert charger.charging_command == 1
