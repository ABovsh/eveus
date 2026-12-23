"""Shorten a failing life to the few steps that matter."""

from __future__ import annotations

from collections.abc import Iterator

from .fleet import Fleet, Plan, Result

# A shorter wait reads better, and one that must stay long says so.
WAITS = (5, 60, 400, 1800)


def kinds(result: Result) -> set[str]:
    return {failure["kind"] for failure in result["failures"]}


def shrink(plan: Plan, kind: str, fleet: Fleet) -> Plan:
    """The shortest life found that still breaks the same rule."""

    def fails(result: Result | None) -> bool:
        return result is not None and kind in kinds(result)

    def first_failing(plans: Iterator[Plan]) -> Plan | None:
        candidates = list(plans)
        results = fleet.run(candidates, enough=fails) if candidates else []
        return next((p for p, r in zip(candidates, results, strict=True) if fails(r)), None)

    result = fleet.run([plan])[0]
    if not fails(result):
        raise ValueError(f"this life does not fail with {kind!r}")
    last = min(failure["step"] for failure in result["failures"] if failure["kind"] == kind)
    plan = first_failing(iter([{**plan, "steps": plan["steps"][: last + 1]}])) or plan
    size = max(1, len(plan["steps"]) // 2)
    while size:
        smaller = first_failing(without_chunks(plan, size))
        if smaller:
            plan = smaller
            size = min(size, max(1, len(plan["steps"]) // 2))
        else:
            size //= 2
    while smaller := first_failing(with_shorter_waits(plan)):
        plan = smaller
    return plan


def without_chunks(plan: Plan, size: int) -> Iterator[Plan]:
    steps = plan["steps"]
    if len(steps) > 1:
        for start in range(0, len(steps), size):
            yield {**plan, "steps": steps[:start] + steps[start + size:]}


def with_shorter_waits(plan: Plan) -> Iterator[Plan]:
    steps = plan["steps"]
    for index, (name, *args) in enumerate(steps):
        for shorter in WAITS:
            if name == "wait" and shorter < args[0]:
                yield {**plan, "steps": [*steps[:index], ["wait", shorter], *steps[index + 1:]]}
