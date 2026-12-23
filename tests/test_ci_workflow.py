"""CI workflow contracts: structural invariants only (one mutation job, its
config in one place, calculations alone mutated, one survivor ratchet).
Flags, caps and strings inside the workflow files are not pinned."""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import tomllib

import yaml


# --- Mutation-tests workflow contracts -------------------------------------
#
# The mutation workflow checks the unit tests of the calculations, in one
# mutmut 3 job. What is left to keep honest is where the selection lives
# (pyproject.toml, once) and the survivor ratchet.

_MUTATION_WORKFLOW = Path(".github/workflows/mutation-tests.yaml")
_MUTATION_BASELINE = Path(".github/mutation-baseline.json")


def test_validate_runs_card_tests_and_uploads_their_coverage() -> None:
    workflow = yaml.safe_load(Path(".github/workflows/validate.yaml").read_text())
    steps = workflow["jobs"]["test"]["steps"]
    card_commands = [step["run"] for step in steps if "tests/card" in step.get("run", "")]
    assert card_commands, "Validate never executes the shipped card's behavior tests"
    assert any("--experimental-test-coverage" in command for command in card_commands)
    uploaded = [step["with"]["path"] for step in steps if "upload-artifact@" in step.get("uses", "")]
    assert any("coverage.xml" in paths and "coverage.lcov" in paths for paths in uploaded)
    assert "sonar.javascript.lcov.reportPaths=coverage.lcov" in Path("sonar-project.properties").read_text()


def test_every_push_lives_through_the_simulator() -> None:
    """The gate runs on each push against the last release, fresh lives at night."""
    push = yaml.safe_load(Path(".github/workflows/validate.yaml").read_text())["jobs"]["lives"]
    commands = " ".join(step.get("run", "") for step in push["steps"])
    assert "tests_sim gate" in commands
    assert "tests_sim card" in commands
    checkout = next(step for step in push["steps"] if "checkout@" in step.get("uses", ""))
    assert checkout["with"]["fetch-depth"] == 0, "the gate needs the release tags"
    night = yaml.safe_load(Path(".github/workflows/nightly-lives.yaml").read_text())
    assert "schedule" in night[True]
    commands = " ".join(step.get("run", "") for step in next(iter(night["jobs"].values()))["steps"])
    assert "--shrink" in commands
    assert "--start" in commands
    assert "--remix" in commands


def _mutmut_config() -> dict:
    return tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["tool"][
        "mutmut"
    ]


def test_mutation_workflow_is_a_single_job_without_a_matrix() -> None:
    """One job, no legs: per-leg target and killer lists cannot come back."""
    doc = yaml.safe_load(_MUTATION_WORKFLOW.read_text(encoding="utf-8"))
    jobs = doc["jobs"]
    assert len(jobs) == 1, "expected a single mutation job"
    job = next(iter(jobs.values()))
    assert "strategy" not in job, "mutation targets/tests belong in [tool.mutmut]"


def test_mutmut_targets_are_config_not_workflow_flags() -> None:
    """The selection lives in `[tool.mutmut]`, and every path in it exists."""
    config = _mutmut_config()
    for path in config["source_paths"] + config["only_mutate"]:
        assert Path(path).exists(), f"[tool.mutmut] names a missing path: {path}"
    for arg in config["pytest_add_cli_args"]:
        if arg.startswith("--ignore="):
            target = arg.removeprefix("--ignore=")
            assert Path(target).is_file(), f"ignored test file is gone: {target}"


def test_only_calculations_are_mutated() -> None:
    """Behaviour over time belongs to tests_sim/; mutants there cost hours and
    were killed by tests that pin lines, not by tests that find regressions."""
    config = _mutmut_config()
    assert sorted(Path(path).name for path in config["only_mutate"]) == [
        "meter_guard.py", "sensor_definitions.py", "utils.py",
    ]


def test_mutation_baseline_is_one_survivor_ratchet() -> None:
    """A single observed number; the per-leg keys belonged to the matrix."""
    import json

    baseline = json.loads(_MUTATION_BASELINE.read_text(encoding="utf-8"))
    keys = {k for k in baseline if not k.startswith("_")}
    assert keys == {"survivors"}, f"unexpected baseline keys: {sorted(keys)}"
    assert isinstance(baseline["survivors"], int) and baseline["survivors"] >= 0


# The weekly schedule only fires on the default branch, so without this step the
# run would measure `main` while the tests evolve on `rc`.
_BRANCH_STEP = "Pick the branch the tests live on"


def _branch_step_script() -> str:
    doc = yaml.safe_load(_MUTATION_WORKFLOW.read_text(encoding="utf-8"))
    steps = next(iter(doc["jobs"].values()))["steps"]
    matches = [k for k, step in enumerate(steps) if step.get("name") == _BRANCH_STEP]
    assert len(matches) == 1, f"expected one {_BRANCH_STEP!r} step"
    first_use = next(
        k for k, step in enumerate(steps) if "mutmut" in step.get("run", "")
    )
    assert matches[0] < first_use, "the branch must be chosen before mutmut installs or runs"
    assert "checkout" in steps[matches[0] - 1].get("uses", ""), (
        "the branch is chosen right after the default checkout"
    )
    return steps[matches[0]]["run"]


def _run_branch_step(tmp_path: Path, *, with_rc: bool) -> dict[str, str]:
    """Run the workflow's own script in a clone of a real (local) remote."""
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
    }

    def git(cwd: Path, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
        ).stdout.strip()

    origin, seed, work = tmp_path / "origin.git", tmp_path / "seed", tmp_path / "work"
    origin.mkdir()
    git(origin, "init", "-q", "--bare", "-b", "main")
    seed.mkdir()
    git(seed, "init", "-q", "-b", "main")
    git(seed, "remote", "add", "origin", str(origin))
    (seed / "f").write_text("main\n")
    git(seed, "add", "f")
    git(seed, "commit", "-q", "-m", "main")
    git(seed, "push", "-q", "origin", "main")
    shas = {"main": git(seed, "rev-parse", "HEAD"), "rc": ""}
    if with_rc:
        git(seed, "checkout", "-q", "-b", "rc")
        (seed / "f").write_text("rc\n")
        git(seed, "commit", "-q", "-am", "rc")
        git(seed, "push", "-q", "origin", "rc")
        shas["rc"] = git(seed, "rev-parse", "HEAD")
    # The runner's checkout: default branch, shallow, no stored credentials.
    git(tmp_path, "clone", "-q", "--depth=1", "--branch", "main", f"file://{origin}", "work")
    subprocess.run(["bash", "-e", "-c", _branch_step_script()], cwd=work, env=env, check=True)
    shas["head"] = git(work, "rev-parse", "HEAD")
    return shas


def test_mutation_run_uses_rc_when_it_exists(tmp_path: Path) -> None:
    shas = _run_branch_step(tmp_path, with_rc=True)
    assert shas["head"] == shas["rc"] != shas["main"]


def test_mutation_run_falls_back_to_the_default_branch_without_rc(tmp_path: Path) -> None:
    shas = _run_branch_step(tmp_path, with_rc=False)
    assert shas["head"] == shas["main"]


def _internal_doc_patterns_from_gitignore() -> list[str]:
    """The internal-doc block of .gitignore, read as data.

    Bounded by its own header comment and the first blank line after it, so a
    pattern added to that block is picked up here with no edit.
    """
    lines = Path(".gitignore").read_text(encoding="utf-8").splitlines()
    start = next(
        k for k, line in enumerate(lines) if line.startswith("# Internal/private docs")
    )
    patterns = []
    for line in lines[start + 1:]:
        if not line.strip():
            break
        if not line.startswith("#"):
            patterns.append(line.strip())
    return patterns


def _leak_guard_expression(name: str) -> str:
    """One of the deny expressions, read from the script that owns it.

    The list moved out of the workflow and into `.github/leak-guard.sh` on
    2026-09-06 (a generated copy of the canonical leak-guard.sh). Reading it
    from wherever it lives today is the point: a test anchored to the old
    location stopped checking anything at all when the list moved.
    """
    script = Path(".github/leak-guard.sh").read_text(encoding="utf-8")
    match = re.search(rf"^{name}='([^']+)'", script, re.M)
    assert match is not None, f"leak-guard.sh must define {name}"
    return match.group(1)


def _guard_matches(expression: str, sample: str) -> bool:
    """Ask the guard's own engine, not Python's.

    `scan()` classifies with `grep -iE`, so the match is case-INSENSITIVE ERE.
    Python's `re.search` would answer this question differently for two of the
    classes .gitignore lists — `AUDIT_FINDINGS*.md` and `*_PLAN.md` are matched
    only by the `-i`.
    """
    return subprocess.run(
        ["grep", "-iE", expression],
        input=f"{sample}\n", capture_output=True, text=True, check=False,
    ).returncode == 0


def test_leak_guard_denies_every_internal_doc_class_gitignore_lists() -> None:
    """The guard and `.gitignore` must name the same classes.

    .gitignore is the fast pre-flight; the guard is the control, because it
    "cannot be bypassed by a local --no-verify or a force-push" — its own words.
    A class the guard does not know is protected only by the bypassable half of
    the pair, which is the wrong way round.

    The samples are DERIVED from .gitignore, not hand-typed. This test exists
    because a round found `*.local.md` listed in .gitignore and missing from the
    guard; a fixed sample list pins today's state and cannot catch the next one
    — the same defect wearing a different filename. It checks BEHAVIOUR (the
    real expression, through the real matcher, with the real case rules) rather
    than the shape of the file the expression happens to live in.
    """
    workflow = Path(".github/workflows/leak-guard.yml").read_text(encoding="utf-8")
    assert ".github/leak-guard.sh" in workflow, (
        "the workflow must invoke the checker script — an expression nothing "
        "calls guards nothing"
    )
    internal_re = _leak_guard_expression("INTERNAL_RE")
    allow_re = _leak_guard_expression("ALLOW_RE")

    patterns = _internal_doc_patterns_from_gitignore()
    assert len(patterns) >= 7, (
        f"only {len(patterns)} patterns found in .gitignore's internal-doc block "
        "— its header comment or terminating blank line moved"
    )

    for pattern in patterns:
        if not (pattern.endswith("/") or pattern.endswith(".md")):
            continue  # non-document artifacts are not this guard's job
        sample = (
            f"{pattern}notes.md" if pattern.endswith("/") else pattern.replace("*", "x")
        )
        # `scan()` drops ALLOW_RE hits BEFORE classifying, so an exempted sample
        # would pass this test while leaking in production.
        assert not _guard_matches(allow_re, sample), (
            f"{sample!r} is exempted by the guard's ALLOW_RE, so the INTERNAL_RE "
            "check below would be vacuous"
        )
        assert _guard_matches(internal_re, sample), (
            f".gitignore lists {pattern!r} as an internal-doc class but the leak "
            f"guard would let {sample!r} through — add it to INTERNAL_RE in "
            "the canonical leak-guard.sh and re-run sync-leak-guard.sh"
        )
