"""Mutation-kill tests for the setup wiring, entry migration and the days WebSocket command."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.const import CONF_HOST
from test_reve_schedule_weekdays import _fake_updater, _weekdays
from test_setup_entry import _ConfigEntries, _data, _Entry, _SafetyManager, _Updater

import custom_components.eveus as eveus
from custom_components.eveus.const import (
    CONF_FIRMWARE_FAMILY,
    CONF_PHASES,
    CONF_SCHEME,
    CONF_SOC_MODE,
    DOMAIN,
    SOC_MODE_ADVANCED,
    SOC_MODE_BASIC,
)
from custom_components.eveus.reve import FAMILY_CLASSIC, FAMILY_REVE

# ---------------------------------------------------------------------------
# _finish_setup: what each helper is handed
# ---------------------------------------------------------------------------

_HELPERS = (
    "update_ocpp_issue",
    "update_reve_fields_issue",
    "update_battery_low_issue",
    "update_clock_drift_issue",
    "update_time_zone_follow",
)


def _finish(
    monkeypatch: pytest.MonkeyPatch,
    *,
    data: dict[str, Any] | None = None,
    running: bool | None = True,
    phases: int = 1,
    phases_were_invalid: bool = False,
    device_number: int = 2,
    issues: dict[str, Any] | None = None,
):
    from custom_components.eveus import safety

    monkeypatch.setattr(
        eveus.ir,
        "async_get",
        # Only this hass and this integration's domain own the notices.
        lambda seen: SimpleNamespace(
            async_get_issue=lambda domain, issue_id: (issues or {}).get(issue_id)
            if seen is hass and domain == eveus.DOMAIN
            else None
        ),
    )

    calls: dict[str, list[tuple[Any, ...]]] = {name: [] for name in _HELPERS}
    for name in _HELPERS:
        monkeypatch.setattr(
            eveus, name, lambda *args, _name=name: calls[_name].append(args)
        )
    pruned: list[tuple[Any, ...]] = []
    monkeypatch.setattr(eveus, "_prune_unused_entities", lambda *a: pruned.append(a))
    registered: list[Any] = []

    async def register(hass: Any) -> None:
        registered.append(hass)

    monkeypatch.setattr(eveus, "_async_register_card_safely", register)
    _SafetyManager.instances.clear()
    monkeypatch.setattr(safety, "EveusSafetyManager", _SafetyManager)

    hass = SimpleNamespace(config_entries=_ConfigEntries())
    if running is not None:
        hass.is_running = running
    entry = _Entry(_data(**(data or {})))
    updater = _Updater(host="charger.local")
    loaded: list[str] = []

    async def shutdown() -> None:
        return None

    async def load() -> None:
        loaded.append("load")

    soc_limit = SimpleNamespace(
        async_shutdown=shutdown, async_load=load, process=lambda: loaded.append("process")
    )
    ok = asyncio.run(
        eveus._finish_setup(hass, entry, updater, soc_limit, device_number, phases, phases_were_invalid)
    )
    assert ok is True
    return SimpleNamespace(
        hass=hass,
        entry=entry,
        updater=updater,
        soc_limit=soc_limit,
        calls=calls,
        pruned=pruned,
        registered=registered,
        loaded=loaded,
    )


def test_each_poll_follower_is_handed_this_hass_entry_and_updater(monkeypatch) -> None:
    run = _finish(monkeypatch)
    for name in _HELPERS:
        assert run.calls[name], name
        for args in run.calls[name]:
            assert args[:3] == (run.hass, run.entry, run.updater), name
    # ... and the trackers that carry state between polls are handed over too.
    assert run.calls["update_battery_low_issue"][0][3] is not None
    assert run.calls["update_clock_drift_issue"][0][3] is not None
    assert run.calls["update_time_zone_follow"][0][3] is not None


@pytest.mark.parametrize("active", [True, False])
def test_the_trackers_resume_from_a_notice_already_in_the_registry(
    monkeypatch, active
) -> None:
    """Kept (active) across a reload, or restored (inactive) after a restart:
    each tracker is handed the notice it owns."""
    entry = _Entry(_data())
    issues = {
        eveus.battery_low_issue_id(entry): SimpleNamespace(
            active=active, translation_key="battery_low", translation_placeholders=None
        ),
        eveus.clock_drift_issue_id(entry): SimpleNamespace(
            active=active,
            translation_key="clock_drift_timezone",
            translation_placeholders={"hours": "2"},
        ),
    }
    run = _finish(monkeypatch, issues=issues)
    battery = run.calls["update_battery_low_issue"][0][3]
    clock = run.calls["update_clock_drift_issue"][0][3]
    assert (battery._active, battery._restored) == (active, not active)
    assert (clock._active, clock._restored) == (active, not active)
    assert clock.published == (("timezone", 2) if active else None)
    fresh = _finish(monkeypatch).calls["update_battery_low_issue"][0][3]
    assert (fresh._active, fresh._restored) == (False, False)


def test_the_poll_followers_run_again_after_every_poll(monkeypatch) -> None:
    run = _finish(monkeypatch)
    before = {name: len(run.calls[name]) for name in _HELPERS}
    for listener in list(run.updater.listeners):
        listener()
    for name in _HELPERS:
        assert len(run.calls[name]) > before[name], name


def test_the_safety_manager_belongs_to_this_hass_and_follows_the_polls(monkeypatch) -> None:
    run = _finish(monkeypatch)
    [manager] = _SafetyManager.instances
    assert (manager.hass, manager.entry, manager.updater) == (run.hass, run.entry, run.updater)
    assert manager.load_calls == 1
    assert manager.process_calls == 1
    assert manager.process in run.updater.listeners


def test_unloading_the_entry_shuts_the_soc_limit_down(monkeypatch) -> None:
    run = _finish(monkeypatch)
    assert run.soc_limit.async_shutdown in run.entry.unloads
    assert run.loaded.count("load") == 1
    assert run.soc_limit.process in run.updater.listeners


def test_the_platforms_are_forwarded_for_this_entry(monkeypatch) -> None:
    run = _finish(monkeypatch)
    assert run.hass.config_entries.forwarded == [(run.entry, eveus.PLATFORMS)]


@pytest.mark.parametrize(
    ("data", "family"),
    [
        ({}, FAMILY_CLASSIC),
        ({CONF_FIRMWARE_FAMILY: FAMILY_REVE}, FAMILY_REVE),
    ],
)
def test_unused_entities_are_pruned_for_this_charger(monkeypatch, data, family) -> None:
    run = _finish(
        monkeypatch,
        data={CONF_SOC_MODE: SOC_MODE_BASIC, **data},
        phases=3,
        device_number=2,
    )
    assert run.pruned == [(run.hass, 2, SOC_MODE_BASIC, 3, family)]


def test_a_valid_single_phase_count_is_not_widened_when_pruning(monkeypatch) -> None:
    run = _finish(monkeypatch, phases=1, phases_were_invalid=False)
    assert run.pruned[0][3] == 1


def test_an_invalid_phase_count_does_not_prune_the_three_phase_rows(monkeypatch) -> None:
    run = _finish(monkeypatch, phases=1, phases_were_invalid=True)
    assert run.pruned[0][3] == 3


def test_the_card_resource_is_restored_only_in_a_running_hass(monkeypatch) -> None:
    running = _finish(monkeypatch, running=True)
    assert running.registered == [running.hass]
    stopped = _finish(monkeypatch, running=False)
    assert stopped.registered == []
    unknown = _finish(monkeypatch, running=None)
    assert unknown.registered == []


# ---------------------------------------------------------------------------
# The days WebSocket command
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "form",
    [
        {"weekdays": [1], "weekday": 1, "on": True},
        {"weekday": 1},
        {"on": True},
    ],
)
def test_a_malformed_days_request_is_named_exactly(form) -> None:
    connection = _weekdays(_fake_updater(), **form)
    connection.send_error.assert_called_once_with(
        9, "invalid_format", "Send either weekdays, or weekday with on"
    )


# ---------------------------------------------------------------------------
# async_migrate_entry
# ---------------------------------------------------------------------------


class _Registry:
    def __init__(self, hass: Any, present: set[str]) -> None:
        self.hass = hass
        self.present = present

    def async_get(self, entity_id: str) -> object | None:
        return object() if entity_id in self.present else None


class _Entries:
    """``hass.config_entries``: other entries answer only for this domain."""

    def __init__(self, others: list[Any] | None = None) -> None:
        self.others = others or []
        self.calls: list[dict[str, Any]] = []

    def async_entries(self, domain: str | None = None) -> list[Any]:
        return self.others if domain == DOMAIN else []

    def async_update_entry(self, entry: Any, **kwargs: Any) -> None:
        self.calls.append(kwargs)


@pytest.fixture
def identifier_moves(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    moves: list[tuple[Any, ...]] = []
    monkeypatch.setattr(
        "custom_components.eveus.config_flow.migrate_device_identifiers",
        lambda *args: moves.append(args),
    )
    monkeypatch.setattr(eveus.er, "async_get", lambda hass: _Registry(hass, set()))
    return moves


def _other(entry_id: str, unique_id: str) -> Any:
    return SimpleNamespace(entry_id=entry_id, unique_id=unique_id)


def test_a_stored_scheme_survives_the_host_canonicalisation(identifier_moves) -> None:
    entries = _Entries()
    hass = SimpleNamespace(config_entries=entries)
    entry = SimpleNamespace(
        data={CONF_HOST: "Charger.Local", CONF_SCHEME: "https"},
        unique_id="Charger.Local",
        entry_id="e1",
        title="Eveus",
        version=1,
    )
    assert asyncio.run(eveus.async_migrate_entry(hass, entry)) is True
    [update] = entries.calls
    assert update["data"][CONF_HOST] == "charger.local"
    assert update["data"][CONF_SCHEME] == "https"


def test_the_device_identifiers_follow_the_canonical_host(identifier_moves) -> None:
    entries = _Entries()
    hass = SimpleNamespace(config_entries=entries)
    entry = SimpleNamespace(
        data={CONF_HOST: "Charger.Local", CONF_SCHEME: "http"},
        unique_id="Charger.Local",
        entry_id="e1",
        title="Eveus",
        version=1,
    )
    asyncio.run(eveus.async_migrate_entry(hass, entry))
    assert identifier_moves == [(hass, entry, "Charger.Local", "charger.local")]
    assert entries.calls[0]["unique_id"] == "charger.local"


def test_another_entry_with_the_canonical_id_blocks_the_unique_id_rewrite(identifier_moves) -> None:
    entries = _Entries([_other("e2", "charger.local")])
    hass = SimpleNamespace(config_entries=entries)
    entry = SimpleNamespace(
        data={CONF_HOST: "Charger.Local", CONF_SCHEME: "http"},
        unique_id="Charger.Local",
        entry_id="e1",
        title="Eveus",
        version=1,
    )
    asyncio.run(eveus.async_migrate_entry(hass, entry))
    assert "unique_id" not in entries.calls[0]
    assert identifier_moves == []


def test_an_entry_without_a_unique_id_attribute_still_migrates(identifier_moves) -> None:
    entries = _Entries()
    hass = SimpleNamespace(config_entries=entries)
    entry = SimpleNamespace(data={CONF_HOST: "charger.local"}, entry_id="e1", title="Eveus", version=1)
    assert asyncio.run(eveus.async_migrate_entry(hass, entry)) is True
    assert entries.calls[0]["unique_id"] == "charger.local"


def test_a_host_changing_entry_without_a_unique_id_attribute_migrates(identifier_moves) -> None:
    entries = _Entries()
    hass = SimpleNamespace(config_entries=entries)
    entry = SimpleNamespace(data={CONF_HOST: "Charger.Local"}, entry_id="e1", title="Eveus", version=1)
    assert asyncio.run(eveus.async_migrate_entry(hass, entry)) is True
    assert entries.calls[0]["data"][CONF_HOST] == "charger.local"
    assert entries.calls[0]["unique_id"] == "charger.local"


def _idless_entry() -> Any:
    return SimpleNamespace(
        data={CONF_HOST: "charger.local", CONF_SCHEME: "http", CONF_PHASES: 1, CONF_SOC_MODE: SOC_MODE_BASIC},
        unique_id=None,
        entry_id="e1",
        title="Eveus",
        version=4,
    )


def test_an_entry_without_a_unique_id_takes_its_host_when_nobody_else_has_it(identifier_moves) -> None:
    entries = _Entries([_other("e2", "another.local")])
    hass = SimpleNamespace(config_entries=entries)
    asyncio.run(eveus.async_migrate_entry(hass, _idless_entry()))
    assert entries.calls == [{"unique_id": "charger.local"}]


def test_an_entry_without_a_unique_id_leaves_a_taken_host_alone(identifier_moves) -> None:
    entries = _Entries([_other("e2", "charger.local")])
    hass = SimpleNamespace(config_entries=entries)
    asyncio.run(eveus.async_migrate_entry(hass, _idless_entry()))
    assert entries.calls == []


def test_the_legacy_helpers_are_looked_up_in_this_hass(monkeypatch, identifier_moves) -> None:
    entries = _Entries()
    states = {
        "input_number.ev_initial_soc": "30",
        "input_number.ev_target_soc": "85",
        "input_number.ev_battery_capacity": "60",
        "input_number.ev_soc_correction": "5",
    }
    hass = SimpleNamespace(
        config_entries=entries,
        states=SimpleNamespace(get=lambda entity_id: SimpleNamespace(state=states[entity_id])),
    )
    monkeypatch.setattr(
        eveus.er,
        "async_get",
        lambda arg: _Registry(arg, set(states) if arg is hass else set()),
    )
    entry = SimpleNamespace(
        data={CONF_HOST: "charger.local", CONF_SCHEME: "http", CONF_PHASES: 1},
        unique_id="charger.local",
        entry_id="e1",
        title="Eveus",
        version=4,
    )
    asyncio.run(eveus.async_migrate_entry(hass, entry))
    assert entries.calls[0]["data"][CONF_SOC_MODE] == SOC_MODE_ADVANCED


def test_without_legacy_helpers_the_entry_becomes_basic(identifier_moves) -> None:
    entries = _Entries()
    hass = SimpleNamespace(config_entries=entries)
    entry = MagicMock()
    entry.data = {CONF_HOST: "charger.local", CONF_SCHEME: "http", CONF_PHASES: 1}
    entry.unique_id = "charger.local"
    entry.entry_id = "e1"
    entry.title = "Eveus"
    entry.version = 4
    asyncio.run(eveus.async_migrate_entry(hass, entry))
    assert entries.calls[0]["data"][CONF_SOC_MODE] == SOC_MODE_BASIC
