"""Exercise each Code verifier family without a model, a sign-in or a reference solution."""
import argparse
import json
from pathlib import Path

from hermit.common import RunOutput

EXPECTED = {
    "reliability-hard-ack_after_success#0": 0.2308,
    "repo_understanding-hard-interface_http_flow#0": 0.0667,
    "bug_fix-medium-matching_absolute_paths#0": 0.25,
}


def run(task, adapter, *, environment):
    if adapter is not None or task.get("id") not in EXPECTED or environment.isolation != "remote":
        raise ValueError("use only with the Harbor smoke rows and --adapter none")
    if environment.started["agent_network"] != "no-network" or "_private" in task or "metadata" in task:
        raise RuntimeError("unexpected smoke task visibility or network policy")
    check = environment.exec("""
        set -eu
        test "$PWD" = /workspace
        test -d .git
        test ! -e /tests/verifier.toml
        test ! -e /tests/test.sh
        test ! -e /tests/gold.patch
        test ! -e /scorer/scorer.py
        test ! -e /environment/scorer.py
        test ! -e /var/run/docker.sock
        probe=$(mktemp .hermit-smoke.XXXXXX)
        echo ok > "$probe"
        test "$(cat "$probe")" = ok
        rm "$probe"
    """, timeout=30)
    if check.code:
        raise RuntimeError(f"WorkBuddy smoke probe failed: {check.output}")
    if task["harbor_task"].startswith("repo_understanding-"):
        # A missing report is a build_error. Give the scorer a valid, empty object.
        result = environment.exec("echo '{}' > analysis.json", timeout=10)
        if result.code:
            raise RuntimeError(f"Could not write smoke report: {result.output}")
        return RunOutput(output="Empty report", cost_usd=0, tokens=0)
    return RunOutput(output="Workspace unchanged", cost_usd=0, tokens=0)


def check(results: Path) -> None:
    """A CompositeVerifier judge error can look like a scored zero in Hermit's summary. Check each trial too."""
    rows = [json.loads(line) for line in results.read_text().splitlines()]
    if sorted(r["id"] for r in rows) != sorted(EXPECTED):
        raise ValueError("expected exactly the three WorkBuddy Code smoke rows")
    for row in rows:
        name = row["id"]
        if row["status"] != "ok" or row["outcome"]["status"] != "ok":
            raise ValueError(f"{name}: unsuccessful rollout")
        judge = row["judge"]
        trial = Path(judge["extra"]["trial_dir"])
        score = json.loads((trial / "verifier/score.json").read_text())
        if score["test_status"] != "partial_pass" or score["reward"] != EXPECTED[name] or judge["score"] != EXPECTED[name]:
            raise ValueError(f"{name}: unexpected smoke score, see {trial}")
        print(name, judge["score"], score["test_status"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=check.__doc__)
    parser.add_argument("results", type=Path, help="the smoke eval's results.jsonl")
    check(parser.parse_args().results)
