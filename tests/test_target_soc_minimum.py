"""F036: Target SOC starts at 10 %.

A target below 10 % has no use, and 0 % used to be accepted while the SOC limit
read it as "not set" and never stopped (2026-11-29). A stored or
restored 1-9 % becomes 10 %. A stored or restored 0 % was "no SOC stop", so it
becomes 100 %: an upgrade must not turn it into a stop at 10 % (ultrareview,
2026-11-30).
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
    assert normalize_soc_input("target_soc", 1, 80) == 10
    assert normalize_soc_input("target_soc", 5, 80) == 10
    assert normalize_soc_input("target_soc", 10, 80) == 10


def test_a_restored_target_below_ten_is_not_taken(monkeypatch) -> None:
    calc = CachedSOCCalculator()
    number = EveusTargetSocNumber(_updater(), calc, seed=80, device_number=1)
    number.hass = HelperHass({})
    _run_added_to_hass(number, 5, monkeypatch)
    assert number.native_value == 80
    assert calc.target_soc == 80


def test_a_stored_target_of_zero_stays_without_a_soc_stop() -> None:
    """0 % never stopped a charge: it becomes the full charge, not a 10 % stop."""
    assert normalize_soc_input("target_soc", 0, 80) == 100
    assert normalize_soc_input("target_soc", 0.0, 80) == 100
    assert normalize_soc_input("initial_soc", 0, 20) == 0


def test_a_restored_target_of_zero_becomes_the_full_charge(monkeypatch) -> None:
    calc = CachedSOCCalculator()
    number = EveusTargetSocNumber(_updater(), calc, seed=80, device_number=1)
    number.hass = HelperHass({})
    _run_added_to_hass(number, 0, monkeypatch)
    assert number.native_value == 100
    assert calc.target_soc == 100
