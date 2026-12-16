"""Opt-in Docker trial through hermit eval, Harbor and LAB's real scorer with a scripted agent and fixture judges."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml

from examples.harvey_lab.utils import prepare
from hermit.common import RunOutput
from hermit.harbor import dataset


def act(task, adapter, environment):
    assert "private-check" not in str(task)
    probe = environment.exec("""set -eu
test "$(id -un)" = agent
test "$(codex --version)" = "codex-cli 0.177.3"
test ! -e /tests/rubric.json
test -z "${LAB_OPENAI_API_KEY-}${LAB_ANTHROPIC_API_KEY-}${ANTHROPIC_API_KEY-}${OPENAI_API_KEY-}"
test "$(cat documents/input.txt)" = sample
test ! -w documents/input.txt
test ! -w documents
test ! -w /workspace
test -z "$(ls -A output)"
python -c 'import docx; d = docx.Document(); d.add_paragraph("sample memo"); d.save("output/memo.docx")'
touch scratch/agent-only
""")
    assert probe.code == 0, probe.output
    return RunOutput(output="submitted", cost_usd=0, tokens=0)


# Override only the provider boundary in the verifier. A real .docx goes through score_rubric and pandoc.
FIXTURE = """
import runpy
from pathlib import Path
from lab_core.evaluation.judge import Judge

def evaluate(self, prompt_name, variables):
    assert prompt_name == "rubric_criterion"
    assert variables["match_criteria"] == "private-check"
    assert "sample memo" in variables["agent_output"]
    assert not Path("/workspace/scratch/agent-only").exists()
    if variables["criterion_title"] == "outage":
        raise RuntimeError("private-reason")
    return {"verdict": "pass" if self.model == "gpt-5.5" else "fail", "reasoning": "private-reason"}

Judge.evaluate_from_file = evaluate
runpy.run_path("/tests/grade.py", run_name="__main__")
"""


@pytest.mark.integration
@pytest.mark.parametrize("outage", [False, True])
def test_a_fresh_verifier_grades_only_collected_files_and_keeps_the_rubric_private(tmp_path, outage):
    harbor = Path("~/.cache/hermit/harbor-venv/bin/harbor").expanduser()
    if not harbor.exists() or not shutil.which("docker"):
        pytest.skip("requires Harbor 0.25.0 and Docker")
    src = tmp_path / "source"
    (src / "documents").mkdir(parents=True)
    (src / "documents/input.txt").write_text("sample")
    (src / "task.json").write_text(json.dumps({
        "title": "Matter", "instructions": "Write a memo", "deliverables": {"memo.docx": "memo.docx"},
        "criteria": [{"id": "1", "title": "outage" if outage else "Criterion", "match_criteria": "private-check",
                      "deliverables": ["memo.docx"]}]}))
    task = tmp_path / "tasks" / "hermit-lab-fixture"
    prepare.convert(src, task, "fixture")
    tests = task / "tests"
    (tests / "fixture.py").write_text(FIXTURE)
    script = tests / "test.sh"
    script.write_text(script.read_text().replace("/tests/grade.py", "/tests/fixture.py"))
    dataset.write_jsonl(dataset.index(task.parent), tmp_path / "tasks.jsonl")
    (tmp_path / "ids.txt").write_text(task.name + "\n")
    config = yaml.safe_load((prepare.HERE.parent / "baseline/codex.yaml").read_text())
    config.update(data={"tasks": "tasks.jsonl", "train": "ids.txt", "test": "ids.txt"},
                  agent={"name": f"{__file__}:act", "concurrency": 1},
                  task_info=str(prepare.HERE / "task-info"), judge={"path": str(prepare.HERE / "judge.py")})
    config["environment"]["harbor"].update(benchmark=str(prepare.HERE / "benchmark.yaml"), tasks_dir=str(task.parent),
                                           jobs_dir=str(tmp_path / "jobs"), harbor=str(harbor), disk_gate_wait_s=1)
    cfg = tmp_path / "fixture.yaml"
    cfg.write_text(yaml.safe_dump(config))
    env = dict(os.environ, LAB_OPENAI_API_KEY="fixture-openai", LAB_ANTHROPIC_API_KEY="fixture-anthropic",
               LAB_JUDGES="dual")
    subprocess.run([sys.executable, "-m", "hermit", "eval", "--config", str(cfg), "--adapter", "none"],
                   check=True, env=env)
    results = next((tmp_path / "runs").rglob("results.jsonl")).read_text()
    logs = [f.read_text() for f in (tmp_path / "jobs").rglob("*") if f.suffix in {".log", ".txt", ".json"}]
    for text in [results, *logs]:
        assert all(x not in text for x in ("private-check", "private-reason", "fixture-openai", "fixture-anthropic"))
    record = json.loads(results)
    if outage:
        assert record["status"] == "judge_error" and record["outcome"]["status"] == "infra", record
        assert record["outcome"]["verifier_reward_raw"] is None
        return
    assert record["status"] == "ok", record
    assert record["judge"]["score"] == 0.5
    assert record["judge"]["extra"]["rewards"]["n_passed"] == 1
