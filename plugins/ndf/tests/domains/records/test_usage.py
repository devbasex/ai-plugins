"""使用量の使用量ログ: 応答ごとの数え方（#1979）・JST の両端（#1978）・保存先（#2575）・停止の差（#2576）。"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

import git_sandbox
import httpx
import pytest
from githubkit import GitHub as Client

from ndf import cli
from ndf.adapters import github
from ndf.contracts import internal
from ndf.contracts.internal import InternalError
from ndf.domains.records import jsonl, usage
from ndf.domains.records import usage_decide as ud


def _line(mid: str, at: str, out: int) -> dict:
    return {"timestamp": at, "message": {"id": mid, "usage": {"input_tokens": 1, "output_tokens": out}}}


def test_same_message_id_counts_the_last_line_once() -> None:
    recs = [_line("m1", "2026-11-14T01:00:00Z", 3), _line("m1", "2026-11-14T01:00:01Z", 9), _line("m2", "2026-11-14T02:00:00Z", 1)]
    assert ud.transcript_total(recs) == ud.Usage(2, 10, 0, 0)


def test_period_is_applied_per_response_not_per_conversation() -> None:
    recs = [_line("m1", "2026-11-13T14:59:59Z", 5), _line("m2", "2026-11-13T15:00:00Z", 7)]
    a, b = ud.jst_bounds(date(2026, 11, 14), date(2026, 11, 14))
    assert ud.transcript_total(recs, a, b) == ud.Usage(1, 7, 0, 0)
    # 読めた記録の期間内に応答が無ければ 0（UNKNOWN にして使用量ログの行へ戻さない）
    assert ud.transcript_total(recs, a.replace(year=2030), None) == ud.Usage()
    assert ud.transcript_total([], a, b) == ud.UNKNOWN


def test_closed_query_uses_both_jst_ends() -> None:
    q = ud.closed_query(date(2026, 11, 1), date(2026, 11, 14))
    assert q == "closed:2026-11-01T00:00:00+09:00..2026-11-14T23:59:59+09:00"


def test_state_location_dir_prefers_env_then_state_and_never_falls_back_to_tmp(tmp_path: Path) -> None:
    assert ud.state_location_dir({"V": str(tmp_path / "x")}, "V", tmp_path, "usage") == tmp_path / "x"
    assert ud.state_location_dir({}, "V", tmp_path, "usage") == tmp_path / "usage"
    with pytest.raises(LookupError):
        ud.state_location_dir({}, "V", None, "usage")


def test_stop_delta_subtracts_the_earlier_rows_of_the_same_agent() -> None:
    prior = [{"agent_id": "a", "usage": {"output_tokens": 4}}, {"agent_id": "b", "usage": {"output_tokens": 100}}]
    assert ud.stop_delta(prior, "a", ud.Usage(0, 10, 0, 0)) == ud.Usage(0, 6, 0, 0)


def test_reconcile_takes_the_transcript_over_rows_and_counts_unknown_rows() -> None:
    rows = [
        {"at": "2026-11-14T00:00:00+00:00", "agent_id": "a", "usage": {"output_tokens": 1}},
        {"at": "2026-11-14T00:00:00+00:00", "caller": "claude-p", "usage": {"output_tokens": 5}},
        {"at": "2026-11-14T00:00:00+00:00", "agent_id": "b", "usage": "unknown"},
    ]
    total, unknown = ud.reconcile(rows, {"a": ud.Usage(0, 3, 0, 0), "b": ud.UNKNOWN})
    assert total == ud.Usage(0, 8, 0, 0) and unknown == 1


# 現状固定（I-003 の前）: reconcile の分岐ごとの振る舞い
_RECONCILE_ROWS = [
    {"at": "2026-11-14T01:00:00Z", "agent_id": "a", "usage": {"output_tokens": 100}},
    {"at": "2026-11-14T01:00:00Z", "agent_id": "b", "usage": {"output_tokens": 2}},
    {"at": "2026-11-13T01:00:00Z", "agent_id": "b", "usage": {"output_tokens": 50}},
    {"at": "2026-11-13T01:00:00Z", "usage": "unknown"},
    {"usage": {"output_tokens": 7}},
    {"at": "2026-11-14T02:00:00Z", "agent_id": 7, "usage": {"input_tokens": 1}},
    {"at": "2026-11-14T03:00:00Z", "usage": None},
]
_RECONCILE_TRANSCRIPTS = {"a": ud.Usage(0, 3, 0, 0), "b": ud.UNKNOWN, "": ud.Usage(9, 9, 9, 9), "z": ud.Usage(1, 0, 0, 0)}


def test_reconcile_within_a_period_skips_rows_outside_or_without_time_and_ignores_the_empty_agent() -> None:
    a = datetime(2026, 11, 14, 0, 0, tzinfo=timezone.utc)
    b = datetime(2026, 11, 14, 23, 0, tzinfo=timezone.utc)
    assert ud.reconcile(_RECONCILE_ROWS, _RECONCILE_TRANSCRIPTS, a, b) == (ud.Usage(2, 5, 0, 0), 1)


def test_reconcile_without_a_period_counts_every_row_not_covered_by_a_transcript() -> None:
    assert ud.reconcile(_RECONCILE_ROWS, _RECONCILE_TRANSCRIPTS) == (ud.Usage(2, 62, 0, 0), 2)


def test_reconcile_with_no_transcripts_counts_rows_since_the_start_only() -> None:
    a = datetime(2026, 11, 14, 0, 0, tzinfo=timezone.utc)
    assert ud.reconcile(_RECONCILE_ROWS, {}, a, None) == (ud.Usage(1, 102, 0, 0), 1)
    assert ud.reconcile([], {}) == (ud.Usage(), 0)


def _transcript(path: Path, lines: list[dict]) -> Path:
    path.write_text("".join(json.dumps(x) + "\n" for x in lines) + "{書きかけ\n", encoding="utf-8")
    return path


def test_subagent_and_cli_rows_share_one_usage_log_and_second_stop_writes_the_delta(tmp_path: Path) -> None:
    env = {"NDF_USAGE_DIR": str(tmp_path / "usage")}
    tr = _transcript(tmp_path / "t.jsonl", [_line("m1", "2026-11-14T01:00:00Z", 4)])
    first = usage.record_subagent({"agent_id": "a", "agent_transcript_path": str(tr)}, env, warnings=[])
    assert first is not None and first["usage"]["output_tokens"] == 4
    _transcript(tr, [_line("m1", "2026-11-14T01:00:00Z", 4), _line("m2", "2026-11-14T01:05:00Z", 6)])
    second = usage.record_subagent({"agent_id": "a", "agent_transcript_path": str(tr)}, env, warnings=[])
    assert second is not None and second["usage"]["output_tokens"] == 6 and second["usage"]["input_tokens"] == 1
    assert usage.record_cli({"output_tokens": 2}, {"run_id": "x"}, env) is not None
    rows, broken = jsonl.read_rows(usage.usage_log_path(env), kind="usage")
    assert [r["caller"] for r in rows] == [usage.SUBAGENT, usage.SUBAGENT, usage.CLAUDE_CLI] and broken == []


def test_unreadable_transcript_writes_unknown_without_raising(tmp_path: Path) -> None:
    env = {"NDF_USAGE_DIR": str(tmp_path)}
    row = usage.record_subagent({"agent_id": "a", "agent_transcript_path": str(tmp_path / "missing.jsonl")}, env, warnings=[])
    assert row is not None and row["usage"] == ud.UNKNOWN
    assert usage.record_subagent({}, env, warnings=[]) is None


def test_a_row_that_does_not_fit_is_reported_and_a_newer_version_stops_the_write(tmp_path: Path) -> None:
    env = {"NDF_USAGE_DIR": str(tmp_path)}
    path = usage.usage_log_path(env)
    path.write_text('{"at": "2026-11-14T01:00:00Z", "agent_id": "a"}\n', encoding="utf-8")
    payload = {"agent_id": "a", "agent_transcript_path": str(tmp_path / "missing.jsonl")}
    warnings: list[dict] = []
    assert usage.record_subagent(payload, env, warnings=warnings) is not None
    assert warnings == [{"kind": "broken_rows", "path": str(path), "lines": [1]}]
    assert usage.report(path, date(2026, 11, 14), date(2026, 11, 14), lambda q: 0)["broken_rows"] == 1
    newer = json.dumps({"version": internal.version() + 1}) + "\n"
    path.write_text(newer, encoding="utf-8")
    with pytest.raises(InternalError):
        usage.record_subagent(payload, env, warnings=[])
    assert path.read_text(encoding="utf-8") == newer


def test_the_meta_of_the_cli_row_takes_only_the_columns_of_the_schema(tmp_path: Path, capsys) -> None:
    """I4: 形の違う行は書かず、例外を外へ出さずに警告を 1 行出す（工程の結果を変えない）。"""
    env = {"NDF_USAGE_DIR": str(tmp_path)}
    assert usage.record_cli({"output_tokens": 2}, {"started_at": "2026-11-14T01:00:00Z"}, env) is None
    assert not usage.usage_log_path(env).exists()
    assert len(capsys.readouterr().err.strip().splitlines()) == 1


def test_the_cli_row_of_a_launch_fits_the_schema_and_drops_the_empty_columns(tmp_path: Path) -> None:
    """#1959 の決定 6: 起動 1 回の行の足した欄がスキーマに合い、None の欄は置かない。使用量が無ければ unknown。"""
    env = {"NDF_USAGE_DIR": str(tmp_path)}
    meta = {
        "launch_id": "l-1",
        "name": "fix",
        "run_id": "run-1",
        "step": "implement",
        "attempt": 1,
        "session_id": "s-1",
        "session_seq": 0,
        "session_cost_usd": 0.5,
        "model": "claude-haiku-5-5",
        "model_usage": {
            "claude-haiku-5-5": {"inputTokens": 4, "outputTokens": 22, "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0}
        },
        "launched_at": "2026-11-27T01:00:00+00:00",
        "seconds": 1.5,
        "repo": None,
    }
    row = usage.record_cli({"output_tokens": 2}, meta, env)
    assert row is not None and "repo" not in row and row["session_cost_usd"] == 0.5 and row["name"] == "fix"
    bare = usage.record_cli(None, {"launch_id": "l-2", "name": "fix", "session_seq": 1, "model": None}, env)
    assert bare is not None and bare["usage"] == ud.UNKNOWN and "model" not in bare


def test_an_unwritable_usage_log_warns_once_and_returns_none(tmp_path: Path, capsys) -> None:
    """I4: 使用量ログへ書けなくても例外を出さない。"""
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")
    assert usage.record_cli({"output_tokens": 2}, {"name": "fix"}, {"NDF_USAGE_DIR": str(blocker / "usage")}) is None
    assert len(capsys.readouterr().err.strip().splitlines()) == 1


def _cli(launch: str, seq, cost, session="s-1", **kw) -> dict:
    row = {"caller": usage.CLAUDE_CLI, "launch_id": launch, "session_seq": seq, **kw}
    if session is not None:
        row["session_id"] = session
    if cost is not None:
        row["session_cost_usd"] = cost
    return row


def _costs(rows: list[dict]) -> dict:
    """`launch_id` → 起動 1 回の費用。"""
    return {row["launch_id"]: cost for row, cost in ud.launch_rows(rows)}


def test_launch_costs_of_a_resumed_conversation_are_the_differences_of_the_running_total() -> None:
    rows = [_cli("a", 0, 0.5), _cli("b", 1, 0.8), _cli("c", 2, 1.0)]
    got = _costs(rows)
    assert got["a"] == 0.5 and got["b"] == pytest.approx(0.3) and got["c"] == pytest.approx(0.2)


def test_launch_costs_take_the_value_for_the_first_launch_and_a_row_without_a_session() -> None:
    assert _costs([_cli("a", 0, 0.4, session=None), {"caller": usage.SUBAGENT, "agent_id": "x"}]) == {"a": 0.4}


def test_launch_costs_are_unknown_for_a_gap_a_missing_value_or_a_negative_difference() -> None:
    rows = [_cli("a", 0, 0.5), _cli("b", 2, 0.9), _cli("c", 0, None, session="s-2"), _cli("d", 1, 0.1, session="s-2")]
    rows += [_cli("e", 0, 0.5, session="s-3"), _cli("f", 1, 0.2, session="s-3"), _cli("g", 1, 0.7, session=None)]
    got = _costs(rows)
    assert got == {"a": 0.5, "b": None, "c": None, "d": None, "e": 0.5, "f": None, "g": None}


def test_launch_costs_count_the_first_row_with_a_value_once_per_launch_id() -> None:
    rows = [_cli("a", 0, None), _cli("a", 0, 0.5), _cli("a", 0, 0.7), _cli("b", 1, 0.9), _cli("z", 0, None, session="s-9")]
    rows.append(_cli("z", 0, None, session="s-9"))
    got = _costs(rows)
    assert got["a"] == 0.5 and got["b"] == pytest.approx(0.4) and got["z"] is None and len(got) == 3


def test_usage_log_path_defaults_to_the_state_dir(tmp_path: Path) -> None:
    got = usage.usage_log_path({})
    assert got.name == "usage.jsonl" and got.parent.name == "usage" and str(tmp_path / "state") in str(got)


def test_report_counts_transcript_once_and_the_last_response_missed_by_the_hook(tmp_path: Path) -> None:
    env = {"NDF_USAGE_DIR": str(tmp_path)}
    tr = _transcript(tmp_path / "t.jsonl", [_line("m1", "2026-11-14T01:00:00Z", 4)])
    usage.record_subagent({"agent_id": "a", "agent_transcript_path": str(tr)}, env, warnings=[])
    # 停止の hook の後に最後の応答が書かれた
    _transcript(tr, [_line("m1", "2026-11-14T01:00:00Z", 4), _line("m2", "2026-11-14T01:01:00Z", 6)])
    queries: list[str] = []
    got = usage.report(usage.usage_log_path(env), date(2026, 11, 14), date(2026, 11, 14), lambda q: queries.append(q) or 3)
    assert got["usage"]["output_tokens"] == 10 and got["closed_issues"] == 3 and queries[0].startswith("closed:2026-11-14T00")
    assert got["since"].endswith("+09:00") and got["unknown_rows"] == 0


def _search_api(calls: list[tuple[str, dict]]) -> Client:
    """GraphQL の検索だけに回答する githubkit のクライアント（件数を文字列で返す。ネットワークへ出ない）。"""

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append((body["query"], body["variables"]))
        return httpx.Response(200, json={"data": {"search": {"issueCount": "4"}}})

    return Client("t", transport=httpx.MockTransport(answer), http_cache=False, auto_retry=False)


def test_usage_report_counts_closed_issues_of_the_origin_repo_with_one_search(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], last_result
) -> None:
    """現状固定（I-005 の前）: `ndf records usage report` が閉じた課題を数える検索の形と、件数の読み方。"""
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    root = tmp_path / "r"
    git_sandbox.sh(tmp_path, "init", "-q", str(root))
    git_sandbox.sh(root, "remote", "add", "origin", "https://github.com/o/r.git")
    monkeypatch.setenv("NDF_USAGE_DIR", str(tmp_path / "usage"))
    calls: list[tuple[str, dict]] = []
    api = _search_api(calls)
    monkeypatch.setattr(github, "client", lambda *a, **k: api)
    code = cli.main(["records", "--cwd", str(root), "usage", "report", "--since", "2026-11-14", "--until", "2026-11-14"])
    got = last_result(capsys.readouterr().out)
    assert code == 0 and got["status"] == "ok"
    assert got["items"][0]["closed_issues"] == 4
    assert calls == [
        (
            "query($q: String!) { search(query: $q, type: ISSUE) { issueCount } }",
            {"q": "repo:o/r is:issue closed:2026-11-14T00:00:00+09:00..2026-11-14T23:59:59+09:00"},
        )
    ]


# 現状固定（I-013 の前）: transcript_usage が会話の記録を読むときの行の扱い（usage._transcript_records）
def test_transcript_usage_returns_unknown_when_the_file_cannot_be_read(tmp_path: Path) -> None:
    assert usage.transcript_usage(tmp_path / "none.jsonl") == ud.UNKNOWN
    assert usage.transcript_usage(tmp_path) == ud.UNKNOWN


def test_transcript_usage_skips_blank_broken_and_non_object_lines(tmp_path: Path) -> None:
    lines = [
        json.dumps(_line("m1", "2026-11-14T01:00:00Z", 4)),
        "",
        '["usage"]',
        '{書きかけ "usage"',
        '"usage"',
        json.dumps(_line("m2", "2026-11-14T01:00:00Z", 6)),
        json.dumps({"message": {"id": "m5"}}),
    ]
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert usage.transcript_usage(path) == ud.Usage(2, 10, 0, 0)


# NOTE: 現状固定。行の文字列に `"usage"` が無ければ JSON として読まない。キーをエスケープで書いた行（`"usage"`）は数えない
def test_transcript_usage_does_not_read_lines_without_the_literal_usage_key(tmp_path: Path) -> None:
    escaped = '{"timestamp": "2026-11-14T01:00:00Z", "message": {"id": "m3", "\\u0075sage": {"output_tokens": 100}}}'
    assert json.loads(escaped)["message"]["usage"] == {"output_tokens": 100}
    path = tmp_path / "t.jsonl"
    path.write_text(json.dumps(_line("m1", "2026-11-14T01:00:00Z", 4)) + "\n" + escaped + "\n", encoding="utf-8")
    assert usage.transcript_usage(path) == ud.Usage(1, 4, 0, 0)


def test_transcript_usage_is_unknown_on_bytes_that_are_not_utf8(tmp_path: Path) -> None:
    path = tmp_path / "bad.jsonl"
    path.write_bytes(b'\xff\xfe "usage"\n')
    assert usage.transcript_usage(path) == ud.UNKNOWN


def test_record_outcome_is_the_receptacle_of_the_experiments(monkeypatch) -> None:
    """#2944: 効果指標の差し込みの受け口は、実験の記録へそのまま渡して結果を返す。"""
    from ndf.domains.records import experiments

    calls: list = []
    monkeypatch.setattr(experiments, "write_outcome", lambda *a: calls.append(a) or True)
    assert usage.record_outcome("a1", 0.5, {"major": 1})
    assert calls == [("a1", 0.5, {"major": 1})]
