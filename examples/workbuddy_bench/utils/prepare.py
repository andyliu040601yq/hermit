"""Prepare the reviewed WorkBuddy Code tasks with Hermit's Harbor downloader, lock, index and smoke rows."""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import random
import shutil
import tarfile
import tempfile
import urllib.request

from hermit.harbor import dataset

HERE = Path(__file__).resolve().parent
REVISION = "3e8ad839685c589d83a1dd60fe2d15eabb75f27a"
ROOT = "wb-bench-code-v1.0"
URL = f"https://huggingface.co/datasets/tencent/workbuddy-bench/resolve/{REVISION}/{ROOT}.tar.gz"
SHA256 = "f60394e44341f45f66af17ba69efc51ceadc61f17c08aa89e4af35b51f6f34e1"


def public_task(row: dict) -> dict:
    """Keep the standard Harbor fields, dropping source commits, PR links and other solution metadata."""
    return {k: v for k, v in row.items() if k != "metadata"}


def extract(archive, out: Path, names: set[str]) -> Path:
    """Read only regular files of reviewed tasks and the shared Code verifier. Never unpack a workspace here."""
    if hashlib.file_digest(archive, "sha256").hexdigest() != SHA256:
        raise ValueError("WorkBuddy Code archive SHA-256 mismatch")
    archive.seek(0)
    tasks = out / "workbuddy-code"
    with tarfile.open(fileobj=archive, mode="r:gz") as tar:
        for member in tar:
            if member.isdir():
                continue
            root, *parts = member.name.split("/")
            if root != ROOT or not member.isfile() or any(p in {"", ".", ".."} for p in parts):
                raise ValueError(f"unexpected archive entry: {member.name}")
            if parts == ["dataset.toml"] or parts[:2] == ["shared", "verifier"]:
                path = out.joinpath(*parts)
            elif len(parts) >= 3 and parts[0] == "tasks" and parts[1] in names and parts[2] in {
                "instruction.md", "task.toml", "environment", "tests"
            }:
                path = tasks.joinpath(*parts[1:])
            else:
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(member) as source, path.open("xb") as dest:
                shutil.copyfileobj(source, dest)
            if member.mode & 0o100:
                path.chmod(0o755)
    if {t.name for t in dataset.task_dirs(tasks)} != names:
        raise ValueError("missing reviewed WorkBuddy Code tasks")
    for task in dataset.task_dirs(tasks):
        isolate(task)
    return tasks


def isolate(task: Path) -> None:
    """Apply once in the partial download. Preserve the public setup phase needed to install CLIs."""
    config = task / "task.toml"
    text = config.read_text()
    for section in ("agent", "verifier"):
        text = text.replace(f"[{section}]\n", f'[{section}]\nnetwork_mode = "no-network"\n')
    config.write_text("# Hermit restricts agent and verifier networks.\n" + text)
    # The release's Compose overlay only adds a route to the host. No Code task needs it.
    env = task / "environment"
    (env / "docker-compose.yaml").unlink()
    # CompositeVerifier uploads this file to /environment after the agent stops.
    dockerfile = env / "Dockerfile"
    original = dockerfile.read_text()
    if "COPY scorer.py" in original:
        dockerfile.write_text(original.replace("COPY scorer.py /scorer/scorer.py",
                                               "# Hermit defers the scorer upload until verification."))


def grouped_split(tasks: Path, *, train: int, val: int, test: str, seed: int) -> dict[str, list[str]]:
    """Shuffle repository groups, filling each quota with whole groups in that order."""
    groups = defaultdict(list)
    for task in dataset.task_dirs(tasks):
        # The release uses both bare and owner-qualified names for the same repo, e.g. httpx and encode/httpx.
        repo = dataset.task_config(task)["metadata"]["repo"].rsplit("/", 1)[-1].casefold()
        groups[repo].append(task.name)
    remaining = sorted(groups)
    random.Random(seed).shuffle(remaining)
    result = {}
    for part, size in (("train", train), ("val", val)):
        chosen = []
        for repo in remaining.copy():
            if len(chosen) + len(groups[repo]) <= size:
                chosen.extend(groups[repo])
                remaining.remove(repo)
        if len(chosen) != size:
            raise ValueError(f"cannot fill {part} with whole repositories")
        result[part] = sorted(chosen)
    if test != "rest":
        raise ValueError("WorkBuddy Code assigns every remaining repository to test")
    result["test"] = sorted(name for repo in remaining for name in groups[repo])
    return result


def prepare(archive: Path | None = None, *, here: Path = HERE, data=None) -> dict:
    benchmark = here / "benchmark.yaml"
    # The committed lock doubles as the positive list of reviewed Code tasks, including on a fresh download.
    names = set(json.loads((here / "dataset.lock").read_text())["tasks"])

    def fetch(ref, out):
        if ref != "workbuddy-code@1.0":
            raise ValueError(f"unexpected dataset: {ref}")
        if archive is not None:
            with archive.open("rb") as source:
                return extract(source, out, names)
        with tempfile.TemporaryFile() as local:
            with urllib.request.urlopen(URL, timeout=120) as response:
                shutil.copyfileobj(response, local)
            local.seek(0)
            return extract(local, out, names)

    written = dataset.prepare(benchmark, download_fn=fetch, data=data)
    # Harbor shuffles individual tasks. Replace just those three lists, preserving its all and #0 smoke rows.
    parts = grouped_split(Path(written["tasks"]), **dataset.dataset_block(benchmark)["split"])
    for part, ids in parts.items():
        (here / "splits" / f"{part}.txt").write_text("".join(f"{i}\n" for i in ids))
    return written


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="local copy of the pinned Code archive for a fresh prepare")
    prepare(parser.parse_args().archive)
