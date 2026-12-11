"""Mutation-kill tests for platform setup wiring, config-flow selectors and small defaults."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

from test_config_flow_end_to_end import _entry, _flow, _Hass, _options_flow
from test_config_flow_soc_selector_b3 import _Registry
from test_setup_entry import _data, _Entry, _Updater

from conftest import TEST_HOST, TEST_PASSWORD, TEST_USERNAME, EveusTestUpdater
from custom_components.eveus import config_flow
from custom_components.eveus.charge_reason import finish_reason
from custom_components.eveus.const import (
    CONF_EXTERNAL_SOC_ENTITY,
    CONF_FIRMWARE_FAMILY,
    CONF_SOC_MODE,
    DOMAIN,
    SOC_MODE_ADVANCED,
)
from custom_components.eveus.ev_sensors import (
    ChargingFinishTimeSensor,
    CostToTargetSocSensor,
    EnergyToTargetSocSensor,
    EVSocKwhSensor,
    EVSocPercentSensor,
    TimeToTargetSocSensor,
)
from custom_components.eveus.number import (
    GLOBAL_LIMIT_NUMBERS,
    EveusBatteryCapacityNumber,
    EveusSetpointNumber,
)
from custom_components.eveus.reve import FAMILY_REVE
from custom_components.eveus.sensor import async_setup_entry as async_setup_sensor_entry

# ---------------------------------------------------------------------------
# sensor platform setup
# ---------------------------------------------------------------------------


def _setup_sensors(*, device_number=2, phases=3, data=None):
    calls: list[tuple[list[Any], dict[str, Any]]] = []
    calc = object()
    entry = _Entry(_data(**{CONF_SOC_MODE: SOC_MODE_ADVANCED, **(data or {})}))
    entry.runtime_data = SimpleNamespace(
        updater=_Updater(host=TEST_HOST, username=TEST_USERNAME, password=TEST_PASSWORD),
        device_number=device_number,
        soc_calculator=calc,
        phases=phases,
    )
    asyncio.run(
        async_setup_sensor_entry(
            object(), entry, lambda entities, **kwargs: calls.append((list(entities), kwargs))
        )
    )
    return calls, calc


def test_the_sensors_are_added_without_a_pre_add_refresh() -> None:
    calls, _ = _setup_sensors()
    assert calls[0][1] == {"update_before_add": False}


def test_every_sensor_belongs_to_this_chargers_device_number() -> None:
    [(sensors, _)], _ = _setup_sensors(device_number=2)
    assert sensors
    assert all(sensor._device_number == 2 for sensor in sensors)


def test_the_soc_sensors_share_the_entrys_calculator_and_phases() -> None:
    [(sensors, _)], calc = _setup_sensors(phases=3)
    soc_classes = (
        EVSocKwhSensor,
        EVSocPercentSensor,
        TimeToTargetSocSensor,
        ChargingFinishTimeSensor,
        EnergyToTargetSocSensor,
        CostToTargetSocSensor,
    )
    found = {type(sensor): sensor for sensor in sensors if type(sensor) in soc_classes}
    assert set(found) == set(soc_classes)
    for sensor in found.values():
        assert sensor._soc_calculator is calc
    assert found[CostToTargetSocSensor]._phases == 3


def test_a_remembered_reve_gets_its_last_session_voltages_for_this_device() -> None:
    calls, _ = _setup_sensors(device_number=2, data={CONF_FIRMWARE_FAMILY: FAMILY_REVE})
    voltages = calls[1][0]
    assert [sensor._device_number for sensor in voltages] == [2, 2, 2]


# ---------------------------------------------------------------------------
# number
# ---------------------------------------------------------------------------


def test_a_soc_number_defaults_to_the_first_device() -> None:
    number = EveusBatteryCapacityNumber(EveusTestUpdater({}), None, seed=60)
    assert number._device_number == 1
    assert number.unique_id == "eveus_battery_capacity"


def _energy_limit(updater):
    description = next(item for item in GLOBAL_LIMIT_NUMBERS if item.key == "limit_energy")
    return EveusSetpointNumber(updater, description)


def test_the_energy_limit_scale_is_the_descriptions_when_the_updater_names_no_wifi_build() -> None:
    updater = EveusTestUpdater({})
    assert not hasattr(updater, "wifi_firmware")
    assert _energy_limit(updater)._write_scale() == 1000.0


def test_the_r3_01_8_wifi_build_writes_tenths_of_a_kwh() -> None:
    updater = EveusTestUpdater({})
    updater.wifi_firmware = "R3.01.8"
    assert _energy_limit(updater)._write_scale() == 10.0
    updater.wifi_firmware = "R3.05.5"
    assert _energy_limit(updater)._write_scale() == 1000.0


# ---------------------------------------------------------------------------
# finish reason defaults
# ---------------------------------------------------------------------------


def test_a_finish_reason_assumes_no_stop_and_no_schedule_unless_told() -> None:
    assert finish_reason(5, 9, modern=True, ocpp=False) == "complete"
    assert finish_reason(5, 9, modern=True, ocpp=False, stopped=True) == "stopped"
    assert finish_reason(5, 9, modern=True, ocpp=False, schedule_waiting=True) == "schedule"


# ---------------------------------------------------------------------------
# estimate hold
# ---------------------------------------------------------------------------


def test_a_held_estimate_that_has_just_come_due_is_re_derived() -> None:
    from custom_components.eveus.ev_sensors import _ESTIMATE_ANCHOR_KEY, CachedSOCCalculator

    updater = EveusTestUpdater({"state": 4})
    updater.session_energy_measured = False  # the held reading: keep the instant while it is ahead
    sensor = ChargingFinishTimeSensor(updater, 1, CachedSOCCalculator())
    now = datetime(2026, 9, 5, 12, 0, tzinfo=timezone.utc)
    updater._estimate_anchors = {_ESTIMATE_ANCHOR_KEY: now.timestamp() + 600}
    assert sensor._damped_finish_timestamp(3600, now) == now.timestamp() + 600
    updater._estimate_anchors = {_ESTIMATE_ANCHOR_KEY: now.timestamp()}
    assert sensor._damped_finish_timestamp(3600, now) == now.timestamp() + 3600


# ---------------------------------------------------------------------------
# config flow selectors
# ---------------------------------------------------------------------------


def _registry_for(hass, monkeypatch):
    rows = [
        ("sensor.eveus_ev_charger_soc_percent", DOMAIN),
        ("sensor.id4_battery", "volkswagen"),
    ]

    def async_get(arg):
        assert arg is hass, "the registry is read for this Home Assistant"
        return _Registry(rows)

    monkeypatch.setattr(config_flow.er, "async_get", async_get)


def test_the_car_sensor_picker_reads_this_hass_registry(monkeypatch) -> None:
    hass = SimpleNamespace(data={"entity_registry": object()})
    _registry_for(hass, monkeypatch)
    selector = config_flow._external_soc_selector(hass)
    assert selector.config["exclude_entities"] == ["sensor.eveus_ev_charger_soc_percent"]


def test_the_options_form_excludes_this_integrations_own_sensors(monkeypatch) -> None:
    entry = _entry(**{CONF_SOC_MODE: SOC_MODE_ADVANCED})
    hass = _Hass(entries=[entry])
    hass.data = {"entity_registry": object()}
    _registry_for(hass, monkeypatch)
    result = asyncio.run(_options_flow(hass, entry).async_step_init())
    key = next(k for k in result["data_schema"].schema if k == CONF_EXTERNAL_SOC_ENTITY)
    selector = result["data_schema"].schema[key]
    assert selector.config["exclude_entities"] == ["sensor.eveus_ev_charger_soc_percent"]


# ---------------------------------------------------------------------------
# reauth
# ---------------------------------------------------------------------------


def _validated(monkeypatch, title: str) -> None:
    async def validate(hass, data):
        return {"title": title, "data": dict(data), "device_info": {}}

    monkeypatch.setattr(config_flow, "validate_input", validate)


def test_reauth_claims_the_chargers_unique_id(monkeypatch) -> None:
    _validated(monkeypatch, f"Eveus Charger ({TEST_HOST})")
    entry = _entry()
    hass = _Hass(entries=[entry])
    flow = _flow(hass, "reauth", entry)
    flow.async_set_unique_id = AsyncMock(return_value=None)
    result = asyncio.run(
        flow.async_step_reauth_confirm({"username": TEST_USERNAME, "password": TEST_PASSWORD})
    )
    assert result == {"type": "abort", "reason": "reauth_successful"}
    flow.async_set_unique_id.assert_awaited_once_with(TEST_HOST)


def test_reauth_refreshes_a_default_title_but_keeps_a_chosen_one(monkeypatch) -> None:
    _validated(monkeypatch, "Eveus Charger (fresh)")
    default = _entry()
    hass = _Hass(entries=[default])
    asyncio.run(
        _flow(hass, "reauth", default).async_step_reauth_confirm(
            {"username": TEST_USERNAME, "password": TEST_PASSWORD}
        )
    )
    assert default.title == "Eveus Charger (fresh)"

    named = _entry()
    named.title = "Garage"
    asyncio.run(
        _flow(_Hass(entries=[named]), "reauth", named).async_step_reauth_confirm(
            {"username": TEST_USERNAME, "password": TEST_PASSWORD}
        )
    )
    assert named.title == "Garage"


# ---------------------------------------------------------------------------
# invalid-config repair flow
# ---------------------------------------------------------------------------


class _RepairEntries:
    """``hass.config_entries`` for the repair flow: others answer only for this domain."""

    def __init__(self, entry, others=()):
        self.entry = entry
        self.others = list(others)
        self.updates: list[tuple[Any, dict[str, Any]]] = []
        self.reloads: list[str] = []

    def async_get_entry(self, entry_id):
        return self.entry if entry_id == self.entry.entry_id else None

    def async_entries(self, domain=None):
        return [self.entry, *self.others] if domain == DOMAIN else []

    def async_update_entry(self, entry, **kwargs):
        self.updates.append((entry, kwargs))

    async def async_reload(self, entry_id):
        self.reloads.append(entry_id)
        return True


def _repair(monkeypatch, entry, *, others=(), new_host=None, title="Eveus Charger (new)", error=None):
    from custom_components.eveus import repairs
    from custom_components.eveus.config_flow import normalize_user_input

    seen: dict[str, Any] = {"validated": [], "deleted": [], "moves": []}

    async def validate(hass, data):
        seen["validated"].append((hass, dict(data)))
        if error is not None:
            raise error
        data = {**data, "host": new_host or data["host"]}
        return {"title": title, "data": normalize_user_input(data), "device_info": {}}

    monkeypatch.setattr(repairs, "validate_input", validate)
    monkeypatch.setattr(
        repairs.ir, "async_delete_issue", lambda *args: seen["deleted"].append(args)
    )
    monkeypatch.setattr(
        repairs, "migrate_device_identifiers", lambda *args: seen["moves"].append(args)
    )
    entries = _RepairEntries(entry, others)
    hass = SimpleNamespace(config_entries=entries)
    flow = repairs.InvalidConfigRepairFlow(hass, "invalid_config_entry-id", entry.entry_id)
    seen.update(hass=hass, entries=entries, flow=flow)
    return seen


def _repair_entry(**extra):
    data = {
        "host": TEST_HOST,
        "username": TEST_USERNAME,
        "password": TEST_PASSWORD,
        "model": "16A",
        "scheme": "https",
        CONF_SOC_MODE: "basic",
    }
    return SimpleNamespace(
        entry_id="entry-id",
        unique_id=TEST_HOST,
        title=f"Eveus Charger ({TEST_HOST})",
        data=data,
        **extra,
    )


def _submit(seen, **overrides):
    form = {"host": TEST_HOST, "username": TEST_USERNAME, "password": "new", "model": "16A", **overrides}
    return asyncio.run(seen["flow"].async_step_confirm(form))


def test_a_repair_validates_for_this_hass_and_keeps_the_stored_scheme(monkeypatch) -> None:
    entry = _repair_entry()
    seen = _repair(monkeypatch, entry)
    result = _submit(seen)
    [(hass, submitted)] = seen["validated"]
    assert hass is seen["hass"]
    assert submitted["scheme"] == "https"
    assert result["type"] == "create_entry"
    assert result["title"] == ""
    assert result["data"] == {}


def test_a_finished_repair_clears_its_issue_for_this_hass_after_the_reload(monkeypatch) -> None:
    entry = _repair_entry()
    seen = _repair(monkeypatch, entry)
    _submit(seen)
    assert seen["entries"].reloads == ["entry-id"]
    assert seen["deleted"] == [(seen["hass"], DOMAIN, "invalid_config_entry-id")]


def test_a_repair_of_a_vanished_entry_clears_its_issue_for_this_hass(monkeypatch) -> None:
    entry = _repair_entry()
    seen = _repair(monkeypatch, entry)
    seen["flow"]._entry_id = "gone"
    result = asyncio.run(seen["flow"].async_step_confirm(None))
    assert result["type"] == "abort"
    assert result["reason"] == "entry_missing"
    assert seen["deleted"] == [(seen["hass"], DOMAIN, "invalid_config_entry-id")]


def test_a_repair_updates_this_entry_with_the_refreshed_title_and_identity(monkeypatch) -> None:
    entry = _repair_entry()
    seen = _repair(monkeypatch, entry, title="Eveus Charger (fresh)")
    _submit(seen)
    [(updated, kwargs)] = seen["entries"].updates
    assert updated is entry
    assert kwargs["title"] == "Eveus Charger (fresh)"
    assert kwargs["unique_id"] == TEST_HOST
    assert kwargs["data"]["password"] == "new"


def test_a_repair_keeps_a_title_the_user_chose(monkeypatch) -> None:
    entry = _repair_entry()
    entry.title = "Garage"
    seen = _repair(monkeypatch, entry, title="Eveus Charger (fresh)")
    _submit(seen)
    assert seen["entries"].updates[0][1]["title"] == "Garage"


def test_a_moved_charger_takes_its_device_along(monkeypatch) -> None:
    entry = _repair_entry()
    seen = _repair(monkeypatch, entry, new_host="moved.local")
    _submit(seen, host="moved.local")
    assert seen["moves"] == [(seen["hass"], entry, TEST_HOST, "moved.local")]
    assert seen["entries"].updates[0][1]["unique_id"] == "moved.local"


def test_an_unmoved_charger_leaves_its_device_alone(monkeypatch) -> None:
    entry = _repair_entry()
    seen = _repair(monkeypatch, entry)
    _submit(seen)
    assert seen["moves"] == []


def test_a_repair_cannot_take_the_address_of_another_charger(monkeypatch) -> None:
    entry = _repair_entry()
    other = SimpleNamespace(entry_id="other", unique_id="moved.local")
    seen = _repair(monkeypatch, entry, others=[other], new_host="moved.local")
    result = _submit(seen, host="moved.local")
    assert result["type"] == "form"
    assert result["errors"] == {"base": "already_configured"}
    assert seen["entries"].updates == []
    assert seen["entries"].reloads == []


def test_an_unchanged_address_is_not_checked_against_other_chargers(monkeypatch) -> None:
    entry = _repair_entry()
    twin = SimpleNamespace(entry_id="twin", unique_id=TEST_HOST)  # a duplicate this repair did not cause
    seen = _repair(monkeypatch, entry, others=[twin])
    assert _submit(seen)["type"] == "create_entry"


def test_an_entry_that_never_had_a_unique_id_gets_one_from_the_repair(monkeypatch) -> None:
    entry = _repair_entry()
    del entry.unique_id
    seen = _repair(monkeypatch, entry)
    assert _submit(seen)["type"] == "create_entry"
    assert seen["entries"].updates[0][1]["unique_id"] == TEST_HOST


def test_a_failed_check_shows_the_form_again_with_the_reason(monkeypatch) -> None:
    from custom_components.eveus.config_flow import InvalidAuth

    entry = _repair_entry()
    seen = _repair(monkeypatch, entry, error=InvalidAuth())
    result = _submit(seen)
    assert result["type"] == "form"
    assert result["step_id"] == "confirm"
    assert result["errors"] == {"base": "invalid_auth"}
    assert seen["deleted"] == []


def test_the_repair_form_prefills_the_stored_connection_without_the_soc_chooser(monkeypatch) -> None:
    entry = _repair_entry()
    seen = _repair(monkeypatch, entry)
    result = asyncio.run(seen["flow"].async_step_confirm(None))
    assert result["type"] == "form"
    assert result["step_id"] == "confirm"
    keys = {str(key): key for key in result["data_schema"].schema}
    assert CONF_SOC_MODE not in keys
    assert keys["host"].default() == f"https://{TEST_HOST}"  # the stored scheme leads the address
