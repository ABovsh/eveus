"""The quality number of the simulator: known bugs it finds again by itself.

``known_bugs.json`` lists bugs users could see in past releases. A bug counts as
found when a random life breaks one of its rules (``signs``) on the last release
that had the bug, and the same life keeps that rule on the release that fixed it.
Nothing here is told where to look: the lives are the ones every push runs.

A bug with a ``life`` is one the rules can notice; ``verify`` replays them. One
without signs is a known gap: no rule notices it yet. One caught before any
release had it is ``broken`` nowhere (null): its life must only hold here.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from .chargers import FAMILIES
from .fleet import Plan, run_lives
from .shrink import kinds

KNOWN_BUGS = Path(__file__).with_name("known_bugs.json")


def known_bugs() -> list[dict[str, Any]]:
    return json.loads(KNOWN_BUGS.read_text(encoding="utf-8"))


def families(bug: dict[str, Any]) -> list[str]:
    return sorted(FAMILIES) if bug["family"] == "any" else [bug["family"]]


def cured(plans: list[Plan], broken: str, fixed: str | None, jobs: int | None) -> dict:
    """(family, rule) broken on one version and kept by the same life on the next."""
    before = run_lives(plans, broken, jobs=jobs)
    failing = [(plan, result) for plan, result in zip(plans, before, strict=True) if result["failures"]]
    after = run_lives([plan for plan, _ in failing], fixed, jobs=jobs)
    found = defaultdict(list)
    for (plan, old), new in zip(failing, after, strict=True):
        for kind in kinds(old) - kinds(new):
            found[plan["family"], kind].append(plan)
    return found


def score(plans: list[Plan], *, jobs: int | None = None, output: str | None = None) -> int:
    bugs = [bug for bug in known_bugs() if bug["broken"]]
    pairs = sorted({(bug["broken"], bug["fixed"] or "") for bug in bugs})
    cures = {}
    for pair in pairs:
        concerned = {
            family for bug in bugs if (bug["broken"], bug["fixed"] or "") == pair for family in families(bug)
        }
        cures[pair] = cured([plan for plan in plans if plan["family"] in concerned], pair[0], pair[1] or None, jobs)
    found = 0
    for bug in bugs:
        cure = cures[bug["broken"], bug["fixed"] or ""]
        lives = [
            plan for family in families(bug) for sign in bug["signs"]
            for plan in cure.get((family, sign), ())
        ]
        bug["lives"] = len(lives)
        found += bool(lives)
        shares = [
            other["id"] for other in bugs if lives and other is not bug
            and other["broken"] == bug["broken"] and set(other["signs"]) & set(bug["signs"])
        ]
        note = f" (the same rule as {', '.join(shares)})" if shares else ""
        print(f"{'found ' if lives else 'missed'} {len(lives):4} {bug['broken']:8} {bug['id']}{note}")
    print(f"\nscore: {found} of {len(bugs)} known bugs ({found / len(bugs):.0%}), {len(plans)} lives per release")
    claimed = {
        (bug["broken"], family, sign) for bug in bugs for family in families(bug) for sign in bug["signs"]
    }
    for (broken, _fixed), cure in cures.items():
        for (family, kind), lives in sorted(cure.items()):
            if (broken, family, kind) not in claimed:
                print(f"unexplained: {broken} {family} {kind}, {len(lives)} lives, seed {lives[0].get('seed')}")
    if output:
        Path(output).write_text(json.dumps({"found": found, "bugs": bugs}, indent=1), encoding="utf-8")
    return 0


def verify(jobs: int | None = None) -> int:
    """Each stored life breaks on the release that had its bug and holds here."""
    bugs = [bug for bug in known_bugs() if "life" in bug]
    held = run_lives([bug["life"] for bug in bugs], jobs=jobs)
    wrong = 0
    for bug, result in zip(bugs, held, strict=True):
        if result["failures"]:
            wrong += 1
            print(f"back again: {bug['id']}: {bug['bug']}\n  {result['failures'][0]}")
    for release in sorted({bug["broken"] for bug in bugs if bug["broken"]}):
        its = [bug for bug in bugs if bug["broken"] == release]
        results = run_lives([bug["life"] for bug in its], release, jobs=jobs)
        for bug, result in zip(its, results, strict=True):
            tries = 1
            # Home Assistant loads the platforms in any order, and some bugs
            # need one of them.
            while not kinds(result) & set(bug["signs"]) and tries < 6:
                tries += 1
                result = run_lives([bug["life"]], release, jobs=1)[0]
            if not kinds(result) & set(bug["signs"]):
                wrong += 1
                print(f"no longer noticed on {release}: {bug['id']}")
    print(f"{len(bugs)} stored lives, {wrong} wrong")
    return 1 if wrong else 0


__all__ = ["known_bugs", "score", "verify"]
