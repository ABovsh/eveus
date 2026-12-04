"""The bundled dashboard card: served and registered by the integration."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import custom_components.eveus as eveus

CARD = Path(__file__).resolve().parents[1] / "custom_components/eveus/frontend/eveus-card.js"


class FakeResources:
    """Storage-mode Lovelace resources, as HACS cards are registered."""

    def __init__(self, items=()):
        self.items = [dict(item) for item in items]
        self.loaded = False

    async def async_get_info(self):
        self.loaded = True
        return {"resources": len(self.items)}

    def async_items(self):
        return list(self.items)

    async def async_create_item(self, data):
        self.items.append({"id": f"r{len(self.items)}", **data})

    async def async_update_item(self, item_id, data):
        for item in self.items:
            if item["id"] == item_id:
                item.update(data)

    async def async_delete_item(self, item_id):
        self.items = [item for item in self.items if item["id"] != item_id]


def _hass(resources, mode="storage", frontend=True):
    async def _executor(func, *args):
        return func(*args)

    return SimpleNamespace(
        config=SimpleNamespace(components={"frontend", "lovelace"} if frontend else set()),
        http=SimpleNamespace(async_register_static_paths=AsyncMock()),
        data={"lovelace": SimpleNamespace(resources=resources, resource_mode=mode)},
        async_add_executor_job=_executor,
        is_running=True,
        bus=MagicMock(),
    )


async def test_card_is_served_and_registered_as_a_lovelace_resource():
    """Loaded after the frontend is ready, like any HACS card."""
    resources = FakeResources([{"id": "x", "res_type": "module", "url": "/hacsfiles/other.js"}])
    hass = _hass(resources)
    with patch.object(eveus, "add_extra_js_url") as add_js:
        await eveus._async_register_card(hass)
    [[paths], _] = hass.http.async_register_static_paths.call_args
    assert paths[0].url_path == eveus.CARD_URL == "/eveus/eveus-card.js"
    assert Path(paths[0].path) == CARD
    ours = [i for i in resources.items if i["url"].startswith(eveus.CARD_URL)]
    assert len(ours) == 1
    assert ours[0]["res_type"] == "module"
    assert len(ours[0]["url"].split("?v=")[1]) == 8, "cache-busting content hash"
    assert resources.loaded
    add_js.assert_not_called()


async def test_resource_url_is_updated_not_duplicated():
    resources = FakeResources([{"id": "old", "res_type": "module", "url": f"{eveus.CARD_URL}?v=deadbeef"}])
    hass = _hass(resources)
    await eveus._async_register_card(hass)
    await eveus._async_register_card(hass)
    ours = [i for i in resources.items if i["url"].startswith(eveus.CARD_URL)]
    assert len(ours) == 1
    assert ours[0]["id"] == "old"
    assert not ours[0]["url"].endswith("deadbeef")


async def test_unchanged_resource_is_not_rewritten():
    resources = FakeResources()
    hass = _hass(resources)
    await eveus._async_register_card(hass)
    resources.async_update_item = AsyncMock()
    await eveus._async_register_card(hass)
    resources.async_update_item.assert_not_called()


async def test_yaml_mode_dashboards_fall_back_to_an_extra_module():
    hass = _hass(MagicMock(spec=["async_items"]), mode="yaml")
    with patch.object(eveus, "add_extra_js_url") as add_js:
        await eveus._async_register_card(hass)
    assert add_js.call_args[0][0] is hass
    assert add_js.call_args[0][1].startswith(f"{eveus.CARD_URL}?v=")


async def test_card_registration_is_skipped_without_the_frontend():
    for hass in (_hass(FakeResources(), frontend=False), SimpleNamespace(http=None, config=SimpleNamespace(components={"frontend"}))):
        with patch.object(eveus, "add_extra_js_url") as add_js:
            await eveus._async_register_card(hass)
        add_js.assert_not_called()


async def test_setup_registers_the_card_now_or_after_start():
    running = _hass(FakeResources())
    with patch.object(eveus, "_async_register_card", AsyncMock()) as register:
        assert await eveus.async_setup(running, {}) is True
    register.assert_awaited_once_with(running)

    starting = _hass(FakeResources())
    starting.is_running = False
    with patch.object(eveus, "_async_register_card", AsyncMock()) as register:
        assert await eveus.async_setup(starting, {}) is True
        register.assert_not_called()
        event, callback = starting.bus.async_listen_once.call_args[0]
        assert event == eveus.EVENT_HOMEASSISTANT_STARTED
        await callback(None)
    register.assert_awaited_once_with(starting)


async def test_a_failed_registration_does_not_fail_setup(caplog):
    hass = _hass(FakeResources())
    hass.http.async_register_static_paths = AsyncMock(side_effect=RuntimeError("boom"))
    with patch.object(eveus, "_async_register_card", wraps=eveus._async_register_card):
        assert await eveus.async_setup(hass, {}) is True


def test_card_ships_in_the_package_with_picker_entry_and_editor():
    source = CARD.read_text(encoding="utf-8")
    assert "customElements.define('eveus-card', EveusCard)" in source
    assert "customElements.define('eveus-card-editor', EveusCardEditor)" in source
    assert "window.customCards" in source
    assert "getConfigElement" in source
    # Dashboards saved with the four-layout card keep opening.
    assert "const LEGACY_LAYOUTS = {" in source



def test_manifest_loads_after_frontend_and_lovelace():
    import json

    manifest = json.loads((CARD.parents[1] / "manifest.json").read_text())
    assert {"frontend", "http", "lovelace"} <= set(manifest.get("after_dependencies", []))


# --- entity lookup by unique_id -------------------------------------------------

def _reg_entry(unique_id, entity_id, device_id="dev1", platform="eveus", disabled_by=None):
    return SimpleNamespace(
        unique_id=unique_id, entity_id=entity_id, device_id=device_id, platform=platform, disabled_by=disabled_by
    )


def _ws_hass(entries, *, families=None, answered=True, stored=None):
    """``families``: what the charger last answered; ``answered``: whether the last poll succeeded;
    ``stored``: the firmware family kept in the config entry."""
    config_entries = [SimpleNamespace(entry_id=entry_id, data={}) for entry_id in entries]
    for entry in config_entries:
        if stored and entry.entry_id in stored:
            entry.data = {eveus.CONF_FIRMWARE_FAMILY: stored[entry.entry_id]}
        if families and entry.entry_id in families:
            entry.runtime_data = SimpleNamespace(
                updater=SimpleNamespace(firmware_family=families[entry.entry_id], last_update_success=answered)
            )
    return SimpleNamespace(
        config_entries=SimpleNamespace(async_entries=lambda domain: config_entries),
    )


def _run_ws(hass, registry_entries, **msg):
    connection = MagicMock()
    by_entry = registry_entries
    with patch.object(eveus.er, "async_get", return_value=object()), patch.object(
        eveus.er, "async_entries_for_config_entry", side_effect=lambda _reg, entry_id: by_entry.get(entry_id, [])
    ):
        eveus._ws_card_entities(hass, connection, {"id": 7, "type": "eveus/card_entities", **msg})
    return connection


def test_card_entities_are_keyed_by_unique_id_not_entity_id():
    """A renamed entity_id still lands on the right tile."""
    registry = {"e1": [
        _reg_entry("eveus_state", "sensor.garage_state"),
        _reg_entry("eveus_soc_percent", "sensor.my_car_battery"),
        _reg_entry("eveus_charging_current", "number.amps"),
        _reg_entry("other_state", "sensor.not_ours", platform="other"),
    ]}
    connection = _run_ws(_ws_hass(["e1"]), registry)
    connection.send_error.assert_not_called()
    msg_id, result = connection.send_result.call_args[0]
    assert msg_id == 7
    assert result == {
        "device_id": "dev1",
        "entities": {
            "state": "sensor.garage_state",
            "soc_percent": "sensor.my_car_battery",
            "charging_current": "number.amps",
        },
    }


def test_second_charger_is_selected_by_device_id_and_its_suffix_is_stripped():
    registry = {
        "e1": [_reg_entry("eveus_state", "sensor.first_state", device_id="dev1")],
        "e2": [
            _reg_entry("eveus2_state", "sensor.second_state", device_id="dev2"),
            _reg_entry("eveus2_one_charge", "switch.second_one", device_id="dev2"),
        ],
    }
    connection = _run_ws(_ws_hass(["e1", "e2"]), registry, device_id="dev2")
    _, result = connection.send_result.call_args[0]
    assert result == {"device_id": "dev2", "entities": {"state": "sensor.second_state", "one_charge": "switch.second_one"}}


def test_without_device_id_the_first_charger_is_used():
    registry = {
        "e1": [_reg_entry("eveus_state", "sensor.first_state", device_id="dev1")],
        "e2": [_reg_entry("eveus2_state", "sensor.second_state", device_id="dev2")],
    }
    hass = _ws_hass(["e1", "e2"], families={"e1": eveus.FAMILY_CLASSIC, "e2": eveus.FAMILY_REVE})
    _, result = _run_ws(hass, registry).send_result.call_args[0]
    assert result["device_id"] == "dev1"
    assert result["reve"] is False


def test_unknown_device_is_reported_as_not_found():
    registry = {"e1": [_reg_entry("eveus_state", "sensor.first_state")]}
    connection = _run_ws(_ws_hass(["e1"]), registry, device_id="nope")
    connection.send_result.assert_not_called()
    assert connection.send_error.call_args[0][:2] == (7, "not_found")


# --- card resource removal on last-entry teardown -------------------------


def _teardown_hass(resources, remaining_entries=()):
    return SimpleNamespace(
        data={"lovelace": SimpleNamespace(resources=resources, resource_mode="storage")},
        config_entries=SimpleNamespace(async_entries=lambda domain: list(remaining_entries)),
    )


async def test_card_resource_is_removed_when_last_entry_goes():
    resources = FakeResources([{"id": "x", "res_type": "module", "url": f"{eveus.CARD_URL}?v=abc"}])
    await eveus._async_unregister_card(_teardown_hass(resources), "e1")
    assert resources.items == []


async def test_card_resource_is_kept_while_other_entries_remain():
    resources = FakeResources([{"id": "x", "res_type": "module", "url": f"{eveus.CARD_URL}?v=abc"}])
    other_entry = SimpleNamespace(entry_id="e2")
    await eveus._async_unregister_card(
        _teardown_hass(resources, remaining_entries=[other_entry]), "e1"
    )
    assert len(resources.items) == 1


async def test_card_resource_is_removed_even_when_the_removed_entry_still_lists_itself():
    """HA 2025.1's ConfigEntries._async_remove calls entry.async_remove()
    (which reaches this function) before deleting the entry from
    self._entries, so async_entries(DOMAIN) still contains the entry being
    removed. Only *other* entries should block removal."""
    resources = FakeResources([{"id": "x", "res_type": "module", "url": f"{eveus.CARD_URL}?v=abc"}])
    self_entry = SimpleNamespace(entry_id="e1")
    await eveus._async_unregister_card(
        _teardown_hass(resources, remaining_entries=[self_entry]), "e1"
    )
    assert resources.items == []


async def test_card_resource_removal_never_raises_without_a_lovelace_resource_collection():
    hass = SimpleNamespace(
        data={},
        config_entries=SimpleNamespace(async_entries=lambda domain: []),
    )
    await eveus._async_unregister_card(hass, "e1")  # must not raise


async def test_card_resource_removal_swallows_errors():
    hass = object()  # missing every attribute the function touches
    await eveus._async_unregister_card(hass, "e1")  # must not raise


async def test_setup_registers_the_card_websocket_command_once():
    hass = _hass(FakeResources())
    with patch.object(eveus, "_async_register_card", AsyncMock()), patch.object(
        eveus.websocket_api, "async_register_command"
    ) as register:
        assert await eveus.async_setup(hass, {}) is True
    assert [call.args for call in register.call_args_list] == [
        (hass, eveus._ws_card_entities),
        (hass, eveus._ws_reve_schedules),
        (hass, eveus._ws_reve_schedule_weekdays),
    ]


def test_card_looks_entities_up_through_the_websocket_command():
    source = CARD.read_text(encoding="utf-8")
    assert "type: 'eveus/card_entities'" in source
    assert "_substate$" not in source, "no entity_id pattern matching"


def test_card_behaviour_suite_passes_in_node():
    """The card's behaviour lives in tests/card/: rendering, taps, confirmations, the
    editor, both languages and the saved-layout mapping, executed against the real file."""
    node = shutil.which("node")
    if node is None:  # pragma: no cover - CI runners all ship node
        pytest.skip("node is required to exercise the card's own behaviour")
    suite = Path(__file__).resolve().parent / "card" / "eveus-card.test.cjs"
    result = subprocess.run([node, "--test", "--test-reporter=tap", str(suite)], capture_output=True, text=True, timeout=120, check=False)
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-2000:]
    assert "# fail 0" in result.stdout


def test_card_entities_hide_entities_the_user_cannot_read():
    """Audit 2026-11-12 #08: no enumeration of unreadable chargers/entities."""
    from homeassistant.auth.permissions.const import POLICY_READ

    registry = {
        "e1": [_reg_entry("eveus_state", "sensor.hidden_state", device_id="dev1")],
        "e2": [
            _reg_entry("eveus2_state", "sensor.second_state", device_id="dev2"),
            _reg_entry("eveus2_reve_api", "binary_sensor.second_reve_api", device_id="dev2"),
        ],
    }
    connection = MagicMock()
    connection.user.permissions.access_all_entities.side_effect = lambda policy: False
    connection.user.permissions.check_entity.side_effect = (
        lambda entity_id, policy: policy == POLICY_READ and entity_id == "sensor.second_state"
    )
    hass = _ws_hass(["e1", "e2"], families={"e1": eveus.FAMILY_CLASSIC, "e2": eveus.FAMILY_REVE})
    with patch.object(eveus.er, "async_get", return_value=object()), patch.object(
        eveus.er, "async_entries_for_config_entry", side_effect=lambda _reg, entry_id: registry.get(entry_id, [])
    ):
        eveus._ws_card_entities(hass, connection, {"id": 7, "type": "eveus/card_entities"})
    connection.send_result.assert_called_once()
    result = connection.send_result.call_args[0][1]
    assert result["device_id"] == "dev2"
    assert set(result["entities"].values()) == {"sensor.second_state"}
    assert result["reve"] is True


# --- F093: the resource comes back when a charger is added again without a restart ---


async def test_the_card_is_served_once_but_its_resource_is_restored_on_a_later_registration():
    resources = FakeResources()
    hass = _hass(resources)
    await eveus._async_register_card(hass)
    for item in list(resources.items):  # the last charger was removed: the resource went with it
        await resources.async_delete_item(item["id"])
    await eveus._async_register_card(hass)
    assert hass.http.async_register_static_paths.await_count == 1, "a second route would be refused"
    assert [i["url"].split("?")[0] for i in resources.items] == [eveus.CARD_URL]


# --- F088 / F101: what the card is told about the charger's firmware and its entities ---


def test_a_charger_that_has_not_answered_is_reported_as_the_firmware_the_entry_remembers():
    """After a Home Assistant restart with the station switched off the live family is unknown."""
    registry = {"e1": [_reg_entry("eveus_state", "sensor.state")]}
    hass = _ws_hass(["e1"], families={"e1": eveus.FAMILY_CLASSIC}, answered=False, stored={"e1": eveus.FAMILY_REVE})
    _, result = _run_ws(hass, registry).send_result.call_args[0]
    assert result["reve"] is True


def test_an_answering_charger_is_reported_as_what_it_says_it_is():
    registry = {"e1": [_reg_entry("eveus_state", "sensor.state")]}
    hass = _ws_hass(["e1"], families={"e1": eveus.FAMILY_CLASSIC}, answered=True, stored={"e1": eveus.FAMILY_REVE})
    assert _run_ws(hass, registry).send_result.call_args[0][1]["reve"] is False
    hass = _ws_hass(["e1"], families={"e1": eveus.FAMILY_REVE}, answered=False)
    assert _run_ws(hass, registry).send_result.call_args[0][1]["reve"] is True


def test_disabled_entities_are_not_offered_to_the_card():
    registry = {"e1": [
        _reg_entry("eveus_state", "sensor.state"),
        _reg_entry("eveus_soc_percent", "sensor.soc", disabled_by="user"),
        _reg_entry("eveus_current", "sensor.current", disabled_by=None),
    ]}
    _, result = _run_ws(_ws_hass(["e1"]), registry).send_result.call_args[0]
    assert result["entities"] == {"state": "sensor.state", "current": "sensor.current"}


def test_the_ukrainian_card_names_entities_by_their_ukrainian_names():
    """A Ukrainian text in the card calls an entity what Home Assistant calls it in
    Ukrainian: "Цільовий SOC", not "Target SOC" (rc 2026-12-04). English names
    that only key a translation map (``'Schedule 1 Limit': ...``) are not texts."""
    import json
    import re

    translations = CARD.parent.parent / "translations"
    english = json.loads((translations / "en.json").read_text(encoding="utf-8"))["entity"]
    ukrainian = json.loads((translations / "uk.json").read_text(encoding="utf-8"))["entity"]
    names = {
        entry["name"]
        for platform, entities in english.items()
        for key, entry in entities.items()
        if entry.get("name")
        and len(entry["name"].split()) > 1
        and ukrainian.get(platform, {}).get(key, {}).get("name") not in (None, entry["name"])
    }
    source = CARD.read_text(encoding="utf-8")
    start = source.index("\n  uk: {", source.index("const I18N"))
    block = source[start:source.index("\n};", start)]
    texts = re.sub(r"'[^']*'\s*:", "", block)
    assert names, "no entity names to check"
    assert sorted(name for name in names if name in texts) == []
