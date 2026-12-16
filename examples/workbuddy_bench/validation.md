# WorkBuddy Bench Code validation

Validated on 2026-12-16 with Hermit on Python 3.12, Linux x86-64, Docker Compose, Harbor 0.25.0 on Python 3.13
and the [pinned Tencent verifier](README.md#prepare). The checks used the Code v1.0 release only.

## Preparation

The download, local `--archive` and cache reuse paths produced the same task index. Its SHA-256 was
`25148655c671ed524727c84aaffacf76b3f656fdb3920262d85f34dd7d683de9`. Hermit's lock check passed.
All 74 task configs, verifier contracts and plans loaded. The plans covered 49 scripts, 21 injected pytest suites
and 4 structured reports. Train, validation and test contained 15, 7 and 52 tasks respectively, with 11, 5 and 26
disjoint repository groups. The three additional smoke rows contained no private fields or author metadata.

## Isolated smoke

Ran the [model-free eval and result check](README.md#verify-the-integration-without-a-model) twice with separate
trial and output directories. Each trial used a fresh Docker container. Both runs produced these scores in
Hermit and in Tencent's `verifier/score.json`, with `partial_pass` for each task.

| Smoke ID | Fixture action | Passed checks | Reward |
|---|---|---:|---:|
| `reliability-hard-ack_after_success#0` | Leave the workspace unchanged | 3/13 | 0.2308 |
| `repo_understanding-hard-interface_http_flow#0` | Write `{}` to `analysis.json` | 1/15 | 0.0667 |
| `bug_fix-medium-matching_absolute_paths#0` | Leave the workspace unchanged | 1/4 | 0.2500 |

Both runs averaged **0.1825**, with zero rollout errors and zero model cost. They took 69.1 s and 68.8 s.
These scores measure the fixture's starting state. No agent solved the tasks or used a reference solution.
An early run without log mounts returned `judge_error` even though Hermit counted zero errors. The config enables
the mounts and the result check rejects that run. The empty JSON report also avoids a missing-file `build_error`.

## Coverage and limits

The focused tests ran with the following command.

```bash
python -m pytest -q examples/workbuddy_bench/utils/tests tests/core/test_harbor_dataset.py \
  tests/core/test_harbor_examples.py tests/core/test_harbor_environment.py -rs
```

296 passed, including all 11 WorkBuddy tests. Two optional Harbor tests skipped because the host lacked a local
`python:3.12-slim` image. The docs build with warnings as errors and the first-training walkthrough also passed.

The broader `python -m pytest --changed --base origin/main` run selected 1,647 core cases. It reported 1,490
passes, 153 skips (including four at collection) and eight failures. It had collected the example before the
OpenCode config was removed. A targeted rerun covered the final WorkBuddy tests and the remaining failures.

- All 11 example tests and four core tests passed on system Python 3.12 with the optional RRSI dependencies
  and a separate PID namespace for the process cleanup test.
- Three unrelated CLBench parity failures remained. The contract, bootstrap prompt and review prompt tests in
  `examples/clbench_database/utils/tests/test_parity_golden.py` failed identically against the local Metaworld
  checkout on the unmodified base (`8e097ea`).

Only the three smoke tasks were built and graded. The Codex and Claude Code configs were loaded and checked for
Harbor support without signing in or running a model. There are no full-split model scores. OpenCode currently
rejects Hermit's remote environments, so no OpenCode config is provided.
