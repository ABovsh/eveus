"""Run the simulator from a shell. ``python -m tests_sim --help`` lists the commands."""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

from .chargers import FAMILIES
from .compare import compare, describe, last_release
from .fleet import Fleet, run_lives
from .plans import random_life, remixed_life
from .score import score, verify
from .shrink import kinds, shrink


def fresh_plans(args: argparse.Namespace) -> list[dict[str, Any]]:
    write = remixed_life if args.remix else random_life
    return [
        {**write(seed, family), "seed": seed}
        for family in args.family
        for seed in range(args.start, args.start + args.lives)
    ]


def command_gate(args: argparse.Namespace) -> int:
    """What every push must pass: fixed lives, past bugs, no undeclared difference."""
    plans = fresh_plans(args)
    results = run_lives(plans, jobs=args.jobs)
    broken = report(plans, results, args)
    release = args.revision or last_release()
    found = compare(plans, release, results)
    print(f"\n{len(found)} undeclared differences from {release}")
    if found:
        print(explain(found))
    return 1 if verify(args.jobs) or broken or found else 0


def command_run(args: argparse.Namespace) -> int:
    """Random lives; every kind of failure is shortened to its few steps."""
    if args.plan:
        plans = [json.loads(Path(args.plan).read_text(encoding="utf-8"))]
    else:
        plans = fresh_plans(args)
    began = time.monotonic()
    results = run_lives(plans, args.revision, jobs=args.jobs)
    print(f"{time.monotonic() - began:.0f} s")
    if args.plan:
        for line in results[0]["trace"]:
            print("  ", *line)
    return report(plans, results, args)


def report(plans: list[dict[str, Any]], results: list[dict[str, Any]], args: argparse.Namespace) -> int:
    """Print each kind of failure once, shortened when asked."""
    broken = [(plan, result) for plan, result in zip(plans, results, strict=True) if result["failures"]]
    checks = sum(len(result["snapshots"]) for result in results)
    print(f"{len(plans)} lives, {checks} checks, {len(broken)} broken")
    counts = Counter((plan["family"], kind) for plan, result in broken for kind in kinds(result))
    shown = set()
    for plan, result in broken:
        for kind in sorted(kinds(result)):
            key = (plan["family"], kind)
            if key in shown:
                continue
            shown.add(key)
            detail = next(f["detail"] for f in result["failures"] if f["kind"] == kind)
            print(f"\n{key[0]}: {kind} {detail} ({counts[key]} lives, first seed {plan.get('seed')})")
            if args.shrink:
                with Fleet(args.revision, args.jobs) as fleet:
                    try:
                        print(json.dumps(shrink(plan, kind, fleet)))
                    except ValueError as err:
                        # Not the same twice is news too, and no reason to lose the others.
                        print(err, json.dumps(plan))
    return 1 if broken else 0


def command_compare(args: argparse.Namespace) -> int:
    """The same lives on the last release and on this code."""
    release = args.revision or last_release()
    found = compare(fresh_plans(args), release)
    if not found:
        print(f"no undeclared difference from {release}")
        return 0
    print(f"undeclared differences from {release}:\n{explain(found)}")
    return 1


def explain(found: dict[str, list[dict[str, Any]]]) -> str:
    lines = [describe(found), "", "Fix each, or declare it in tests_sim/intended.json."]
    lines += ["The first life of each, for `run --plan FILE`:"]
    return "\n".join(lines + [f"{name}: {json.dumps(cases[0]['plan'])}" for name, cases in found.items()])


def command_score(args: argparse.Namespace) -> int:
    """How many bugs of old releases the random lives find on their own."""
    return score(fresh_plans(args), jobs=args.jobs, output=args.output)


def command_verify(args: argparse.Namespace) -> int:
    """Stored lives of past bugs: broken on the old release, whole on this code."""
    return verify(args.jobs)


def command_card(args: argparse.Namespace) -> int:
    """The dashboard card in a browser, on every state the lives produce."""
    from .card import check_cards  # noqa: PLC0415 - needs a browser, unlike the rest

    return check_cards(fresh_plans(args), args.revision, jobs=args.jobs, pictures=args.output)


COMMANDS = {
    "gate": command_gate, "card": command_card,
    "run": command_run, "verify": command_verify, "compare": command_compare, "score": command_score,
}


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m tests_sim", description=__doc__)
    commands = parser.add_subparsers(required=True)
    for name, function in COMMANDS.items():
        command = commands.add_parser(name, help=function.__doc__)
        command.set_defaults(function=function)
        command.add_argument("--family", action="append", choices=sorted(FAMILIES))
        command.add_argument("--lives", type=int, default=100, help="per charger family")
        command.add_argument("--start", type=int, default=0, help="first seed")
        command.add_argument("--revision", help="a release tag instead of the working tree")
        command.add_argument("--jobs", type=int)
        command.add_argument("--plan", help="run one stored life and print what happened")
        command.add_argument("--shrink", action="store_true")
        command.add_argument("--remix", action="store_true", help="past bugs, varied and combined")
        command.add_argument("--output")
    args = parser.parse_args()
    args.family = args.family or sorted(FAMILIES)
    return args.function(args)


if __name__ == "__main__":
    sys.exit(main())
