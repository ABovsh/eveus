"""What changed since the last release, over the same lives.

Every difference between the released integration and the working tree must be
either wanted and written down in ``intended.json``, or fixed.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from .fleet import REPO, run_lives
from .shrink import kinds

INTENDED = Path(__file__).with_name("intended.json")
RELEASE = re.compile(r"v(\d+)\.(\d+)\.(\d+)$")
# Two versions may poll at slightly different moments of a running charge.
RELATIVE, ABSOLUTE, SECONDS = 0.03, 0.4, 180


def last_release() -> str:
    """The newest stable tag this commit is built on, or the newest there is."""
    for extra in (["--merged", "HEAD"], []):
        tags = subprocess.run(
            ["git", "tag", *extra], cwd=REPO, check=True, capture_output=True, text=True
        ).stdout.split()
        stable = [(tuple(map(int, match.groups())), tag) for tag in tags if (match := RELEASE.match(tag))]
        if stable:
            return max(stable)[1]
    raise RuntimeError("no release tag; fetch the tags first")


def intended(release: str) -> list[dict[str, Any]]:
    """Declared differences from this release. Those from older ones have expired."""
    entries = json.loads(INTENDED.read_text(encoding="utf-8"))
    return [entry for entry in entries if entry["since"] == release]


def alike(old: str | None, new: str | None) -> bool:
    if old == new:
        return True
    if old is None or new is None:
        return False
    try:
        before, after = float(old), float(new)
    except ValueError:
        try:
            gap = datetime.fromisoformat(old) - datetime.fromisoformat(new)
        except (ValueError, TypeError):
            return False
        return abs(gap.total_seconds()) <= SECONDS
    return abs(before - after) <= max(ABSOLUTE, RELATIVE * abs(before))


def first_difference(old: dict[str, Any], new: dict[str, Any]) -> list[tuple[str, Any, Any, float]]:
    """The differences at the first check where the two lives part.

    Later ones mostly follow from the first, so they would only add noise.
    """
    for before, after in zip(old["snapshots"], new["snapshots"], strict=False):
        names = before["states"].keys() | after["states"].keys()
        found = [
            (name, before["states"].get(name), after["states"].get(name), after["minute"])
            for name in sorted(names)
            if not alike(before["states"].get(name), after["states"].get(name))
        ]
        if found:
            return found
    for what in ("commands", "events"):
        for before, after in zip(old[what] + [None], new[what] + [None], strict=False):
            if before != after:
                return [(what, before, after, 0.0)]
    return []


def adjacent_charge_estimates(differences: list[tuple[str, Any, Any, float]]) -> bool:
    """The remaining time and finish clock both moved by one five-minute display bucket."""
    values = {name: (before, after) for name, before, after, _minute in differences}
    if values.keys() != {"charging_finish_time", "time_to_target_soc"}:
        return False
    before, after = values["time_to_target_soc"]
    old_duration = re.fullmatch(r"(\d+)m", str(before))
    new_duration = re.fullmatch(r"(\d+)m", str(after))
    if old_duration is None or new_duration is None:
        return False
    minutes = int(new_duration[1]) - int(old_duration[1])
    before, after = values["charging_finish_time"]
    try:
        seconds = (datetime.fromisoformat(after) - datetime.fromisoformat(before)).total_seconds()
    except (ValueError, TypeError):
        return False
    return abs(minutes) == 5 and seconds == minutes * 60


def compare(
    plans: list[dict[str, Any]], release: str, results: list[dict[str, Any]] | None = None
) -> dict[str, list[dict[str, Any]]]:
    """Undeclared differences by entity, with the lives that show them.

    ``results`` are the same lives on this code, when they were run already.
    """
    entries = intended(release)
    declared = {name for entry in entries for name in entry.get("entities", ())}
    # Looked through by hand, whole: "family seed". Every other life stays strict.
    reviewed = {life for entry in entries for life in entry.get("lives", ())}
    found: dict[str, list[dict[str, Any]]] = defaultdict(list)
    pairs = zip(plans, run_lives(plans, release), results or run_lives(plans), strict=True)
    for plan, old, new in pairs:
        if f"{plan['family']} {plan.get('seed')}" in reviewed:
            continue
        if kinds(old) - kinds(new):
            continue  # The release breaks a rule here that this code keeps: a fix, not a change.
        differences = first_difference(without(old, declared), without(new, declared))
        if adjacent_charge_estimates(differences) and not (kinds(old) or kinds(new)):
            # A crowded worker pool can land on opposite sides of a display
            # bucket even with identical charger behavior (classic life 93).
            # Repeat both versions with fresh, serial workers. Stable ETA and
            # non-ETA differences still block the gate.
            baseline = run_lives([plan], release, jobs=1)[0]
            candidate = run_lives([plan], jobs=1)[0]
            if not (kinds(baseline) or kinds(candidate)):
                differences = first_difference(without(baseline, declared), without(candidate, declared))
        for name, before, after, minute in differences:
            found[name].append({"plan": plan, "minute": minute, "old": before, "new": after})
    return dict(found)


def without(result: dict[str, Any], names: set[str]) -> dict[str, Any]:
    snapshots = [
        {**shot, "states": {k: v for k, v in shot["states"].items() if k not in names}}
        for shot in result["snapshots"]
    ]
    kept = {what: [] if what in names else result[what] for what in ("commands", "events")}
    return {**result, **kept, "snapshots": snapshots}


def describe(found: dict[str, list[dict[str, Any]]]) -> str:
    lines = []
    for name, cases in sorted(found.items(), key=lambda item: -len(item[1])):
        pairs = Counter((str(case["old"]), str(case["new"])) for case in cases)
        shown = ", ".join(f"{old} → {new} (×{count})" for (old, new), count in pairs.most_common(3))
        seeds = sorted({f"{case['plan']['family']} {case['plan'].get('seed')}" for case in cases})
        lines.append(f"{name}: {len(cases)} lives, {shown} [{', '.join(seeds[:8])}]")
    return "\n".join(lines)
