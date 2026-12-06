"""Ignored Repairs notices across a reload and a restart.

An Ignore kept across a reload must survive the fresh debounce, the kept notice
must still follow the drift it describes, and a dismissal restored after a
restart must end when the problem does, so the next incident is shown.
"""

from copy import deepcopy

import pytest
from homeassistant.helpers import issue_registry as ir

from custom_components.eveus import issues, reve
from custom_components.eveus.const import CLOCK_DRIFT_TRIGGER_POLLS, CLOCK_DRIFT_CLEAR_POLLS, DOMAIN
from tests_ha.conftest import _entry, _mock_charger, _setup
from tests_ha.test_reve_smoke import HOST, REVE_GRAPHQL, REVE_MAIN
from tests_ha.test_scenarios import HOST_A, REAL_MAIN, Scenario

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


async def test_an_ignored_reve_fields_notice_stays_ignored_across_a_reload(hass, aioclient_mock):
    graphql = deepcopy(REVE_GRAPHQL)
    station = graphql["data"]["stationData"]
    station.pop("RSSI")
    aioclient_mock.post(f"http://{HOST}/main", json=REVE_MAIN)
    aioclient_mock.post(f"http://{HOST}/graphql", json=graphql)
    entry = _entry(hass, HOST)
    await _setup(hass, entry)
    registry = ir.async_get(hass)
    issue_id = issues.reve_fields_issue_id(entry)

    async def refresh():
        for _ in range(reve.FIELDS_MISSING_READS):
            await entry.runtime_data.updater.async_refresh()
            await hass.async_block_till_done()

    await refresh()
    original = registry.async_get_issue(DOMAIN, issue_id)
    assert original is not None and "RSSI" in original.translation_placeholders["fields"]
    ir.async_ignore_issue(hass, DOMAIN, issue_id, True)

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    at_setup = registry.async_get_issue(DOMAIN, issue_id)
    await refresh()
    reopened = registry.async_get_issue(DOMAIN, issue_id)
    assert reopened is not None and "RSSI" in reopened.translation_placeholders["fields"]
    assert reopened.dismissed_version is not None, f"at setup the issue was {at_setup!r}"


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
