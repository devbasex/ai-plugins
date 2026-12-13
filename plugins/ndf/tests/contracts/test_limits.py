from __future__ import annotations

import pytest

from ndf import contracts
from ndf.contracts import limits


def test_policy_and_values_from_plugin_ndf_settings():
    p = limits.policy("cause.infra-wait")
    assert (p.attempts, p.interval, p.factor, p.max_interval) == (3, 600, 2, 3600)
    assert limits.value("handoff.lines", "count") == 300
    assert limits.seconds("loop.lease") == 21600
    assert p.read_by == ("ndf.contracts.causes",)


@pytest.mark.parametrize(("name", "key"), [("no.such", "seconds"), ("cause.usage-limit", "interval"), ("cause.usage-limit", "nope")])
def test_missing_policy_or_value_stops(name, key):
    with pytest.raises(limits.LimitsError):
        limits.value(name, key)


def test_scaled_never_goes_below_the_floor():
    # #2983: 記録が 66.2 秒でも、実測 244〜371 秒の全体テストを打ち切らない
    floor = limits.seconds("test-run.test")
    assert limits.scaled("test-run.test", 66.2) == floor
    assert floor > 371
    assert limits.scaled("test-run.test", None) == floor


def test_scaled_follows_long_measurements():
    factor = limits.value("test-run.test", "factor")
    assert limits.scaled("test-run.test", 1000) == factor * 1000


@pytest.mark.parametrize(
    ("rel", "change"),
    [
        ("_meta.json", lambda d: {**d, "version": 1}),
        ("_meta.json", lambda d: {k: v for k, v in d.items() if k != "owner"}),
        ("_meta.json", lambda d: {**d, "owner": ""}),
        ("a.b.json", lambda _: {"summary": "x", "read_by": ["ndf.a"]}),
        ("a.b.json", lambda _: {"summary": "x", "read_by": ["ndf.a"], "seconds": -1}),
        ("a.b.json", lambda _: {"summary": "x", "read_by": ["ndf.a"], "attempts": 1.5}),
        ("a.b.json", lambda _: {"summary": "x", "read_by": ["ndf.a"], "seconds": 1, "weird": 1}),
        ("a.b.json", lambda _: {"summary": "x", "read_by": ["ndf.a"], "retries": -1}),
        ("a.b.json", lambda _: {"summary": "x", "read_by": ["ndf.a"], "max_bytes": 0}),
        ("a.b.json", lambda _: {"summary": "x", "read_by": ["ndf.a"], "peers": {"github": "2"}}),
        ("nodot.json", lambda _: {"summary": "x", "read_by": ["ndf.a"], "seconds": 1}),
        ("a.b.json", lambda _: {"summary": " ", "read_by": ["ndf.a"], "seconds": 1}),
        # 読み手の指定（read_by）は必須で、`ndf.` で始まるモジュールの名前を 1 つ以上持つ（#3684）
        ("a.b.json", lambda _: {"summary": "x", "seconds": 1, "interval": 1}),
        ("a.b.json", lambda _: {"summary": "x", "read_by": [], "seconds": 1}),
        ("a.b.json", lambda _: {"summary": "x", "read_by": ["os.path"], "seconds": 1}),
        # #4068: 倍率は 0 より大きく、割合は 1 以下、バージョンは「数.数.数」で重複なし
        ("a.b.json", lambda _: {"summary": "x", "read_by": ["ndf.a"], "ratios": {"1h": 0}}),
        ("a.b.json", lambda _: {"summary": "x", "read_by": ["ndf.a"], "default": -0.05}),
        ("a.b.json", lambda _: {"summary": "x", "read_by": ["ndf.a"], "ratio": 1.5}),
        ("a.b.json", lambda _: {"summary": "x", "read_by": ["ndf.a"], "versions": ["2.1"]}),
        ("a.b.json", lambda _: {"summary": "x", "read_by": ["ndf.a"], "versions": ["2.1.330", "2.1.330"]}),
    ],
)
def test_wrong_shape_stops(contracts_copy, rel, change):
    contracts_copy(f"limits/{rel}", change)
    with pytest.raises(limits.LimitsError):
        limits.table()


def test_duplicate_keys_in_a_policy_stop(contracts_copy):
    contracts_copy("limits/a.b.json", text='{"summary": "x", "seconds": 1, "seconds": 2}')
    with pytest.raises(limits.LimitsError, match="a.b"):
        limits.table()


@pytest.mark.parametrize("pattern", ["limits/_meta.json", "limits/[!_]*.json"], ids=["no-meta", "no-policy"])
def test_missing_ndf_settings_stops(contracts_copy, pattern):
    contracts_copy.remove(pattern)
    with pytest.raises(limits.LimitsError):
        limits.table()


# 現状固定（I-006）: 値のキーは Policy の欄（name・summary・read_by を除く）と設定の形の値のキーの 3 か所が同じ集合を持つ。
_SCHEMA_VALUE_KEYS = (
    "seconds",
    "interval",
    "factor",
    "max_interval",
    "max_seconds",
    "stable_seconds",
    "budget",
    "per_call",
    "attempts",
    "same_cause",
    "count",
    "requeue",
    "binding_seconds",
    "earlier_removals",
    "files_retries",
    "retry",
    "reopen",
    "listed_seconds",
    "p95_ms",
    "deadline",
    "margin",
    "timeout",
    "inject_chars",
    "gib",
    "min_gib",
    "max_gib",
    "lock",
    "gate",
    "first",
    "max_chars",
    "rest_seconds",
    "lock_seconds",
    "answer_seconds",
    "retry_seconds",
    "retry_max_seconds",
    "denials",
    "denials_total",
    "rounds",
    "retries",
    "max_bytes",
    "default",
    "ratio",
    "calls",
    "start",
    "fetches",
    "pages",
    "skew",
    "peer_wait",
)
# 数でない値（`hook.stop-wait.judge` の model・runtimes・auth_markers・rest_failures・endpoint と `samples.fetch` の peers と `cache.*` の ratios・versions）。
# `limits.value` では引かない
_SCHEMA_OTHER_KEYS = ("model", "runtimes", "auth_markers", "rest_failures", "endpoint", "peers", "ratios", "versions")


def test_value_keys_match_policy_fields_and_schema():
    schema = contracts.load_json(limits.SCHEMA)
    declared = schema["properties"]
    assert set(declared) - {"summary", "read_by"} == set(_SCHEMA_VALUE_KEYS) | set(_SCHEMA_OTHER_KEYS)
    assert set(limits.Policy._fields) - {"name", "summary", "read_by"} == set(_SCHEMA_VALUE_KEYS) | set(_SCHEMA_OTHER_KEYS)
    assert set(limits.VALUE_KEYS) == set(_SCHEMA_VALUE_KEYS)


def test_the_stop_wait_judge_row_is_read_from_the_shipped_settings():
    """プラグインの `contracts/limits/` に判定の方針があり、hook の表（`tables.policy_value`）が差し替えなしで読める（#4000）。"""
    from ndf.domains.hooks import reply_judge

    assert reply_judge.judge_setting("model") == "haiku"
    assert reply_judge.judge_setting("max_chars") == 1600
    assert reply_judge.judge_setting("seconds") <= limits.value("hook.budget.stop", "deadline") - limits.value("hook.budget.stop", "margin")
    assert limits.policy("hook.stop-wait.judge").endpoint["entrypoints"] == ["cli", "sdk-cli"]


@pytest.mark.parametrize("key", _SCHEMA_VALUE_KEYS)
def test_value_reads_every_value_key(contracts_copy, key):
    got = 1 if key == "ratio" else 7  # 割合（ratio）は 1 以下
    contracts_copy("limits/a.b.json", lambda _: {"summary": "x", "read_by": ["ndf.a"], key: got})
    assert limits.value("a.b", key) == got
    assert getattr(limits.policy("a.b"), key) == got
    others = [k for k in _SCHEMA_VALUE_KEYS if k != key]
    assert all(getattr(limits.policy("a.b"), k) is None for k in others)


@pytest.mark.parametrize("key", ["name", "summary", "read_by", "_fields", "count_", ""])
def test_value_rejects_non_value_keys(key):
    with pytest.raises(limits.LimitsError, match=f"cause.infra-wait に {key} が無い"):
        limits.value("cause.infra-wait", key)


def test_validate_builds_policies_with_name_and_absent_values_as_none():
    got = limits.validate({"a.b": {"summary": "x", "seconds": 1.5, "attempts": 2, "read_by": ["ndf.a"]}})
    assert got == {"a.b": limits.Policy(name="a.b", summary="x", seconds=1.5, attempts=2, read_by=("ndf.a",))}
    assert got["a.b"].interval is None


def test_table_keeps_representative_values():
    # #3687: 表を方針ごとのファイルへ分けても、読みの結果は分ける前と同じ値を返す
    table = limits.table()
    assert limits.value("test-run.test", "seconds") == 900
    assert limits.value("test-run.test", "factor") == 3
    assert limits.value("launch.weight.test", "gib") == 14
    fetch = limits.policy("samples.fetch")
    assert (fetch.seconds, fetch.retries, fetch.max_bytes, fetch.peers) == (60, 0, 64 * 1024 * 1024, {"github": 2})
    assert table["test-run.test"].name == "test-run.test"


def test_cache_policies_are_read_and_text_lists_come_only_from_texts():
    # #4068 の受け入れ条件 13: 値は上限の設定に置き、バージョンの一覧は `texts`、数は `value` で引く
    assert limits.texts("cache.rewake", "versions") == ()
    assert limits.value("cache.wake", "seconds") == 600 and limits.value("cache.wake", "interval") == 60
    assert limits.value("cache.hit", "ratio") == 0.9 and limits.value("cache.wake-cost", "count") == 2000
    assert limits.policy("cache.read-ratio").ratios["claude-opus-5-5"] == 0.05
    for name, key in (("cache.write-ratio", "ratios"), ("cache.rewake", "versions")):
        with pytest.raises(limits.LimitsError):
            limits.value(name, key)
    with pytest.raises(limits.LimitsError):
        limits.texts("cache.wake", "seconds")


def test_swapped_cache_policies_are_what_the_readers_return(contracts_copy):
    contracts_copy("limits/cache.rewake.json", lambda d: {**d, "versions": ["2.1.330", "2.1.332"]})
    contracts_copy("limits/cache.write-ratio.json", lambda d: {**d, "ratios": {"1h": 3.0, "5m": 1.5}})
    assert limits.texts("cache.rewake", "versions") == ("2.1.330", "2.1.332")
    assert limits.policy("cache.write-ratio").ratios == {"1h": 3.0, "5m": 1.5}
