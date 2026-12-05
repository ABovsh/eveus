"""Issue #25: classic leakage words are hundredths of a milliampere.

The charger's own display divides `leakValue` by 100 before printing "%d mA"
(firmware evidence, eveus-fw `evidence/reve-leakage.md` F15/F16). Its protection
trips at 4.20 mA on the slow estimate, so a notice from HA's own threshold on
the raw word is a false alarm; the charger's fault codes stay the alarm.
"""
from __future__ import annotations


import pytest

from custom_components.eveus import sensor_definitions as sensors
from custom_components.eveus.reve import FAMILY_REVE
from custom_components.eveus.safety import POLICIES, evaluate_policy_signals
from custom_components.eveus.snapshot import EveusSnapshot
from conftest import TEST_HOST, PayloadUpdater

_LEAK_POLICY = next(policy for policy in POLICIES if policy.key == "leakage_detected")


def _updater(data, **attrs):
    updater = PayloadUpdater(data, available=True, host=TEST_HOST)
    for name, value in attrs.items():
        setattr(updater, name, value)
    return updater


def test_classic_leakage_is_shown_in_milliamperes() -> None:
    updater = _updater({"leakValue": 34, "leakValueH": 35})
    assert sensors.get_leak_current(updater, None) == pytest.approx(0.34)
    assert sensors.get_leak_current_peak(updater, None) == pytest.approx(0.35)


def test_classic_leakage_zero_stays_zero() -> None:
    assert sensors.get_leak_current(_updater({"leakValue": 0}), None) == 0


def test_reve_leakage_is_already_in_milliamperes() -> None:
    updater = _updater({"leakValue": 3}, firmware_family=FAMILY_REVE)
    assert sensors.get_leak_current(updater, None) == 3


def test_legacy_leakage_keeps_its_reported_value() -> None:
    updater = _updater({"leakValue": 3}, is_legacy_firmware=True)
    assert sensors.get_leak_current(updater, None) == 3


@pytest.mark.parametrize("leak", [0, 34, 420, 3400])
def test_a_leakage_reading_without_a_charger_fault_raises_no_notice(leak) -> None:
    snapshot = EveusSnapshot.parse({"state": 4, "subState": 0, "leakValue": leak}, "16A")
    trigger, recovered = evaluate_policy_signals(_LEAK_POLICY, snapshot)
    assert trigger is False
    assert recovered is True


@pytest.mark.parametrize("code", [2, 4])
def test_the_chargers_leakage_fault_still_raises_the_notice(code) -> None:
    snapshot = EveusSnapshot.parse({"state": 7, "subState": code, "leakValue": 0}, "16A")
    assert evaluate_policy_signals(_LEAK_POLICY, snapshot)[0] is True
