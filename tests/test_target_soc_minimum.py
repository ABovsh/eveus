"""F036: Target SOC starts at 10 %.

A target below 10 % has no use, and 0 % used to be accepted while the SOC limit
read it as "not set" and never stopped (2026-11-29). A stored or
restored value below the minimum becomes 10 %.
"""
from __future__ import annotations

from conftest import HelperHass
from custom_components.eveus.ev_sensors import CachedSOCCalculator
from custom_components.eveus.number import EveusTargetSocNumber
from custom_components.eveus.utils import normalize_soc_input
from test_soc_number_entities import _run_added_to_hass, _updater


def test_target_soc_slider_starts_at_ten() -> None:
    number = EveusTargetSocNumber(_updater(), CachedSOCCalculator(), seed=80, device_number=1)
    assert number.native_min_value == 10
    assert number.native_max_value == 100


def test_a_stored_target_below_ten_becomes_ten() -> None:
    assert normalize_soc_input("target_soc", 0, 80) == 10
    assert normalize_soc_input("target_soc", 5, 80) == 10
    assert normalize_soc_input("target_soc", 10, 80) == 10


def test_a_restored_target_below_ten_is_not_taken(monkeypatch) -> None:
    calc = CachedSOCCalculator()
    seed = normalize_soc_input("target_soc", 0, 80)
    number = EveusTargetSocNumber(_updater(), calc, seed=seed, device_number=1)
    number.hass = HelperHass({})
    _run_added_to_hass(number, 0, monkeypatch)
    assert number.native_value == 10
    assert calc.target_soc == 10
