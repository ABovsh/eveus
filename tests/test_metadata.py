"""Tests for release and metadata files."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.util import slugify
from PIL import Image

from conftest import TEST_HOST
from custom_components.eveus.common_base import BaseEveusEntity
from custom_components.eveus.safety import POLICIES


ROOT = Path(__file__).resolve().parents[1]


def test_manifest_domain_matches_integration_directory() -> None:
    manifest_path = ROOT / "custom_components" / "eveus" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())

    assert manifest["domain"] == manifest_path.parent.name
    assert manifest["integration_type"] == "device"


def test_manifest_readme_and_changelog_versions_match() -> None:
    """Manifest, README badge and CHANGELOG must agree.

    Home Assistant's manifest validator accepts final ``X.Y.Z`` versions and
    PEP 440-style prereleases such as ``X.Y.Zb1``. The README badge mirrors the
    manifest version exactly. Prereleases document changes under the matching
    final-version CHANGELOG heading.
    """
    import re

    manifest = json.loads(
        (ROOT / "custom_components" / "eveus" / "manifest.json").read_text()
    )
    readme = (ROOT / "README.md").read_text()
    changelog = (ROOT / "CHANGELOG.md").read_text()

    version = manifest["version"]
    final_match = re.fullmatch(r"(\d+\.\d+\.\d+)", version)
    prerelease_match = re.fullmatch(r"(\d+\.\d+\.\d+)(?:a|b|rc)\d+", version)
    assert final_match or prerelease_match, version

    # README badge mirrors the manifest version verbatim (shields escapes - as --).
    badge_version = version.replace("-", "--")
    assert f"version-{badge_version}-blue" in readme

    changelog_version = (
        prerelease_match.group(1) if prerelease_match is not None else version
    )
    assert f"## {changelog_version}" in changelog


def test_hacs_metadata_has_allowed_keys_only() -> None:
    hacs = json.loads((ROOT / "hacs.json").read_text())

    assert set(hacs) == {
        "name",
        "content_in_root",
        "render_readme",
        "homeassistant",
        "zip_release",
        "filename",
    }
    assert hacs["homeassistant"] == "2025.1.0"


def test_zip_release_asset_is_produced_by_the_release_workflow() -> None:
    """A release without the named asset is not installable through HACS."""
    hacs = json.loads((ROOT / "hacs.json").read_text())
    workflow = (ROOT / ".github" / "workflows" / "release-asset.yaml").read_text()

    assert hacs["zip_release"] is True
    assert hacs["filename"] == "eveus.zip"
    assert f"-o {hacs['filename']} HEAD:custom_components/eveus" in workflow
    assert f'gh release upload "$TAG" {hacs["filename"]}' in workflow


def test_translation_state_attributes_use_dictionary_shape() -> None:
    translations = json.loads(
        (ROOT / "custom_components" / "eveus" / "translations" / "en.json").read_text()
    )
    state_attributes = translations["entity"]["number"]["charging_current"][
        "state_attributes"
    ]

    assert state_attributes["min"] == {"name": "Minimum Current"}
    assert state_attributes["max"] == {"name": "Maximum Current"}


def test_repair_issue_translations_are_present() -> None:
    translations = json.loads(
        (ROOT / "custom_components" / "eveus" / "translations" / "en.json").read_text()
    )

    assert "invalid_config" in translations["issues"]
    assert "fix_flow" in translations["issues"]["invalid_config"]


def test_soc_dashboard_repair_issue_points_at_device_page() -> None:
    """Multi-charger setups have per-device SOC entity IDs, so the notice must
    direct users to their charger's device page instead of prescribing the
    first charger's fixed entity IDs."""
    translations = json.loads(
        (ROOT / "custom_components" / "eveus" / "translations" / "en.json").read_text()
    )
    strings = json.loads(
        (ROOT / "custom_components" / "eveus" / "strings.json").read_text()
    )

    description = translations["issues"]["soc_dashboard_update"]["description"]
    assert strings["issues"]["soc_dashboard_update"]["description"] == description
    assert "number.eveus_ev_charger_" not in description
    assert "device page" in description
    for entity_name in ("Initial SOC", "Target SOC", "Battery Capacity", "SOC Correction"):
        assert entity_name in description


def test_entity_key_matches_slugify_for_all_entity_names():
    names = ['Car Connected', 'OCPP Connected', 'Session Active',
             'Connection Quality', 'Active Rate Cost']
    for name in names:
        assert name.lower().replace(' ', '_') == slugify(name)


def _slug(name: str) -> str:
    return slugify(name)


def _expected_entity_translation_keys() -> dict[str, set[str]]:
    """Every entity the integration builds, grouped by platform → translation_key.

    Mirrors the `_attr_translation_key = ENTITY_NAME.lower().replace(" ", "_")`
    rule in common_base, so a new entity that forgets its translation block fails
    here (and in hassfest) before release.
    """
    import sys

    sys.path.insert(0, str(ROOT))
    from custom_components.eveus.sensor_definitions import create_sensor_specifications
    from custom_components.eveus.switch import SWITCH_DESCRIPTIONS
    from custom_components.eveus.time import TIME_DESCRIPTIONS

    expected: dict[str, set[str]] = {p: set() for p in (
        "sensor", "number", "switch", "time", "button", "select", "binary_sensor"
    )}
    for spec in create_sensor_specifications(phases=3):
        expected["sensor"].add(_slug(spec.name))
    for name in ("SOC Energy", "SOC Percent", "Time to Target SOC", "Charging Finish Time",
                 "Energy to Target SOC", "Cost to Target SOC"):
        expected["sensor"].add(_slug(name))
    from custom_components.eveus import session_history
    for sensor_cls in (
        session_history.LastSessionEnergySensor,
        session_history.LastSessionCostSensor,
        session_history.LastSessionDurationSensor,
    ):
        expected["sensor"].add(_slug(sensor_cls.ENTITY_NAME))
    for name in (
        "Charging Current",
        "Initial SOC",
        "Target SOC",
        "Battery Capacity",
        "SOC Correction",
        "Undervoltage threshold",
    ):
        expected["number"].add(_slug(name))
    from custom_components.eveus.number import (
        GLOBAL_LIMIT_NUMBERS,
        SCHEDULE_LIMIT_NUMBERS,
    )
    for desc in (*GLOBAL_LIMIT_NUMBERS, *SCHEDULE_LIMIT_NUMBERS):
        expected["number"].add(_slug(desc.name))
    for desc in SWITCH_DESCRIPTIONS:
        expected["switch"].add(slugify(desc.name))
    expected["switch"].add(_slug("Limit: SOC enabled"))
    expected["switch"].add(_slug("Follow HA Time Zone"))
    for desc in TIME_DESCRIPTIONS:
        expected["time"].add(_slug(desc.name))
    for name in ("Force Refresh", "Reset Counter A", "Reset Counter B", "Sync Time"):
        expected["button"].add(_slug(name))
    for name in ("Time Zone", "Minimum voltage", "Adaptive Mode"):
        expected["select"].add(_slug(name))
    for name in ("Car Connected", "Session Active", "OCPP Connected"):
        expected["binary_sensor"].add(_slug(name))
    # Added for REVE chargers only, once the first poll identifies one.
    from custom_components.eveus.binary_sensor import (
        EveusManualModeBinarySensor,
        EveusReveApiBinarySensor,
        EveusReveCloudBinarySensor,
    )
    expected["binary_sensor"].add(_slug(EveusReveApiBinarySensor.ENTITY_NAME))
    expected["binary_sensor"].add(_slug(EveusReveCloudBinarySensor.ENTITY_NAME))
    expected["binary_sensor"].add(_slug(EveusManualModeBinarySensor.ENTITY_NAME))
    from custom_components.eveus.reve_sensors import STATION_SENSOR_NAMES
    for name in STATION_SENSOR_NAMES:
        expected["sensor"].add(_slug(name))
    return expected


def test_every_entity_has_a_translation_name() -> None:
    """en.json must carry a name for every entity translation_key the code emits."""
    en = json.loads(
        (ROOT / "custom_components" / "eveus" / "translations" / "en.json").read_text()
    )
    entity = en["entity"]
    for platform, keys in _expected_entity_translation_keys().items():
        present = set(entity.get(platform, {}))
        missing = keys - present
        assert not missing, f"{platform}: missing translation names for {sorted(missing)}"
        extra = present - keys
        assert not extra, f"{platform}: stale translation names for {sorted(extra)}"
        for key in keys:
            assert entity[platform][key].get("name"), f"{platform}.{key} has no name"


def test_entity_translations_are_consistent_across_locales() -> None:
    """strings.json, en.json and uk.json expose the exact same entity key tree."""
    base = ROOT / "custom_components" / "eveus"
    strings = json.loads((base / "strings.json").read_text())["entity"]
    en = json.loads((base / "translations" / "en.json").read_text())["entity"]
    uk = json.loads((base / "translations" / "uk.json").read_text())["entity"]

    def name_paths(section: dict) -> set[str]:
        paths: set[str] = set()
        for platform, ents in section.items():
            for key, body in ents.items():
                paths.add(f"{platform}/{key}")
                for attr in body.get("state_attributes", {}):
                    paths.add(f"{platform}/{key}/{attr}")
        return paths

    assert name_paths(strings) == name_paths(en) == name_paths(uk)


def _flatten_translation_paths(section: dict, prefix: str = "") -> set[str]:
    paths: set[str] = set()
    for key, value in section.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            paths.update(_flatten_translation_paths(value, path))
        else:
            paths.add(path)
    return paths


def test_translation_trees_are_consistent_across_locales() -> None:
    """strings.json, en.json and uk.json expose the same translation keys."""
    base = ROOT / "custom_components" / "eveus"
    strings = json.loads((base / "strings.json").read_text())
    en = json.loads((base / "translations" / "en.json").read_text())
    uk = json.loads((base / "translations" / "uk.json").read_text())

    assert _flatten_translation_paths(strings) == _flatten_translation_paths(en)
    assert _flatten_translation_paths(en) == _flatten_translation_paths(uk)


def test_ocpp_warning_is_a_repair_issue_translation() -> None:
    """The OCPP warning is created through the issue registry, not options flow."""
    base = ROOT / "custom_components" / "eveus"
    for relative in (
        "strings.json",
        "translations/en.json",
        "translations/uk.json",
    ):
        translations = json.loads((base / relative).read_text())
        assert "ocpp_enabled" in translations["issues"]
        assert "ocpp_enabled" not in translations.get("options", {})


def test_battery_low_warning_is_a_repair_issue_translation() -> None:
    """The low RTC-battery warning is a repair issue with title + description."""
    base = ROOT / "custom_components" / "eveus"
    for relative in (
        "strings.json",
        "translations/en.json",
        "translations/uk.json",
    ):
        translations = json.loads((base / relative).read_text())
        issue = translations["issues"]["battery_low"]
        assert issue["title"]
        assert issue["description"]


def test_all_safety_repair_issue_translations_are_present() -> None:
    base = ROOT / "custom_components" / "eveus"
    expected = {f"safety_{policy.key}" for policy in POLICIES}
    loaded = {}
    for relative in ("strings.json", "translations/en.json", "translations/uk.json"):
        translations = json.loads((base / relative).read_text())
        loaded[relative] = translations
        for key in expected:
            issue = translations["issues"][key]
            assert issue["title"].startswith("Eveus:")
            assert len(issue["title"]) <= 90
            assert len(issue["description"]) <= 550

    assert all(
        "What to do:\n\n-"
        in loaded["translations/en.json"]["issues"][key]["description"]
        for key in expected
    )
    assert all(
        "Що зробити:\n\n-"
        in loaded["translations/uk.json"]["issues"][key]["description"]
        for key in expected
    )
    assert all(
        loaded["strings.json"]["issues"][key]
        == loaded["translations/en.json"]["issues"][key]
        for key in expected
    )


def test_ukrainian_translation_has_no_known_untranslated_ui_phrases() -> None:
    """Guard against the known English phrases left in uk.json."""
    uk_text = (
        ROOT / "custom_components" / "eveus" / "translations" / "uk.json"
    ).read_text()

    for phrase in (
        "Connect to OCPP",
        " or ",
        "Settings → Devices & Services",
        "Charger Model",
        "Username",
        "Password",
    ):
        assert phrase not in uk_text


def test_brand_images_are_complete_and_sized() -> None:
    brand_dir = ROOT / "custom_components" / "eveus" / "brand"
    expected_sizes = {
        "icon.png": (256, 256),
        "icon@2x.png": (512, 512),
    }

    for filename, expected_size in expected_sizes.items():
        path = brand_dir / filename
        assert path.exists(), filename
        with Image.open(path) as image:
            assert image.size == expected_size
            assert image.mode == "RGBA"


def test_macos_metadata_files_are_not_packaged() -> None:
    assert not list((ROOT / "custom_components" / "eveus").rglob(".DS_Store"))


def test_manifest_has_quality_scale() -> None:
    manifest = json.loads(
        (ROOT / "custom_components" / "eveus" / "manifest.json").read_text()
    )
    assert "quality_scale" in manifest, "manifest.json must declare quality_scale"


def test_manifest_has_loggers() -> None:
    manifest = json.loads(
        (ROOT / "custom_components" / "eveus" / "manifest.json").read_text()
    )
    assert "loggers" in manifest, "manifest.json must declare loggers"
    assert "custom_components.eveus" in manifest["loggers"]


def test_device_registry_finalized_once_for_shared_updater(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Firmware finalization writes the shared device registry row only once."""

    class Updater:
        host = TEST_HOST
        scheme = "http"
        available = True
        last_update_success = True
        _device_registry_finalized = False

        def __init__(self) -> None:
            self.data = {}

        def async_add_listener(self, *args: object, **kwargs: object):
            return lambda: None

    class PowerEntity(BaseEveusEntity):
        ENTITY_NAME = "Power"

    class VoltageEntity(BaseEveusEntity):
        ENTITY_NAME = "Voltage"

    updater = Updater()
    entities = [PowerEntity(updater), VoltageEntity(updater)]
    for entity in entities:
        entity.hass = object()
        entity.device_entry = SimpleNamespace(id="device-id")

    updates: list[tuple[str, dict[str, object]]] = []

    class Registry:
        def async_get_device(self, *, identifiers):
            assert identifiers == {("eveus", TEST_HOST)}
            return SimpleNamespace(id="device-id")

        def async_update_device(self, device_id, **kwargs):
            updates.append((device_id, kwargs))

    monkeypatch.setattr(
        "custom_components.eveus.common_base.dr.async_get",
        lambda hass: Registry(),
    )

    for entity in entities:
        entity._maybe_finalize_device_info()

    updater.data = {
        "verFWMain": "R3.05.2",
        "verFWWifi": "W1.0",
        "serialNum": "EV-12345",
    }
    for entity in entities:
        entity._maybe_finalize_device_info()

    assert len(updates) == 1


def test_unit_suite_disables_homeassistant_pytest_plugin(pytestconfig) -> None:
    """The fast unit path must not load the Home Assistant pytest plugin."""

    assert not pytestconfig.pluginmanager.hasplugin("homeassistant")


def test_ground_repair_copy_explains_independent_conditions_and_switch() -> None:
    base = ROOT / "custom_components" / "eveus"
    en = json.loads((base / "translations" / "en.json").read_text())
    uk = json.loads((base / "translations" / "uk.json").read_text())

    en_missing = en["issues"]["safety_ground_missing"]["description"]
    en_disabled = en["issues"]["safety_ground_control_disabled"]["description"]
    assert "independently" in en_missing
    assert "**Ground Protection** switch" in en_disabled
    assert "separate" in en_disabled

    uk_missing = uk["issues"]["safety_ground_missing"]["description"]
    uk_disabled = uk["issues"]["safety_ground_control_disabled"]["description"]
    assert "незалежно" in uk_missing
    assert "перемикач **Захист заземлення**" in uk_disabled
    assert "окреме" in uk_disabled


def test_thermal_repair_copy_explains_early_warning_before_stop() -> None:
    base = ROOT / "custom_components" / "eveus"
    documents = (
        json.loads((base / "strings.json").read_text()),
        json.loads((base / "translations" / "en.json").read_text()),
        json.loads((base / "translations" / "uk.json").read_text()),
    )

    for document in documents:
        for key in ("safety_box_overheat", "safety_plug_overheat"):
            description = document["issues"][key]["description"]
            assert "80 °C" in description
            assert "85 °C" in description


SHIPPED_DASHBOARDS = (
    "dashboard.yaml",
    "dashboard-uk.yaml",
    "dashboard-reve.yaml",
    "dashboard-reve-uk.yaml",
)


@pytest.mark.parametrize("name", SHIPPED_DASHBOARDS)
def test_shipped_dashboards_only_reference_real_sensors(name: str) -> None:
    """Users paste these files verbatim — a stale entity id renders as an
    error card in their dashboard, and nothing else in the repo would notice.
    Only sensor.* is checked here: those ids come straight from the spec keys,
    so the mapping is exact.
    """
    import re

    import yaml

    from custom_components.eveus.sensor_definitions import get_sensor_specifications

    text = (ROOT / "docs" / name).read_text()
    yaml.safe_load(text)  # the file must also stay parseable
    # (?<!binary_) matters: "binary_sensor.…_car_connected" contains the
    # sensor.* pattern as a substring and would be read as a missing sensor.
    referenced = set(re.findall(r"(?<!binary_)sensor\.eveus_ev_charger_([a-z0-9_]+)", text))

    # entity_id is built from the entity NAME (suggested_object_id=ENTITY_NAME),
    # not from spec.key — e.g. key "leak_current" ships as "…_leakage_current".
    known = {slugify(spec.name) for spec in get_sensor_specifications(phases=3)}
    # Entities not built from a SensorSpec (EV helpers, Last Session history).
    known |= {
        slugify(n)
        for n in (
            "SOC Energy", "SOC Percent", "Time to Target SOC", "Charging Finish Time",
            "Energy to Target SOC", "Cost to Target SOC",
            "Last Session Energy", "Last Session Cost", "Last Session Duration",
        )
    }
    assert referenced <= known, f"{name} references unknown sensors: {sorted(referenced - known)}"


@pytest.mark.parametrize("name", SHIPPED_DASHBOARDS)
def test_shipped_dashboards_paste_as_one_view(name: str) -> None:
    """Pasted whole into a view's "Edit in YAML", the file is that view: a
    `views:` wrapper there leaves an empty view, and a `path` an existing
    dashboard already uses cannot be saved."""
    import yaml

    view = yaml.safe_load((ROOT / "docs" / name).read_text())
    assert "views" not in view
    assert "path" not in view
    assert view["type"] == "sections"
    assert len(view["sections"]) >= 8


def _dashboard_cards(node):
    """Every card and entities-card row in a dashboard, depth first. A
    conditional row stands for its row; conditions are not cards."""
    if isinstance(node, dict):
        yield node
        for key, value in node.items():
            if key not in ("row", "conditions", "visibility"):
                yield from _dashboard_cards(value)
    elif isinstance(node, list):
        for value in node:
            yield from _dashboard_cards(value)


@pytest.mark.parametrize("name", SHIPPED_DASHBOARDS)
def test_shipped_dashboards_use_icons_home_assistant_ships(name: str) -> None:
    """An mdi:* name missing from HA's bundled set renders as an empty spot
    (and Spook raises a repair): mdi:shield-flash-outline did both."""
    import re

    lines = (ROOT / "tests" / "fixtures" / "ha_mdi_icons.txt").read_text().splitlines()
    known = {line for line in lines if line and not line.startswith("#")}
    used = set(re.findall(r"mdi:([a-z0-9-]+)", (ROOT / "docs" / name).read_text()))
    assert used - known == set()


@pytest.mark.parametrize("name", ["dashboard.yaml", "dashboard-uk.yaml"])
def test_shipped_dashboards_hide_firmware_specific_entities(name: str) -> None:
    """One file serves both firmware families: an entity the charger's
    firmware does not have (or never reports) must hide itself instead of
    showing a warning card."""
    import yaml

    firmware_specific = {
        f"eveus_ev_charger_{key}"
        for key in (
            # Eveus firmware only
            "limit_disable_all",
            "schedule_1_energy_limit",
            "schedule_1_energy_limit_enabled",
            "schedule_2_energy_limit",
            "schedule_2_energy_limit_enabled",
            "plug_temperature",
            "leakage_current",
            "leakage_current_peak",
            "ocpp_connected",
            # REVE only
            "manual_mode",
            "reve_api",
        )
    }
    config = yaml.safe_load((ROOT / "docs" / name).read_text())
    guarded, shown = set(), set()
    for card in _dashboard_cards(config):
        entity = card.get("entity")
        if card.get("type") == "conditional" and "row" in card:
            guarded.add(card["row"]["entity"])
        elif entity and card.get("visibility"):
            guarded.add(entity)
        elif entity:
            shown.add(entity)
    object_id = lambda entity_id: entity_id.split(".", 1)[1]  # noqa: E731
    assert firmware_specific <= {object_id(e) for e in guarded}
    assert not firmware_specific & {object_id(e) for e in shown}


@pytest.mark.parametrize("name", SHIPPED_DASHBOARDS)
def test_shipped_dashboards_need_no_custom_cards(name: str) -> None:
    import yaml

    config = yaml.safe_load((ROOT / "docs" / name).read_text())
    custom = {
        card["type"]
        for card in _dashboard_cards(config)
        if str(card.get("type", "")).startswith("custom:")
    }
    assert custom == set()


@pytest.mark.parametrize("name", ["dashboard-reve.yaml", "dashboard-reve-uk.yaml"])
def test_reve_dashboards_show_only_what_reve_reports(name: str) -> None:
    """The REVE files leave out what REVE never reports (README → REVE
    firmware) and show its own Manual Mode and REVE API without conditions."""
    import re

    import yaml

    text = (ROOT / "docs" / name).read_text()
    referenced = set(re.findall(r"\.eveus_ev_charger_([a-z0-9_]+)", text))
    not_on_reve = {
        "limit_disable_all",
        "schedule_1_energy_limit",
        "schedule_1_energy_limit_enabled",
        "schedule_2_energy_limit",
        "schedule_2_energy_limit_enabled",
        "plug_temperature",
        "leakage_current",
        "leakage_current_peak",
        "ocpp_connected",
        "counter_a_cost",
        "counter_b_cost",
    }
    assert referenced & not_on_reve == set()
    shown = {
        card["entity"]
        for card in _dashboard_cards(yaml.safe_load(text))
        if card.get("entity") and not card.get("visibility")
    }
    assert {
        "binary_sensor.eveus_ev_charger_manual_mode",
        "binary_sensor.eveus_ev_charger_reve_api",
    } <= shown


def test_shipped_dashboards_match_their_generator(tmp_path) -> None:
    """The four dashboards come from one layout; a hand edit to one file
    would let the languages or firmware variants drift apart."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "generate_dashboards", ROOT / "tools" / "generate_dashboards.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.main(tmp_path)
    for name in SHIPPED_DASHBOARDS:
        assert (tmp_path / name).read_text() == (ROOT / "docs" / name).read_text(), name


@pytest.mark.parametrize("name", ["dashboard-reve.yaml", "dashboard-reve-uk.yaml"])
def test_reve_dashboards_do_not_offer_ocpp(name: str) -> None:
    """The card has no OCPP button on REVE, so the REVE dashboards have no OCPP
    switch and their settings section does not name it."""
    text = (ROOT / "docs" / name).read_text()
    assert "connect_to_ocpp" not in text
    assert "OCPP" not in text


@pytest.mark.parametrize("name", ["dashboard.yaml", "dashboard-uk.yaml"])
def test_the_general_dashboards_keep_ocpp(name: str) -> None:
    text = (ROOT / "docs" / name).read_text()
    assert "switch.eveus_ev_charger_connect_to_ocpp" in text
    assert "binary_sensor.eveus_ev_charger_ocpp_connected" in text
