"""The simulated chargers must behave as real ones were seen to behave."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tests_sim.chargers import FAMILIES, Charger
from tests_sim.world import Clock

RECORDINGS = sorted((Path(__file__).parent / "recordings").glob("*.json"))


def minutes(text: str) -> int:
    hours, rest = text.split(":")
    return int(hours) * 60 + int(rest)


def window(hours: list[str] | None) -> tuple[int, int] | None:
    return None if hours is None else (minutes(hours[0]), minutes(hours[1]))


def act(charger: Charger, clock: Clock, step: dict[str, Any]) -> None:
    if step.get("unplug"):
        charger.unplug()
    if "schedule" in step:
        charger.app_command("schedule", window(step["schedule"]))
    if "plug" in step:
        charger.plug(step["plug"])
    for name, value in step.get("app", {}).items():
        charger.app_command(name, value)
    for key, value in step.get("write", {}).items():
        charger.tick()
        charger.write(key, value)
        charger.tick()
    if "restart" in step:
        charger.power_off()
        clock.offset += step["restart"]
        charger.power_on()
    clock.offset += step.get("wait", 0)
    charger.tick()


def seen(charger: Charger, name: str) -> Any:
    if name.startswith("reply."):
        return charger.reply()[name.removeprefix("reply.")]
    if name == "limits":
        return next((value for value in charger.limits.values() if value is not None), None)
    return getattr(charger, name)


@pytest.mark.parametrize("path", RECORDINGS, ids=lambda path: path.stem)
def test_simulated_charger_behaves_like_the_recorded_one(path: Path) -> None:
    recording = json.loads(path.read_text(encoding="utf-8"))
    clock = Clock()
    options = {"version": recording["version"]} if "version" in recording else {}
    charger = FAMILIES[recording["family"]](clock, **options)
    clock.offset += (minutes(recording["clock"]) - charger.minute) % 1440 * 60
    charger.tick()
    charger.app_command("schedule", window(recording.get("schedule")))
    for number, step in enumerate(recording["steps"], 1):
        act(charger, clock, step)
        for name, expected in step.get("see", {}).items():
            where = f"step {number} ({step.get('note', '')}): {name}"
            assert seen(charger, name) == pytest.approx(expected, abs=0.05), where
