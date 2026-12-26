"""Put a blueprint where the test's Home Assistant looks for it."""
from __future__ import annotations

import os
import shutil
from pathlib import Path


def install(source: Path, target: Path) -> None:
    """Whole at once: test processes share the folder, and one must never read
    the empty file that another has just begun to copy."""
    part = target / f"{source.name}.{os.getpid()}.part"
    shutil.copy(source, part)
    part.replace(target / source.name)
