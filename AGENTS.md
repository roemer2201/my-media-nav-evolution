# Working agreement for coding agents

These rules hold for every session. A prompt only names the task.

## Start and resume

1. Run `git fetch --prune origin`. Read [docs/next-session.md](docs/next-session.md).
   It holds the tested baseline and the numbered work queue.
2. Look for a branch and a PR of the requested queue item. If one exists,
   read its Status section and continue there. Never start over.
3. Work on **one** queue item per session. Stop after it and report.

## Small steps that survive an interruption

- Create the branch from current main and push it with the first useful
  commit. Open the PR as a draft right away.
- Commit and push after every finished part, at the latest before a long
  firmware run. Unpushed work is lost when the session ends.
- Keep a section **Status** in the PR description with three lists: done,
  next step, open questions. Update it with every push.
- Run only the tests for the changed part while working. Run the complete
  suites once at the end.
- Record a negative or inconclusive result as well. It closes the step.
- Mark the PR as ready, update the queue, then write the final report.

## Limits

- Never answer, bypass or analyze the Authentication key check. Do not
  read or guess codes, also not in firmware.hex.
- Never run or install anything on a real unit. Phase 5 needs the explicit
  approval of the owner. Build no update package without a request.
- Never commit firmware, extracted files, images, dumps, traces, game data
  or third-party source. Counts, addresses and hashes are fine.
- Do not merge your own new PRs. Claude reviews them first. Merge only
  reviewed PRs when the prompt asks for it, with merge commits.
- No force-push, no rewritten history, no deleted branches, no disabled tests.

## Code and tests

- Use ASCII in scripts and program code. Support Python 3.9 and 3.12.
- Every new success or stop condition needs a test without firmware that
  fails on wrong logic. Also test the wiring to the kernel and the CLI.
- Avoid edits to the same lines in parallel PRs, above all the version
  header of `lab/main.py` and shared paragraphs in `docs/`.
- Keep `docs/lab.md` and `docs/plan.md` current. Separate observation,
  hypothesis and proof. Put plans under `docs/` with descriptive names.
- State in every PR what was checked with real firmware and what was not.
- Commit as Codex with a per-command identity. Leave the personal Git
  settings unchanged.

```sh
make -C lab check smoke check-board
MEDIANAV_LAB_TEST_IMAGE="${ROOT}/Storage Card" \
  MEDIANAV_LAB_TEST_STORAGE="${MMC}" make -C lab check check-board
```

ROOT is the extracted `upgrade` directory, MMC the private lab image.
Both are absolute paths.
