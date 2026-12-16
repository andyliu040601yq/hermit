"""Check the Code plugin on every prepare, including reuse. Harbor's task lock covers only individual tasks."""
import hashlib
from pathlib import Path

from hermit.harbor.dataset import digest

DATASET_SHA256 = "9f129b518d994d417acad0440c6e8c0727a96c2e3491a11263cc81da41b3967f"
SHARED_DIGEST = "d34bb48890aecd02a2ff2eb9d7aa44e9d65592ffe5f7e95e67396e69c7988425"


def check_release(tasks: Path) -> None:
    root = tasks.parent
    if hashlib.sha256((root / "dataset.toml").read_bytes()).hexdigest() != DATASET_SHA256:
        raise ValueError("unexpected WorkBuddy Code dataset.toml")
    if digest(root / "shared") != SHARED_DIGEST:
        raise ValueError("unexpected WorkBuddy Code shared verifier")
