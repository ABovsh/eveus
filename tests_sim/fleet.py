"""Many lives at once, against the working tree or any released version."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event
from typing import Any

REPO = Path(__file__).resolve().parents[1]
Plan = Result = dict[str, Any]


def integration_at(revision: str | None) -> Path:
    """A folder with the integration as it was at a tag; None is the working tree."""
    if revision is None:
        return REPO
    commit = subprocess.run(
        ["git", "rev-parse", "--verify", f"{revision}^{{commit}}"],
        cwd=REPO, check=True, capture_output=True, text=True,
    ).stdout.strip()
    folder = Path(tempfile.gettempdir()) / "eveus-sim" / commit
    if not folder.exists():
        archive = subprocess.run(
            ["git", "archive", commit, "custom_components"], cwd=REPO, check=True, capture_output=True
        ).stdout
        folder.parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder.parent) as fresh:
            with tarfile.open(fileobj=io.BytesIO(archive)) as files:
                files.extractall(fresh, filter="data")
            Path(fresh).chmod(0o755)
            Path(fresh).replace(folder)
            Path(fresh).mkdir()
    return folder


class Fleet:
    """Simulator processes for one version of the integration, kept warm."""

    def __init__(self, revision: str | None = None, jobs: int | None = None) -> None:
        self._integration = integration_at(revision)
        self._jobs = jobs or os.cpu_count() or 1
        self._idle: list[subprocess.Popen] = []

    def __enter__(self) -> Fleet:
        return self

    def __exit__(self, *_exc) -> None:
        for process in self._idle:
            process.stdin.close()
        for process in self._idle:
            process.wait(30)
        self._idle.clear()

    def _start(self) -> subprocess.Popen:
        return subprocess.Popen(
            [sys.executable, "-m", "tests_sim.worker", str(self._integration)],
            cwd=REPO, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )

    def run(
        self, plans: list[Plan], enough: Callable[[Result], bool] | None = None
    ) -> list[Result | None]:
        """Results in the order of the plans; None after one that was ``enough``."""
        queue: SimpleQueue[int] = SimpleQueue()
        for index in range(len(plans)):
            queue.put(index)
        results: list[Result | None] = [None] * len(plans)
        found = Event()

        def lane() -> None:
            process = self._idle.pop() if self._idle else self._start()
            while not found.is_set():
                try:
                    index = queue.get_nowait()
                except Empty:
                    break
                process.stdin.write(json.dumps(plans[index]) + "\n")
                process.stdin.flush()
                line = process.stdout.readline()
                if not line:
                    raise RuntimeError(f"the simulator died on {json.dumps(plans[index])}")
                results[index] = json.loads(line)
                if any(failure["kind"] == "crashed" for failure in results[index]["failures"]):
                    # What a broken-off Home Assistant leaves behind must not reach the next life.
                    process.kill()
                    process.communicate()
                    process = self._start()
                if enough and enough(results[index]):
                    found.set()
            self._idle.append(process)

        jobs = min(self._jobs, len(plans))
        with ThreadPoolExecutor(max(jobs, 1)) as pool:
            for done in [pool.submit(lane) for _ in range(jobs)]:
                done.result()
        return results


def run_lives(plans: list[Plan], revision: str | None = None, *, jobs: int | None = None) -> list[Result]:
    with Fleet(revision, jobs) as fleet:
        return fleet.run(plans)
