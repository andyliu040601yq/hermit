"""Grade the collected output in Harbor's fresh verifier. Only numeric aggregates leave this process."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path

from lab_core.evaluation.judge import Judge
from lab_core.evaluation.run_eval import JUDGE_MODELS
from lab_core.evaluation.scoring import score_rubric


class CheckedJudge(Judge):
    """A missing verdict otherwise defaults to 'fail' in score_rubric."""

    def evaluate_from_file(self, *args, **kwargs):
        result = super().evaluate_from_file(*args, **kwargs)
        if result.get("verdict") not in ("pass", "fail"):
            raise ValueError("invalid judge verdict")
        return result


def grade(rubric: dict, workspace: Path) -> dict:
    profile = os.environ.get("LAB_JUDGES", "dual")
    # LAB's fallback filename matcher uses Claude even when evaluating with GPT.
    models = {"dual": JUDGE_MODELS, JUDGE_MODELS[0]: JUDGE_MODELS[:1]}[profile]
    if not os.environ.get("ANTHROPIC_API_KEY") or (len(models) == 2 and not os.environ.get("OPENAI_API_KEY")):
        raise ValueError("missing judge credentials")
    criteria = rubric["criteria"]
    if not criteria:
        raise ValueError("empty rubric")
    passed = 0
    scores = []
    for model in models:
        # v1.4.0 logs and swallows an API failure matching filenames. That too leaves the task ungraded.
        with redirect_stdout(io.StringIO()) as log:
            result = score_rubric(criteria=criteria, run_dir=workspace, judge=CheckedJudge(model=model),
                                  task_desc=rubric["title"], parallel=6)
        if result.n_grading_errors or "LLM matching failed:" in log.getvalue():
            raise RuntimeError("incomplete grading")
        verdicts = [c["verdict"] for c in result.criteria_results]
        if len(verdicts) != len(criteria) or set(verdicts) - {"pass", "fail"}:
            raise ValueError("invalid criterion results")
        scores.append(result.score)
        passed += verdicts.count("pass")
    total = len(criteria) * len(models)
    return {"reward": sum(scores) / len(scores), "all_pass": int(all(scores)), "n_judges": len(models),
            "n_passed": passed, "n_criteria": total, "criterion_pass_rate": passed / total}


if __name__ == "__main__":
    rubric = json.loads(Path("/tests/rubric.json").read_text())
    rewards = grade(rubric, Path("/workspace"))
    logs = Path("/logs/verifier")
    (logs / "feedback.txt").write_text(f"Passed {rewards['n_passed']}/{rewards['n_criteria']} criterion checks.\n")
    (logs / "reward.json").write_text(json.dumps(rewards) + "\n")
