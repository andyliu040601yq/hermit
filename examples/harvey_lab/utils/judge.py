"""Read Harbor's verdict and refuse incomplete grading or a failed best-effort artifact transfer."""
import json
from pathlib import Path

from hermit.task.verify import Unscored, environment


def score(task, output):
    if ((output.extra.get("verified") or {}).get("rewards") or {}).get("grading_error"):
        raise Unscored("LAB grading failed. Check verifier credentials, dependencies and judge availability.")
    verdict = environment(task, output)
    if output.extra.get("adapter_failed"):
        return verdict
    # A missing reward file, or a grading error after an agent timeout, can otherwise count as zero.
    if "reward" not in (verdict.extra.get("rewards") or {}):
        raise Unscored("LAB verifier returned no grade")
    # Harbor 0.25 skips missing artifacts. An empty output is a legitimate fail only after a successful copy.
    try:
        manifest = Path(verdict.extra["trial_dir"]) / "artifacts" / "manifest.json"
        entries = json.loads(manifest.read_text())
        collected = any(e["source"] == "/workspace/output" and e["status"] == "ok" for e in entries)
    except (KeyError, OSError, TypeError, ValueError) as exc:
        raise Unscored("LAB artifact manifest unavailable") from exc
    if not collected:
        raise Unscored("LAB deliverables were not collected")
    return verdict
