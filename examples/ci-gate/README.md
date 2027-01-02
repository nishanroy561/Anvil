# CI gate

Fail a pull request when a prompt change makes the output worse.

`anvil eval run` creates an eval run against a dataset, waits for it, prints the
per-grader results, and exits non-zero if a score fell below a threshold or a
grader **significantly** regressed against a baseline run.

## The 60-second version

```bash
pip install 'anvil-sdk[cli]'          # in-tree: pip install './sdks/python[cli]'
export ANVIL_API_KEY=ak_...           # Settings -> API keys in the dashboard
export ANVIL_BASE_URL=https://anvil.internal   # default: http://localhost:8000

anvil eval run \
  --dataset <dataset-id> \
  --config eval.yaml \
  --wait \
  --min-score accuracy=0.8 \
  --baseline-run <previous-run-id>
```

```
run 9f3c… created (40 items)
  running: 12/40
  completed: 40/40

  grader             mean   pass   scored  errored
  accuracy          0.910   1.00       40        0
  citation_present  0.975   0.98       40        0

  cost $0.014820

  compared on 40 items
  accuracy: improved 0.840 → 0.910
  citation_present: inconclusive (ci_contains_zero) 0.980 → 0.975

PASSED
```

## Files

| File | What it is |
|---|---|
| `eval.yaml` | The eval config — target model, prompt, graders. Commented. |
| `anvil.yml` | Minimal config for the workflow, with both gated graders. |
| `workflow.yml` | GitHub Actions workflow. Copy to `.github/workflows/eval-gate.yml`. |

## Keep the thresholds in the repo

Thresholds can live in the config file instead of the workflow, so a change to
the gate shows up in the same diff as the prompt. Name the file `anvil.yml`, put
it where the CLI runs, and add the limits to what `eval.yaml` already has:

```yaml
min_score:
  accuracy: 0.8
  citation_present: 0.9
max_p95_latency_ms: 2500
max_cost_usd: 0.50      # for the whole run
max_error_rate: 0.05    # 0 to 1
```

The command is then `anvil eval run --wait`. `./anvil.yml` is used when `--config`
is missing, with `./eval.yaml` as the fallback. A flag overrides the same value in
the file and leaves the other limits alone. A misspelled limit exits with `3`.

## Troubleshooting

| Result | Meaning | What to check |
|---|---|---|
| `0` (`EXIT_OK`) | Thresholds met, no significant regression | The eval gate passed. |
| `1` (`EXIT_GATE_FAILED`) | A score or run budget failed, or a grader significantly regressed | Review the prompt change and the per-grader output. |
| `2` (`EXIT_RUN_INCOMPLETE`) | The run failed, was cancelled, or `--timeout` elapsed before it finished | Check the run and worker; this is not a quality verdict. |
| `3` (`EXIT_USAGE`) | Invocation, config, credential, or API error | Read the CLI error output; check `anvil.yml` or `eval.yaml`, credentials, and API availability. A `403` means the key does not have `full` scope; a `401` means it is wrong, revoked or expired. |
| `inconclusive` verdict | Fewer than 30 paired items (`n < 30`), or a confidence interval still includes zero | This verdict alone does not fail the regression gate. Add more paired data for a more conclusive comparison. |
| Missing `ANVIL_API_KEY` secret | The CLI has no API key and exits with `3` (`EXIT_USAGE`) | Add the project-scoped, `full` scope `ANVIL_API_KEY` repository secret used by `workflow.yml`. Do not put provider keys here. |
| Baseline run ID mismatch | `--baseline-run` refers to a run the API cannot compare; an API error exits with `3` (`EXIT_USAGE`) | Verify `vars.ANVIL_BASELINE_RUN` is set to the intended run ID and that the run is available to this project and dataset. |
| API URL unavailable in Actions | The API cannot be reached; the CLI exits with `3` (`EXIT_USAGE`) | Check the `ANVIL_BASE_URL` secret used by `workflow.yml` and confirm the Actions runner can reach that URL. |

**1 and 2 are deliberately different.** "Quality dropped" is a verdict about
your change; "the eval never ran" is an infrastructure problem. A red check that
conflates them is a red check people learn to ignore.

## Run the gate in GitHub Actions

1. Copy [anvil.yml](./anvil.yml) to the checkout root. Set the dataset ID,
   supply `prompts/answer.txt` and select a model available on your worker.
2. Copy [workflow.yml](./workflow.yml) to `.github/workflows/eval-gate.yml`.
   The install step assumes the SDK is in the checkout. For other repositories,
   install a trusted CLI build with `anvil eval run --format markdown` support.
3. Set the [project credentials](#credentials) in Actions secrets. Optionally
   set `ANVIL_BASELINE_RUN` in repository variables for paired comparisons.
   Without a baseline the score thresholds and run budgets still apply.
4. Set the repository variable `ANVIL_WEB_URL` to your dashboard origin
   (for example, `https://anvil.example.org`). The CLI uses it for Markdown
   links to the run in the dashboard. Locally, `--web-url URL` overrides
   the variable. Without a web URL or project ID, the link opens the API JSON.

The workflow runs on same-repository PRs changing the config or prompts.
Only run it on trusted branches. Fork PRs skip this job because the project
secret is unavailable to them.

## What the gate will and won't fail on

Absolute score thresholds apply at any sample size. The optional baseline
check fails only on a **significant** regression. Anvil compares two runs with a
paired bootstrap and reports `inconclusive` when the data can't support a call —
n < 30, or a confidence interval that still contains zero
([ADR-0008](../../plan/adr/0008-small-n-statistics.md)). Those don't block the
merge, because a gate that fires on noise gets switched off within a week.

A 12-item dataset can fail a threshold but is too small for a significant
paired regression. Grow the dataset for more informative comparisons. The failure
inbox (Phase 9) is designed to feed it from real thumbs-down traffic.

Three things *will* fail the gate that might look like passes:

- A grader named in `--min-score` that isn't in the run — a typo'd name would
  otherwise silently disable that check while the build stays green.
- A grader where every item errored. `mean` is null, not zero; nothing was
  measured, so it can't have passed.
- A grader where every score was tautological — the output was graded against
  itself, so a perfect score was the only possible outcome
  ([ADR-0018](../../plan/adr/0018-recorded-output-is-kept-apart-from-expected-output.md)).
  This happens with `mode: rescore` over promoted items whose expected outputs
  were never edited.

## Credentials

CI holds **`ANVIL_API_KEY`**, a project-scoped key
([ADR-0021](../../plan/adr/0021-eval-apis-accept-either-a-session-or-an-api-key.md)) —
never a user's email and password. It reaches exactly one project, rotates
independently, and revoking it locks nobody out of the dashboard. The key needs
**`full`** scope (the default), because the gate creates eval runs; `ingest` and
`read` keys get a `403`. If you set an expiry date, replace the key before then or
the gate fails with a `401`.

**Provider keys (Anthropic / Google / Groq) do not go in CI.** They live on the
Anvil worker, which is what actually calls the models. CI only ever talks to
the Anvil API.

## Picking a baseline

`--baseline-run` is the run the new one is compared against. Two common
patterns:

- **A pinned golden run** — store its id in a repository variable
  (`vars.ANVIL_BASELINE_RUN`, as the workflow does) and bump it deliberately
  when you accept a new normal. Stable, and drift is a decision.
- **The last run on the default branch** — fetch it with
  `GET /v1/projects/{id}/eval-runs?dataset_id=…`. Always current, but a slow
  slide downward can pass every individual comparison.

Pin one unless you have a reason not to.

## Read the job summary and PR comment

The workflow runs the evaluation once. It appends the Markdown report to
`$GITHUB_STEP_SUMMARY` and posts the same table on the PR, even when a score
fails. The gate step exits with the original CLI code. If the CLI fails before
producing a table, the step prints the diagnostic to stderr in the Actions
log and posts only a short failure notice. The table includes a run link,
so use a URL that can be shared with everyone who can see the PR.
To use only the job summary, remove the comment step and `pull-requests: write`.

The example gates on accuracy (0.8), citation presence (0.9), p95 latency
(2,500 ms), total cost ($0.50) and error rate (5%). Check that your worker
reports each metric. Missing budget measurements fail the gate.
