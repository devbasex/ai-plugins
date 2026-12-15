"""#1959: worker の再開の呼び出し・読むだけの相手役の引数。"""

from __future__ import annotations

from pathlib import Path

import pytest

from ndf.adapters import agents, claude
from ndf.contracts import worker_paths
from ndf.core import worker
from ndf.core.converge import participants


@pytest.fixture(autouse=True)
def _no_plugin_list(monkeypatch):
    monkeypatch.setattr(claude, "list_plugins", lambda **_: [])


# モデルか effort を指定する引数（#2944 の Task 1 で値を選ぶ処理を入れる前の退行を縛る）
_CHOICE_FLAGS = {"--model", "--effort", "-m", "--config"}


def _has_choice(argv) -> bool:
    """モデルか effort を指定する引数を持つか（claude の `--model`・`--effort`、codex の `-m`・`-c model_reasoning_effort=…`）。"""
    words = list(argv)
    return bool(_CHOICE_FLAGS & set(words)) or any("model_reasoning_effort" in w for w in words)


def test_worker_resumes_with_the_same_full_arguments_and_only_the_session_changes(tmp_path: Path) -> None:
    """worker は最初の起動と再開で同じ full の引数を使い、会話の指定だけが `--session-id` から `--resume` へ変わる。"""
    h = worker.Handoff("fix", "直す", tmp_path / "result.json", tmp_path, tmp_path / "state")
    calls: list[tuple[list[str], Path | None]] = []

    def fake(argv, prompt, timeout, cwd, options):
        calls.append((list(argv), cwd))
        if len(calls) == 2:
            h.result_file.write_text('{"status": "ok"}', encoding="utf-8")
        return claude.ClaudeReply(True, None, "終えた", 0.0)

    with worker_paths.open_workdir(tmp_path) as wd:
        done = worker.delegate(h, "規則", root=tmp_path, wd=wd, call=fake, session="s-1")

    full = claude.claude_args(claude.ClaudeCall("規則", claude.Permission.FULL), tmp_path)
    assert done.cause is None and [cwd for _, cwd in calls] == [tmp_path, tmp_path]
    assert calls[0][0] == [*full, "--session-id", "s-1"]
    assert calls[1][0] == [*full, "--resume", "s-1"]
    assert not any(_has_choice(argv) for argv, _ in calls)  # #2944 の Task 1: モデルと effort を指定しない


def test_the_previous_result_is_removed_before_the_first_launch(tmp_path: Path) -> None:
    """前の試行の結果ファイルを消してから起動し、書かなかった worker の結果と見なさない。"""
    h = worker.Handoff("fix", "直す", tmp_path / "result.json", tmp_path, tmp_path / "state")
    h.result_file.write_text('{"status": "ok"}', encoding="utf-8")
    left: list[bool] = []

    def fake(argv, prompt, timeout, cwd, options):
        left.append(h.result_file.exists())
        return claude.ClaudeReply(True, None, "終えた", 0.0)

    with worker_paths.open_workdir(tmp_path) as wd:
        done = worker.delegate(h, "規則", root=tmp_path, wd=wd, call=fake, session="s-1")
    assert left and not any(left) and done.cause == "work_stopped"


class Rows:
    """差し込む偽の使用量ログの書き込み処理。"""

    def __init__(self) -> None:
        self.rows: list[tuple[object, dict]] = []

    def record_cli(self, usage, meta):
        self.rows.append((usage, dict(meta)))


def _ran(reply: claude.ClaudeReply) -> claude.ClaudeReply:
    return reply._replace(launched=True, seconds=1.0, launched_at="2026-11-27T01:00:00+00:00")


def test_each_child_of_a_resumed_worker_writes_one_row_in_order(tmp_path: Path, monkeypatch) -> None:
    """条件 3・E4: 再開した worker は子の数だけ行が増え、会話の中の番号が 0 から進む。JSON の無い失敗の子も使用量なしの行になる。"""
    rows = Rows()
    monkeypatch.setattr(claude, "launch_recorder", rows)
    monkeypatch.setenv("NDF_PLAN_RUN_ID", "run-1")
    monkeypatch.setenv("NDF_STEP_ID", "implement")
    monkeypatch.setenv("NDF_STEP_ATTEMPT", "2")
    h = worker.Handoff("fix", "直す", tmp_path / "result.json", tmp_path, tmp_path / "state")
    logs: list[claude.LaunchLog] = []

    def fake(argv, prompt, timeout, cwd, options):
        """`call_claude` と同じく、起動した子が終わったその場で行を `options.log` へ渡す。"""
        logs.append(options.log)
        if len(logs) == 1:
            reply = _ran(claude.ClaudeReply.failed("出力なし", "claude が終了コード 1 で終えた"))
        else:
            h.result_file.write_text('{"status": "ok"}', encoding="utf-8")
            reply = _ran(claude.parse_reply('{"result": "{}", "usage": {"output_tokens": 3}, "total_cost_usd": 0.2}'))
        options.log.report(reply)
        return reply

    with worker_paths.open_workdir(tmp_path) as wd:
        done = worker.delegate(h, "規則", root=tmp_path, wd=wd, call=fake, session="s-1")

    assert done.cause is None and len(rows.rows) == 2 and logs[0] is logs[1]  # 再開しても同じ記録先が番号を進める
    (u0, r0), (u1, r1) = rows.rows
    assert u0 is None and u1 == {"output_tokens": 3}
    assert [r0["session_seq"], r1["session_seq"]] == [0, 1] and r0["session_id"] == r1["session_id"] == "s-1"
    assert r1["name"] == "fix" and (r1["run_id"], r1["step"], r1["attempt"]) == ("run-1", "implement", 2)
    assert "repo" not in r1  # リポジトリ名を得るためだけに git を起動しない
    assert r1["session_cost_usd"] == 0.2 and "直す" not in str(r1)  # 行に質問の本文を書かない


def test_a_worker_child_that_did_not_launch_writes_no_row(tmp_path: Path, monkeypatch) -> None:
    """起動しなかった子（スロット・下限・照らし直しで止まった）は行を書かない。"""
    rows = Rows()
    monkeypatch.setattr(claude, "launch_recorder", rows)
    h = worker.Handoff("fix", "直す", tmp_path / "result.json", tmp_path, tmp_path / "state")

    def fake(argv, prompt, timeout, cwd, options):
        reply = claude.ClaudeReply.failed("", "空かない", failure=claude.Failure.NO_SLOT)
        options.log.report(reply)
        return reply

    with worker_paths.open_workdir(tmp_path) as wd:
        done = worker.delegate(h, "規則", root=tmp_path, wd=wd, call=fake, session="s-1")
    assert done.cause is not None and rows.rows == []


@pytest.mark.parametrize(
    ("agent", "namespaces", "expected"),
    [
        ("codex", True, ["codex", "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only", "-C", "{wt}", "質問"]),
        ("kiro", False, ["kiro-cli", "chat", "--no-interactive", "--trust-tools=fs_read", "質問"]),
    ],
)
def test_read_only_partner_arguments_are_unchanged(tmp_path: Path, monkeypatch, agent, namespaces, expected) -> None:
    """読むだけの相手役の引数。kiro は名前空間の有無に関わらず読むだけの指定（安全装置を外す codex は test_converge が見る）。"""
    monkeypatch.setattr(agents, "user_namespaces", lambda: namespaces)
    argv = participants.review_launch(agent, tmp_path, "質問", tmp_path / "round1").argv
    assert list(argv) == [a.replace("{wt}", str(tmp_path)) for a in expected]


def test_read_only_claude_partner_is_a_minimal_launch_with_read_tools(tmp_path: Path) -> None:
    """claude の読むだけの担当は最小構成（利用者の設定と MCP を読まない）で、読む Tool だけを許す。"""
    argv = participants.read_only_launch("sys", tmp_path, "読む", tmp_path / "s", 30.0).argv
    assert list(argv[1:8]) == ["-p", "--output-format", "json", "--no-session-persistence", "--setting-sources", "", "--strict-mcp-config"]
    assert argv[argv.index("--tools") + 1] == participants.READ_TOOLS == argv[argv.index("--allowed-tools") + 1]
    assert argv[-1] == "読む"


# 退行を縛る（#2944 の Task 1）: 値を選ぶ処理を入れる前の、worker と cross-refactoring の起動の引数


@pytest.mark.parametrize("kind", ["design", "impl", "worktree", "release"])
def test_worker_launches_and_resumes_without_model_or_effort(tmp_path: Path, kind: str) -> None:
    """fix 以外の作業の worker も、最初の起動と再開にモデルと effort を指定しない（fix は再開のテストが見る）。"""
    h = worker.Handoff(kind, "作業", tmp_path / "result.json", tmp_path, tmp_path / "state")
    calls: list[list[str]] = []

    def fake(argv, prompt, timeout, cwd, options):
        calls.append(list(argv))
        if len(calls) == 2:
            h.result_file.write_text('{"status": "ok"}', encoding="utf-8")
        return claude.ClaudeReply(True, None, "終えた", 0.0)

    with worker_paths.open_workdir(tmp_path) as wd:
        worker.delegate(h, "規則", root=tmp_path, wd=wd, call=fake, session="s-1")

    assert len(calls) == 2 and not any(_has_choice(argv) for argv in calls)
