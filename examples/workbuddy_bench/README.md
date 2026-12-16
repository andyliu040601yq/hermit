# WorkBuddy Bench Code

This example runs **74 ordinary software-engineering tasks** from [Tencent's WorkBuddy Bench](https://github.com/Tencent/workbuddy-bench).
The agent works in a fresh repository under `/workspace` in each task's Harbor Docker container. It receives the
original Chinese instruction. The upstream verifier grades the files after the agent stops.

The [release](https://huggingface.co/datasets/tencent/workbuddy-bench) has 80 Code tasks. The reviewed set excludes
four security-hardening tasks and two involving token validation and signing-key rotation. Only the IDs in
[`dataset.lock`](utils/dataset.lock) are extracted. There is no subset switch.

[Issue 153](https://github.com/Infini-AI-Lab/hermit/issues/153) describes Security as 60 tasks in six domains with
deterministic grading. Its published directory layout uses the same Harbor conventions for instructions, metadata,
environments and tests. Format compatibility alone does not establish verifier compatibility. Security is outside
this integration. Web and Office are deferred.

## Prepare

Review the [dataset card](https://huggingface.co/datasets/tencent/workbuddy-bench) and
[Tencent license](https://github.com/Tencent/workbuddy-bench/blob/a4ef69ca0615a40b442c8f162361ab504b51bc4f/LICENSE)
before downloading. Tencent states that the benchmark is not intended for use in the European Union. The license
sets conditions on redistribution, including license and attribution notices and marking changes. Third-party
components have their own terms. This example distributes preparation code, hashes and split IDs only. Keep
archives, generated data, logs and trial artifacts private.

Use [Hermit from this checkout](../../CONTRIBUTING.md), Linux x86-64, Docker with Compose and working Harbor
egress control, and Python 3.13 in a separate Harbor environment. Run from the repository root. The benchmark
uses Hermit's Harbor 0.25.0 and the pinned upstream Python verifier package. Tencent's own runner pins Harbor 0.18.0.

```bash
uv venv --python 3.13 ~/.cache/hermit/workbuddy-venv
uv pip install --python ~/.cache/hermit/workbuddy-venv/bin/python 'harbor==0.25.0' \
  'workbuddy-bench @ https://github.com/Tencent/workbuddy-bench/archive/a4ef69ca0615a40b442c8f162361ab504b51bc4f.tar.gz#sha256=f2c82166f794044cd5d168dae84e68c255d17f6f8b37f611c5487e51da1ce190'
python -m examples.workbuddy_bench.utils.prepare
python -m hermit.harbor.dataset check examples/workbuddy_bench/utils/tasks --lock examples/workbuddy_bench/utils/dataset.lock
```

Use this example's prepare command for both initial setup and reuse. It calls `hermit.harbor.dataset.prepare`
with a Code-only download function because the source is an archive outside the Harbor registry. It checks the
[release SHA-256](https://huggingface.co/datasets/tencent/workbuddy-bench/blob/3e8ad839685c589d83a1dd60fe2d15eabb75f27a/SHA256SUMS)
before unpacking. On a fresh prepare, `--archive /path/to/wb-bench-code-v1.0.tar.gz` uses a local copy with the same
check. Hermit keeps the tasks under `$HERMIT_HARBOR_TASKS` (default `~/.cache/hermit/harbor-tasks`), links
`utils/tasks` there and writes `utils/tasks.jsonl` and `utils/splits/`. Prepare checks the per-task lock and
[`patches.py`](utils/patches.py) checks the dataset manifest and shared verifier on every reuse. A changed cache
fails preparation. Use a fresh cache root to fetch clean copies. Keep the cache trusted and prepare before running.

The wrapper replaces Harbor's individual-task shuffle with a repository split. The release has no official splits.
We target 2:1:7 by rounding the train and validation counts and assigning the remainder to test. Group names are
the case-folded final components of `metadata.repo`, so bare and owner-qualified names match. This also keeps each
synthetic workspace together. Starting from sorted groups, shuffle once with seed 42, take whole groups that fit
each quota in order and sort the IDs in each split. Finish preparing before starting an evaluation.

| Split | Tasks | Repository groups |
|---|---:|---:|
| Train | 15 | 11 |
| Validation | 7 | 5 |
| Test | 52 | 26 |

`all.txt` contains the 74 ordinary IDs. The three `#0` smoke rows are separate attempts on train or validation tasks.

## Verify the integration without a model

```bash
python -m pytest examples/workbuddy_bench/utils/tests
hermit eval --config examples/workbuddy_bench/baseline/smoke.yaml --adapter none
python -m examples.workbuddy_bench.utils.smoke examples/workbuddy_bench/baseline/runs/code-smoke/eval/none/results.jsonl
```

The fixture checks the agent's network policy, workspace access and absence of private verifier files and the
Docker socket. It leaves two workspaces unchanged and writes an empty JSON object for the report task. The last
command checks both Hermit's scores and Tencent's `verifier/score.json` in each trial. A judge error can otherwise
appear as a zero reward in a successful eval. The [validation record](validation.md) gives the expected results.

## Evaluate a CLI

Each baseline runs once on the 52 test tasks without an adapter. Choose a configured CLI and its credentials.

| Config | Model | Setup |
|---|---|---|
| [Codex](baseline/codex.yaml) | GPT-5.6-Luna, medium | `codex login` on a ChatGPT plan |
| [Claude Code](baseline/claude.yaml) | Claude Haiku 5.5, medium | Export `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token` |

Harbor installs the CLI during setup. Web search is disabled for both. The OpenCode baseline suggested in the
issue is blocked because [Hermit's OpenCode Base Agent](../../docs/framework/agent-layers.md) refuses Harbor's
`remote` environment, even with a binary mounted. This example leaves the shared agent and sandbox unchanged.

```bash
hermit eval --config examples/workbuddy_bench/baseline/codex.yaml --adapter none
hermit eval --config examples/workbuddy_bench/baseline/claude.yaml --adapter none
```

For all 74 tasks, append `data.test=../utils/splits/all.txt trainer.run_name=code-all-<cli>` with the CLI name.
The eval writes `results.jsonl` and `summary.json` under `examples/workbuddy_bench/baseline/runs/<run_name>/eval/none/`.
Trial logs live under `~/.cache/hermit/harbor/jobs/workbuddy-code-<cli>/`. Each result names its trial directory.
These are evaluation-only configs. No learning method or model results are included.

## Scoring and isolation

The release's `tests/test.sh` is a stub. Harbor loads Tencent's
[`CompositeVerifier`](https://github.com/Tencent/workbuddy-bench/blob/a4ef69ca0615a40b442c8f162361ab504b51bc4f/src/workbuddy_bench/judge/profiles/dispatcher.py)
and the pinned Code plugin on the host. They orchestrate grading inside the same task container after the agent
stops. Docker's `auto_mounting` makes the trial's log and artifact directories visible so the upstream plugin can
read the score. The plugin uploads the private tests and scorer. The 49 script, 21 injected pytest and 4 structured
report tasks use their own deterministic rules. No judge model is needed. Hermit's `hermit.task.verify.environment`
returns the upstream `reward` including partial credit. Report mean reward on 0–1 and the error count. Multiply the
mean by 100 for a percentage. Check trial statuses before interpreting zeros. Hermit counts infrastructure errors
as zero in the summary. These one-attempt results on a filtered split are not comparable to full-release averages.

The public rows keep the instruction, ID, rollout, timeouts, resource and network settings. They omit the release's
author metadata, including commit and PR references. Preparation skips solutions, removes the host-gateway Compose
overlay and omits the Dockerfile step that copies the scorer into some images. Workspace archives stay packed until
image build. Docker builds and CLI setup need network access. The agent and verifier phases specify `no-network`,
with only the CLI's model or login hosts added by Hermit. The fixture gets no exceptions. The public setup policy
can return between phases. Use a dedicated Docker host and credentials suitable for running repository code.
The host runs trusted upstream plugin code, and the shared workspace and writable logs assume cooperative agents.

Each task requests 2 CPUs, 4096 MiB memory, 10240 MiB storage and no GPU. Allow at least 25 GB free on Docker's
data root and 1 GB on `/tmp` for Hermit's disk gates. The baseline concurrency is four, the smoke runs serially.
The configs keep the task limits of 600 s for build, 1800 s for the agent and 600 s for verification. Harbor setup
has a separate 1200 s budget. Hermit reserves 60 s for session cleanup, leaving up to 1740 s for the CLI.
The [upstream job preset](https://github.com/Tencent/workbuddy-bench/blob/a4ef69ca0615a40b442c8f162361ab504b51bc4f/configs/bench/wb-bench-code-v1.0.yaml)
uses three attempts and a 2× timeout multiplier. This example uses one attempt and no multiplier.
