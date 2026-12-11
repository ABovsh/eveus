"""Ignored Repairs notices across a reload and a restart.

An Ignore kept across a reload must survive the fresh debounce, the kept notice
must still follow the drift it describes, and a dismissal restored after a
restart must end when the problem does, so the next incident is shown.
"""

import asyncio
from copy import deepcopy

import pytest
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse
from yarl import URL

from custom_components.eveus import issues, reve
from custom_components.eveus.const import CLOCK_DRIFT_TRIGGER_POLLS, CLOCK_DRIFT_CLEAR_POLLS, DOMAIN
from tests_ha.conftest import _entry, _mock_charger, _setup
from tests_ha.test_reve_smoke import HOST, REVE_GRAPHQL, REVE_MAIN
from tests_ha.test_scenarios import HOST_A, REAL_MAIN, Scenario

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


def _graphql_missing(*fields):
    graphql = deepcopy(REVE_GRAPHQL)
    for field in fields:
        parent = graphql["data"]["stationData"]
        parts = field.split(".")
        for part in parts[:-1]:
            parent = parent[part]
        parent.pop(parts[-1])
    return graphql


def _replies(aioclient_mock, *, main=None, graphql=None):
    aioclient_mock.clear_requests()
    aioclient_mock.post(
        f"http://{HOST}/main",
        **({"exc": asyncio.TimeoutError()} if main is None else {"json": main}),
    )
    aioclient_mock.post(
        f"http://{HOST}/graphql",
        **({"exc": asyncio.TimeoutError()} if graphql is None else {"json": graphql}),
    )


async def _poll(hass, entry, count=1):
    updater = entry.runtime_data.updater
    for _ in range(count):
        updater._next_poll_attempt = 0
        updater._reve._measurements_retry_at = 0
        await updater.async_refresh()
        await hass.async_block_till_done()


@pytest.fixture
async def ignored_rssi(hass, aioclient_mock):
    _replies(aioclient_mock, main=REVE_MAIN, graphql=_graphql_missing("RSSI"))
    entry = _entry(hass, HOST)
    await _setup(hass, entry)
    await _poll(hass, entry, reve.FIELDS_MISSING_READS)
    registry = ir.async_get(hass)
    issue_id = issues.reve_fields_issue_id(entry)
    assert registry.async_get_issue(DOMAIN, issue_id).translation_placeholders["fields"] == "RSSI"
    ir.async_ignore_issue(hass, DOMAIN, issue_id, True)
    return entry, registry, issue_id


@pytest.mark.parametrize("main_answers", [True, False])
async def test_an_ignored_reve_fields_notice_stays_ignored_across_a_reload(hass, aioclient_mock, ignored_rssi, main_answers):
    entry, registry, issue_id = ignored_rssi
    attempts = 0
    if main_answers:
        aioclient_mock.clear_requests()
        aioclient_mock.post(f"http://{HOST}/main", json=REVE_MAIN)
        # Built here, not taken from request(): HA 2025.1's mocker returns None.
        response = AiohttpClientMockResponse(
            "post", URL(f"http://{HOST}/graphql"), json=_graphql_missing("RSSI")
        )

        async def timeout_once(method, url, data):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise asyncio.TimeoutError()
            return response

        aioclient_mock.post(f"http://{HOST}/graphql", side_effect=timeout_once)
    else:
        _replies(aioclient_mock)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    updater = entry.runtime_data.updater
    assert updater.available == main_answers
    assert updater.last_update_success == main_answers
    assert updater.reve_missing_fields == ()
    after_reload = registry.async_get_issue(DOMAIN, issue_id)

    if not main_answers:
        _replies(aioclient_mock, main=REVE_MAIN, graphql=_graphql_missing("RSSI"))
    await _poll(hass, entry, reve.FIELDS_MISSING_READS)
    if main_answers:
        assert attempts > 1
    resumed = registry.async_get_issue(DOMAIN, issue_id)
    assert resumed.translation_placeholders["fields"] == "RSSI"
    assert resumed.dismissed_version is not None, f"issue after reload: {after_reload!r}"


async def test_a_returned_field_ends_the_ignore_so_a_new_missing_field_shows(hass, aioclient_mock, ignored_rssi):
    entry, registry, issue_id = ignored_rssi
    _replies(aioclient_mock, main=REVE_MAIN, graphql=_graphql_missing("measurements.powerMeasurement"))
    await _poll(hass, entry)
    updater = entry.runtime_data.updater
    assert updater.reve_missing_fields == ()
    after_recovery = registry.async_get_issue(DOMAIN, issue_id)
    await _poll(hass, entry, reve.FIELDS_MISSING_READS - 1)
    new_issue = registry.async_get_issue(DOMAIN, issue_id)
    assert new_issue.translation_placeholders["fields"] == "measurements.powerMeasurement"
    assert new_issue.dismissed_version is None, f"issue after RSSI returned: {after_recovery!r}"


async def test_a_classic_charger_after_a_reload_clears_an_old_reve_notice(hass, aioclient_mock, ignored_rssi):
    entry, registry, issue_id = ignored_rssi
    _replies(aioclient_mock, main=REAL_MAIN)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.updater.firmware_family == "classic"
    assert registry.async_get_issue(DOMAIN, issue_id) is None


@pytest.fixture
async def clock(hass, aioclient_mock, monkeypatch):
    wall = 1_790_000_000
    monkeypatch.setattr(issues, "get_local_wall_clock_seconds", lambda: wall)
    monkeypatch.setattr(issues, "get_local_utc_offset_seconds", lambda: 0)
    entry = _entry(hass, HOST_A)
    _mock_charger(aioclient_mock, HOST_A, json={**REAL_MAIN, "systemTime": wall + 3600, "timeZone": 1})
    await _setup(hass, entry)
    scenario = Scenario(hass, aioclient_mock, monkeypatch, HOST_A, entry)
    for _ in range(CLOCK_DRIFT_TRIGGER_POLLS):
        await scenario.poll(systemTime=wall + 3600, timeZone=1)
    registry = ir.async_get(hass)
    issue_id = issues.clock_drift_issue_id(entry)
    assert registry.async_get_issue(DOMAIN, issue_id).translation_key == "clock_drift_timezone"
    ir.async_ignore_issue(hass, DOMAIN, issue_id, True)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get_issue(DOMAIN, issue_id).dismissed_version is not None
    return wall, entry, scenario, registry, issue_id


async def test_a_clock_notice_kept_across_a_reload_follows_a_changed_drift(hass, clock):
    wall, entry, scenario, registry, issue_id = clock
    for _ in range(CLOCK_DRIFT_TRIGGER_POLLS + 1):
        await scenario.poll(systemTime=wall + 1200, timeZone=0)
    assert registry.async_get_issue(DOMAIN, issue_id).dismissed_version is not None
    ir.async_ignore_issue(hass, DOMAIN, issue_id, False)
    unignored = registry.async_get_issue(DOMAIN, issue_id)
    assert unignored.translation_key == "clock_drift"


@pytest.mark.parametrize("restore_registry", [False, True])
async def test_a_recovery_ends_the_clock_dismissal_also_after_a_restart(hass, clock, hass_storage, restore_registry):
    wall, entry, scenario, registry, issue_id = clock
    if restore_registry:
        registry_storage = {
            "key": ir.STORAGE_KEY,
            "version": ir.STORAGE_VERSION_MAJOR,
            "minor_version": ir.STORAGE_VERSION_MINOR,
            "data": registry._data_to_save(),
        }
        assert await hass.config_entries.async_unload(entry.entry_id)
        hass_storage[ir.STORAGE_KEY] = registry_storage
        await registry.async_load()
        assert registry.async_get_issue(DOMAIN, issue_id).active is False
        await _setup(hass, entry)

    for _ in range(CLOCK_DRIFT_CLEAR_POLLS):
        await scenario.poll(systemTime=wall, timeZone=0)
    still_present = registry.async_get_issue(DOMAIN, issue_id)
    for _ in range(CLOCK_DRIFT_TRIGGER_POLLS):
        await scenario.poll(systemTime=wall + 1200, timeZone=0)
    recurrence = registry.async_get_issue(DOMAIN, issue_id)
    assert recurrence is not None and recurrence.active
    assert recurrence.dismissed_version is None, f"after recovery, issue was {still_present!r}"
