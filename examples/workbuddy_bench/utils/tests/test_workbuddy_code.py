"""WorkBuddy Code preparation and eval settings, using a tiny archive in the v1.0 layout and no network or CLI."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import shutil
import sys
import tarfile

import pytest
import yaml

from hermit.config import Config
from hermit.harbor import dataset
from hermit.isolate import task_environments
from hermit.task.benchmark import Benchmark
from examples.workbuddy_bench.utils import prepare, smoke

HERE = Path(__file__).resolve().parents[1]


def archive_at(path, files):
    with tarfile.open(path, "w:gz") as tar:
        for name, body in files.items():
            info = tarfile.TarInfo(f"{prepare.ROOT}/{name}")
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))


@pytest.fixture
def release(tmp_path, monkeypatch):
    # Model the different repo spellings used in v1.0 and a task outside the reviewed set.
    here = tmp_path / "utils"
    here.mkdir()
    source = here / "code.tar.gz"
    repos = ["charlie", "api", "cli", "other", "http", "alpha", "bravo", "owner/Charlie", "web", "lib"]
    files = {"tasks/extra/task.toml": b"", "shared/verifier/plugin.py": b"# fixture", "dataset.toml": b"[dataset]"}
    names = {f"t{i}" for i in range(len(repos))}
    for i, repo in enumerate(repos):
        task = f"tasks/t{i}"
        files.update({
            f"{task}/instruction.md": b"Format a number",
            f"{task}/task.toml": (f'[metadata]\nrepo = "{repo}"\nsource_commit = "private"\n'
                                   '[verifier]\ntimeout_sec = 600\n[agent]\ntimeout_sec = 1800\n'
                                   '[environment]\nbuild_timeout_sec = 600\nnetwork_mode = "public"\n').encode(),
            f"{task}/environment/Dockerfile": b"FROM python\nCOPY scorer.py /scorer/scorer.py\n",
            f"{task}/environment/docker-compose.yaml": b"services: {}",
            f"{task}/environment/scorer.py": b"# private",
            f"{task}/tests/gold.patch": b"private",
            f"{task}/solution/solve.sh": b"private",
        })
    archive_at(source, files)
    monkeypatch.setattr(prepare, "SHA256", hashlib.sha256(source.read_bytes()).hexdigest())
    cfg = yaml.safe_load((HERE / "benchmark.yaml").read_text())
    cfg["dataset"].update(smoke=["t0"], split=dict(train=2, val=1, test="rest", seed=42))
    (here / "benchmark.yaml").write_text(yaml.safe_dump(cfg))
    shutil.copy(HERE / "prepare.py", here)
    # Pin the fixture and shared verifier exactly as for the real release.
    with source.open("rb") as archive:
        tasks = prepare.extract(archive, tmp_path / "reference", names)
    from examples.workbuddy_bench.utils import patches
    patch = (HERE / "patches.py").read_text()
    patch = patch.replace(patches.DATASET_SHA256, hashlib.sha256(files["dataset.toml"]).hexdigest())
    patch = patch.replace(patches.SHARED_DIGEST, dataset.digest(tasks.parent / "shared"))
    (here / "patches.py").write_text(patch)
    origin = dataset.source_of(cfg["dataset"])
    origin["patch"] = {"hook": cfg["dataset"]["patch"], "sha256": hashlib.sha256(patch.encode()).hexdigest()}
    (here / "dataset.lock").write_text(json.dumps(dataset.lock_of(tasks, source=origin)))
    return source, here, tmp_path / "cache"


def test_prepare_keeps_only_reviewed_tasks_and_hides_private_material_even_on_smoke_rows(release):
    source, here, data = release
    written = prepare.prepare(source, here=here, data=data)
    assert written["splits"] == {"all": 10, "train": 2, "val": 1, "test": 7, "smoke": 1}
    tasks = here / "tasks"
    assert tasks.is_symlink() and not (tasks / "extra").exists()
    task = tasks / "t0"
    assert not (task / "solution").exists()
    assert (task / "tests/gold.patch").read_bytes() == b"private"
    assert (task / "environment/scorer.py").is_file()
    assert "COPY scorer.py" not in (task / "environment/Dockerfile").read_text()
    assert not (task / "environment/docker-compose.yaml").exists()
    index = here / "tasks.jsonl"
    assert "private" not in index.read_text()
    bench = Benchmark.load(index, train=here / "splits/train.txt", val=here / "splits/val.txt",
                           test=here / "splits/test.txt")
    assert not bench.overlaps()
    assert bench.splits["train"] == ["t0", "t7"]  # same repo under bare and qualified names
    assert bench.splits["val"] == ["t9"]
    assert bench.tasks["t0#0"].public["rollout"] == 0
    for task in bench.tasks.values():
        assert not task.private and "metadata" not in task.public
        assert task.public["instruction"] == "Format a number"
        assert task.public["network"] == {"agent": "no-network", "verifier": "no-network"}
        assert task.public["agent_timeout_sec"] == 1800 and task.public["verifier_timeout_sec"] == 600
    before = [p.read_bytes() for p in sorted((here / "splits").iterdir())]
    assert prepare.prepare(here=here, data=data)["reused"]
    assert before == [p.read_bytes() for p in sorted((here / "splits").iterdir())]


@pytest.mark.parametrize("file", ["dataset.toml", "shared/verifier/plugin.py", "workbuddy-code/t1/tests/gold.patch"])
def test_cached_grader_changes_are_refused_before_writing_rows(release, file):
    source, here, data = release
    prepare.prepare(source, here=here, data=data)
    (data / file).write_bytes(b"changed")
    (here / "tasks.jsonl").unlink()
    with pytest.raises(ValueError):
        prepare.prepare(here=here, data=data)
    assert not (here / "tasks.jsonl").exists()


def test_a_bad_archive_is_refused_before_extracting_any_tasks(release):
    source, here, data = release
    source.write_bytes(b"wrong version")
    with pytest.raises(ValueError, match="SHA-256"):
        prepare.prepare(source, here=here, data=data)
    assert not data.exists() and not (here / "tasks").is_symlink()


def test_archive_paths_cannot_write_outside_the_partial_download(tmp_path, monkeypatch):
    archive = tmp_path / "bad.tar.gz"
    archive_at(archive, {"tasks/t0/tests/../../../../outside": b"bad"})
    monkeypatch.setattr(prepare, "SHA256", hashlib.sha256(archive.read_bytes()).hexdigest())
    with archive.open("rb") as source, pytest.raises(ValueError):
        prepare.extract(source, tmp_path / "out", {"t0"})
    assert not (tmp_path / "outside").exists()


def test_the_locked_code_split_covers_every_reviewed_task_once_with_separate_smoke_ids():
    lock = json.loads((HERE / "dataset.lock").read_text())
    block = dataset.dataset_block(HERE / "benchmark.yaml")
    assert block["ref"] == lock["source"]["ref"] == "workbuddy-code@1.0"
    assert block["split"] == {"train": 15, "val": 7, "test": "rest", "seed": 42}
    assert dataset.load_patch(block["patch"], HERE)[1] == lock["source"]["patch"]["sha256"]
    splits = {p.stem: p.read_text().splitlines() for p in (HERE / "splits").glob("*.txt")}
    train, val, test = (splits[k] for k in ("train", "val", "test"))
    assert (len(train), len(val), len(test)) == (15, 7, 52)
    assert sorted(train + val + test) == splits["all"] == sorted(lock["tasks"])
    assert splits["smoke"] == [f"{name}#0" for name in block["smoke"]]
    assert set(splits["smoke"]) == set(smoke.EXPECTED)
    assert set(block["smoke"]) <= set(train + val)
    assert all(not name.startswith("security_") for name in splits["all"])


@pytest.mark.parametrize("name", ["codex", "claude", "smoke"])
def test_eval_uses_the_native_composite_verifier_and_harbor_log_mounts(name, tmp_path):
    config = Config.load(HERE.parent / "baseline" / f"{name}.yaml")
    settings = config.data
    assert settings["judge"]["path"] == "hermit.task.verify" and settings["judge"]["name"] == "environment"
    assert settings["data"]["test"] == f"../utils/splits/{'smoke' if name == 'smoke' else 'test'}.txt"
    settings["environment"]["harbor"].update(harbor=sys.executable, jobs_dir=str(tmp_path))
    harbor = task_environments(config)
    request = harbor.start_request(tmp_path / "task", tmp_path, "trial")
    assert request["verifier"] == {"import_path": "workbuddy_bench.judge:CompositeVerifier"}
    assert request["environment"]["kwargs"]["auto_mounting"] is True
    assert "override_timeout_sec" not in request["agent"]
    assert harbor.pass_reward is None and harbor.reward_key == "reward"
    if name == "smoke":
        assert not harbor.allowed_hosts and settings["agent"]["name"] == "../utils/smoke.py:run"
    else:
        from hermit.agent.acting.workspace import base_agent
        assert "remote" in base_agent(name, settings["agent"]["params"]).isolations
        assert settings["agent"]["params"]["web_search"] is False
        assert harbor.allowed_hosts


def test_smoke_rejects_a_judge_error_even_when_harbor_reports_success(tmp_path):
    # Reduced results.jsonl and score.json from Hermit's Harbor 0.25 trial with the v1.0 composite verifier.
    results = tmp_path / "results.jsonl"
    rows = []
    for name, reward in smoke.EXPECTED.items():
        trial = tmp_path / name
        (trial / "verifier").mkdir(parents=True)
        score = trial / "verifier/score.json"
        score.write_text(json.dumps({"reward": reward, "test_status": "partial_pass"}))
        rows.append({"id": name, "status": "ok", "outcome": {"status": "ok"},
                     "judge": {"score": reward, "extra": {"trial_dir": str(trial)}}})
    results.write_text("".join(json.dumps(row) + "\n" for row in rows))
    smoke.check(results)
    score.write_text(json.dumps({"reward": 0, "test_status": "judge_error"}))
    with pytest.raises(ValueError):
        smoke.check(results)
