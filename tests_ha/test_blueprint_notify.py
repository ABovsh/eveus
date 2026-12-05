"""The session notification blueprint's text, rendered from the shipped file.

The message must say what the charger reported: a figure it did not report is a
dash, not a zero, and the cost always has two decimals.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.template import Template
from homeassistant.util import yaml as yaml_util

BLUEPRINT = (
    Path(__file__).resolve().parents[1]
    / "blueprints" / "automation" / "eveus" / "notify_session.yaml"
)


def _render(hass: HomeAssistant, trigger_id: str, data: dict) -> str:
    message = yaml_util.load_yaml(BLUEPRINT)["variables"]["message"]
    variables = {
        "currency": "UAH",
        "trigger": {"id": trigger_id, "event": {"data": data}},
    }
    return " ".join(Template(message, hass).async_render(variables).split())


def test_a_full_report_reads_as_in_the_readme(hass: HomeAssistant) -> None:
    text = _render(hass, "finished", {
        "reason": "complete",
        "session_energy_kwh": 12.35,
        "session_cost": 56.2,
        "session_duration_s": 7500,
    })
    assert text == "Charging finished (complete): 12.35 kWh, 56.20 UAH, 2h 05m."


def test_the_start_message_is_unchanged(hass: HomeAssistant) -> None:
    assert _render(hass, "started", {}) == "Charging started."


@pytest.mark.parametrize("missing", [None, "unknown", "unavailable"])
def test_a_figure_the_charger_did_not_report_is_a_dash(hass: HomeAssistant, missing) -> None:
    text = _render(hass, "finished", {
        "reason": "complete",
        "session_energy_kwh": missing,
        "session_cost": missing,
        "session_duration_s": missing,
    })
    assert text == "Charging finished (complete): —, —, —."


def test_an_absent_figure_is_a_dash(hass: HomeAssistant) -> None:
    text = _render(hass, "finished", {"reason": "stopped", "session_energy_kwh": 3.0})
    assert text == "Charging finished (stopped): 3.00 kWh, —, —."


def test_a_reported_zero_is_still_a_zero(hass: HomeAssistant) -> None:
    text = _render(hass, "finished", {
        "reason": "stopped",
        "session_energy_kwh": 0,
        "session_cost": 0,
        "session_duration_s": 0,
    })
    assert text == "Charging finished (stopped): 0.00 kWh, 0.00 UAH, 0h 00m."
