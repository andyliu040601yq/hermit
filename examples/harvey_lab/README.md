# Harvey Legal Agent Benchmark in Harbor

Run Codex on a fixed sample of [Harvey LAB v1.4.0](https://github.com/harveyai/harvey-labs/tree/v1.4.0).
The agent reads a legal matter's documents and produces files such as Word memos and Excel workbooks.
Harbor starts a fresh verifier to grade those files with Harvey's `lab_core`. This is a Hermit baseline
with its own harness, tools and split. It covers public tasks only.

## Prepare

Use Linux, Git, Hermit installed from this checkout, working bubblewrap namespaces, and Docker with Compose
and Harbor's nftables egress control. Allow at least 25 GB free on Docker's data volume. Run from the repo root.
Install Harbor once in its own Python 3.13 environment if needed.

```bash
uv venv --python 3.13 ~/.cache/hermit/harbor-venv
uv pip install --python ~/.cache/hermit/harbor-venv/bin/python harbor==0.25.0
python examples/harvey_lab/utils/prepare.py
python -m hermit.harbor.dataset check examples/harvey_lab/utils/tasks --lock examples/harvey_lab/utils/dataset.lock
```

LAB ships JSON and documents, so `prepare.py` converts a sparse Git checkout at
`580611b6af43152162546fffad8b0143938a397f` into Harbor tasks. To use an existing clean checkout, pass
`--source /path/to/harvey-labs`. Preparation checks the source commit, task digests and split IDs before
replacing `utils/tasks/` and the public index `utils/tasks.jsonl`. Keep both local. Run one preparation at a
time, outside active evaluations. Reserve `--relock` for deliberate changes to the conversion or release.
The lock covers each Dockerfile, document, instruction, verifier and rubric. The image pins the base images
by digest, Codex 0.177.3, the LAB wheel by SHA-256, and Pandoc 3.11 via Harvey's checked installer.
OS packages and transitive Python dependencies resolve at build time.

The sample has **250 tasks and 14,458 criteria**. For each of the 24 practice areas and contracts, the
preparer shuffles sorted task paths using one Python random generator seeded with 42, in sorted area order.
It takes the first ten distinct task families, keeping one scenario per family. Two go to training, one to
validation and seven to test, for 50 / 25 / 175 overall. The smoke ID comes from validation.
The shared firm-knowledge corpus and the large diligence rooms are outside this sample.
Only IDs and hashes are checked in. The sample weights areas equally and has no private holdout coverage.

## Run

Sign in with `codex login` for the acting model. Supply **separate** judge credentials through the calling
process's environment or a secret manager. Never put key values in YAML, task files or command-line overrides.

| Variable | Used by the verifier |
|---|---|
| `LAB_ANTHROPIC_API_KEY` | Required for Claude Sonnet 4.6 and LAB's fallback filename matcher |
| `LAB_OPENAI_API_KEY` | Required for GPT-5.5 in the default dual profile |
| `LAB_JUDGES` | Defaults to `dual`. Set to `claude-sonnet-4-6` for single-judge development only |

A live run sends matter content to the acting model and the relevant deliverables and criteria to the judges.
Use providers authorized to receive them. Budget for up to two judge calls per criterion plus retries
and possible filename matching. Hermit's acting-model cost figures exclude verifier calls.

```bash
# One paid development task with Claude as the sole judge
LAB_JUDGES=claude-sonnet-4-6 python -m hermit eval --config examples/harvey_lab/baseline/codex.yaml \
  --adapter none data.test=../utils/splits/smoke.txt trainer.run_name=codex-smoke

# Reported profile, once per test task
LAB_JUDGES=dual python -m hermit eval --config examples/harvey_lab/baseline/codex.yaml --adapter none
python -m hermit.harbor.report examples/harvey_lab/baseline/runs/codex-baseline/eval/none
```

The baseline is eval-only. Codex runs GPT-5.6-Luna at medium effort with hosted search disabled. It runs as
an unprivileged user in `/workspace` with read-only `documents/`, writable `scratch/` and empty writable
`output/`. The prompt uses the task instructions and public deliverable names. Contract tasks specify the
files in their instructions alone. Only files in `output/` are graded. Use the requested filenames.

Harbor limits the agent to its model and sign-in hosts. The verifier starts separately from the pristine
image with access to the Anthropic and OpenAI API hosts. Each environment requests 2 CPUs and 4 GiB of RAM
with 1,200 seconds for image build. Each phase has 3,600 seconds, with Hermit reserving the last minute of
the agent phase for delivery. Harbor uploads the private tests and rubric only to the verifier and resolves
the key references in `[verifier.env]` for its command. The verifier suppresses raw judge and converter
output. Keep Docker caches, the prepared tasks, runs and trials under `~/.cache/hermit/harbor/jobs/harvey-lab-codex`
private, as they can contain documents or work product.

## Read scores

Follow [Harvey's evaluation protocol](https://github.com/harveyai/harvey-labs/blob/v1.4.0/docs/eval-strategies.md).
Each judge gives 1 only if every criterion passes. The headline task reward is the mean of those binary
scores, so disagreement gives 0.5. Report `mean_scored` with the counts of scored, failed and infrastructure
trials. The report's `pass_at_1` requires both judges to pass. The eval summary's `mean_score` includes errors as zeros.

In `results.jsonl` beside `summary.json`, `judge.extra.rewards` holds the reward, strict `all_pass`, `n_judges`,
and aggregate `n_passed`, `n_criteria` and `criterion_pass_rate`. Counts pool judge-criterion checks within a
task. Divide summed passes by summed checks across scored tasks for the pooled diagnostic. Average task
rates for the macro diagnostic. The learner receives no individual verdicts, rubric text or judge reasons.

LAB fails criteria with no applicable output. A failed artifact transfer, unreadable deliverable reported as a
grading error, missing credentials, judge error or verifier timeout leaves a trial unscored. Automatic infrastructure
retries are disabled to limit spending. Inspect the trial and rerun affected IDs under a fresh run name.

## Verify without paying for model calls

```bash
python -m pytest examples/harvey_lab/utils/tests -q
python -m pytest examples/harvey_lab/utils/tests/test_harvey_smoke.py --integration -q
```

The optional local scorer test requires the [v1.4.0 wheel](https://github.com/harveyai/harvey-labs/releases/tag/v1.4.0)
in a Python 3.12 or 3.13 test environment. The Docker checks build the
image and run synthetic matters through `hermit eval` with a scripted agent and fixture judges. They require
no sign-in, live keys or prepared data. These checks measure integration behavior only.

## Verification record

On 2026-12-16 a fresh sparse clone reproduced the lock. Harbor 0.25.0 parsed all 250 tasks and resolved
separate verifiers for each. All 1,828 input files matched the pinned checkout byte for byte. No identical
input document or instruction appeared in two splits.

| Check | Observed result |
|---|---|
| Docker, one synthetic Word memo, two fixture judges | One pass and one fail, reward 0.5, strict all-pass 0, zero errors |
| Docker, simulated judge outage | One infrastructure error, zero scored trials, no verifier reward |
| Empty output with the validation smoke rubric, scorer only | Zero of 84 checks passed, reward 0, no model calls |

The Docker probes verified the non-root user's file access, Codex version and absence of the rubric and
judge keys during the agent phase. The verifier read the memo through Pandoc 3.11. The fixture secrets,
rubric and reasons were absent from the inspected trial logs and eval results. No live model baseline was run.
