"""Prepare the locked, practice-balanced subset of Harvey LAB v1.4.0 for Harbor."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import random
import shutil
import subprocess
import tempfile

from hermit.harbor import dataset
from hermit.task.directory import write_task

HERE = Path(__file__).resolve().parent
REPO = "https://github.com/harveyai/harvey-labs"
TAG = "v1.4.0"
COMMIT = "580611b6af43152162546fffad8b0143938a397f"
SOURCE = {"ref": f"{REPO}@{COMMIT}:tasks", "release": TAG, "seed": 42, "per_area": 10}


def sample(paths):
    """Two train, one validation and seven test matters per area. Take at most one scenario of a task."""
    areas = defaultdict(list)
    for path in paths:
        area = path.parts[0]
        # The release's 24 practice areas + contracts. The shared DMS and the large diligence rooms are separate.
        if area not in {"firm-knowledge", "diligence"}:
            areas[area].append(path)
    rng = random.Random(SOURCE["seed"])
    selected = {}
    splits = {"train": [], "val": [], "test": []}
    for area, candidates in sorted(areas.items()):
        candidates.sort()
        rng.shuffle(candidates)
        families = {}
        for path in candidates:
            family = path.parent if path.name.startswith("scenario-") else path
            families.setdefault(family, path)
        if len(families) < SOURCE["per_area"]:
            raise ValueError(f"too few distinct tasks in {area}")
        for i, path in enumerate(list(families.values())[:SOURCE["per_area"]]):
            name = f"lab-{area}-" + hashlib.sha256(path.as_posix().encode()).hexdigest()[:12]
            selected[name] = path
            split = "train" if i < 2 else "val" if i == 2 else "test"
            splits[split].append(name)
    splits["smoke"] = splits["val"][:1]
    return selected, splits


def checkout(repo: Path, download: bool):
    if download:
        subprocess.run(["git", "clone", "--quiet", "--depth=1", "--filter=blob:none", "--no-checkout",
                        "--branch", TAG, REPO, str(repo)], check=True)
    git = ["git", "-C", str(repo)]
    if subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip() != COMMIT:
        raise ValueError(f"expected Harvey LAB {TAG} at {COMMIT}")
    if not download and subprocess.check_output([*git, "status", "--porcelain", "--ignored", "--", "tasks"]):
        raise ValueError("use a clean checkout of Harvey LAB")
    files = subprocess.check_output([*git, "ls-tree", "-rz", "--name-only", "HEAD:tasks"]).decode().split("\0")
    selected, splits = sample(Path(f).parent for f in files if f.endswith("/task.json"))
    if download:
        subprocess.run([*git, "sparse-checkout", "set", "--cone", "--stdin"], check=True, text=True,
                       input="".join(f"tasks/{path}\n" for path in selected.values()))
        subprocess.run([*git, "checkout", "--quiet", "--detach", COMMIT], check=True)
    return selected, splits


def convert(src: Path, dest: Path, area: str):
    task = json.loads((src / "task.json").read_text(encoding="utf-8"))
    if task.get("docs_dir") or not task["instructions"].strip() or not task["criteria"]:
        raise ValueError(f"expected a self-contained LAB task in {src}")
    instruction = (task["instructions"].strip() + "\n\nRead the input documents in /workspace/documents (read-only). "
                   "Use /workspace/scratch for intermediate work. Save the deliverables in /workspace/output.")
    # Contracts name the files in the instructions alone. Never infer a filename from a criterion.
    if task.get("deliverables"):
        instruction += "\n\nRequired filenames\n" + "\n".join(f"- {f}" for f in task["deliverables"].values())
    resources = {"cpus": 2, "memory_mb": 4096, "build_timeout_sec": 1200}
    write_task(dest, instruction, metadata={"practice_area": area},
               environment={**resources, "network_mode": "no-network"},
               agent={"user": "agent", "timeout_sec": 3600, "network_mode": "allowlist",
                      "allowed_hosts": ["chatgpt.com", "auth.openai.com"]},
               verifier={"environment_mode": "separate", "timeout_sec": 3600,
                         "environment": {**resources, "network_mode": "allowlist",
                                         "allowed_hosts": ["api.anthropic.com", "api.openai.com"]},
                         "env": {"ANTHROPIC_API_KEY": "${LAB_ANTHROPIC_API_KEY:-}",
                                 "OPENAI_API_KEY": "${LAB_OPENAI_API_KEY:-}", "LAB_JUDGES": "${LAB_JUDGES:-dual}"}})
    # write_task writes tables. Harbor declares collected artifacts at the root.
    toml = dest / "task.toml"
    toml.write_text('artifacts = ["/workspace/output"]\n' + toml.read_text())
    env = dest / "environment"
    shutil.copytree(src / "documents", env / "documents")
    shutil.copyfile(HERE / "Dockerfile", env / "Dockerfile")
    tests = dest / "tests"
    tests.mkdir()
    for name in ("test.sh", "grade.py"):
        shutil.copyfile(HERE / "verifier" / name, tests / name)
    (tests / "test.sh").chmod(0o755)
    rubric = {k: task[k] for k in ("title", "criteria")}
    (tests / "rubric.json").write_text(json.dumps(rubric) + "\n")


def prepare(source: Path | None, relock: bool):
    lock = HERE / "dataset.lock"
    tasks = HERE / "tasks"
    with tempfile.TemporaryDirectory(prefix=".prepare-", dir=HERE) as tmp:
        stage = Path(tmp)
        repo = source or stage / "lab"
        selected, splits = checkout(repo, download=source is None)
        for name, path in selected.items():
            convert(repo / "tasks" / path, stage / "tasks" / name, path.parts[0])
        expected = dataset.lock_of(stage / "tasks", source=SOURCE)
        if relock:
            (stage / "dataset.lock").write_text(json.dumps(expected, indent=1) + "\n")
        else:
            recorded = json.loads(lock.read_text())
            if any(recorded.get(k) != expected[k] for k in ("schema", "source", "tasks")):
                raise ValueError("prepared LAB tasks differ from dataset.lock")
        if relock:
            (stage / "splits").mkdir()
        for name, ids in splits.items():
            path = Path("splits") / f"{name}.txt"
            text = "".join(f"{i}\n" for i in ids)
            if relock:
                (stage / path).write_text(text)
            elif (HERE / path).read_text() != text:
                raise ValueError(f"prepared LAB split differs from {path}")
        dataset.write_jsonl(dataset.index(stage / "tasks"), stage / "tasks.jsonl")
        if tasks.exists():
            tasks.rename(stage / "previous")
        try:
            (stage / "tasks").rename(tasks)
        except OSError:
            if (stage / "previous").exists():
                (stage / "previous").rename(tasks)
            raise
        (stage / "tasks.jsonl").replace(HERE / "tasks.jsonl")
        if relock:
            (stage / "dataset.lock").replace(lock)
            (HERE / "splits").mkdir(exist_ok=True)
            for path in (stage / "splits").iterdir():
                path.replace(HERE / "splits" / path.name)
    print(f"Prepared {len(selected)} Harvey LAB {TAG} tasks in {tasks}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help=f"existing clean Harvey checkout at {COMMIT} (default: sparse clone)")
    parser.add_argument("--relock", action="store_true", help="regenerate the tracked lock and splits after a change")
    args = parser.parse_args()
    prepare(args.source, args.relock)
