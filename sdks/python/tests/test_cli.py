"""Eval CLI (plan/evaluation.md §5). No services, no keys — HTTP is mocked.

The exit codes are the deliverable. A gate that cannot fail is decoration, so
most of these tests are about *failing* correctly, and about the distinction
between "quality dropped" (1, block the merge) and "the eval never ran" (2,
go look at your infrastructure).
"""

import io
import json

import httpx
import pytest
import respx
from anvil_sdk import cli

BASE = "http://anvil.test"
KEY = "ak_test_key"

RUN_ID = "11111111-1111-1111-1111-111111111111"
BASELINE_ID = "22222222-2222-2222-2222-222222222222"
DATASET_ID = "33333333-3333-3333-3333-333333333333"


def write_config(tmp_path, **overrides):
    config = {
        "target": {"mode": "rescore"},
        "graders": [{"name": "accuracy", "config": {"threshold": 0.5}}],
    }
    config.update(overrides)
    path = tmp_path / "eval.yaml"
    path.write_text(json.dumps(config), encoding="utf-8")
    return str(path)


def run_row(status="completed", graders=None, progress=3, total=3):
    return {
        "id": RUN_ID,
        "status": status,
        "progress": progress,
        "total": total,
        "summary": {
            "graders": graders
            if graders is not None
            else {
                "accuracy": {
                    "mean": 0.9,
                    "pass_rate": 1.0,
                    "scored_items": 3,
                    "errored_items": 0,
                    "tautological_items": 0,
                }
            },
            "total_cost_usd": 0.0012,
        },
    }


def invoke(argv, out=None):
    out = out or io.StringIO()
    code = cli.main(argv, out=out)
    return code, out.getvalue()


def base_args(config, *extra):
    return [
        "eval", "run",
        "--dataset", DATASET_ID,
        "--config", config,
        "--api-key", KEY,
        "--base-url", BASE,
        *extra,
    ]


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(cli.time, "sleep", lambda _s: None)


# ---- the gate ---------------------------------------------------------------


@respx.mock
def test_lenient_threshold_exits_zero(tmp_path):
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=run_row()))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=run_row()))

    code, out = invoke(base_args(write_config(tmp_path), "--wait", "--min-score", "accuracy=0.8"))

    assert code == cli.EXIT_OK, out
    assert "PASSED" in out


@respx.mock
def test_strict_threshold_exits_one(tmp_path):
    """The Phase 7 acceptance in one test: same run, stricter bar, exit 1."""
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=run_row()))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=run_row()))

    code, out = invoke(base_args(write_config(tmp_path), "--wait", "--min-score", "accuracy=0.95"))

    assert code == cli.EXIT_GATE_FAILED, out
    assert "0.900 < 0.950" in out


@respx.mock
def test_a_threshold_on_an_absent_grader_fails_rather_than_passing(tmp_path):
    """Silently ignoring a typo'd grader name would make the gate a no-op while
    still going green — the worst outcome available."""
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=run_row()))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=run_row()))

    code, out = invoke(base_args(write_config(tmp_path), "--wait", "--min-score", "acuracy=0.5"))

    assert code == cli.EXIT_GATE_FAILED
    assert "no such grader" in out


@respx.mock
def test_an_all_errored_grader_fails_rather_than_passing(tmp_path):
    """mean=None means nothing was measured. Passing on that is a silent pass."""
    graders = {"accuracy": {"mean": None, "pass_rate": None, "scored_items": 0, "errored_items": 3}}
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=run_row()))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(
        return_value=httpx.Response(200, json=run_row(graders=graders))
    )

    code, out = invoke(base_args(write_config(tmp_path), "--wait", "--min-score", "accuracy=0.1"))

    assert code == cli.EXIT_GATE_FAILED
    assert "all 3 items errored" in out


@respx.mock
def test_a_wholly_tautological_grader_fails_the_gate(tmp_path):
    """A perfect score from grading output against itself is not a pass
    (ADR-0018) — the gate must not be satisfied by a measurement that
    could only ever have come back perfect."""
    graders = {
        "accuracy": {
            "mean": 1.0, "pass_rate": 1.0, "scored_items": 3,
            "errored_items": 0, "tautological_items": 3,
        }
    }
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=run_row()))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(
        return_value=httpx.Response(200, json=run_row(graders=graders))
    )

    code, out = invoke(base_args(write_config(tmp_path), "--wait", "--min-score", "accuracy=0.5"))

    assert code == cli.EXIT_GATE_FAILED
    assert "measured nothing" in out


# ---- regression gate --------------------------------------------------------


def comparison(verdict, reason=None, mean_a=0.9, mean_b=0.4):
    return {
        "compared_items": 40,
        "partial": False,
        "graders": [
            {
                "grader": "accuracy", "n": 40, "mean_a": mean_a, "mean_b": mean_b,
                "delta": mean_b - mean_a, "ci": [-0.6, -0.4], "p_value": 0.001,
                "significant": verdict != "inconclusive", "verdict": verdict,
                "reason": reason, "tautological_pairs": 0,
            }
        ],
    }


@respx.mock
def test_a_significant_regression_fails_the_gate(tmp_path):
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=run_row()))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=run_row()))
    respx.get(f"{BASE}/v1/eval-runs/compare").mock(
        return_value=httpx.Response(200, json=comparison("regressed"))
    )

    code, out = invoke(base_args(write_config(tmp_path), "--wait", "--baseline-run", BASELINE_ID))

    assert code == cli.EXIT_GATE_FAILED, out
    assert "regressed" in out.lower()


@respx.mock
def test_an_inconclusive_verdict_does_not_block_the_merge(tmp_path):
    """Blocking on noise gets the gate switched off within a week. The honest
    reading of inconclusive is that no change was established (ADR-0008)."""
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=run_row()))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=run_row()))
    respx.get(f"{BASE}/v1/eval-runs/compare").mock(
        return_value=httpx.Response(200, json=comparison("inconclusive", reason="insufficient_data"))
    )

    code, out = invoke(base_args(write_config(tmp_path), "--wait", "--baseline-run", BASELINE_ID))

    assert code == cli.EXIT_OK, out
    assert "inconclusive" in out


@respx.mock
def test_an_improvement_passes(tmp_path):
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=run_row()))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=run_row()))
    respx.get(f"{BASE}/v1/eval-runs/compare").mock(
        return_value=httpx.Response(200, json=comparison("improved", mean_a=0.4, mean_b=0.9))
    )

    code, out = invoke(base_args(write_config(tmp_path), "--wait", "--baseline-run", BASELINE_ID))
    assert code == cli.EXIT_OK, out


# ---- run didn't finish is not the same as quality dropped -------------------


@respx.mock
def test_a_failed_run_exits_two_not_one(tmp_path):
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=run_row()))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(
        return_value=httpx.Response(200, json=run_row(status="failed"))
    )

    code, out = invoke(base_args(write_config(tmp_path), "--wait", "--min-score", "accuracy=0.1"))

    assert code == cli.EXIT_RUN_INCOMPLETE, out
    assert "run failed" in out


@respx.mock
def test_a_run_that_never_finishes_times_out_to_two(tmp_path):
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=run_row()))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(
        return_value=httpx.Response(200, json=run_row(status="running", progress=1))
    )

    code, out = invoke(base_args(write_config(tmp_path), "--wait", "--timeout", "0"))

    assert code == cli.EXIT_RUN_INCOMPLETE
    assert "did not finish" in out


@respx.mock
def test_an_api_error_exits_three_not_one(tmp_path):
    """A 500 is an infrastructure problem, not a verdict about the change."""
    respx.post(f"{BASE}/v1/eval-runs").mock(
        return_value=httpx.Response(500, json={"detail": {"message": "boom"}})
    )

    code, out = invoke(base_args(write_config(tmp_path), "--wait"))

    assert code == cli.EXIT_USAGE, out
    assert "boom" in out


@respx.mock
def test_without_wait_nothing_is_gated(tmp_path):
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=run_row()))
    code, out = invoke(base_args(write_config(tmp_path), "--min-score", "accuracy=0.99"))
    assert code == cli.EXIT_OK
    assert "no gate applied" in out


# ---- config and usage -------------------------------------------------------


def test_a_missing_api_key_is_a_usage_error(tmp_path, monkeypatch):
    monkeypatch.delenv("ANVIL_API_KEY", raising=False)
    code, out = invoke(
        ["eval", "run", "--dataset", DATASET_ID, "--config", write_config(tmp_path), "--base-url", BASE]
    )
    assert code == cli.EXIT_USAGE
    assert "ANVIL_API_KEY" in out


def test_a_missing_config_file_is_a_usage_error():
    code, out = invoke(base_args("does-not-exist.yaml"))
    assert code == cli.EXIT_USAGE
    assert "couldn't read config" in out


def test_a_config_with_no_graders_is_refused(tmp_path):
    path = tmp_path / "eval.yaml"
    path.write_text(json.dumps({"target": {"mode": "rescore"}, "graders": []}), encoding="utf-8")
    code, out = invoke(base_args(str(path)))
    assert code == cli.EXIT_USAGE
    assert "measure nothing" in out


def test_generate_mode_without_a_model_is_refused(tmp_path):
    config = write_config(tmp_path, target={"mode": "generate"})
    code, out = invoke(base_args(config))
    assert code == cli.EXIT_USAGE
    assert "target.model" in out


def test_a_bare_grader_name_is_accepted(tmp_path):
    body = cli.build_run_body({"graders": ["valid_json"], "target": {"mode": "rescore"}}, "d", None)
    assert body["graders"] == [{"name": "valid_json", "config": {}}]


def test_prompt_file_is_read_into_the_target(tmp_path):
    """CI keeps the prompt in the repo, so the diff that triggers the gate is
    the diff being evaluated."""
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("Answer {{question}} briefly.", encoding="utf-8")
    body = cli.build_run_body(
        {"graders": ["valid_json"], "target": {"mode": "generate", "model": "groq/x", "prompt_file": str(prompt)}},
        "d",
        None,
    )
    assert body["target"]["prompt"] == "Answer {{question}} briefly."
    assert "prompt_file" not in body["target"]


def test_prompt_and_prompt_file_together_are_refused(tmp_path):
    prompt = tmp_path / "p.txt"
    prompt.write_text("x", encoding="utf-8")
    with pytest.raises(cli.CliError, match="use one"):
        cli.build_run_body(
            {"graders": ["valid_json"], "target": {"prompt": "y", "prompt_file": str(prompt)}}, "d", None
        )


def test_malformed_min_score_is_a_usage_error():
    with pytest.raises(cli.CliError, match="grader=value"):
        cli.parse_thresholds(["accuracy"])
    with pytest.raises(cli.CliError, match="isn't a number"):
        cli.parse_thresholds(["accuracy=high"])


@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
def test_non_finite_min_score_is_a_usage_error(value):
    with pytest.raises(cli.CliError, match="finite number"):
        cli.parse_thresholds([f"accuracy={value}"])


def test_dataset_may_come_from_the_config(tmp_path):
    config = write_config(tmp_path, dataset=DATASET_ID)
    with respx.mock:
        respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=run_row()))
        code, out = invoke(
            ["eval", "run", "--config", config, "--api-key", KEY, "--base-url", BASE]
        )
    assert code == cli.EXIT_OK, out


def test_the_api_key_can_come_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("ANVIL_API_KEY", KEY)
    monkeypatch.setenv("ANVIL_BASE_URL", BASE)
    with respx.mock:
        route = respx.post(f"{BASE}/v1/eval-runs").mock(
            return_value=httpx.Response(201, json=run_row())
        )
        code, _ = invoke(["eval", "run", "--dataset", DATASET_ID, "--config", write_config(tmp_path)])
    assert code == cli.EXIT_OK
    assert route.calls[0].request.headers["authorization"] == f"Bearer {KEY}"


# ---- output must survive a non-UTF-8 console --------------------------------


def cp1252_stream():
    """A stream that behaves like a Windows console at the default codepage.

    `errors="strict"` is the point: any character cp1252 can't represent raises
    UnicodeEncodeError on flush, exactly as it did on the real console.
    """
    return io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict", newline="")


@respx.mock
def test_full_gate_output_encodes_on_a_cp1252_console(tmp_path):
    """Regression: the CLI printed U+2192 and U+2014, so the gate died mid-run
    with UnicodeEncodeError on any Windows console at the default codepage —
    after the eval had already been paid for.

    The other tests capture to StringIO, which accepts every character and so
    could never have caught this. Found by the live acceptance run instead.
    """
    graders = {
        "accuracy": {"mean": None, "pass_rate": None, "scored_items": 0, "errored_items": 3},
        "citation_present": {
            "mean": 1.0, "pass_rate": 1.0, "scored_items": 3,
            "errored_items": 0, "tautological_items": 3,
        },
    }
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=run_row()))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(
        return_value=httpx.Response(200, json=run_row(graders=graders))
    )
    respx.get(f"{BASE}/v1/eval-runs/compare").mock(
        return_value=httpx.Response(200, json=comparison("regressed"))
    )

    out = cp1252_stream()
    code = cli.main(
        base_args(write_config(tmp_path), "--wait", "--min-score", "accuracy=0.5",
                  "--baseline-run", BASELINE_ID),
        out=out,
    )
    # Raises UnicodeEncodeError here if any un-encodable character was written.
    out.flush()

    assert code == cli.EXIT_GATE_FAILED
    written = out.buffer.getvalue().decode("cp1252")
    assert "->" in written, "the arrow should render as ASCII"
    assert "FAILED" in written


def test_the_partial_comparison_notice_encodes_too(tmp_path):
    """`partial` and `inconclusive` take different branches from the regressed
    path above, and both were carrying non-ASCII."""
    out = cp1252_stream()
    partial = comparison("inconclusive", reason="insufficient_data")
    partial["partial"] = True
    cli.check_regressions(partial, out)
    out.flush()
    assert "partial" in out.buffer.getvalue().decode("cp1252")


def test_a_null_mean_renders_as_ascii(tmp_path):
    """`_fmt(None)` was an em dash — printed for every grader that errored out,
    which is precisely when someone is reading the output."""
    assert cli._fmt(None).isascii()
    out = cp1252_stream()
    cli.print_results(
        {"summary": {"graders": {"g": {"mean": None, "pass_rate": None,
                                       "scored_items": 0, "errored_items": 2}}}},
        out,
    )
    out.flush()


def tail(monkeypatch, *options):
    monkeypatch.setenv("ANVIL_SESSION", "test-session")
    out = io.StringIO()
    code = cli.main(["traces", "tail", "--project", RUN_ID, "--base-url", BASE, *options], out)
    return code, out.getvalue()


@respx.mock
def test_tail_filters_and_deduplicates_across_polls_and_pages(monkeypatch):
    row = {
        "started_at": "2026-01-01T00:00:00Z",
        "status": "error",
        "model": "tiny",
        "latency_ms": 0,
        "id": "a",
    }
    route = respx.get(f"{BASE}/v1/projects/{RUN_ID}/traces").mock(
        side_effect=[
            httpx.Response(200, json={"items": [row], "next_cursor": "history"}),
            httpx.Response(200, json={"items": [], "next_cursor": None}),
            httpx.Response(200, json={"items": [dict(row, id="c")], "next_cursor": "older"}),
            httpx.Response(200, json={"items": [dict(row, id="b"), row], "next_cursor": "history"}),
        ]
    )
    delays = []

    def sleep(seconds):
        delays.append(seconds)
        if len(delays) == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(cli.time, "sleep", sleep)
    code, output = tail(monkeypatch, "--status", "error", "--model", "tiny", "--interval", "0.5")
    assert code == cli.EXIT_OK
    assert delays == [0.5] * 3
    assert output.splitlines() == [f"2026-01-01T00:00:00Z error tiny 0ms {i}" for i in "acb"]
    for call in route.calls:
        assert call.request.headers["cookie"] == "anvil_session=test-session"
        assert call.request.url.params["status"] == "error"
        assert call.request.url.params["model"] == "tiny"
    assert route.calls[-1].request.url.params["cursor"] == "older"


@respx.mock
@pytest.mark.parametrize(
    "failure, message",
    [
        (httpx.Response(401, json={"error": {"message": "Login required"}}), "Login required"),
        (httpx.ConnectError("offline"), "cannot reach Anvil"),
    ],
)
def test_tail_reports_errors(monkeypatch, failure, message):
    respx.get(f"{BASE}/v1/projects/{RUN_ID}/traces").mock(side_effect=[failure])
    code, output = tail(monkeypatch)
    assert code == cli.EXIT_USAGE
    assert message in output
    assert "Traceback" not in output


def test_tail_requires_session_and_positive_interval(monkeypatch):
    monkeypatch.delenv("ANVIL_SESSION", raising=False)
    out = io.StringIO()
    assert cli.main(["traces", "tail", "--project", RUN_ID], out) == cli.EXIT_USAGE
    assert "ANVIL_SESSION" in out.getvalue()
    for interval in ("0", "-1", "nan", "inf"):
        assert tail(monkeypatch, "--interval", interval)[0] == cli.EXIT_USAGE


# ---- datasets list & evals list ---------------------------------------------


PROJECT_ID = "44444444-4444-4444-4444-444444444444"


def dataset_row(dataset_id=DATASET_ID, name="rag-golden", item_count=25):
    return {
        "id": dataset_id,
        "project_id": PROJECT_ID,
        "name": name,
        "description": "Golden QA set",
        "created_at": "2027-01-01T10:00:00+00:00",
        "item_count": item_count,
    }


def eval_list_row(run_id=RUN_ID, name="ci-main", status="completed", progress=3, total=3):
    return {
        "id": run_id,
        "project_id": PROJECT_ID,
        "dataset_id": DATASET_ID,
        "name": name,
        "status": status,
        "progress": progress,
        "total": total,
        "created_at": "2027-01-01T11:30:00+00:00",
    }


@respx.mock
def test_datasets_list_table_output():
    respx.get(f"{BASE}/v1/projects/{PROJECT_ID}/datasets").mock(
        return_value=httpx.Response(200, json=[dataset_row()])
    )
    out = cp1252_stream()
    code = cli.main(
        ["datasets", "list", "--project", PROJECT_ID, "--api-key", KEY, "--base-url", BASE],
        out=out,
    )
    out.flush()
    written = out.buffer.getvalue().decode("cp1252")
    assert code == cli.EXIT_OK
    assert DATASET_ID in written
    assert "rag-golden" in written
    assert "25" in written
    assert "2027-01-01 10:00:00" in written


@respx.mock
def test_datasets_list_json_output():
    payload = [dataset_row()]
    respx.get(f"{BASE}/v1/projects/{PROJECT_ID}/datasets").mock(
        return_value=httpx.Response(200, json=payload)
    )
    code, out = invoke(
        ["datasets", "list", "--project", PROJECT_ID, "--json", "--api-key", KEY, "--base-url", BASE]
    )
    assert code == cli.EXIT_OK
    assert json.loads(out) == payload


@respx.mock
def test_datasets_list_empty():
    respx.get(f"{BASE}/v1/projects/{PROJECT_ID}/datasets").mock(
        return_value=httpx.Response(200, json=[])
    )
    code, out = invoke(
        ["datasets", "list", "--project", PROJECT_ID, "--api-key", KEY, "--base-url", BASE]
    )
    assert code == cli.EXIT_OK
    assert "no datasets found" in out


def test_datasets_list_missing_api_key_exits_usage(monkeypatch):
    monkeypatch.delenv("ANVIL_API_KEY", raising=False)
    code, out = invoke(["datasets", "list", "--project", PROJECT_ID, "--base-url", BASE])
    assert code == cli.EXIT_USAGE
    assert "ANVIL_API_KEY" in out


@respx.mock
def test_datasets_list_api_error_exits_usage():
    respx.get(f"{BASE}/v1/projects/{PROJECT_ID}/datasets").mock(
        return_value=httpx.Response(404, json={"detail": {"message": "Not found"}})
    )
    code, out = invoke(
        ["datasets", "list", "--project", PROJECT_ID, "--api-key", KEY, "--base-url", BASE]
    )
    assert code == cli.EXIT_USAGE
    assert "404" in out
    assert "Traceback" not in out


# ---- unauthenticated health check -------------------------------------------


@respx.mock
def test_health_reports_all_services_without_credentials(monkeypatch):
    monkeypatch.delenv("ANVIL_API_KEY", raising=False)
    monkeypatch.delenv("ANVIL_SESSION", raising=False)
    route = respx.get(f"{BASE}/healthz").mock(
        return_value=httpx.Response(200, json={"db": True, "redis": True})
    )

    code, out = invoke(["health", "--base-url", BASE])

    assert code == cli.EXIT_OK, out
    assert "API: healthy" in out
    assert "DB: healthy" in out
    assert "Redis: healthy" in out
    assert "authorization" not in route.calls[0].request.headers


@pytest.mark.parametrize(
    ("body", "unhealthy"),
    [
        ({"db": False, "redis": True}, "DB: unhealthy"),
        ({"db": True, "redis": False}, "Redis: unhealthy"),
    ],
)
@respx.mock
def test_health_reports_degraded_services(body, unhealthy):
    respx.get(f"{BASE}/healthz").mock(return_value=httpx.Response(503, json=body))

    code, out = invoke(["health", "--base-url", BASE])

    assert code == cli.EXIT_GATE_FAILED, out
    assert "API: degraded" in out
    assert unhealthy in out


@respx.mock
def test_health_http_error_is_reported_without_traceback():
    respx.get(f"{BASE}/healthz").mock(
        return_value=httpx.Response(500, json={"detail": "internal error"})
    )

    code, out = invoke(["health", "--base-url", BASE])

    assert code == cli.EXIT_USAGE
    assert "API: error (HTTP 500)" in out
    assert "GET /healthz returned HTTP 500" in out
    assert "Traceback" not in out


@respx.mock
def test_datasets_list_network_error_exits_usage():
    respx.get(f"{BASE}/v1/projects/{PROJECT_ID}/datasets").mock(
        side_effect=httpx.ConnectError("connection refused")
    )
    code, out = invoke(
        ["datasets", "list", "--project", PROJECT_ID, "--api-key", KEY, "--base-url", BASE]
    )
    assert code == cli.EXIT_USAGE
    assert "ConnectError" in out
    assert "Traceback" not in out


@respx.mock
def test_evals_list_table_output():
    respx.get(f"{BASE}/v1/projects/{PROJECT_ID}/eval-runs").mock(
        return_value=httpx.Response(200, json=[eval_list_row()])
    )
    out = cp1252_stream()
    code = cli.main(
        ["evals", "list", "--project", PROJECT_ID, "--api-key", KEY, "--base-url", BASE],
        out=out,
    )
    out.flush()
    written = out.buffer.getvalue().decode("cp1252")
    assert code == cli.EXIT_OK
    assert RUN_ID in written
    assert "ci-main" in written
    assert "completed" in written
    assert "3/3" in written
    assert DATASET_ID in written


@respx.mock
def test_evals_list_json_output_with_filters():
    payload = [eval_list_row()]
    route = respx.get(f"{BASE}/v1/projects/{PROJECT_ID}/eval-runs").mock(
        return_value=httpx.Response(200, json=payload)
    )
    code, out = invoke(
        [
            "evals", "list",
            "--project", PROJECT_ID,
            "--dataset", DATASET_ID,
            "--limit", "10",
            "--json",
            "--api-key", KEY,
            "--base-url", BASE,
        ]
    )
    assert code == cli.EXIT_OK
    assert json.loads(out) == payload
    assert route.calls[0].request.url.params["dataset_id"] == DATASET_ID
    assert route.calls[0].request.url.params["limit"] == "10"


@respx.mock
def test_evals_list_empty():
    respx.get(f"{BASE}/v1/projects/{PROJECT_ID}/eval-runs").mock(
        return_value=httpx.Response(200, json=[])
    )
    code, out = invoke(
        ["evals", "list", "--project", PROJECT_ID, "--api-key", KEY, "--base-url", BASE]
    )
    assert code == cli.EXIT_OK
    assert "no eval runs found" in out


def test_evals_list_missing_api_key_exits_usage(monkeypatch):
    monkeypatch.delenv("ANVIL_API_KEY", raising=False)
    code, out = invoke(["evals", "list", "--project", PROJECT_ID, "--base-url", BASE])
    assert code == cli.EXIT_USAGE
    assert "ANVIL_API_KEY" in out


@respx.mock
def test_evals_list_api_and_network_errors_exit_usage():
    respx.get(f"{BASE}/v1/projects/{PROJECT_ID}/eval-runs").mock(
        return_value=httpx.Response(401, json={"error": {"message": "Invalid API key"}})
    )
    code, out = invoke(
        ["evals", "list", "--project", PROJECT_ID, "--api-key", KEY, "--base-url", BASE]
    )
    assert code == cli.EXIT_USAGE
    assert "Invalid API key" in out
    assert "Traceback" not in out

    respx.get(f"{BASE}/v1/projects/{PROJECT_ID}/eval-runs").mock(
        side_effect=httpx.ConnectError("connection refused")
    )
    code, out = invoke(
        ["evals", "list", "--project", PROJECT_ID, "--api-key", KEY, "--base-url", BASE]
    )
    assert code == cli.EXIT_USAGE
    assert "ConnectError" in out
    assert "Traceback" not in out


@respx.mock
def test_health_connection_failure_is_reported_without_traceback():
    respx.get(f"{BASE}/healthz").mock(side_effect=httpx.ConnectError("connection refused"))

    code, out = invoke(["health", "--base-url", BASE])

    assert code == cli.EXIT_USAGE
    assert "API: unavailable" in out
    assert "DB: unknown" in out
    assert "Redis: unknown" in out
    assert "connection refused" in out
    assert "Traceback" not in out


# ---- --json output across remaining commands --------------------------------


@respx.mock
def test_health_json_healthy_and_cp1252_safe():
    respx.get(f"{BASE}/healthz").mock(
        return_value=httpx.Response(200, json={"db": True, "redis": True})
    )
    out = cp1252_stream()
    code = cli.main(["health", "--base-url", BASE, "--json"], out=out)
    out.flush()
    payload = json.loads(out.buffer.getvalue().decode("cp1252"))
    assert code == cli.EXIT_OK
    assert payload == {
        "api": "healthy",
        "db": "healthy",
        "redis": "healthy",
        "status_code": 200,
        "healthy": True,
    }


@respx.mock
def test_health_json_degraded_exits_one():
    respx.get(f"{BASE}/healthz").mock(
        return_value=httpx.Response(503, json={"db": True, "redis": False})
    )
    code, out = invoke(["health", "--base-url", BASE, "--json"])
    assert code == cli.EXIT_GATE_FAILED
    assert json.loads(out) == {
        "api": "degraded",
        "db": "healthy",
        "redis": "unhealthy",
        "status_code": 503,
        "healthy": False,
    }


@respx.mock
def test_health_json_http_and_connection_errors_exit_usage():
    respx.get(f"{BASE}/healthz").mock(
        return_value=httpx.Response(500, json={"detail": "internal error"})
    )
    code, out = invoke(["health", "--base-url", BASE, "--json"])
    payload = json.loads(out)
    assert code == cli.EXIT_USAGE
    assert payload["api"] == "error (HTTP 500)"
    assert payload["status_code"] == 500
    assert payload["healthy"] is False
    assert "HTTP 500" in payload["error"]

    respx.get(f"{BASE}/healthz").mock(side_effect=httpx.ConnectError("connection refused"))
    code, out = invoke(["health", "--base-url", BASE, "--json"])
    payload = json.loads(out)
    assert code == cli.EXIT_USAGE
    assert payload["api"] == "unavailable"
    assert payload["status_code"] is None
    assert payload["healthy"] is False
    assert "connection refused" in payload["error"]


@respx.mock
def test_eval_run_json_without_wait(tmp_path):
    row = run_row()
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=row))

    code, out = invoke(base_args(write_config(tmp_path), "--json"))

    assert code == cli.EXIT_OK
    assert json.loads(out) == {
        "run": row,
        "passed": None,
        "exit_code": cli.EXIT_OK,
        "wait": False,
        "failures": [],
        "comparison": None,
    }


@respx.mock
def test_eval_run_json_wait_pass(tmp_path):
    row = run_row()
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=row))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=row))

    code, out = invoke(
        base_args(write_config(tmp_path), "--wait", "--min-score", "accuracy=0.8", "--json")
    )

    assert code == cli.EXIT_OK
    assert json.loads(out) == {
        "run": row,
        "passed": True,
        "exit_code": cli.EXIT_OK,
        "wait": True,
        "failures": [],
        "comparison": None,
    }


@respx.mock
def test_eval_run_json_threshold_failure_exits_one(tmp_path):
    row = run_row()
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=row))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=row))

    code, out = invoke(
        base_args(write_config(tmp_path), "--wait", "--min-score", "accuracy=0.95", "--json")
    )

    payload = json.loads(out)
    assert code == cli.EXIT_GATE_FAILED
    assert payload["passed"] is False
    assert payload["exit_code"] == cli.EXIT_GATE_FAILED
    assert payload["wait"] is True
    assert payload["comparison"] is None
    assert any("0.900 < 0.950" in f for f in payload["failures"])


@respx.mock
def test_eval_run_json_regression_includes_comparison(tmp_path):
    row = run_row()
    comp = comparison("regressed")
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=row))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=row))
    respx.get(f"{BASE}/v1/eval-runs/compare").mock(return_value=httpx.Response(200, json=comp))

    code, out = invoke(
        base_args(write_config(tmp_path), "--wait", "--baseline-run", BASELINE_ID, "--json")
    )

    payload = json.loads(out)
    assert code == cli.EXIT_GATE_FAILED
    assert payload["passed"] is False
    assert payload["exit_code"] == cli.EXIT_GATE_FAILED
    assert payload["comparison"] == comp
    assert any("regressed" in f.lower() for f in payload["failures"])


@respx.mock
def test_eval_run_json_incomplete_and_timeout_exit_two(tmp_path):
    failed = run_row(status="failed")
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=failed))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=failed))

    code, out = invoke(base_args(write_config(tmp_path), "--wait", "--json"))
    payload = json.loads(out)
    assert code == cli.EXIT_RUN_INCOMPLETE
    assert payload["passed"] is False
    assert payload["exit_code"] == cli.EXIT_RUN_INCOMPLETE
    assert payload["failures"] == ["run failed"]

    running = run_row(status="running", progress=1)
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=running))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=running))

    code, out = invoke(base_args(write_config(tmp_path), "--wait", "--timeout", "0", "--json"))
    payload = json.loads(out)
    assert code == cli.EXIT_RUN_INCOMPLETE
    assert payload["passed"] is False
    assert payload["exit_code"] == cli.EXIT_RUN_INCOMPLETE
    assert any("did not finish" in f for f in payload["failures"])


@respx.mock
def test_traces_tail_json_emits_ndjson_with_dedup(monkeypatch):
    row_a = {
        "started_at": "2027-01-01T00:00:00Z",
        "status": "ok",
        "model": "tiny",
        "latency_ms": 12,
        "id": "a",
    }
    row_b = dict(row_a, id="b", status="error")
    route = respx.get(f"{BASE}/v1/projects/{RUN_ID}/traces").mock(
        side_effect=[
            httpx.Response(200, json={"items": [row_a], "next_cursor": None}),
            httpx.Response(200, json={"items": [row_b, row_a], "next_cursor": None}),
        ]
    )
    polls = []

    def sleep(_seconds):
        polls.append(1)
        if len(polls) == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(cli.time, "sleep", sleep)
    code, output = tail(monkeypatch, "--status", "error", "--json")
    assert code == cli.EXIT_OK
    lines = output.splitlines()
    assert [json.loads(line) for line in lines] == [row_a, row_b]
    assert all(call.request.url.params["status"] == "error" for call in route.calls)


def test_json_flag_formats_cli_errors_as_json(monkeypatch):
    monkeypatch.delenv("ANVIL_API_KEY", raising=False)
    code, out = invoke(["datasets", "list", "--project", PROJECT_ID, "--json"])
    payload = json.loads(out)
    assert code == cli.EXIT_USAGE
    assert "ANVIL_API_KEY" in payload["error"]


@respx.mock
def test_json_flag_formats_api_errors_as_json():
    respx.get(f"{BASE}/v1/projects/{PROJECT_ID}/datasets").mock(
        return_value=httpx.Response(401, json={"error": {"message": "Invalid API key"}})
    )
    code, out = invoke(
        ["datasets", "list", "--project", PROJECT_ID, "--json", "--api-key", KEY, "--base-url", BASE]
    )
    payload = json.loads(out)
    assert code == cli.EXIT_USAGE
    assert "Invalid API key" in payload["error"]
    assert "Traceback" not in out


@pytest.mark.parametrize(
    "threshold, expected_code, verdict, grader_gate",
    [("0.8", cli.EXIT_OK, "PASSED", "PASS"),
     ("0.95", cli.EXIT_GATE_FAILED, "FAILED", "FAIL")],
)
@respx.mock
def test_eval_run_markdown_gate(tmp_path, threshold, expected_code, verdict, grader_gate):
    row = dict(run_row(), project_id=PROJECT_ID)
    row["summary"]["p95_latency_ms"] = 120
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=row))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=row))

    code, out = invoke(base_args(
        write_config(tmp_path), "--wait", "--min-score", f"accuracy={threshold}",
        "--format", "markdown", "--web-url", "https://web.test",
    ))

    assert code == expected_code
    assert out.startswith(f"## Anvil evaluation - {verdict}\n")
    assert f"| accuracy | 0.900 | {grader_gate} | 120.00 | 0.001200 |" in out
    assert f"[View run](https://web.test/p/{PROJECT_ID}/evals/{RUN_ID})" in out
    assert "created (" not in out
    assert "completed: 3/3" not in out
    if expected_code == cli.EXIT_GATE_FAILED:
        assert "0.900 &lt; 0.950" in out


@respx.mock
def test_eval_run_markdown_baseline_regression(tmp_path, monkeypatch):
    monkeypatch.delenv("ANVIL_WEB_URL", raising=False)
    row = run_row()
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=row))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=row))
    respx.get(f"{BASE}/v1/eval-runs/compare").mock(
        return_value=httpx.Response(200, json=comparison("regressed"))
    )

    code, out = invoke(base_args(
        write_config(tmp_path), "--wait", "--baseline-run", BASELINE_ID, "--format", "markdown",
    ))

    assert code == cli.EXIT_GATE_FAILED
    assert "| accuracy | 0.900 | FAIL | - | 0.001200 |" in out
    assert f"[Run API details]({BASE}/v1/eval-runs/{RUN_ID})" in out
    assert "accuracy regressed" in out
    assert "compared on" not in out


@respx.mock
def test_eval_run_markdown_no_wait_and_timeout(tmp_path):
    row = run_row(status="running")
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=row))

    config = write_config(tmp_path)
    code, out = invoke(base_args(config, "--format", "markdown"))
    assert code == cli.EXIT_OK
    assert out.startswith("## Anvil evaluation - NOT GATED\n")

    code, out = invoke(base_args(config, "--format", "markdown", "--wait", "--timeout", "0"))
    assert code == cli.EXIT_RUN_INCOMPLETE
    assert out.startswith("## Anvil evaluation - INCOMPLETE\n")
    assert "did not finish" in out


@respx.mock
def test_eval_run_explicit_text_matches_default(tmp_path):
    row = run_row()
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=row))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=row))

    args = base_args(write_config(tmp_path), "--wait", "--min-score", "accuracy=0.8")
    assert invoke(args + ["--format", "text"]) == invoke(args)


# ---- composite readiness gates (#172) ---------------------------------------


def _composite_row(p95=500.0, cost=0.005, error_rate=0.05, graders=None):
    row = run_row(graders=graders)
    if p95 is not None:
        row["summary"]["p95_latency_ms"] = p95
    if cost is not None:
        row["summary"]["total_cost_usd"] = cost
    else:
        row["summary"].pop("total_cost_usd", None)
    if error_rate is not None:
        row["summary"]["error_rate"] = error_rate
    return row


@respx.mock
def test_composite_gates_pass_when_within_limits(tmp_path):
    row = _composite_row(p95=450.0, cost=0.004, error_rate=0.02)
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=row))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=row))

    code, out = invoke(
        base_args(
            write_config(tmp_path),
            "--wait",
            "--min-score",
            "accuracy=0.8",
            "--max-p95-latency-ms",
            "500",
            "--max-cost-usd",
            "0.01",
            "--max-error-rate",
            "0.05",
        )
    )
    assert code == cli.EXIT_OK, out
    assert "PASSED" in out


@pytest.mark.parametrize(
    ("flag", "value", "expected_fragment"),
    [
        ("--max-p95-latency-ms", "400", "p95_latency_ms: 850.00ms > 400.00ms"),
        ("--max-cost-usd", "0.01", "total_cost_usd: $0.050000 > $0.010000"),
        ("--max-error-rate", "0.1", "error_rate: 0.250 > 0.100"),
    ],
)
@respx.mock
def test_composite_gate_single_dimension_breach(tmp_path, flag, value, expected_fragment):
    row = _composite_row(p95=850.0, cost=0.05, error_rate=0.25)
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=row))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=row))

    code, out = invoke(base_args(write_config(tmp_path), "--wait", flag, value))
    assert code == cli.EXIT_GATE_FAILED, out
    assert expected_fragment in out


@respx.mock
def test_composite_gate_multi_dimension_breach_and_json_output(tmp_path):
    row = _composite_row(p95=1200.0, cost=0.12, error_rate=0.30)
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=row))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=row))

    code, out = invoke(
        base_args(
            write_config(tmp_path),
            "--wait",
            "--max-p95-latency-ms",
            "500",
            "--max-cost-usd",
            "0.05",
            "--max-error-rate",
            "0.1",
            "--json",
        )
    )
    assert code == cli.EXIT_GATE_FAILED, out
    payload = json.loads(out)
    assert payload["passed"] is False
    assert payload["exit_code"] == cli.EXIT_GATE_FAILED
    assert len(payload["failures"]) == 3
    joined = "\n".join(payload["failures"])
    assert "p95_latency_ms: 1200.00ms > 500.00ms" in joined
    assert "total_cost_usd: $0.120000 > $0.050000" in joined
    assert "error_rate: 0.300 > 0.100" in joined


@respx.mock
def test_composite_error_rate_derived_from_graders_when_absent(tmp_path):
    graders = {
        "accuracy": {
            "mean": 0.9,
            "pass_rate": 1.0,
            "scored_items": 3,
            "errored_items": 1,
            "tautological_items": 0,
        }
    }
    row = _composite_row(p95=100.0, cost=0.001, error_rate=None, graders=graders)
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=row))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=row))

    code, out = invoke(base_args(write_config(tmp_path), "--wait", "--max-error-rate", "0.2"))
    assert code == cli.EXIT_GATE_FAILED, out
    assert "error_rate: 0.250 > 0.200" in out


@respx.mock
def test_composite_missing_metrics_fail_closed(tmp_path):
    row = _composite_row(p95=None, cost=None, error_rate=None, graders={})
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=row))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=row))

    code, out = invoke(
        base_args(
            write_config(tmp_path),
            "--wait",
            "--max-p95-latency-ms",
            "500",
            "--max-cost-usd",
            "0.05",
            "--max-error-rate",
            "0.1",
        )
    )
    assert code == cli.EXIT_GATE_FAILED, out
    assert "p95_latency_ms: missing from summary" in out
    assert "total_cost_usd: missing from run summary" in out
    assert "error_rate: missing from run summary" in out


@pytest.mark.parametrize(
    ("flag", "value"),
    [
        ("--max-p95-latency-ms", "-1"),
        ("--max-p95-latency-ms", "nan"),
        ("--max-cost-usd", "-0.01"),
        ("--max-cost-usd", "inf"),
        ("--max-error-rate", "-0.1"),
        ("--max-error-rate", "1.5"),
    ],
)
@respx.mock
def test_composite_invalid_limits_exit_usage_without_api_call(tmp_path, flag, value):
    route = respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=run_row()))

    code, out = invoke(base_args(write_config(tmp_path), "--wait", flag, value))
    assert code == cli.EXIT_USAGE, out
    assert route.call_count == 0


@pytest.mark.parametrize(
    ("total_items", "failed_items", "scored_items", "errored_items", "limit", "expected"),
    [
        (4, 2, 2, 0, "0.05", "error_rate: 0.500 > 0.050"),
        (4, 4, 0, 0, "0.05", "error_rate: 1.000 > 0.050"),
        (4, 1, 2, 1, "0.25", "error_rate: 0.500 > 0.250"),
    ],
)
@respx.mock
def test_composite_error_rate_uses_real_summarize_shape(
    tmp_path, total_items, failed_items, scored_items, errored_items, limit, expected
):
    row = run_row(
        graders={
            "accuracy": {
                "mean": 0.9 if scored_items else None,
                "pass_rate": 1.0 if scored_items else None,
                "scored_items": scored_items,
                "errored_items": errored_items,
                "tautological_items": 0,
            }
        }
    )
    row["summary"]["total_items"] = total_items
    row["summary"]["failed_items"] = failed_items
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=row))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=row))

    code, out = invoke(base_args(write_config(tmp_path), "--wait", "--max-error-rate", limit))
    assert code == cli.EXIT_GATE_FAILED, out
    assert expected in out


@respx.mock
def test_composite_gates_markdown_output_lists_breaches(tmp_path):
    row = _composite_row(p95=900.0, cost=0.05, error_rate=0.2)
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=row))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=row))

    code, out = invoke(
        base_args(
            write_config(tmp_path),
            "--wait",
            "--format",
            "markdown",
            "--max-p95-latency-ms",
            "500",
            "--max-cost-usd",
            "0.01",
            "--max-error-rate",
            "0.1",
        )
    )
    assert code == cli.EXIT_GATE_FAILED, out
    assert out.startswith("## Anvil evaluation - FAILED\n")
    assert "p95\\_latency\\_ms: 900.00ms &gt; 500.00ms" in out
    assert "total\\_cost\\_usd: $0.050000 &gt; $0.010000" in out
    assert "error\\_rate: 0.200 &gt; 0.100" in out


@respx.mock
def test_composite_zero_boundary_thresholds(tmp_path):
    ok_row = _composite_row(p95=0.0, cost=0.0, error_rate=0.0)
    respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=ok_row))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=ok_row))

    args = base_args(
        write_config(tmp_path),
        "--wait",
        "--max-p95-latency-ms",
        "0",
        "--max-cost-usd",
        "0",
        "--max-error-rate",
        "0",
    )
    code, out = invoke(args)
    assert code == cli.EXIT_OK, out

    fail_row = _composite_row(p95=0.01, cost=0.000001, error_rate=0.01)
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=fail_row))
    code, out = invoke(args)
    assert code == cli.EXIT_GATE_FAILED, out
    assert "p95_latency_ms: 0.01ms > 0.00ms" in out
    assert "total_cost_usd: $0.000001 > $0.000000" in out
    assert "error_rate: 0.010 > 0.000" in out


# --------------------------------------------------------------- traces get

TRACE_ID = "44444444-4444-4444-4444-444444444444"


def span_row(sid, name, parent=None, **overrides):
    row = {
        "id": sid,
        "parent_span_id": parent,
        "name": name,
        "type": "llm",
        "status": "ok",
        "cost_usd": None,
        "error": None,
        "started_at": "2027-01-01T00:00:00Z",
        "ended_at": "2027-01-01T00:00:00.250000Z",
    }
    row.update(overrides)
    return row


def trace_row(spans):
    return {
        "id": TRACE_ID,
        "name": "ask",
        "status": "error",
        "latency_ms": 900,
        "total_cost_usd": 0.0012,
        "spans": spans,
    }


def get_trace(*extra, trace_id=TRACE_ID):
    return invoke(
        ["traces", "get", trace_id, "--base-url", BASE, "--api-key", KEY, *extra]
    )


def mock_trace(status=200, **kwargs):
    return respx.get(f"{BASE}/v1/traces/{TRACE_ID}").mock(
        return_value=httpx.Response(status, **kwargs)
    )


@respx.mock
def test_traces_get_renders_an_indented_tree():
    route = mock_trace(
        json=trace_row(
            [
                span_row("a", "root", type="chain"),
                span_row("b", "retrieve", "a", type="retrieval", ended_at=None),
                span_row("c", "generate", "a", cost_usd=0.0012, status="error", error="boom"),
                span_row("d", "rerank", "b"),
            ]
        )
    )
    code, text = get_trace()

    assert code == cli.EXIT_OK
    assert route.calls[0].request.headers["authorization"] == f"Bearer {KEY}"
    assert text.splitlines()[2:] == [
        "- [chain] root  latency=250ms  cost=-",
        "  - [retrieval] retrieve  latency=-  cost=-",
        "    - [llm] rerank  latency=250ms  cost=-",
        "  - [llm] generate  latency=250ms  cost=$0.001200",
        "      error: boom",
    ]


@respx.mock
def test_traces_get_keeps_orphaned_and_cyclic_spans():
    mock_trace(
        json=trace_row(
            [span_row("a", "orphan", "gone"), span_row("b", "loop1", "c"),
             span_row("c", "loop2", "b")]
        )
    )
    code, text = get_trace()

    assert code == cli.EXIT_OK
    for name in ("orphan", "loop1", "loop2"):
        assert text.count(name) == 1


@respx.mock
def test_traces_get_strips_terminal_control_codes():
    mock_trace(json=trace_row([span_row("a", "x", error="bad\x1b[2J\nsecond line")]))

    _, text = get_trace()

    assert "\x1b" not in text
    assert "error: bad?[2J second line" in text


@respx.mock
def test_traces_get_json_prints_the_response():
    payload = trace_row([span_row("a", "root")])
    mock_trace(json=payload)

    code, text = get_trace("--json")

    assert code == cli.EXIT_OK
    assert json.loads(text) == payload


@pytest.mark.parametrize(
    ("status", "expected"),
    [(401, "check that ANVIL_API_KEY"), (403, "'read' or 'full' scope"), (404, "not found (404)"), (500, "500: kaput")],
)
@respx.mock
def test_traces_get_http_errors_exit_non_zero(status, expected):
    mock_trace(status, json={"error": {"code": "x", "message": "kaput"}})

    code, text = get_trace()

    assert code == cli.EXIT_USAGE
    assert expected in text


def test_traces_get_rejects_a_malformed_id_without_calling_the_api():
    code, text = get_trace(trace_id="../projects")

    assert code == cli.EXIT_USAGE
    assert "not a valid trace id" in text


def test_traces_get_without_a_key(monkeypatch):
    monkeypatch.delenv("ANVIL_API_KEY", raising=False)

    code, text = invoke(["traces", "get", TRACE_ID])

    assert code == cli.EXIT_USAGE
    assert "no API key" in text


# ---- gate settings in the config file (#173) ----------------------------------

GATED = {
    "dataset": DATASET_ID,
    "target": {"mode": "rescore"},
    "graders": ["accuracy"],
    "min_score": {"accuracy": 0.8},
    "max_p95_latency_ms": 500,
    "max_cost_usd": 0.01,
    "max_error_rate": 0.1,
}
CONNECTION = ("--api-key", KEY, "--base-url", BASE)


def gate(tmp_path, monkeypatch, config, *flags, row=None, filename="anvil.yml"):
    """Run the gate from a folder that has `config` in it. Returns code, output and sent body."""
    row = row or _composite_row(p95=400.0, cost=0.005, error_rate=0.05)
    sent = respx.post(f"{BASE}/v1/eval-runs").mock(return_value=httpx.Response(201, json=row))
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(return_value=httpx.Response(200, json=row))
    content = config if isinstance(config, str) else json.dumps(config)
    (tmp_path / filename).write_text(content, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    code, out = invoke(["eval", "run", "--wait", *CONNECTION, *flags])
    return code, out, json.loads(sent.calls.last.request.content) if sent.called else None


@respx.mock
def test_anvil_yml_is_found_and_holds_the_whole_gate(tmp_path, monkeypatch):
    code, out, body = gate(tmp_path, monkeypatch, GATED)
    assert code == cli.EXIT_OK, out
    assert body["dataset_id"] == DATASET_ID
    assert body["graders"] == [{"name": "accuracy", "config": {}}]
    # The API rejects fields it does not know, and the gate is not its business.
    assert set(body) == {"dataset_id", "name", "target", "graders"}


@pytest.mark.parametrize(
    ("limit", "message"),
    [
        ({"min_score": {"accuracy": 0.95}}, "accuracy: 0.900 < 0.950"),
        ({"max_p95_latency_ms": 300}, "p95_latency_ms: 400.00ms > 300.00ms"),
        ({"max_cost_usd": 0}, "total_cost_usd: $0.005000 > $0.000000"),
        ({"max_error_rate": 0}, "error_rate: 0.050 > 0.000"),
    ],
)
@respx.mock
def test_each_limit_in_the_file_can_fail_the_gate(tmp_path, monkeypatch, limit, message):
    code, out, _ = gate(tmp_path, monkeypatch, {**GATED, **limit})
    assert code == cli.EXIT_GATE_FAILED, out
    assert out.count("  - ") == 1
    assert message in out


@pytest.mark.parametrize(
    ("in_file", "flags"),
    [
        ({"min_score": {"accuracy": 0.95}}, ("--min-score", "accuracy=0.8")),
        ({"max_p95_latency_ms": 300}, ("--max-p95-latency-ms", "400")),
        ({"max_cost_usd": 0.001}, ("--max-cost-usd", "0.005")),
        ({"max_error_rate": 0.01}, ("--max-error-rate", "0.05")),
    ],
)
@respx.mock
def test_a_flag_overrides_the_file(tmp_path, monkeypatch, in_file, flags):
    assert gate(tmp_path, monkeypatch, {**GATED, **in_file})[0] == cli.EXIT_GATE_FAILED
    code, out, _ = gate(tmp_path, monkeypatch, {**GATED, **in_file}, *flags)
    assert code == cli.EXIT_OK, out


@respx.mock
def test_a_flag_of_zero_is_still_a_flag(tmp_path, monkeypatch):
    code, out, _ = gate(tmp_path, monkeypatch, GATED, "--max-cost-usd", "0")
    assert code == cli.EXIT_GATE_FAILED
    assert "total_cost_usd" in out


@respx.mock
def test_overriding_one_limit_keeps_the_others(tmp_path, monkeypatch):
    row = _composite_row(p95=900.0, cost=0.005, error_rate=0.05)
    config = {**GATED, "min_score": {"accuracy": 0.95, "citation_present": 0.9}}
    code, out, _ = gate(tmp_path, monkeypatch, config, "--min-score", "accuracy=0.5", row=row)
    assert code == cli.EXIT_GATE_FAILED
    assert "citation_present: no such grader" in out
    assert "p95_latency_ms: 900.00ms" in out
    assert "accuracy:" not in out


@respx.mock
def test_dataset_and_name_flags_override_the_file(tmp_path, monkeypatch):
    flags = ("--dataset", BASELINE_ID, "--name", "pr-7")
    _, _, body = gate(tmp_path, monkeypatch, {**GATED, "name": "nightly"}, *flags)
    assert (body["dataset_id"], body["name"]) == (BASELINE_ID, "pr-7")


@respx.mock
def test_which_file_is_used(tmp_path, monkeypatch):
    def name(*flags):
        return gate(tmp_path, monkeypatch, {**GATED, "name": "old"}, *flags, filename="eval.yaml")[2]["name"]

    assert name() == "old"
    (tmp_path / "anvil.yml").write_text(json.dumps({**GATED, "name": "new"}), encoding="utf-8")
    assert name() == "new"
    assert name("--config", "eval.yaml") == "old"


@respx.mock
def test_real_yaml_is_read(tmp_path, monkeypatch):
    config = f"""
# thresholds live next to the run
dataset: {DATASET_ID}
target: {{mode: rescore}}
graders: [accuracy]
min_score:
  accuracy: 0.95
max_cost_usd:   # no limit yet
"""
    code, out, _ = gate(tmp_path, monkeypatch, config)
    assert code == cli.EXIT_GATE_FAILED
    assert "0.900 < 0.950" in out
    assert "total_cost_usd" not in out


@pytest.mark.parametrize(
    ("wrong", "message"),
    [
        ({"dataset": 7}, "'dataset' must be a dataset id, got 7"),
        ({"target": "generate"}, "'target' must be a mapping"),
        ({"graders": "accuracy"}, "'graders' must be a list, got 'accuracy'"),
        ({"min_score": 0.8}, "'min_score' must be a mapping of grader to minimum"),
        ({"min_score": ["accuracy=0.8"]}, "'min_score' must be a mapping of grader to minimum"),
        ({"min_score": {"accuracy": "0.8"}}, "min_score for 'accuracy' must be a number, got '0.8'"),
        ({"min_score": {"accuracy": True}}, "min_score for 'accuracy' must be a number, got True"),
        ({"min_score": {"accuracy": None}}, "min_score for 'accuracy' must be a number, got None"),
        ({"max_p95_latency_ms": "2s"}, "'max_p95_latency_ms' must be a number of at least 0, got '2s'"),
        ({"max_cost_usd": -1}, "'max_cost_usd' must be a number of at least 0, got -1"),
        ({"max_cost_usd": float("nan")}, "'max_cost_usd' must be a number of at least 0, got nan"),
        ({"max_error_rate": 5}, "'max_error_rate' must be between 0 and 1, got 5"),
        ({"max_cost": 1}, "unknown limit 'max_cost'; use one of min_score, max_p95_latency_ms"),
        ({"min_scores": {"accuracy": 1}}, "unknown limit 'min_scores'"),
    ],
)
@respx.mock
def test_a_malformed_file_is_refused_before_a_run_is_created(tmp_path, monkeypatch, wrong, message):
    yaml = pytest.importorskip("yaml")
    code, out, body = gate(tmp_path, monkeypatch, yaml.safe_dump({**GATED, **wrong}))
    assert code == cli.EXIT_USAGE, out
    assert f"error: anvil.yml: {message}" in out
    assert body is None


@respx.mock
def test_a_flag_does_not_hide_a_malformed_file(tmp_path, monkeypatch):
    config = {**GATED, "max_cost_usd": "cheap"}
    code, out, body = gate(tmp_path, monkeypatch, config, "--max-cost-usd", "1")
    assert (code, body) == (cli.EXIT_USAGE, None), out


@pytest.mark.parametrize("output_args", [
    [],
    ["--format", "markdown"],
    ["--json"],
])
@respx.mock
def test_prompt_version_id_forwarded(tmp_path, output_args):
    version_id = "44444444-4444-4444-4444-444444444444"
    row = dict(run_row(), prompt_version_id=version_id)

    route = respx.post(f"{BASE}/v1/eval-runs").mock(
        return_value=httpx.Response(201, json=row)
    )

    config = write_config(tmp_path, target={"mode": "generate"})
    code, out = invoke(
        base_args(config, "--prompt-version-id", version_id, *output_args)
    )

    assert code == cli.EXIT_OK, out
    assert route.called
    assert json.loads(route.calls.last.request.content)["prompt_version_id"] == version_id
    if "--json" in output_args:
        assert json.loads(out)["run"]["prompt_version_id"] == version_id
    else:
        assert version_id in out


@pytest.mark.parametrize("version_id", ["invalid", "", "1234"])
@respx.mock
def test_invalid_prompt_version_id(tmp_path, version_id):
    route = respx.post(f"{BASE}/v1/eval-runs").mock(
        return_value=httpx.Response(201, json=run_row())
    )
    config = write_config(tmp_path, target={"mode": "generate"})

    code, out = invoke(base_args(config, "--prompt-version-id", version_id))

    assert code == cli.EXIT_USAGE
    assert "valid UUID" in out
    assert not route.called


@respx.mock
def test_prompt_version_id_is_optional(tmp_path):
    route = respx.post(f"{BASE}/v1/eval-runs").mock(
        return_value=httpx.Response(201, json=run_row())
    )

    code, out = invoke(base_args(write_config(tmp_path)))

    assert code == cli.EXIT_OK, out
    assert "prompt_version_id" not in json.loads(route.calls.last.request.content)


# ------------------------------------------------------- test upload-traces


def _sample_trace(index=0):
    return {
        "id": f"00000000-0000-0000-0000-{index:012d}",
        "name": f"test-run-{index}",
        "status": "ok",
        "started_at": "2027-01-02T00:00:00+00:00",
        "ended_at": "2027-01-02T00:00:01+00:00",
        "spans": [],
    }


def _write_batch(tmp_path, traces, name="traces.json"):
    path = tmp_path / name
    path.write_text(json.dumps({"traces": traces}), encoding="utf-8")
    return path


@respx.mock
def test_upload_traces_happy_path(tmp_path, monkeypatch):
    monkeypatch.setenv("ANVIL_API_KEY", KEY)
    monkeypatch.setenv("ANVIL_BASE_URL", BASE)
    traces = [_sample_trace(1)]
    batch_file = _write_batch(tmp_path, traces)
    route = respx.post(f"{BASE}/v1/ingest/traces").mock(
        return_value=httpx.Response(202, json={"accepted": 1})
    )

    code, text = invoke(["test", "upload-traces", str(batch_file)])

    assert code == cli.EXIT_OK, text
    assert "uploaded 1 trace in 1 batch" in text
    assert route.call_count == 1
    assert route.calls[0].request.headers["authorization"] == f"Bearer {KEY}"
    assert json.loads(route.calls[0].request.content) == {"traces": traces}


@respx.mock
def test_upload_traces_chunks_large_batches(tmp_path, monkeypatch):
    monkeypatch.setenv("ANVIL_API_KEY", KEY)
    monkeypatch.setenv("ANVIL_BASE_URL", BASE)
    traces = [_sample_trace(i) for i in range(501)]
    batch_file = _write_batch(tmp_path, traces)
    route = respx.post(f"{BASE}/v1/ingest/traces").mock(
        return_value=httpx.Response(202, json={"accepted": 500})
    )

    code, text = invoke(["test", "upload-traces", str(batch_file)])

    assert code == cli.EXIT_OK, text
    assert "uploaded 501 traces in 2 batches" in text
    assert route.call_count == 2
    assert len(json.loads(route.calls[0].request.content)["traces"]) == 500
    assert len(json.loads(route.calls[1].request.content)["traces"]) == 1


@respx.mock
def test_upload_traces_empty_batch_exits_zero_without_http_call(tmp_path, monkeypatch):
    monkeypatch.delenv("ANVIL_API_KEY", raising=False)
    batch_file = _write_batch(tmp_path, [])
    route = respx.post(f"{BASE}/v1/ingest/traces").mock(
        return_value=httpx.Response(202, json={"accepted": 0})
    )

    code, text = invoke(["test", "upload-traces", str(batch_file)])

    assert code == cli.EXIT_OK, text
    assert "no traces to upload" in text
    assert route.call_count == 0


def test_upload_traces_missing_api_key_exits_usage(tmp_path, monkeypatch):
    monkeypatch.delenv("ANVIL_API_KEY", raising=False)
    batch_file = _write_batch(tmp_path, [_sample_trace(1)])

    code, text = invoke(["test", "upload-traces", str(batch_file), "--base-url", BASE])

    assert code == cli.EXIT_USAGE
    assert "ANVIL_API_KEY" in text


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("{bad json", "not valid JSON"),
        ("[]", "with a 'traces' array"),
        ('{"traces": "nope"}', "with a 'traces' array"),
        ('{"traces": ["not-an-object"]}', "must be JSON objects"),
    ],
)
def test_upload_traces_rejects_invalid_files(tmp_path, monkeypatch, content, expected):
    monkeypatch.setenv("ANVIL_API_KEY", KEY)
    bad = tmp_path / "bad.json"
    bad.write_text(content, encoding="utf-8")

    code, text = invoke(["test", "upload-traces", str(bad), "--base-url", BASE])

    assert code == cli.EXIT_USAGE
    assert expected in text


def test_upload_traces_missing_file_exits_usage(monkeypatch):
    monkeypatch.setenv("ANVIL_API_KEY", KEY)

    code, text = invoke(["test", "upload-traces", "missing-traces.json", "--base-url", BASE])

    assert code == cli.EXIT_USAGE
    assert "couldn't read trace file" in text


@respx.mock
def test_upload_traces_http_and_network_errors_exit_usage(tmp_path, monkeypatch):
    monkeypatch.setenv("ANVIL_API_KEY", KEY)
    monkeypatch.setenv("ANVIL_BASE_URL", BASE)
    batch_file = _write_batch(tmp_path, [_sample_trace(1)])

    respx.post(f"{BASE}/v1/ingest/traces").mock(
        return_value=httpx.Response(401, json={"error": {"message": "Invalid API key"}})
    )
    code, text = invoke(["test", "upload-traces", str(batch_file)])
    assert code == cli.EXIT_USAGE
    assert "Invalid API key" in text
    assert KEY not in text
    assert "Traceback" not in text

    respx.post(f"{BASE}/v1/ingest/traces").mock(
        side_effect=httpx.ConnectError("connection refused")
    )
    code, text = invoke(["test", "upload-traces", str(batch_file)])
    assert code == cli.EXIT_USAGE
    assert "ConnectError" in text
    assert "Traceback" not in text


# ------------------------------------------------------- eval gate --compare


def _gate_comparison(
    verdict="improved",
    *,
    reason=None,
    mean_a=0.8,
    mean_b=0.9,
    p95_a=300.0,
    p95_b=320.0,
    cost_a=0.004,
    cost_b=0.005,
    partial=False,
):
    return {
        "run_a": {"id": BASELINE_ID, "name": "baseline", "total_items": 40},
        "run_b": {"id": RUN_ID, "name": "candidate", "total_items": 40},
        "compared_items": 40,
        "partial": partial,
        "graders": [
            {
                "grader": "accuracy",
                "n": 40,
                "mean_a": mean_a,
                "mean_b": mean_b,
                "delta": mean_b - mean_a,
                "ci": [mean_b - mean_a - 0.05, mean_b - mean_a + 0.05],
                "p_value": 0.002 if verdict != "inconclusive" else 0.42,
                "significant": verdict != "inconclusive",
                "verdict": verdict,
                "reason": reason,
                "tautological_pairs": 0,
            }
        ],
        "latency": {
            "a": 200.0,
            "b": 210.0,
            "delta": 10.0,
            "p95_a": p95_a,
            "p95_b": p95_b,
            "p95_delta": (p95_b - p95_a) if (p95_a is not None and p95_b is not None) else None,
        },
        "cost": {
            "a": cost_a,
            "b": cost_b,
            "delta": cost_b - cost_a,
            "mean_a": cost_a / 40,
            "mean_b": cost_b / 40,
        },
    }


def _gate_args(*extra):
    return [
        "eval",
        "gate",
        "--run",
        RUN_ID,
        "--compare",
        BASELINE_ID,
        "--api-key",
        KEY,
        "--base-url",
        BASE,
        *extra,
    ]


@respx.mock
def test_eval_gate_improved_within_budgets_passes():
    run_route = respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(
        return_value=httpx.Response(
            200, json=_composite_row(p95=320.0, cost=0.005, error_rate=0.02)
        )
    )
    cmp_route = respx.get(f"{BASE}/v1/eval-runs/compare").mock(
        return_value=httpx.Response(200, json=_gate_comparison("improved"))
    )

    code, out = invoke(
        _gate_args(
            "--max-p95-latency-ms",
            "500",
            "--max-cost-usd",
            "0.01",
            "--max-error-rate",
            "0.05",
        )
    )

    assert code == cli.EXIT_OK, out
    assert run_route.called
    assert cmp_route.calls[0].request.url.params["a"] == BASELINE_ID
    assert cmp_route.calls[0].request.url.params["b"] == RUN_ID
    assert "grader:accuracy" in out
    assert "improved" in out
    assert "budget:p95_latency_ms" in out
    assert "budget:total_cost_usd" in out
    assert "budget:error_rate" in out
    assert "PASSED" in out


@respx.mock
def test_eval_gate_regressed_fails_even_with_allow_inconclusive():
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(
        return_value=httpx.Response(200, json=_composite_row())
    )
    respx.get(f"{BASE}/v1/eval-runs/compare").mock(
        return_value=httpx.Response(
            200, json=_gate_comparison("regressed", mean_a=0.9, mean_b=0.4)
        )
    )

    code, out = invoke(_gate_args("--allow-inconclusive"))

    assert code == cli.EXIT_GATE_FAILED, out
    assert "regressed" in out
    assert "FAIL" in out
    assert "FAILED:" in out


@respx.mock
def test_eval_gate_inconclusive_fails_by_default_and_passes_when_allowed():
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(
        return_value=httpx.Response(200, json=_composite_row())
    )
    respx.get(f"{BASE}/v1/eval-runs/compare").mock(
        return_value=httpx.Response(
            200,
            json=_gate_comparison(
                "inconclusive", reason="insufficient_data", mean_a=0.85, mean_b=0.84
            ),
        )
    )

    code_strict, out_strict = invoke(_gate_args())
    assert code_strict == cli.EXIT_GATE_FAILED, out_strict
    assert "inconclusive (insufficient_data)" in out_strict
    assert "--allow-inconclusive" in out_strict
    assert "FAILED:" in out_strict

    code_allowed, out_allowed = invoke(_gate_args("--allow-inconclusive"))
    assert code_allowed == cli.EXIT_OK, out_allowed
    assert "inconclusive (insufficient_data) [allowed]" in out_allowed
    assert "PASSED" in out_allowed


@pytest.mark.parametrize(
    ("flag", "value", "expected"),
    [
        ("--max-p95-latency-ms", "200", "p95_latency_ms: 500.00ms > 200.00ms"),
        ("--max-cost-usd", "0.001", "total_cost_usd: $0.005000 > $0.001000"),
        ("--max-error-rate", "0.01", "error_rate: 0.050 > 0.010"),
    ],
)
@respx.mock
def test_eval_gate_fails_on_budget_breach(flag, value, expected):
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(
        return_value=httpx.Response(
            200, json=_composite_row(p95=500.0, cost=0.005, error_rate=0.05)
        )
    )
    respx.get(f"{BASE}/v1/eval-runs/compare").mock(
        return_value=httpx.Response(200, json=_gate_comparison("improved"))
    )

    code, out = invoke(_gate_args(flag, value))

    assert code == cli.EXIT_GATE_FAILED, out
    assert expected in out
    assert "FAILED:" in out


@respx.mock
def test_eval_gate_uses_comparison_latency_and_cost_when_summary_omits_them():
    bare_run = run_row()
    bare_run["summary"].pop("total_cost_usd", None)
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(
        return_value=httpx.Response(200, json=bare_run)
    )
    respx.get(f"{BASE}/v1/eval-runs/compare").mock(
        return_value=httpx.Response(
            200, json=_gate_comparison("improved", p95_b=650.0, cost_b=0.025)
        )
    )

    code, out = invoke(_gate_args("--max-p95-latency-ms", "500", "--max-cost-usd", "0.01"))

    assert code == cli.EXIT_GATE_FAILED, out
    assert "p95_latency_ms: 650.00ms > 500.00ms" in out
    assert "total_cost_usd: $0.025000 > $0.010000" in out


@respx.mock
def test_eval_gate_ignores_comparison_latency_and_cost_when_coverage_is_partial():
    bare_run = run_row()
    bare_run["summary"].pop("total_cost_usd", None)
    comparison = _gate_comparison("improved", p95_b=100.0, cost_b=0.001, partial=True)
    comparison["compared_items"] = 30
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(
        return_value=httpx.Response(200, json=bare_run)
    )
    respx.get(f"{BASE}/v1/eval-runs/compare").mock(
        return_value=httpx.Response(200, json=comparison)
    )

    code, out = invoke(_gate_args("--max-p95-latency-ms", "500", "--max-cost-usd", "0.01"))

    assert code == cli.EXIT_GATE_FAILED, out
    assert "p95_latency_ms: missing from summary" in out
    assert "total_cost_usd: missing from run summary" in out


@respx.mock
def test_eval_gate_incomplete_run_exits_two():
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(
        return_value=httpx.Response(200, json=run_row(status="running", progress=1, total=3))
    )
    cmp_route = respx.get(f"{BASE}/v1/eval-runs/compare").mock(
        return_value=httpx.Response(200, json=_gate_comparison("improved"))
    )

    code, out = invoke(_gate_args())

    assert code == cli.EXIT_RUN_INCOMPLETE, out
    assert "run running" in out
    assert not cmp_route.called


@respx.mock
def test_eval_gate_json_output_includes_verdict_and_failures():
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(
        return_value=httpx.Response(
            200, json=_composite_row(p95=600.0, cost=0.005, error_rate=0.02)
        )
    )
    respx.get(f"{BASE}/v1/eval-runs/compare").mock(
        return_value=httpx.Response(
            200, json=_gate_comparison("regressed", mean_a=0.9, mean_b=0.5)
        )
    )

    code, out = invoke(_gate_args("--max-p95-latency-ms", "500", "--json"))

    assert code == cli.EXIT_GATE_FAILED
    payload = json.loads(out)
    assert payload["passed"] is False
    assert payload["exit_code"] == cli.EXIT_GATE_FAILED
    assert payload["run_id"] == RUN_ID
    assert payload["baseline_run_id"] == BASELINE_ID
    assert len(payload["failures"]) == 2


@respx.mock
def test_eval_gate_output_encodes_on_cp1252():
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(
        return_value=httpx.Response(
            200, json=_composite_row(p95=600.0, cost=0.02, error_rate=0.2)
        )
    )
    respx.get(f"{BASE}/v1/eval-runs/compare").mock(
        return_value=httpx.Response(
            200,
            json=_gate_comparison("regressed", mean_a=0.9, mean_b=0.4, partial=True),
        )
    )

    out = cp1252_stream()
    code = cli.main(
        _gate_args(
            "--max-p95-latency-ms",
            "500",
            "--max-cost-usd",
            "0.01",
            "--max-error-rate",
            "0.1",
        ),
        out=out,
    )
    out.flush()
    written = out.buffer.getvalue().decode("cp1252")
    assert code == cli.EXIT_GATE_FAILED
    assert "partial" in written
    assert "FAILED:" in written


@pytest.mark.parametrize(
    ("flag", "value"),
    [
        ("--max-p95-latency-ms", "-1"),
        ("--max-cost-usd", "-0.5"),
        ("--max-error-rate", "1.5"),
    ],
)
def test_eval_gate_rejects_invalid_budget_flags(flag, value):
    code, out = invoke(_gate_args(flag, value))
    assert code == cli.EXIT_USAGE
    assert flag in out


def test_eval_gate_missing_api_key_exits_usage(monkeypatch):
    monkeypatch.delenv("ANVIL_API_KEY", raising=False)
    code, out = invoke(
        ["eval", "gate", "--run", RUN_ID, "--compare", BASELINE_ID, "--base-url", BASE]
    )
    assert code == cli.EXIT_USAGE
    assert "ANVIL_API_KEY" in out


@respx.mock
def test_eval_gate_api_error_exits_usage():
    respx.get(f"{BASE}/v1/eval-runs/{RUN_ID}").mock(
        return_value=httpx.Response(404, json={"error": {"message": "Eval run not found"}})
    )
    code, out = invoke(_gate_args())
    assert code == cli.EXIT_USAGE
    assert "Eval run not found" in out
    assert "Traceback" not in out
