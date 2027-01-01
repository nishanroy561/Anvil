"""Custom model pricing overrides (ANVIL_MODEL_PRICING_JSON).

No services needed: parsing is pure, and the registry is swapped out per test.
"""

import json
import logging

import pytest
from anvil_worker import registry
from anvil_worker.config import Settings, get_settings
from anvil_worker.derive import span_cost_usd
from anvil_worker.pricing import PRICES_PER_MTOK, build_price_table, load_overrides, resolve

CUSTOM = {"my-azure-gpt4": {"input": 2, "output": 8.5}}


@pytest.fixture
def configure(monkeypatch):
    """Load the registry with a given override; the original is restored afterwards."""
    monkeypatch.setattr(registry, "_pricing_resolvers", [])

    def _configure(source: str | None) -> None:
        monkeypatch.setattr(get_settings(), "anvil_model_pricing_json", source)
        registry.load_pricing_resolvers()

    return _configure


# ---- overrides and fallback --------------------------------------------------


def test_inline_json_prices_a_custom_model(configure):
    configure(json.dumps(CUSTOM))
    assert registry.resolve_price("my-azure-gpt4") == (2.0, 8.5)
    assert span_cost_usd("my-azure-gpt4", 1_000_000, 1_000_000) == 10.5


def test_json_file_prices_a_custom_model(configure, tmp_path):
    path = tmp_path / "pricing.json"
    path.write_text(json.dumps(CUSTOM), encoding="utf-8")
    configure(str(path))
    assert registry.resolve_price("my-azure-gpt4") == (2.0, 8.5)


def test_json_file_with_a_windows_bom_is_accepted(tmp_path):
    path = tmp_path / "pricing.json"
    path.write_text(json.dumps(CUSTOM), encoding="utf-8-sig")
    assert load_overrides(str(path)) == {"my-azure-gpt4": (2.0, 8.5)}


def test_override_replaces_a_built_in_price_and_leaves_the_rest(configure):
    configure('{"gpt-4o": {"input": 1, "output": 2}}')
    assert registry.resolve_price("gpt-4o") == (1.0, 2.0)
    assert registry.resolve_price("gpt-4o-mini") == PRICES_PER_MTOK["gpt-4o-mini"]
    assert registry.resolve_price("still-unknown") is None


def test_override_names_are_case_insensitive(configure):
    configure('{"My-Model": {"input": 1, "output": 2}}')
    assert registry.resolve_price("MY-MODEL") == (1.0, 2.0)


def test_zero_is_a_valid_rate():
    """Free is a real price for a self-hosted model; only unknown means null."""
    assert load_overrides('{"local": {"input": 0, "output": 0}}') == {"local": (0.0, 0.0)}


def test_overrides_apply_in_cloud_mode(configure, monkeypatch):
    """Cloud mode blocks third-party code; operator-supplied rates are only data."""
    monkeypatch.setattr(get_settings(), "deployment_mode", "cloud")
    configure(json.dumps(CUSTOM))
    assert registry.resolve_price("my-azure-gpt4") == (2.0, 8.5)


@pytest.mark.parametrize("source", [None, "", "   "])
def test_no_override_keeps_built_in_prices(source, caplog):
    with caplog.at_level(logging.WARNING):
        assert build_price_table(source) == PRICES_PER_MTOK
    assert not caplog.records


def test_merging_does_not_mutate_the_built_in_table(configure):
    before = dict(PRICES_PER_MTOK)
    configure('{"gpt-4o": {"input": 1, "output": 2}, "new": {"input": 1, "output": 2}}')
    assert before == PRICES_PER_MTOK
    assert resolve("gpt-4o") == before["gpt-4o"]

    configure(None)
    assert registry.resolve_price("gpt-4o") == before["gpt-4o"]
    assert registry.resolve_price("new") is None


# ---- malformed config --------------------------------------------------------


def test_invalid_inline_json_warns_and_keeps_built_ins(configure, caplog):
    with caplog.at_level(logging.WARNING):
        configure('{"gpt-4o": ')
    assert "ANVIL_MODEL_PRICING_JSON ignored" in caplog.text
    assert registry.resolve_price("gpt-4o") == PRICES_PER_MTOK["gpt-4o"]


def test_missing_file_warns_and_keeps_built_ins(configure, caplog, tmp_path):
    with caplog.at_level(logging.WARNING):
        configure(str(tmp_path / "nope.json"))
    assert "ANVIL_MODEL_PRICING_JSON ignored" in caplog.text
    assert "nope.json" in caplog.text
    assert registry.resolve_price("gpt-4o") == PRICES_PER_MTOK["gpt-4o"]


@pytest.mark.parametrize("content", [b"not json", b"[1, 2]", b"\xff\xfe"])
def test_unusable_file_contents_warn(content, caplog, tmp_path):
    path = tmp_path / "pricing.json"
    path.write_bytes(content)
    with caplog.at_level(logging.WARNING):
        assert load_overrides(str(path)) == {}
    assert "ANVIL_MODEL_PRICING_JSON ignored" in caplog.text


@pytest.mark.parametrize(
    "rates",
    [
        '{"input": -1, "output": 2}',
        '{"input": 1, "output": "2"}',
        '{"input": true, "output": 2}',
        '{"input": null, "output": 2}',
        '{"input": NaN, "output": 2}',
        '{"input": 1, "output": Infinity}',
        '{"input": 1e12, "output": 2}',
        '{"input": 1}',
        "[1, 2]",
        "5",
    ],
)
def test_a_bad_entry_is_skipped_and_good_ones_still_apply(rates, caplog):
    source = f'{{"gpt-4o": {rates}, "good": {{"input": 1, "output": 2}}}}'
    with caplog.at_level(logging.WARNING):
        prices = build_price_table(source)
    assert "skipping 'gpt-4o'" in caplog.text
    assert prices["gpt-4o"] == PRICES_PER_MTOK["gpt-4o"]
    assert prices["good"] == (1.0, 2.0)


# ---- settings ----------------------------------------------------------------


def test_the_setting_reads_its_env_var_and_blank_means_unset(monkeypatch):
    monkeypatch.setenv("ANVIL_MODEL_PRICING_JSON", json.dumps(CUSTOM))
    assert Settings(_env_file=None).anvil_model_pricing_json == json.dumps(CUSTOM)

    monkeypatch.setenv("ANVIL_MODEL_PRICING_JSON", "")
    assert Settings(_env_file=None).anvil_model_pricing_json is None
