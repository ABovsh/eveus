"""The simulator gate checks a display bucket mismatch in fresh workers."""

import pytest

from tests_sim import compare


def _result(minutes, *, checked_command=False):
    return {
        "snapshots": [{
            "minute": 13 * 60,
            "states": {
                "time_to_target_soc": f"{minutes}m",
                "charging_finish_time": f"2027-01-15T13:{minutes:02d}:00+00:00",
            },
        }],
        "commands": ["stop"] if checked_command else [],
        "events": [],
        "failures": [],
    }


@pytest.mark.parametrize(("repeat", "expected"), [
    (_result(35), set()),
    (_result(40), {"charging_finish_time", "time_to_target_soc"}),
    (_result(35, checked_command=True), {"commands"}),
])
def test_an_adjacent_estimate_bucket_is_rechecked(monkeypatch, repeat, expected):
    plan = {"family": "classic", "seed": 93}
    calls = []

    def run(plans, revision=None, *, jobs=None):
        assert plans == [plan]
        calls.append((revision, jobs))
        return [repeat if revision is None else _result(35)]

    monkeypatch.setattr(compare, "run_lives", run)
    monkeypatch.setattr(compare, "intended", lambda _: [])
    assert set(compare.compare([plan], "v4.35.1", [_result(40)])) == expected
    assert calls == [("v4.35.1", None), ("v4.35.1", 1), (None, 1)]
