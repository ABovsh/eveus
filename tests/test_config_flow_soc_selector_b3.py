"""F029: the car SOC sensor picker leaves out this integration's own sensors."""
from __future__ import annotations

import pytest
import voluptuous as vol

from conftest import HelperHass
from custom_components.eveus import config_flow
from custom_components.eveus.const import CONF_EXTERNAL_SOC_ENTITY, DOMAIN


class _Registry:
    def __init__(self, rows):
        self.entities = {row[0]: _Row(*row) for row in rows}


class _Row:
    def __init__(self, entity_id, platform):
        self.entity_id, self.platform = entity_id, platform
        self.domain = entity_id.split(".")[0]


def _selector(monkeypatch, rows):
    monkeypatch.setattr(config_flow.er, "async_get", lambda hass: _Registry(rows))
    hass = HelperHass({})
    hass.data = {"entity_registry": object()}  # a live hass always has its data
    schema = config_flow.build_soc_step_schema(hass)
    key = next(k for k in schema.schema if k == CONF_EXTERNAL_SOC_ENTITY)
    return schema.schema[key]


def test_the_integrations_own_sensors_are_not_offered(monkeypatch):
    selector = _selector(
        monkeypatch,
        [
            ("sensor.eveus_ev_charger_soc_percent", DOMAIN),
            ("sensor.id4_battery", "volkswagen"),
            ("number.eveus_ev_charger_target_soc", DOMAIN),
        ],
    )
    assert selector.config["exclude_entities"] == ["sensor.eveus_ev_charger_soc_percent"]
    with pytest.raises(vol.Invalid):
        selector("sensor.eveus_ev_charger_soc_percent")
    assert selector("sensor.id4_battery") == "sensor.id4_battery"


def test_the_picker_still_filters_on_the_battery_class(monkeypatch):
    selector = _selector(monkeypatch, [])
    assert selector.config["device_class"] == ["battery"]
    assert selector.config["domain"] == ["sensor"]
