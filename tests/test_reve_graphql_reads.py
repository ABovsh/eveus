"""REVE: measurements read from GraphQL, ``/main`` only as the fallback.

The vendor calls ``/main`` and ``/pageEvent`` leftovers of the move to GraphQL,
and on REVE ``/main`` already misreports part of what it carries (frozen
session, garbage tariffs). Once a charger has identified as REVE, each poll
reads the measurements from the local GraphQL ``stationData`` — the very
document the charger's own web app polls every 4 s, cut down to the fields the
entities read — and turns them into the ``/main`` keys the entities already
use. ``/main`` is read only when GraphQL does not answer, and every five
minutes for the few fields GraphQL has no place for (maker, model, serial
number, the limits' master switch, the adaptive current).
"""
from __future__ import annotations

import asyncio
import copy
import re
from pathlib import Path
from typing import Any

import pytest

from custom_components.eveus import reve, reve_fields
from custom_components.eveus.common_network import EveusUnreachable
from test_reve_firmware import _Charger, _clock, _load, _reve_main, _updater
from test_reve_graphql_writes import _known

_FIXTURES = Path(__file__).parent / "fixtures"


def _paths(document: str) -> set[tuple[str, ...]]:
    """Every leaf path of a ``query StationData { stationData { … } }`` document."""
    # From the query's own brace: "query StationData" names the operation.
    tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_]*|[{}]", document[document.index("{"):])
    stack: list[str] = []
    paths: set[tuple[str, ...]] = set()
    previous: str | None = None
    for token in tokens:
        if token == "{":
            stack.append(previous or "")
            previous = None
        elif token == "}":
            if previous is not None:
                paths.add(tuple(stack[2:]) + (previous,))
            previous = None
            stack.pop()
        else:
            if previous is not None:
                paths.add(tuple(stack[2:]) + (previous,))
            previous = token
    return paths


def _station() -> dict[str, Any]:
    return copy.deepcopy(_load("reve_graphql_station.json")["data"]["stationData"])


def _known_reve(monkeypatch: pytest.MonkeyPatch, charger: _Charger):
    """An updater whose first poll (``/main``) has identified the charger as REVE."""
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    charger.calls.clear()
    return updater


# ---------------------------------------------------------------------------
# The document
# ---------------------------------------------------------------------------


def test_the_measurements_document_asks_for_exactly_the_mapped_fields() -> None:
    asked = _paths(reve.MEASUREMENTS_QUERY)
    # REVE_PLUS 1.0.3's own additions, named by its developer (2026-10-23);
    # the app's document predates them.
    added = {(field,) for field in reve._STATION_SYSTEM_FIELDS} | {("ratesV2", "activeRate")}
    # REVE_PLUS 1.0.6's running-session voltages (its developer, 2026-12-08).
    added |= {("session", field) for field, _key in (*reve._SESSION_VOLTAGE, reve._SESSION_MAX_TEMP)}
    assert asked == reve_fields.graphql_paths() | {("chargingCommand",)} | added
    app = _paths((_FIXTURES / "reve_app_station_query.graphql").read_text())
    assert asked - added - app == {("adaptiveModeCurrent",)}
    assert reve.MEASUREMENTS_QUERY.lstrip().startswith("query StationData")


def test_no_secret_is_ever_asked_for() -> None:
    for secret in ("ocppAuthKey", "chargerSsidPassword", "stationKey", "modemPIN"):
        assert secret not in reve.MEASUREMENTS_QUERY


# ---------------------------------------------------------------------------
# Polls once the charger is known to be REVE
# ---------------------------------------------------------------------------


def test_a_known_reve_charger_is_polled_through_graphql_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)
    charger.station["measurements"]["voltMeasurement1"] = 231

    data = asyncio.run(updater._async_update_data())

    assert charger.paths() == ["/graphql"]
    assert charger.calls[0][1]["query"] == reve.MEASUREMENTS_QUERY
    assert charger.calls[0][1]["operationName"] == "StationData"
    assert data["voltMeas1"] == 231
    # The settings read on the first poll still stand.
    assert data["sh1Start"] == 1380
    assert updater.last_update_success is True
    assert updater.firmware_family == "reve"


def test_the_first_poll_reads_main_then_the_measurements_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    # /main recognises the firmware; the same poll then shows GraphQL's
    # measurements, so a restart never publishes /main's frozen session.
    charger = _Charger(_reve_main())
    charger.station["session"]["sessionTime"] = 120
    updater = _updater(monkeypatch, charger)

    data = asyncio.run(updater._async_update_data())

    assert charger.paths()[:2] == ["/main", "/graphql"]
    assert charger.calls[1][1]["query"] == reve.MEASUREMENTS_AND_SETTINGS_QUERY
    assert data["sessionTime"] == 120
    assert data["manufacturer"] == "Reve"
    assert updater.reve_diagnostics()["measurements"]["last_source"] == "graphql"


def test_a_first_poll_whose_measurements_fail_shows_main(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_reve_main())
    charger.measurements_status = 500
    updater = _updater(monkeypatch, charger)

    data = asyncio.run(updater._async_update_data())

    assert updater.last_update_success is True
    assert data["state"] == 2
    assert updater.reve_diagnostics()["measurements"]["main_fallbacks"] == 0


def test_a_first_poll_whose_measurements_fail_validation_shows_main(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_reve_main())
    charger.station["stationCurrent"] = 99  # above this 16 A charger's maximum
    updater = _updater(monkeypatch, charger)

    data = asyncio.run(updater._async_update_data())

    assert updater.last_update_success is True
    assert data["currentSet"] == 7


def test_a_graphql_outage_falls_back_to_main_in_the_same_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)
    charger.measurements_status = 500
    charger.main["voltMeas1"] = 229

    data = asyncio.run(updater._async_update_data())

    assert charger.paths() == ["/graphql", "/main"]
    assert data["voltMeas1"] == 229
    assert updater.last_update_success is True
    assert updater.reve_diagnostics()["measurements"]["main_fallbacks"] == 1
    # One missed reply from a server that has answered before.
    assert updater.reve_api_answering is True


def test_a_reply_without_the_state_is_a_failed_read(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)
    del charger.station["stationState"]

    asyncio.run(updater._async_update_data())

    assert charger.paths() == ["/graphql", "/main"]


def test_after_a_failed_read_graphql_waits_before_it_is_tried_again(monkeypatch: pytest.MonkeyPatch) -> None:
    # A GraphQL server that times out costs its whole timeout; trying it on
    # every poll would delay every poll by that much.
    now = _clock(monkeypatch)
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)
    charger.measurements_status = 500
    asyncio.run(updater._async_update_data())
    charger.measurements_status = 200
    charger.calls.clear()

    now[0] += reve.MEASUREMENTS_RETRY_SECONDS - 1
    asyncio.run(updater._async_update_data())
    assert charger.paths() == ["/main"]

    charger.calls.clear()
    now[0] += 1
    asyncio.run(updater._async_update_data())
    assert charger.paths() == ["/graphql"]


def test_measurements_that_fail_validation_fall_back_to_main(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)
    charger.station["stationCurrent"] = 99  # above this 16 A charger's maximum

    data = asyncio.run(updater._async_update_data())

    assert charger.paths() == ["/graphql", "/main"]
    assert updater.last_update_success is True
    assert data["currentSet"] == 7
    assert updater.reve_diagnostics()["measurements"]["graphql_failures"] == 1


def test_latency_leaves_out_the_main_read_for_its_own_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    now = _clock(monkeypatch)
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)
    real_post = charger.post

    def slow_main(url: str, **kwargs: Any) -> Any:
        if url.endswith("/main"):
            now[0] += 5.0
        return real_post(url, **kwargs)

    charger.post = slow_main
    now[0] += reve.MAIN_RESIDUE_REFRESH_SECONDS
    asyncio.run(updater._async_update_data())

    assert charger.paths()[:2] == ["/graphql", "/main"]
    assert updater.connection_quality["latency_avg"] < 1.0


def test_both_sources_silent_is_an_ordinary_failed_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)
    charger.measurements_status = 500
    charger.main_status = 503

    with pytest.raises(EveusUnreachable):
        asyncio.run(updater._async_update_data())


def test_latency_is_the_answering_sources_own(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    assert updater.connection_quality["latency_avg"] < 1.0


# ---------------------------------------------------------------------------
# What only /main carries
# ---------------------------------------------------------------------------


def test_fields_only_main_carries_are_kept_from_the_last_main(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)

    data = asyncio.run(updater._async_update_data())

    assert charger.paths() == ["/graphql"]
    assert data["manufacturer"] == "Reve"
    assert data["model"] == "Plus"
    assert data["serialNum"] == "EVS-1M00000K3897"
    assert data["aiModecurrent"] == 7
    assert updater.snapshot.supports("aiModecurrent") is True


def test_a_value_graphql_reports_wins_over_the_kept_main_one(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)
    charger.station["session"]["energyLimit"] = 3000

    data = asyncio.run(updater._async_update_data())

    assert data["energyLimit"] == 3.0
    assert data["energyLimitS"] == 1


def test_the_main_only_fields_are_refreshed_every_five_minutes(monkeypatch: pytest.MonkeyPatch) -> None:
    now = _clock(monkeypatch)
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)
    charger.main["aiModecurrent"] = 9

    now[0] += reve.MAIN_RESIDUE_REFRESH_SECONDS - 1
    data = asyncio.run(updater._async_update_data())
    assert charger.paths() == ["/graphql"]
    assert data["aiModecurrent"] == 7

    charger.calls.clear()
    now[0] += 1
    data = asyncio.run(updater._async_update_data())
    # Measurements, then /main for its own fields (the five-minute settings
    # read follows in the same poll).
    assert charger.paths()[:2] == ["/graphql", "/main"]
    assert data["aiModecurrent"] == 9


def test_reve_has_no_disable_all(monkeypatch: pytest.MonkeyPatch) -> None:
    # Measured 18.10 10:30:55: REVE drops suspendLimits written through
    # /pageEvent within 4 s, while /main still reports the field.
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)
    charger.main["suspendLimits"] = 1
    updater._reve._residue_tried_at = None

    data = asyncio.run(updater._async_update_data())

    assert "suspendLimits" not in data
    assert updater.snapshot.supports("suspendLimits") is False

    charger.graphql_status = 500
    data = asyncio.run(updater._async_update_data())
    assert updater._reve.last_source == "main"
    assert "suspendLimits" not in data, "nor when /main stands in for GraphQL"


def test_a_failed_refresh_of_them_never_fails_the_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    now = _clock(monkeypatch)
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)
    charger.main_status = 503

    now[0] += reve.MAIN_RESIDUE_REFRESH_SECONDS
    data = asyncio.run(updater._async_update_data())

    assert updater.last_update_success is True
    assert data["aiModecurrent"] == 7


def test_main_only_fields_kept_too_long_are_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    now = _clock(monkeypatch)
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)
    charger.main_status = 503

    now[0] += reve.MAIN_RESIDUE_MAX_AGE_SECONDS + 1
    data = asyncio.run(updater._async_update_data())

    assert "aiModecurrent" not in data
    assert updater.snapshot.supports("aiModecurrent") is False
    # The device-registry strings are not entity values: they stay.
    assert data["manufacturer"] == "Reve"


def test_main_only_fields_are_kept_by_their_age_not_by_the_clock_reading(monkeypatch: pytest.MonkeyPatch) -> None:
    # A host that has been up for hours has a large monotonic reading; the kept
    # fields are fresh by how long ago they were read, so a minute is no age.
    now = _clock(monkeypatch, start=100_000.0)
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)
    charger.main_status = 503

    now[0] += 60
    data = asyncio.run(updater._async_update_data())

    assert "aiModecurrent" in data


# ---------------------------------------------------------------------------
# The session /main reports frozen
# ---------------------------------------------------------------------------


def test_the_frozen_main_session_never_reaches_the_entities(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_reve_main())  # /main: sessionTime 52745, frozen since the old firmware
    charger.measurements_status = 500
    updater = _updater(monkeypatch, charger)

    data = asyncio.run(updater._async_update_data())

    assert "sessionTime" not in data
    assert updater.snapshot.supports("sessionTime") is False


def test_a_fallback_poll_holds_the_last_graphql_session(monkeypatch: pytest.MonkeyPatch) -> None:
    now = _clock(monkeypatch)
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)
    charger.station["session"].update(sessionTime=600, sessionEnergy=0.58, sessionCost=2.51)
    asyncio.run(updater._async_update_data())

    charger.measurements_status = 500
    now[0] += reve.SESSION_HOLD_SECONDS
    charger.calls.clear()
    data = asyncio.run(updater._async_update_data())
    assert charger.paths()[:2] == ["/graphql", "/main"]
    assert (data["sessionTime"], data["sessionEnergy"], data["sessionMoney"]) == (600, 0.58, 2.51)

    now[0] += reve.MEASUREMENTS_RETRY_SECONDS + 1
    data = asyncio.run(updater._async_update_data())
    assert "sessionTime" not in data


@pytest.mark.parametrize("unplug_source", ["main", "main_string", "graphql"])
def test_a_replug_during_graphql_outage_cannot_reuse_the_previous_sessions_soc(
    monkeypatch: pytest.MonkeyPatch, unplug_source: str,
) -> None:
    """An observed unplug ends a held session, even within its five-minute TTL."""
    from unittest.mock import AsyncMock
    from test_soc_limit import _calc, _make

    _clock(monkeypatch)
    charger = _Charger(_reve_main())
    charger.station.update(stationState=4, stationSubState=0)
    charger.station["session"].update(sessionTime=3600, sessionEnergy=30, sessionCost=120)
    updater = _known_reve(monkeypatch, charger)
    assert updater.snapshot.session_energy_kwh == 30

    charger.main.update(state=2, subState=0)
    charger.station.update(stationState=2, stationSubState=0)
    if unplug_source.startswith("main"):
        charger.measurements_status = 500
    if unplug_source == "main_string":
        charger.main["state"] = "2"  # numeric strings are accepted /main telemetry
    asyncio.run(updater._async_update_data())
    assert updater.snapshot.state == 2

    charger.measurements_status = 500
    charger.main.update(state=4, subState=0)
    if unplug_source == "main_string":
        charger.main["state"] = "4"
    asyncio.run(updater._async_update_data())
    assert updater.snapshot.state == 4
    # 30 kWh from the old session would make this fresh 20% battery look 80% full.
    updater.send_command = AsyncMock(return_value=True)
    controller, _, _ = _make(_calc(initial=20, target=80, cap=50, corr=0), updater)
    controller.set_enabled(True)
    controller.process()
    updater.send_command.assert_not_awaited()
    assert updater.snapshot.session_energy_kwh is None

    charger.measurements_status = 200
    charger.station.update(stationState=4, stationSubState=0)
    charger.station["session"].update(sessionTime=60, sessionEnergy=0.1, sessionCost=0.4)
    updater._reve._measurements_retry_at = 0
    asyncio.run(updater._async_update_data())
    assert updater.snapshot.session_energy_kwh == 0.1
    charger.measurements_status = 500
    asyncio.run(updater._async_update_data())
    assert updater.snapshot.session_energy_kwh == 0.1


# ---------------------------------------------------------------------------
# Stop read with the measurements
# ---------------------------------------------------------------------------


def test_stop_set_in_the_app_shows_on_the_next_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)
    charger.charging_command = 2  # stopped from the vendor app

    data = asyncio.run(updater._async_update_data())

    assert charger.paths() == ["/graphql"]
    assert data["evseEnabled"] == 1


@pytest.mark.parametrize("unusable", [7, -1, "2", None, True])
def test_an_unusable_charging_command_keeps_the_last_read(monkeypatch: pytest.MonkeyPatch, unusable: Any) -> None:
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)
    charger.charging_command = 2
    assert asyncio.run(updater._async_update_data())["evseEnabled"] == 1
    charger.charging_command = unusable

    data = asyncio.run(updater._async_update_data())

    assert data["evseEnabled"] == 1, "Stop stays as last read"


def test_diagnostics_count_where_the_reads_came_from(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    charger.measurements_status = 500
    asyncio.run(updater._async_update_data())

    measurements = updater.reve_diagnostics()["measurements"]
    # The first poll's own read, then the second poll's.
    assert measurements["graphql_reads"] == 2
    assert measurements["graphql_failures"] == 1
    assert measurements["main_fallbacks"] == 1
    assert measurements["last_source"] == "main"


def test_measurements_above_this_models_current_fall_back_to_main(monkeypatch: pytest.MonkeyPatch) -> None:
    # 20 A passes the largest model's bound, not this 16 A charger's: the
    # GraphQL read is checked against the configured model, so the poll falls
    # back to /main instead of failing as a whole.
    from custom_components.eveus.const import MODEL_16A

    charger = _Charger(_reve_main())
    updater = _updater(monkeypatch, charger, MODEL_16A)
    asyncio.run(updater._async_update_data())
    charger.calls.clear()
    charger.station["stationCurrent"] = 20
    charger.main["voltMeas1"] = 229

    data = asyncio.run(updater._async_update_data())

    assert updater.last_update_success is True
    assert charger.paths() == ["/graphql", "/main"]
    assert data["voltMeas1"] == 229


def test_a_known_reve_charger_stays_reve_on_a_main_without_its_markers(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_reve_main())
    updater = _known_reve(monkeypatch, charger)
    charger.measurements_status = 500
    for marker in ("manufacturer", "verFWWifi"):
        charger.main.pop(marker, None)

    data = asyncio.run(updater._async_update_data())

    assert "leakValue" not in data, "REVE's raw leakage counts are still dropped"
    assert updater.firmware_family == "reve"


def test_reve_api_stays_off_while_only_the_settings_read_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    # The measurements answer every poll, the schedules read keeps failing
    # (a shape the integration cannot read): REVE API must not flip back on
    # between two settings retries, five minutes apart.
    now = _clock(monkeypatch)
    charger = _Charger(_reve_main())
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    assert updater.reve_api_answering is True

    charger.schedules = "not a list"
    now[0] += reve.EXTRAS_REFRESH_SECONDS
    asyncio.run(updater._async_update_data())
    # One failed read is tolerated; the settings retry failing as well is not.
    assert updater.reve_api_answering is True
    now[0] += reve.EXTRAS_RETRY_SECONDS
    asyncio.run(updater._async_update_data())
    assert updater.reve_api_answering is False

    now[0] += 30
    asyncio.run(updater._async_update_data())
    assert updater.reve_api_answering is False

    # A good settings read turns it back on.
    charger.schedules = copy.deepcopy(_Charger(_reve_main()).schedules)
    now[0] += reve.EXTRAS_RETRY_SECONDS
    asyncio.run(updater._async_update_data())
    assert updater.reve_api_answering is True


def test_reve_api_stays_off_when_the_first_settings_read_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    now = _clock(monkeypatch)
    charger = _Charger(_reve_main())
    charger.schedules = "not a list"
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    assert updater.reve_api_answering is False

    # The measurements read on their own (F005); the settings retry is not due.
    now[0] += 30
    asyncio.run(updater._async_update_data())
    assert updater.reve_api_answering is True

    now[0] += reve.EXTRAS_RETRY_SECONDS
    asyncio.run(updater._async_update_data())
    assert updater.reve_api_answering is False


def test_diagnostics_show_the_station_memory_and_uptime(monkeypatch: pytest.MonkeyPatch) -> None:
    """REVE_PLUS 1.0.3 reports its heap and uptime; diagnostics only, no entities."""
    charger, updater = _known(monkeypatch)
    charger.station.update({
        "heapFreeSize": 19428, "heapMinFreeSize": 2716, "heapLargestFreeBlock": 12288,
        "heapTotalSize": 191704, "stationUptimeMs": 839781, "chargingManualControl": False,
    })
    asyncio.run(updater._async_update_data())
    assert updater.reve_diagnostics()["station"] == {
        "heap_free": 19428, "heap_min_free": 2716, "heap_largest_free_block": 12288,
        "heap_total": 191704, "uptime_seconds": 839, "manual_control": False,
    }
    for field in ("heapFreeSize", "stationUptimeMs"):
        assert field in reve.MEASUREMENTS_QUERY
        assert (field,) not in reve._EXPECTED_PATHS


def test_diagnostics_show_whether_the_station_reaches_its_cloud(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _known(monkeypatch)
    charger.station["isServerConnected"] = False
    asyncio.run(updater._async_update_data())
    assert updater.reve_diagnostics()["station"]["server_connected"] is False
    assert "isServerConnected" in reve.MEASUREMENTS_QUERY
    assert ("isServerConnected",) not in reve._EXPECTED_PATHS


def test_diagnostics_station_is_empty_on_firmware_without_it(monkeypatch: pytest.MonkeyPatch) -> None:
    charger, updater = _known(monkeypatch)
    charger.station["heapFreeSize"] = "x"
    asyncio.run(updater._async_update_data())
    assert updater.reve_diagnostics()["station"] == {}


def test_diagnostics_keep_the_settings_error_while_measurements_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    # F085: measurements answering must not blank the error of settings that still fail.
    now = _clock(monkeypatch)
    charger = _Charger(_reve_main())
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    charger.schedules = "not a list"
    now[0] += reve.EXTRAS_REFRESH_SECONDS
    asyncio.run(updater._async_update_data())
    assert updater.reve_diagnostics()["last_error"] == "ValueError"
    now[0] += 30  # measurements alone; the settings retry is not due
    asyncio.run(updater._async_update_data())
    diagnostics = updater.reve_diagnostics()
    assert diagnostics["last_error"] == "ValueError"
    # A good settings read clears it.
    charger.schedules = copy.deepcopy(_Charger(_reve_main()).schedules)
    now[0] += reve.EXTRAS_RETRY_SECONDS
    asyncio.run(updater._async_update_data())
    assert updater.reve_diagnostics()["last_error"] is None


def test_reve_cloud_sensor_belongs_to_its_device_number() -> None:
    from conftest import EveusTestUpdater
    from custom_components.eveus.binary_sensor import EveusReveCloudBinarySensor

    updater = EveusTestUpdater({})
    first = EveusReveCloudBinarySensor(updater)
    assert first.unique_id == EveusReveCloudBinarySensor(updater, 1).unique_id
    assert first.unique_id != EveusReveCloudBinarySensor(updater, 2).unique_id
