"""Harvey task preparation from a synthetic Git tree, Harbor verdict handling and LAB 1.4.0 with fixture judges."""
from collections import Counter
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib

import pytest

from examples.harvey_lab.utils import judge, prepare
from hermit.common import RunOutput
from hermit.config import Config
from hermit.environment.harbor import HarborEnvironments
from hermit.harbor import dataset
from hermit.task.verify import Unscored

UTILS = prepare.HERE
BASELINE = UTILS.parent / "baseline/codex.yaml"


def test_the_codex_baseline_tests_seven_of_ten_locked_tasks_in_every_area():
    cfg = Config.load(BASELINE)
    assert cfg["agent"]["name"] == "codex"
    assert cfg["agent"]["params"]["web_search"] is False
    assert cfg["agent"]["params"]["version"] == "0.177.3"
    assert (cfg["judge"]["path"], cfg["judge"]["name"]) == ("../utils/judge.py", "score")
    lock = json.loads((UTILS / "dataset.lock").read_text())
    assert lock["source"] == prepare.SOURCE
    ids = []
    for split, count in (("train", 2), ("val", 1), ("test", 7)):
        names = cfg.path(cfg["data"][split]).read_text().split()
        assert len(names) == count * 25
        assert set(Counter(name.rsplit("-", 1)[0] for name in names).values()) == {count}
        ids.extend(names)
    assert len(set(ids)) == len(ids) and set(ids) == lock["tasks"].keys()
    smoke = (UTILS / "splits/smoke.txt").read_text().split()
    assert len(smoke) == 1 and smoke[0] in (UTILS / "splits/val.txt").read_text().split()


def test_sampling_ignores_input_order_and_keeps_sibling_scenarios_out_of_other_splits():
    paths = [Path("contracts/area") / str(i) / f"scenario-{j}" for i in range(10) for j in range(3)]
    selected, splits = prepare.sample(paths)
    assert (selected, splits) == prepare.sample(reversed(paths))
    assert len(selected) == len({path.parent for path in selected.values()}) == 10
    assert [len(splits[k]) for k in ("train", "val", "test")] == [2, 1, 7]


def test_preparation_checks_the_source_private_rubric_documents_and_splits_before_install(tmp_path, monkeypatch):
    repo, utils = tmp_path / "lab", tmp_path / "utils"
    utils.mkdir()
    shutil.copytree(UTILS / "verifier", utils / "verifier")
    shutil.copyfile(UTILS / "Dockerfile", utils / "Dockerfile")
    monkeypatch.setattr(prepare, "HERE", utils)
    for i in range(10):
        matter = repo / "tasks" / "tax" / str(i)
        (matter / "documents").mkdir(parents=True)
        (matter / "documents/input.txt").write_text("source")
        task = {"title": "private title", "instructions": f"Write memo {i}", "tags": ["private tag"],
                "criteria": [{"id": "1", "title": "private check", "match_criteria": "private rubric"}]}
        if i:  # Some tasks specify the deliverables only in their instructions.
            task["deliverables"] = {"memo.docx": "memo.docx"}
        (matter / "task.json").write_text(json.dumps(task))
    git = ["git", "-C", str(repo), "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid"]
    for cmd in (["init", "-q"], ["add", "tasks"], ["commit", "-qm", "fixture"]):
        subprocess.run([*git, *cmd], check=True)
    with pytest.raises(ValueError, match="expected Harvey LAB"):
        prepare.prepare(repo, relock=True)
    monkeypatch.setattr(prepare, "COMMIT", subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip())
    monkeypatch.setenv("LAB_OPENAI_API_KEY", "private credential")
    prepare.prepare(repo, relock=True)
    prepare.prepare(repo, relock=False)
    rows = (utils / "tasks.jsonl").read_text()
    assert "private" not in rows and "API_KEY" not in rows
    assert rows.count("memo.docx") == 9 and rows.count("Write memo") == 10
    tasks = utils / "tasks"
    name = (utils / "splits/test.txt").read_text().split()[0]
    toml = (tasks / name / "task.toml").read_text()
    cfg = tomllib.loads(toml)
    assert "private" not in toml
    assert cfg["artifacts"] == ["/workspace/output"] and cfg["agent"]["user"] == "agent"
    assert cfg["verifier"]["environment_mode"] == "separate"
    assert cfg["verifier"]["env"]["OPENAI_API_KEY"] == "${LAB_OPENAI_API_KEY:-}"
    assert "api.openai.com" not in cfg["agent"]["allowed_hosts"]
    assert cfg["verifier"]["environment"]["allowed_hosts"] == ["api.anthropic.com", "api.openai.com"]
    env = tasks / name / "environment"
    assert (env / "documents/input.txt").read_text() == "source"
    assert set(p.name for p in env.iterdir()) == {"Dockerfile", "documents"}
    rubric = tasks / name / "tests/rubric.json"
    assert "private rubric" in rubric.read_text()
    assert dataset.check_lock(tasks, utils / "dataset.lock") == []
    rubric.write_text("{}")
    assert dataset.check_lock(tasks, utils / "dataset.lock") == [f"task changed since the lock: {name}"]
    (utils / "Dockerfile").write_text("changed recipe")
    with pytest.raises(ValueError, match="dataset.lock"):
        prepare.prepare(repo, relock=False)
    assert rubric.read_text() == "{}"
    shutil.copyfile(UTILS / "Dockerfile", utils / "Dockerfile")
    (utils / "splits/test.txt").write_text("")
    with pytest.raises(ValueError, match="split"):
        prepare.prepare(repo, relock=False)


def test_a_verifier_failure_or_lost_artifact_is_unscored_but_no_deliverable_scores_zero(tmp_path):
    cfg = Config.load(BASELINE)
    settings = dict(cfg["environment"]["harbor"], harbor=sys.executable, jobs_dir=str(tmp_path))
    harbor = HarborEnvironments(settings, base=cfg.base)

    def read(**result):
        verified = harbor.verdict(dict(result, trial_dir=str(tmp_path)))
        return judge.score({}, RunOutput(output=None, extra={"verified": verified}))

    for result in ({"rewards": {"grading_error": 1}}, {"exception": {"type": "VerifierTimeoutError"}},
                   {"exception": {"type": "RewardFileNotFoundError"}}):
        with pytest.raises(Unscored):
            read(**result)
    (tmp_path / "artifacts").mkdir()
    manifest = tmp_path / "artifacts/manifest.json"
    manifest.write_text('[{"source":"/workspace/output","status":"failed"}]')
    with pytest.raises(Unscored):
        read(rewards={"reward": 0})
    manifest.write_text('[{"source":"/workspace/output","status":"ok"}]')
    assert read(rewards={"reward": 0}).score == 0
    assert read(rewards={"reward": 0.5}).extra["passed"] is False
    assert read(rewards={"reward": 1}).extra["passed"] is True


def test_lab_scores_complete_judgments_only_and_returns_aggregates(tmp_path, monkeypatch):
    """Use the release wheel when installed. Replace just Judge.evaluate_from_file, before any provider call."""
    pytest.importorskip("lab_core", reason="requires the optional Harvey LAB v1.4.0 wheel")
    from examples.harvey_lab.utils.verifier.grade import Judge, grade

    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    monkeypatch.setenv("LAB_JUDGES", "dual")
    rubric = {"title": "Matter", "criteria": [
        {"id": str(i), "title": f"Check {i}", "match_criteria": "private", "deliverables": ["memo.md"]}
        for i in range(2)]}
    output = tmp_path / "output"
    output.mkdir()
    calls = []

    def evaluate(self, prompt_name, variables):
        calls.append(self.model)
        assert prompt_name == "rubric_criterion" and variables["task_description"] == "Matter"
        assert "memo content" in variables["agent_output"]
        passed = self.model == "claude-sonnet-4-6" or variables["criterion_title"] == "Check 0"
        return {"verdict": "pass" if passed else "fail", "reasoning": "private"}

    monkeypatch.setattr(Judge, "evaluate_from_file", evaluate)
    assert grade(rubric, tmp_path)["reward"] == 0 and not calls
    (output / "memo.md").write_text("memo content")
    assert grade(rubric, tmp_path) == {"reward": 0.5, "all_pass": 0, "n_judges": 2, "n_passed": 3,
                                      "n_criteria": 4, "criterion_pass_rate": 0.75}
    monkeypatch.delenv("OPENAI_API_KEY")
    with pytest.raises(ValueError, match="credentials"):
        grade(rubric, tmp_path)
    monkeypatch.setenv("LAB_JUDGES", "claude-sonnet-4-6")
    assert grade(rubric, tmp_path)["reward"] == 1
    monkeypatch.setattr(Judge, "evaluate_from_file", lambda *args, **kwargs: {"reasoning": "no verdict"})
    with pytest.raises(RuntimeError, match="incomplete"):
        grade(rubric, tmp_path)
