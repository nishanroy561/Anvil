"""`anvil` — CI evaluation gate and trace inspection.

Exit codes:
    0  every threshold met, no significant regression against baseline
    1  threshold failed or grader significantly regressed
    2  run did not finish (failed, cancelled, or timed out)
    3  invocation/config/credential/API error (`EXIT_USAGE`)

Eval uses `ANVIL_API_KEY` (ADR-0021). `traces tail` requires an Anvil session.
`traces get` uses `ANVIL_API_KEY` (ADR-0026); it exits 0 on success, 3 on any error.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import os
import sys
import time
import uuid
from datetime import datetime
from typing import Any
from urllib.parse import quote

from ._client import MAX_BATCH

DEFAULT_BASE_URL = "http://localhost:8000"
POLL_INTERVAL_S = 3.0
DEFAULT_TIMEOUT_S = 1800.0

EXIT_OK = 0
EXIT_GATE_FAILED = 1
EXIT_RUN_INCOMPLETE = 2
EXIT_USAGE = 3

TERMINAL = ("completed", "failed", "cancelled")

GATE_CONFIG = "anvil.yml"
LEGACY_CONFIG = "eval.yaml"
LIMIT_KEYS = ("max_p95_latency_ms", "max_cost_usd", "max_error_rate")


class CliError(Exception):
    """A problem with the invocation or environment — exits `EXIT_USAGE`."""


def find_config(path: str | None) -> str:
    """The given path, else `./anvil.yml` if there is one, else `./eval.yaml`."""
    return path or (GATE_CONFIG if os.path.isfile(GATE_CONFIG) else LEGACY_CONFIG)


def load_config(path: str) -> dict:
    """Read `eval.yaml` using PyYAML if installed, falling back to JSON."""
    try:
        with open(path, encoding="utf-8") as fh:
            raw = fh.read()
    except OSError as exc:
        raise CliError(f"couldn't read config {path!r}: {exc}") from exc

    try:
        import yaml  # type: ignore

        parsed = yaml.safe_load(raw)
    except ImportError:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise CliError(
                f"{path} isn't valid JSON and PyYAML isn't installed, so YAML can't be "
                f"parsed. Install it with: pip install 'anvil-sdk[cli]'  ({exc})"
            ) from exc
    except Exception as exc:
        raise CliError(f"{path} is not valid YAML: {exc}") from exc

    if not isinstance(parsed, dict):
        raise CliError(f"{path} must contain a mapping at the top level")
    return parsed


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    )


def validate_config(config: dict, path: str) -> None:
    """Refuse a malformed config, naming the key, before anything is sent."""
    for key, kind, expected in (
        ("dataset", str, "a dataset id"),
        ("name", str, "text"),
        ("target", dict, "a mapping"),
        ("graders", list, "a list"),
        ("min_score", dict, "a mapping of grader to minimum, such as 'accuracy: 0.8'"),
    ):
        if config.get(key) is not None and not isinstance(config[key], kind):
            raise CliError(f"{path}: '{key}' must be {expected}, got {config[key]!r}")

    for grader, minimum in (config.get("min_score") or {}).items():
        if not isinstance(grader, str) or not _is_number(minimum):
            raise CliError(f"{path}: min_score for {grader!r} must be a number, got {minimum!r}")
    for key in LIMIT_KEYS:
        value = config.get(key)
        if value is None:
            continue
        if not _is_number(value) or value < 0:
            raise CliError(f"{path}: '{key}' must be a number of at least 0, got {value!r}")
        if key == "max_error_rate" and value > 1:
            raise CliError(f"{path}: '{key}' must be between 0 and 1, got {value!r}")

    # A misspelled limit would switch off that part of the gate while CI stays green.
    for key in config:
        if str(key).lower().startswith(("min", "max")) and key not in ("min_score", *LIMIT_KEYS):
            known = ", ".join(("min_score", *LIMIT_KEYS))
            raise CliError(f"{path}: unknown limit {key!r}; use one of {known}")


def build_run_body(
    config: dict,
    dataset_id: str,
    name: str | None,
    *,
    prompt_version_id: str | None = None,
) -> dict:
    """Turn the config file into a `POST /v1/eval-runs` body."""
    target = dict(config.get("target") or {})
    prompt_file = target.pop("prompt_file", None)
    if prompt_file:
        if target.get("prompt"):
            raise CliError("target has both 'prompt' and 'prompt_file'; use one")
        try:
            with open(prompt_file, encoding="utf-8") as fh:
                target["prompt"] = fh.read()
        except OSError as exc:
            raise CliError(f"couldn't read prompt_file {prompt_file!r}: {exc}") from exc

    target.setdefault("mode", "generate")
    if prompt_version_id is not None:
        try:
            prompt_version_id = str(uuid.UUID(prompt_version_id))
        except ValueError as exc:
            raise CliError("--prompt-version-id must be a valid UUID") from exc
        if target["mode"] == "rescore":
            raise CliError("--prompt-version-id cannot be used in rescore mode")
        if target.get("prompt") is not None:
            raise CliError("use either --prompt-version-id or target.prompt, not both")

    if (
        target["mode"] == "generate"
        and not target.get("model")
        and prompt_version_id is None
    ):
        raise CliError("target.mode is 'generate' but no target.model is set")

    graders = config.get("graders") or []
    if not graders:
        raise CliError("config lists no graders, so the run would measure nothing")
    normalised = []
    for g in graders:
        if isinstance(g, str):
            normalised.append({"name": g, "config": {}})
        elif isinstance(g, dict) and "name" in g:
            normalised.append({"name": g["name"], "config": g.get("config") or {}})
        else:
            raise CliError(f"grader entry {g!r} needs a 'name'")

    return {
        "dataset_id": dataset_id,
        "name": name or config.get("name") or f"ci-{int(time.time())}",
        "target": target,
        "graders": normalised,
        **({"prompt_version_id": prompt_version_id} if prompt_version_id is not None else {}),
    }


def parse_thresholds(pairs: list[str]) -> dict[str, float]:
    out: dict[str, float] = {}
    for pair in pairs:
        if "=" not in pair:
            raise CliError(f"--min-score expects grader=value, got {pair!r}")
        grader, _, value = pair.partition("=")
        try:
            minimum = float(value)
        except ValueError as exc:
            raise CliError(f"--min-score value in {pair!r} isn't a number") from exc
        # `mean < nan` is always false, so a NaN minimum would silently disable the gate.
        if not math.isfinite(minimum):
            raise CliError(f"--min-score value in {pair!r} must be a finite number")
        out[grader.strip()] = minimum
    return out


class Api:
    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        timeout: float = 30.0,
        *,
        session: str | None = None,
    ):
        import httpx

        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
            cookies={"anvil_session": session} if session else {},
            timeout=timeout,
        )

    def _check(self, res: Any) -> Any:
        if res.status_code >= 400:
            # Support both {"error": {"message"}} and legacy {"detail"} for older servers in CI.
            try:
                body = res.json()
                detail = body.get("error") or body.get("detail") or body
                message = detail.get("message") if isinstance(detail, dict) else str(detail)
            except Exception:  # noqa: BLE001
                message = res.text[:300]
            request_id = res.headers.get("x-request-id")
            suffix = f" (request {request_id})" if request_id else ""
            raise CliError(
                f"{res.request.method} {res.request.url.path} -> "
                f"{res.status_code}: {message}{suffix}"
            )
        return res.json()

    def list_traces(self, project: str, params: dict) -> dict:
        return self._check(self._client.get(f"/v1/projects/{project}/traces", params=params))

    def get_trace(self, trace_id: str) -> dict:
        res = self._client.get(f"/v1/traces/{trace_id}")
        if res.status_code == 401:
            raise CliError(
                "not authorised (401): check that ANVIL_API_KEY is valid and not revoked, and "
                "that ANVIL_BASE_URL points at the server that issued it. Servers without "
                "API-key access to traces also answer 401; upgrade the API."
            )
        if res.status_code == 403:
            raise CliError(
                "forbidden (403): this API key can't read traces. Use a key with the "
                "'read' or 'full' scope."
            )
        if res.status_code == 404:
            raise CliError(
                f"trace {trace_id} not found (404): check the id and that the API key belongs "
                "to the trace's project. A just-finished trace may not be stored yet."
            )
        return self._check(res)

    def create_run(self, body: dict) -> dict:
        return self._check(self._client.post("/v1/eval-runs", json=body))

    def get_run(self, run_id: str) -> dict:
        return self._check(self._client.get(f"/v1/eval-runs/{run_id}"))

    def compare(self, a: str, b: str) -> dict:
        return self._check(self._client.get("/v1/eval-runs/compare", params={"a": a, "b": b}))

    def list_datasets(self, project_id: str) -> list[dict]:
        return self._check(self._client.get(f"/v1/projects/{project_id}/datasets"))

    def list_eval_runs(
        self,
        project_id: str,
        *,
        dataset_id: str | None = None,
        limit: int | None = None,
    ) -> list[dict]:
        params: dict[str, Any] = {}
        if dataset_id is not None:
            params["dataset_id"] = dataset_id
        if limit is not None:
            params["limit"] = limit
        return self._check(
            self._client.get(f"/v1/projects/{project_id}/eval-runs", params=params or None)
        )

    def ingest_traces(self, traces: list[dict]) -> dict:
        return self._check(self._client.post("/v1/ingest/traces", json={"traces": traces}))

    def close(self) -> None:
        self._client.close()


def wait_for(api: Api, run_id: str, timeout_s: float, out, *, quiet: bool = False) -> dict:
    deadline = time.time() + timeout_s
    last = -1
    while time.time() < deadline:
        run = api.get_run(run_id)
        if run["progress"] != last:
            last = run["progress"]
            if not quiet:
                print(
                    f"  {run['status']}: {run['progress']}/{run['total']}",
                    file=out,
                    flush=True,
                )
        if run["status"] in TERMINAL:
            return run
        time.sleep(POLL_INTERVAL_S)
    raise TimeoutError(f"run {run_id} did not finish within {timeout_s:.0f}s")


def _emit_json(data: Any, out, *, compact: bool = False, flush: bool = False) -> None:
    indent = None if compact else 2
    print(json.dumps(data, indent=indent), file=out, flush=flush)


def _fmt(value: float | None, digits: int = 3) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def _fmt_ts(value: str | None) -> str:
    if not value:
        return "-"
    return value[:19].replace("T", " ")


def _print_table(headers: list[str], rows: list[list[str]], out) -> None:
    """Render an ASCII table with column widths fitted to headers and rows."""
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(headers)]
    print("  ".join(h.ljust(widths[i]) for i, h in enumerate(headers)), file=out)
    print("  ".join("-" * w for w in widths), file=out)
    for row in rows:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)), file=out)


def _resolve_api_config(args: argparse.Namespace) -> tuple[str, str]:
    api_key = args.api_key or os.getenv("ANVIL_API_KEY")
    if not api_key:
        raise CliError("no API key: set ANVIL_API_KEY or pass --api-key")
    base_url = args.base_url or os.getenv("ANVIL_BASE_URL") or DEFAULT_BASE_URL
    return base_url, api_key


def _health_status(value: Any) -> str:
    if value is True:
        return "healthy"
    if value is False:
        return "unhealthy"
    return "unknown"


def print_results(run: dict, out) -> None:
    summary = run.get("summary") or {}
    graders = summary.get("graders") or {}
    if not graders:
        print("  (no grader results)", file=out)
        return

    width = max(len(g) for g in graders)
    print(f"\n  {'grader'.ljust(width)}   mean   pass   scored  errored", file=out)
    for name, g in sorted(graders.items()):
        line = (
            f"  {name.ljust(width)}  {_fmt(g.get('mean'), 3):>5}  "
            f"{_fmt(g.get('pass_rate'), 2):>5}  {g.get('scored_items', 0):>6}  "
            f"{g.get('errored_items', 0):>7}"
        )
        if g.get("tautological_items"):
            line += f"   [{g['tautological_items']} graded against itself]"
        print(line, file=out)
    cost = summary.get("total_cost_usd")
    if cost:
        print(f"\n  cost ${cost:.6f}", file=out)


def check_thresholds(run: dict, thresholds: dict[str, float], out) -> list[str]:
    failures = []
    graders = (run.get("summary") or {}).get("graders") or {}
    for grader, minimum in thresholds.items():
        entry = graders.get(grader)
        if entry is None:
            failures.append(f"{grader}: no such grader in this run")
            continue
        mean = entry.get("mean")
        if mean is None:
            failures.append(f"{grader}: no score (all {entry.get('errored_items', 0)} items errored)")
            continue
        if entry.get("tautological_items") and entry["tautological_items"] == entry.get("scored_items"):
            failures.append(f"{grader}: every item was graded against its own output - this measured nothing")
            continue
        if mean < minimum:
            failures.append(f"{grader}: {mean:.3f} < {minimum:.3f}")
    return failures


def _validate_composite_limits(args: argparse.Namespace) -> None:
    if args.max_p95_latency_ms is not None and (
        not math.isfinite(args.max_p95_latency_ms) or args.max_p95_latency_ms < 0
    ):
        raise CliError("--max-p95-latency-ms must be a finite non-negative number")
    if args.max_cost_usd is not None and (
        not math.isfinite(args.max_cost_usd) or args.max_cost_usd < 0
    ):
        raise CliError("--max-cost-usd must be a finite non-negative number")
    if args.max_error_rate is not None and (
        not math.isfinite(args.max_error_rate)
        or args.max_error_rate < 0
        or args.max_error_rate > 1
    ):
        raise CliError("--max-error-rate must be a finite number between 0 and 1")


def _summary_error_rate(summary: dict) -> float | None:
    if summary.get("error_rate") is not None:
        return float(summary["error_rate"])
    graders = summary.get("graders") or {}
    total_items_raw = summary.get("total_items")
    if total_items_raw is not None:
        total_items = int(total_items_raw)
        if total_items <= 0:
            return None
        failed_items = int(summary.get("failed_items") or 0)
        rates = [failed_items / total_items]
        for g in graders.values():
            err_count = int(g.get("errored_items", 0) or 0)
            rates.append((failed_items + err_count) / total_items)
        return min(1.0, max(rates))
    errored = 0
    total = 0
    for g in graders.values():
        scored = int(g.get("scored_items", 0) or 0)
        err_count = int(g.get("errored_items", 0) or 0)
        errored += err_count
        total += scored + err_count
    return (errored / total) if total > 0 else None


def check_composite_gates(
    run: dict,
    *,
    max_p95_latency_ms: float | None = None,
    max_cost_usd: float | None = None,
    max_error_rate: float | None = None,
) -> list[str]:
    """Check optional latency, cost, and error-rate gates against run summary."""
    failures: list[str] = []
    summary = run.get("summary") or {}

    if max_p95_latency_ms is not None:
        p95 = summary.get("p95_latency_ms")
        if p95 is None:
            failures.append(
                f"p95_latency_ms: missing from summary (limit <= {max_p95_latency_ms:.2f}ms)"
            )
        elif float(p95) > max_p95_latency_ms:
            failures.append(f"p95_latency_ms: {float(p95):.2f}ms > {max_p95_latency_ms:.2f}ms")

    if max_cost_usd is not None:
        cost = summary.get("total_cost_usd")
        if cost is None:
            failures.append(
                f"total_cost_usd: missing from run summary (cannot verify <= ${max_cost_usd:.6f})"
            )
        elif float(cost) > max_cost_usd:
            failures.append(f"total_cost_usd: ${float(cost):.6f} > ${max_cost_usd:.6f}")

    if max_error_rate is not None:
        error_rate = _summary_error_rate(summary)
        if error_rate is None:
            failures.append(
                f"error_rate: missing from run summary (cannot verify <= {max_error_rate:.3f})"
            )
        elif error_rate > max_error_rate:
            failures.append(f"error_rate: {error_rate:.3f} > {max_error_rate:.3f}")

    return failures


def check_regressions(
    comparison: dict,
    out,
    *,
    quiet: bool = False,
    allow_inconclusive: bool = True,
) -> list[str]:
    """Check paired comparison verdicts; optionally fail on inconclusive verdicts too."""
    failures = []
    if not quiet:
        partial_note = (
            " (partial - the dataset changed between runs)" if comparison.get("partial") else ""
        )
        print(f"\n  compared on {comparison['compared_items']} items{partial_note}", file=out)
    for g in comparison.get("graders", []):
        verdict = g["verdict"]
        ci = g.get("ci")
        detail = f"{_fmt(g.get('mean_a'))} -> {_fmt(g.get('mean_b'))}"
        if verdict == "regressed":
            failures.append(
                f"{g['grader']} regressed {detail}"
                + (f" (95% CI {ci[0]:.3f}..{ci[1]:.3f})" if ci else "")
            )
            if not quiet:
                print(f"  {g['grader']}: REGRESSED {detail}", file=out)
        elif verdict == "improved":
            if not quiet:
                print(f"  {g['grader']}: improved {detail}", file=out)
        else:
            reason = g.get("reason") or "inconclusive"
            if not allow_inconclusive:
                failures.append(
                    f"{g['grader']} inconclusive ({reason}) {detail}; "
                    "pass --allow-inconclusive to permit"
                )
            if not quiet:
                status = "inconclusive" if allow_inconclusive else "INCONCLUSIVE"
                print(f"  {g['grader']}: {status} ({reason}) {detail}", file=out)
    return failures


def _fmt_signed(value: float | None, digits: int = 3, *, prefix: str = "", suffix: str = "") -> str:
    if value is None:
        return "-"
    sign = "+" if value >= 0 else "-"
    return f"{sign}{prefix}{abs(value):.{digits}f}{suffix}"


def _effective_gate_run(run: dict, comparison: dict) -> dict:
    """Fill missing latency/cost summary metrics from the comparison when it covers the run.

    The comparison's latency and cost cover only the items both runs share, so they can
    understate the candidate. Without full coverage the metric stays missing and the
    budget check fails closed.
    """
    summary = dict(run.get("summary") or {})
    total_items = (comparison.get("run_b") or {}).get("total_items")
    if total_items is None or comparison.get("compared_items", 0) < total_items:
        return {**run, "summary": summary}
    latency = comparison.get("latency") or {}
    cost = comparison.get("cost") or {}
    if summary.get("p95_latency_ms") is None and latency.get("p95_b") is not None:
        summary["p95_latency_ms"] = latency["p95_b"]
    if summary.get("total_cost_usd") is None and cost.get("b") is not None:
        summary["total_cost_usd"] = cost["b"]
    return {**run, "summary": summary}


def _print_gate_summary_table(
    run: dict,
    comparison: dict,
    out,
    *,
    thresholds: dict[str, float],
    max_p95_latency_ms: float | None,
    max_cost_usd: float | None,
    max_error_rate: float | None,
    allow_inconclusive: bool,
) -> None:
    """Render an ASCII pass/fail summary table for `anvil eval gate`."""
    partial_note = (
        " (partial - the dataset changed between runs)" if comparison.get("partial") else ""
    )
    print(
        f"comparing run {run['id']} against baseline "
        f"{(comparison.get('run_a') or {}).get('id', '-')} "
        f"({comparison.get('compared_items', 0)} items{partial_note})\n",
        file=out,
    )

    rows: list[list[str]] = []
    for g in comparison.get("graders", []):
        verdict = g["verdict"]
        reason = g.get("reason")
        if verdict == "regressed":
            status = "FAIL"
            verdict_text = "regressed"
        elif verdict == "improved":
            status = "PASS"
            verdict_text = "improved"
        else:
            status = "PASS" if allow_inconclusive else "FAIL"
            verdict_text = f"inconclusive ({reason})" if reason else "inconclusive"
            if allow_inconclusive:
                verdict_text += " [allowed]"
        rows.append(
            [
                f"grader:{g['grader']}",
                _fmt(g.get("mean_a")),
                _fmt(g.get("mean_b")),
                _fmt_signed(g.get("delta")),
                verdict_text,
                status,
            ]
        )

    summary = run.get("summary") or {}
    graders = summary.get("graders") or {}
    for grader, minimum in thresholds.items():
        entry = graders.get(grader) or {}
        mean = entry.get("mean")
        failed = bool(check_thresholds(run, {grader: minimum}, out))
        rows.append(
            [
                f"min_score:{grader}",
                "-",
                _fmt(mean),
                "-",
                f">= {minimum:.3f}",
                "FAIL" if failed else "PASS",
            ]
        )

    latency = comparison.get("latency") or {}
    cost = comparison.get("cost") or {}

    if max_p95_latency_ms is not None:
        p95 = summary.get("p95_latency_ms")
        p95_a = latency.get("p95_a")
        p95_delta = latency.get("p95_delta")
        failed = p95 is None or float(p95) > max_p95_latency_ms
        rows.append(
            [
                "budget:p95_latency_ms",
                "-" if p95_a is None else f"{float(p95_a):.2f}ms",
                "missing" if p95 is None else f"{float(p95):.2f}ms",
                _fmt_signed(p95_delta, 2, suffix="ms"),
                f"<= {max_p95_latency_ms:.2f}ms",
                "FAIL" if failed else "PASS",
            ]
        )

    if max_cost_usd is not None:
        total_cost = summary.get("total_cost_usd")
        cost_a = cost.get("a")
        cost_delta = cost.get("delta")
        failed = total_cost is None or float(total_cost) > max_cost_usd
        rows.append(
            [
                "budget:total_cost_usd",
                "-" if cost_a is None else f"${float(cost_a):.6f}",
                "missing" if total_cost is None else f"${float(total_cost):.6f}",
                _fmt_signed(cost_delta, 6, prefix="$"),
                f"<= ${max_cost_usd:.6f}",
                "FAIL" if failed else "PASS",
            ]
        )

    if max_error_rate is not None:
        error_rate = _summary_error_rate(summary)
        failed = error_rate is None or error_rate > max_error_rate
        rows.append(
            [
                "budget:error_rate",
                "-",
                "missing" if error_rate is None else f"{error_rate:.3f}",
                "-",
                f"<= {max_error_rate:.3f}",
                "FAIL" if failed else "PASS",
            ]
        )

    if rows:
        _print_table(
            ["check", "baseline", "candidate", "delta", "verdict", "status"],
            rows,
            out,
        )
    else:
        print("  (no grader results or budget checks)", file=out)


def cmd_eval_gate(args: argparse.Namespace, out) -> int:
    _validate_composite_limits(args)
    thresholds = parse_thresholds(args.min_score or [])
    base_url, api_key = _resolve_api_config(args)

    api = Api(base_url, api_key)
    try:
        run = api.get_run(args.run)
        if run.get("status") != "completed":
            failure = f"run {run.get('status', 'unknown')}"
            if args.json:
                _emit_json(
                    {
                        "run_id": args.run,
                        "baseline_run_id": args.compare,
                        "run": run,
                        "comparison": None,
                        "allow_inconclusive": bool(args.allow_inconclusive),
                        "passed": False,
                        "exit_code": EXIT_RUN_INCOMPLETE,
                        "failures": [failure],
                    },
                    out,
                )
            else:
                print(f"FAIL: {failure}", file=out)
            return EXIT_RUN_INCOMPLETE

        comparison = api.compare(args.compare, args.run)
    finally:
        api.close()

    effective_run = _effective_gate_run(run, comparison)
    failures = check_regressions(
        comparison,
        out,
        quiet=True,
        allow_inconclusive=bool(args.allow_inconclusive),
    )
    failures += check_thresholds(effective_run, thresholds, out)
    failures += check_composite_gates(
        effective_run,
        max_p95_latency_ms=args.max_p95_latency_ms,
        max_cost_usd=args.max_cost_usd,
        max_error_rate=args.max_error_rate,
    )

    passed = len(failures) == 0
    exit_code = EXIT_OK if passed else EXIT_GATE_FAILED

    if args.json:
        _emit_json(
            {
                "run_id": args.run,
                "baseline_run_id": args.compare,
                "run": run,
                "comparison": comparison,
                "allow_inconclusive": bool(args.allow_inconclusive),
                "passed": passed,
                "exit_code": exit_code,
                "failures": failures,
            },
            out,
        )
        return exit_code

    _print_gate_summary_table(
        effective_run,
        comparison,
        out,
        thresholds=thresholds,
        max_p95_latency_ms=args.max_p95_latency_ms,
        max_cost_usd=args.max_cost_usd,
        max_error_rate=args.max_error_rate,
        allow_inconclusive=bool(args.allow_inconclusive),
    )

    if failures:
        print("\nFAILED:", file=out)
        for failure in failures:
            print(f"  - {failure}", file=out)
        return EXIT_GATE_FAILED

    print("\nPASSED", file=out)
    return EXIT_OK


def _eval_run_payload(
    run: dict,
    *,
    wait: bool,
    passed: bool | None,
    exit_code: int,
    failures: list[str] | None = None,
    comparison: dict | None = None,
) -> dict[str, Any]:
    return {
        "run": run,
        "passed": passed,
        "exit_code": exit_code,
        "wait": wait,
        "failures": failures or [],
        "comparison": comparison,
    }


def _markdown_cell(value: Any) -> str:
    """Keep grader names and failure messages inside Markdown cells."""
    text = html.escape(" ".join(str(value).splitlines()))
    return "".join("\\" + char if char in "\\|[]_*~`" else char for char in text)


def print_markdown_results(
    run: dict,
    out,
    *,
    base_url: str,
    web_url: str | None,
    thresholds: dict[str, float],
    passed: bool | None,
    exit_code: int,
    failures: list[str] | None = None,
    comparison: dict | None = None,
) -> None:
    """Print a single GitHub-flavored summary without polling output."""
    summary = run.get("summary") or {}
    graders = summary.get("graders") or {}
    run_id = quote(str(run["id"]), safe="")
    if web_url and run.get("project_id"):
        project_id = quote(str(run["project_id"]), safe="")
        url = f"{web_url.rstrip('/')}/p/{project_id}/evals/{run_id}"
        label = "View run"
    else:
        url = f"{base_url.rstrip('/')}/v1/eval-runs/{run_id}"
        label = "Run API details"
    link = f"[{label}]({quote(url, safe=':/%?=&#+@')})"
    if passed is None:
        verdict = "NOT GATED"
    elif exit_code == EXIT_RUN_INCOMPLETE:
        verdict = "INCOMPLETE"
    else:
        verdict = "PASSED" if passed else "FAILED"
    latency = _fmt(summary.get("p95_latency_ms"), 2)
    cost = _fmt(summary.get("total_cost_usd"), 6)
    regressions = {
        g["grader"]: g["verdict"] for g in (comparison or {}).get("graders", [])
    }
    print(f"## Anvil evaluation - {verdict}\n", file=out)
    if run.get("prompt_version_id"):
        print(f"Prompt version ID: `{run['prompt_version_id']}`\n", file=out)
    print("| Grader | Mean score | Gate | Run p95 (ms) | Run cost (USD) | Run |", file=out)
    print("| --- | ---: | --- | ---: | ---: | --- |", file=out)
    for name, grader in sorted(graders.items()):
        status = "NOT GATED"
        if passed is not None and exit_code != EXIT_RUN_INCOMPLETE:
            if regressions.get(name) == "regressed" or (
                name in thresholds and check_thresholds(run, {name: thresholds[name]}, out)
            ):
                status = "FAIL"
            elif name in thresholds or regressions.get(name) == "improved":
                status = "PASS"
            elif regressions.get(name) == "inconclusive":
                status = "INCONCLUSIVE"
        mean = _fmt(grader.get("mean"))
        print(
            f"| {_markdown_cell(name)} | {mean} | {status} | {latency} | {cost} | {link} |",
            file=out,
        )
    if not graders:
        print(f"| No grader results | - | {verdict} | {latency} | {cost} | {link} |", file=out)
    if failures:
        print("\nGate details:", file=out)
        for failure in failures:
            print(f"- {_markdown_cell(failure)}", file=out)


def cmd_eval_run(args: argparse.Namespace, out) -> int:
    _validate_composite_limits(args)
    base_url, api_key = _resolve_api_config(args)

    config_path = find_config(args.config)
    config = load_config(config_path)
    validate_config(config, config_path)
    dataset_id = args.dataset or config.get("dataset")
    if not dataset_id:
        raise CliError("no dataset: pass --dataset or set 'dataset' in the config")
    body = build_run_body(
        config, dataset_id, args.name, prompt_version_id=args.prompt_version_id
    )
    # Flags win one by one, so overriding one limit keeps the others from the file.
    thresholds = {**(config.get("min_score") or {}), **parse_thresholds(args.min_score or [])}
    limits = {
        key: config.get(key) if getattr(args, key) is None else getattr(args, key)
        for key in LIMIT_KEYS
    }

    markdown = args.format == "markdown"
    quiet = args.json or markdown

    api = Api(base_url, api_key)
    try:
        run = api.create_run(body)

        def emit_markdown(passed, exit_code, failures=None, comparison=None):
            print_markdown_results(
                run, out, base_url=base_url, web_url=args.web_url or os.getenv("ANVIL_WEB_URL"),
                thresholds=thresholds, passed=passed, exit_code=exit_code,
                failures=failures, comparison=comparison,
            )

        if not quiet:
            print(f"run {run['id']} created ({run['total']} items)", file=out)
            if run.get("prompt_version_id"):
                print(f"Prompt version ID: {run['prompt_version_id']}", file=out)
        if not args.wait:
            if args.json:
                _emit_json(
                    _eval_run_payload(run, wait=False, passed=None, exit_code=EXIT_OK),
                    out,
                )
            elif markdown:
                emit_markdown(None, EXIT_OK)
            else:
                print("not waiting (--wait not given); no gate applied", file=out)
            return EXIT_OK

        try:
            run = wait_for(api, run["id"], args.timeout, out, quiet=quiet)
        except TimeoutError as exc:
            if args.json:
                _emit_json(
                    _eval_run_payload(
                        run,
                        wait=True,
                        passed=False,
                        exit_code=EXIT_RUN_INCOMPLETE,
                        failures=[str(exc)],
                    ),
                    out,
                )
            elif markdown:
                emit_markdown(False, EXIT_RUN_INCOMPLETE, [str(exc)])
            else:
                print(f"\nFAIL: {exc}", file=out)
            return EXIT_RUN_INCOMPLETE

        if run["status"] != "completed":
            if args.json:
                _emit_json(
                    _eval_run_payload(
                        run,
                        wait=True,
                        passed=False,
                        exit_code=EXIT_RUN_INCOMPLETE,
                        failures=[f"run {run['status']}"],
                    ),
                    out,
                )
            elif markdown:
                emit_markdown(False, EXIT_RUN_INCOMPLETE, [f"run {run['status']}"])
            else:
                print(f"\nFAIL: run {run['status']}", file=out)
            return EXIT_RUN_INCOMPLETE

        if not quiet:
            print_results(run, out)

        failures = check_thresholds(run, thresholds, out)
        failures += check_composite_gates(run, **limits)
        comparison = None
        if args.baseline_run:
            comparison = api.compare(args.baseline_run, run["id"])
            failures += check_regressions(comparison, out, quiet=quiet)

        if failures:
            if args.json:
                _emit_json(
                    _eval_run_payload(
                        run,
                        wait=True,
                        passed=False,
                        exit_code=EXIT_GATE_FAILED,
                        failures=failures,
                        comparison=comparison,
                    ),
                    out,
                )
            elif markdown:
                emit_markdown(False, EXIT_GATE_FAILED, failures, comparison)
            else:
                print("\nFAILED:", file=out)
                for f in failures:
                    print(f"  - {f}", file=out)
            return EXIT_GATE_FAILED

        if args.json:
            _emit_json(
                _eval_run_payload(
                    run,
                    wait=True,
                    passed=True,
                    exit_code=EXIT_OK,
                    comparison=comparison,
                ),
                out,
            )
        elif markdown:
            emit_markdown(True, EXIT_OK, comparison=comparison)
        else:
            print("\nPASSED", file=out)
        return EXIT_OK
    finally:
        api.close()


def cmd_traces_tail(args: argparse.Namespace, out) -> int:
    import httpx

    if not math.isfinite(args.interval) or args.interval <= 0:
        raise CliError("--interval must be a positive number of seconds")
    session = os.getenv("ANVIL_SESSION")
    if not session:
        raise CliError("set ANVIL_SESSION for trace reads (the dashboard session cookie)")
    base_url = args.base_url or os.getenv("ANVIL_BASE_URL") or DEFAULT_BASE_URL
    api = Api(base_url, None, session=session)
    filters = {k: v for k, v in {"status": args.status, "model": args.model}.items() if v}
    first_poll = True
    seen: set[str] = set()
    try:
        while True:
            params = filters.copy()
            # Start with the latest page. On later polls follow bursts across pages
            # until we reach the previous window of results.
            while True:
                page = api.list_traces(args.project, params)
                overlap = False
                for trace in page["items"]:
                    trace_id = trace["id"]
                    if trace_id in seen:
                        overlap = True
                        continue
                    seen.add(trace_id)
                    if args.json:
                        _emit_json(trace, out, compact=True, flush=True)
                        continue
                    ms = trace.get("latency_ms")
                    latency = "-" if ms is None else f"{ms}ms"
                    model = trace.get("model") or "-"
                    print(
                        trace["started_at"],
                        trace["status"],
                        model,
                        latency,
                        trace_id,
                        file=out,
                        flush=True,
                    )
                cursor = page.get("next_cursor")
                if not cursor or overlap or first_poll:
                    break
                params["cursor"] = cursor
            first_poll = False
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return EXIT_OK
    except httpx.RequestError as exc:
        raise CliError(f"cannot reach Anvil at {base_url}: {exc}") from exc
    finally:
        api.close()


def _one_line(value: Any) -> str:
    """Trace text is untrusted: keep it on one line and strip terminal control codes."""
    text = " ".join(str(value).split())
    return "".join(c if c.isprintable() else "?" for c in text)


def _latency(row: dict) -> str:
    if not row.get("started_at") or not row.get("ended_at"):
        return "-"
    # Python < 3.11 can't parse a trailing "Z".
    start, end = (
        datetime.fromisoformat(row[k].replace("Z", "+00:00")) for k in ("started_at", "ended_at")
    )
    return f"{round((end - start).total_seconds() * 1000)}ms"


def _cost(value: float | None) -> str:
    return "-" if value is None else f"${value:.6f}"


def print_trace(trace: dict, out) -> None:
    latency = trace.get("latency_ms")
    print(
        f"trace {trace['id']}  {_one_line(trace['name'])}\n"
        f"status={trace['status']}  latency={'-' if latency is None else f'{latency}ms'}  "
        f"cost={_cost(trace.get('total_cost_usd'))}",
        file=out,
    )

    spans = trace.get("spans") or []
    if not spans:
        print("(no spans)", file=out)
        return
    ids = {s["id"] for s in spans}
    children: dict[str | None, list[dict]] = {}
    for span in spans:
        parent = span.get("parent_span_id")
        children.setdefault(parent if parent in ids else None, []).append(span)

    seen: set[str] = set()

    def walk(root: dict) -> None:
        # Iterative, so a very deep agent trace can't hit the recursion limit.
        stack = [(root, 0)]
        while stack:
            span, depth = stack.pop()
            if span["id"] in seen:
                continue
            seen.add(span["id"])
            indent = "  " * depth
            print(
                f"{indent}- [{span['type']}] {_one_line(span['name'])}  "
                f"latency={_latency(span)}  cost={_cost(span.get('cost_usd'))}",
                file=out,
            )
            if span.get("error"):
                print(f"{indent}    error: {_one_line(span['error'])}", file=out)
            elif span.get("status") == "error":
                print(f"{indent}    error: (no message)", file=out)
            stack.extend((child, depth + 1) for child in reversed(children.get(span["id"], [])))

    for root in children.get(None, []):
        walk(root)
    # Spans whose parents form a cycle have no root; still show them.
    for span in spans:
        if span["id"] not in seen:
            walk(span)


def cmd_traces_get(args: argparse.Namespace, out) -> int:
    base_url, api_key = _resolve_api_config(args)
    try:
        trace_id = str(uuid.UUID(args.trace_id))
    except ValueError as exc:
        raise CliError(f"{args.trace_id!r} is not a valid trace id (expected a UUID)") from exc

    api = Api(base_url, api_key)
    try:
        trace = api.get_trace(trace_id)
    finally:
        api.close()

    if args.json:
        _emit_json(trace, out)
    else:
        print_trace(trace, out)
    return EXIT_OK


def cmd_datasets_list(args: argparse.Namespace, out) -> int:
    base_url, api_key = _resolve_api_config(args)
    api = Api(base_url, api_key)
    try:
        datasets = api.list_datasets(args.project)
    finally:
        api.close()

    if args.json:
        print(json.dumps(datasets, indent=2), file=out)
        return EXIT_OK

    if not datasets:
        print("no datasets found", file=out)
        return EXIT_OK

    rows = [
        [
            str(d.get("id", "-")),
            str(d.get("name", "-")),
            str(d.get("item_count", 0)),
            _fmt_ts(d.get("created_at")),
        ]
        for d in datasets
    ]
    _print_table(["id", "name", "items", "created"], rows, out)
    return EXIT_OK


def cmd_evals_list(args: argparse.Namespace, out) -> int:
    base_url, api_key = _resolve_api_config(args)
    api = Api(base_url, api_key)
    try:
        runs = api.list_eval_runs(args.project, dataset_id=args.dataset, limit=args.limit)
    finally:
        api.close()

    if args.json:
        print(json.dumps(runs, indent=2), file=out)
        return EXIT_OK

    if not runs:
        print("no eval runs found", file=out)
        return EXIT_OK

    rows = [
        [
            str(r.get("id", "-")),
            str(r.get("name", "-")),
            str(r.get("status", "-")),
            f"{r.get('progress', 0)}/{r.get('total', 0)}",
            str(r.get("dataset_id", "-")),
            _fmt_ts(r.get("created_at")),
        ]
        for r in runs
    ]
    _print_table(["id", "name", "status", "progress", "dataset_id", "created"], rows, out)
    return EXIT_OK


def _load_trace_batch(path: str) -> list[dict]:
    try:
        with open(path, encoding="utf-8") as fh:
            payload = json.load(fh)
    except OSError as exc:
        raise CliError(f"couldn't read trace file {path!r}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise CliError(f"{path!r} is not valid JSON: {exc}") from exc

    if not isinstance(payload, dict) or not isinstance(payload.get("traces"), list):
        raise CliError(f"{path!r} must be a JSON object with a 'traces' array")
    traces = payload["traces"]
    if not all(isinstance(item, dict) for item in traces):
        raise CliError(f"{path!r} 'traces' entries must be JSON objects")
    return traces


def cmd_test_upload_traces(args: argparse.Namespace, out) -> int:
    traces = _load_trace_batch(args.file)
    if not traces:
        print("no traces to upload", file=out)
        return EXIT_OK

    base_url, api_key = _resolve_api_config(args)
    api = Api(base_url, api_key)
    batches = 0
    try:
        for start in range(0, len(traces), MAX_BATCH):
            api.ingest_traces(traces[start : start + MAX_BATCH])
            batches += 1
    finally:
        api.close()

    trace_word = "trace" if len(traces) == 1 else "traces"
    batch_word = "batch" if batches == 1 else "batches"
    print(f"uploaded {len(traces)} {trace_word} in {batches} {batch_word}", file=out)
    return EXIT_OK


def _add_connection_args(subparser: argparse.ArgumentParser) -> None:
    subparser.add_argument("--api-key", help="defaults to $ANVIL_API_KEY")
    subparser.add_argument("--base-url", help="defaults to $ANVIL_BASE_URL, else localhost:8000")


def cmd_health(args: argparse.Namespace, out) -> int:
    import httpx

    base_url = args.base_url or os.getenv("ANVIL_BASE_URL") or DEFAULT_BASE_URL
    try:
        with httpx.Client(base_url=base_url.rstrip("/"), timeout=5.0) as client:
            response = client.get("/healthz")
    except httpx.RequestError as exc:
        if args.json:
            _emit_json(
                {
                    "api": "unavailable",
                    "db": "unknown",
                    "redis": "unknown",
                    "status_code": None,
                    "healthy": False,
                    "error": f"GET /healthz failed: {exc}",
                },
                out,
            )
            return EXIT_USAGE
        print("API: unavailable", file=out)
        print("DB: unknown", file=out)
        print("Redis: unknown", file=out)
        print(f"error: GET /healthz failed: {exc}", file=out)
        return EXIT_USAGE

    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        body = {}

    if response.status_code == 200:
        api_status = "healthy"
    elif response.status_code == 503:
        api_status = "degraded"
    else:
        api_status = f"error (HTTP {response.status_code})"

    db_ok = body.get("db") is True
    redis_ok = body.get("redis") is True
    db_status = _health_status(body.get("db"))
    redis_status = _health_status(body.get("redis"))
    healthy = response.status_code == 200 and db_ok and redis_ok

    if args.json:
        payload: dict[str, Any] = {
            "api": api_status,
            "db": db_status,
            "redis": redis_status,
            "status_code": response.status_code,
            "healthy": healthy,
        }
        if response.status_code not in (200, 503):
            payload["error"] = f"GET /healthz returned HTTP {response.status_code}"
            _emit_json(payload, out)
            return EXIT_USAGE
        _emit_json(payload, out)
        return EXIT_OK if healthy else EXIT_GATE_FAILED

    print(f"API: {api_status}", file=out)
    print(f"DB: {db_status}", file=out)
    print(f"Redis: {redis_status}", file=out)

    if response.status_code not in (200, 503):
        print(f"error: GET /healthz returned HTTP {response.status_code}", file=out)
        return EXIT_USAGE
    if not healthy:
        return EXIT_GATE_FAILED
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="anvil", description="Anvil CLI")
    sub = parser.add_subparsers(dest="group", required=True)

    health = sub.add_parser("health", help="check API, database, and Redis health")
    health.add_argument(
        "--base-url", help="defaults to $ANVIL_BASE_URL, else localhost:8000"
    )
    health.add_argument("--json", action="store_true", help="output raw JSON")
    health.set_defaults(func=cmd_health)

    ev = sub.add_parser("eval", help="evaluation commands").add_subparsers(
        dest="command", required=True
    )
    run = ev.add_parser("run", help="run an eval and gate on the result")
    run.add_argument("--dataset", help="dataset id (or set 'dataset' in the config)")
    run.add_argument(
        "--config",
        help="eval config file (default: ./anvil.yml if it exists, else ./eval.yaml)",
    )
    run.add_argument("--name", help="run name (default: from config, else ci-<timestamp>)")
    run.add_argument("--prompt-version-id", help="saved prompt version UUID")
    run.add_argument("--wait", action="store_true", help="poll to completion and apply the gate")
    run.add_argument(
        "--min-score",
        action="append",
        metavar="GRADER=VALUE",
        help="fail if the grader's mean is below VALUE; repeatable",
    )
    run.add_argument(
        "--max-p95-latency-ms",
        type=float,
        help="fail if run summary p95_latency_ms exceeds VALUE",
    )
    run.add_argument(
        "--max-cost-usd",
        type=float,
        help="fail if run summary total_cost_usd exceeds VALUE",
    )
    run.add_argument(
        "--max-error-rate",
        type=float,
        help="fail if run error rate (0..1) exceeds VALUE",
    )
    run.add_argument(
        "--baseline-run",
        help="fail if any grader significantly regressed against this run",
    )
    run.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S, help="seconds to wait")
    output = run.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="output raw JSON")
    output.add_argument(
        "--format", choices=("text", "markdown"), default="text",
        help="result format (default: text)",
    )
    run.add_argument("--web-url", help="dashboard URL for Markdown links (or $ANVIL_WEB_URL)")
    _add_connection_args(run)
    run.set_defaults(func=cmd_eval_run)

    gate = ev.add_parser(
        "gate",
        help="gate an existing eval run against a baseline run and latency/cost/error budgets",
    )
    gate.add_argument("--run", required=True, help="candidate eval run id to gate")
    gate.add_argument("--compare", required=True, help="baseline eval run id to compare against")
    gate.add_argument(
        "--min-score",
        action="append",
        metavar="GRADER=VALUE",
        help="fail if the candidate grader's mean is below VALUE; repeatable",
    )
    gate.add_argument(
        "--max-p95-latency-ms",
        type=float,
        help="fail if candidate run p95_latency_ms exceeds VALUE",
    )
    gate.add_argument(
        "--max-cost-usd",
        type=float,
        help="fail if candidate run total_cost_usd exceeds VALUE",
    )
    gate.add_argument(
        "--max-error-rate",
        type=float,
        help="fail if candidate run error rate (0..1) exceeds VALUE",
    )
    gate.add_argument(
        "--allow-inconclusive",
        action="store_true",
        help="allow inconclusive paired comparison verdicts without failing the gate",
    )
    gate.add_argument("--json", action="store_true", help="output raw JSON")
    _add_connection_args(gate)
    gate.set_defaults(func=cmd_eval_gate)

    traces = sub.add_parser("traces", help="trace commands").add_subparsers(
        dest="command", required=True
    )
    tail = traces.add_parser("tail", help="follow recent traces using $ANVIL_SESSION")
    tail.add_argument("--project", required=True, help="project ID")
    tail.add_argument("--status", help="filter by trace status")
    tail.add_argument("--model", help="filter by model")
    tail.add_argument(
        "--interval", type=float, default=2, help="seconds between polls (default: 2)"
    )
    tail.add_argument("--base-url", help="defaults to $ANVIL_BASE_URL, else localhost:8000")
    tail.add_argument("--json", action="store_true", help="output newline-delimited JSON")
    tail.set_defaults(func=cmd_traces_tail)

    get = traces.add_parser("get", help="show a trace and its span tree")
    get.add_argument("trace_id", help="trace id (UUID)")
    get.add_argument("--json", action="store_true", help="output raw JSON")
    _add_connection_args(get)
    get.set_defaults(func=cmd_traces_get)

    datasets = sub.add_parser("datasets", help="dataset commands").add_subparsers(
        dest="command", required=True
    )
    datasets_list = datasets.add_parser("list", help="list datasets in a project")
    datasets_list.add_argument("--project", required=True, help="project id")
    datasets_list.add_argument("--json", action="store_true", help="output raw JSON")
    _add_connection_args(datasets_list)
    datasets_list.set_defaults(func=cmd_datasets_list)

    evals = sub.add_parser("evals", help="eval run commands").add_subparsers(
        dest="command", required=True
    )
    evals_list = evals.add_parser("list", help="list recent eval runs in a project")
    evals_list.add_argument("--project", required=True, help="project id")
    evals_list.add_argument("--dataset", help="filter by dataset id")
    evals_list.add_argument("--limit", type=int, help="max number of runs to return")
    evals_list.add_argument("--json", action="store_true", help="output raw JSON")
    _add_connection_args(evals_list)
    evals_list.set_defaults(func=cmd_evals_list)

    test_cmds = sub.add_parser("test", help="local test trace commands").add_subparsers(
        dest="command", required=True
    )
    upload = test_cmds.add_parser(
        "upload-traces",
        help="upload exported InMemorySpanCollector traces to /v1/ingest/traces",
    )
    upload.add_argument("file", help="path to trace batch JSON file")
    _add_connection_args(upload)
    upload.set_defaults(func=cmd_test_upload_traces)
    return parser


def main(argv: list[str] | None = None, out=None) -> int:
    out = out or sys.stdout
    args = build_parser().parse_args(argv)
    as_json = bool(getattr(args, "json", False))
    try:
        return args.func(args, out)
    except CliError as exc:
        if as_json:
            _emit_json({"error": str(exc)}, out)
        else:
            print(f"error: {exc}", file=out)
        return EXIT_USAGE
    except Exception as exc:  # noqa: BLE001
        # Unexpected errors are infrastructure failures (exit 3), not gate verdicts (exit 1).
        message = f"{type(exc).__name__}: {exc}"
        if as_json:
            _emit_json({"error": message}, out)
        else:
            print(f"error: {message}", file=out)
        return EXIT_USAGE


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
