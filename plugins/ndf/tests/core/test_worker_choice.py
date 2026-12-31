"""#2944: worker の起動が選んだモデルと effort で動き、再開で同じ値を使い、拒否では起動し直さずに止まる。

`claude` の起動は偽に差し替え、子プロセスと実際の待ちを使わない。値を選ぶ処理はエントリポイントと同じく差し込む（`launch_chooser`）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ndf import identity
from ndf.adapters import claude, model_choice, model_chooser, run_log
from ndf.contracts import internal, worker_paths
from ndf.core import worker

from model_tables import overlaid

EFFORT_ENV = identity.env_name("claude-effort-level")
# 実測した拒否の結果の最小の欄（tests/adapters/test_claude_choice.py の見本と同じ形）
REFUSED = {"is_error": True, "api_error_status": 404, "result": "There's an issue with the selected model", "modelUsage": {}}
REFUSED["usage"] = dict.fromkeys(claude.REFUSED_TOKENS, 0)
MODELS = {"claude-sonnet-5-5": {"inputTokens": 1, "outputTokens": 1}}


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch, launch_chooser):
    monkeypatch.setattr(claude, "list_plugins", lambda **_: [])
    monkeypatch.setenv("NDF_USAGE_DIR", str(tmp_path / "store"))
    for key in ("launch-model", "launch-effort", "claude-effort-level", "retry-cause", "workflow-mode"):
        monkeypatch.delenv(identity.env_name(key), raising=False)


class Recorder:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def record_cli(self, usage, meta):
        self.rows.append(dict(meta))


@pytest.fixture
def rows(monkeypatch) -> list[dict]:
    rec = Recorder()
    monkeypatch.setattr(claude, "launch_recorder", rec)
    return rec.rows


def _refused() -> claude.ClaudeReply:
    return claude.parse_reply(json.dumps(REFUSED))._replace(launched=True)


class Fake:
    """回答を順に返し、渡された引数と子の環境の変数を残す。`write_on` 回目の起動で結果ファイルを書く。"""

    def __init__(self, h: worker.Handoff, replies: list[claude.ClaudeReply], write_on: int | None = None) -> None:
        self.h, self.replies, self.write_on = h, replies, write_on
        self.argv: list[list[str]] = []
        self.effort_env: list[str | None] = []

    def __call__(self, argv, prompt, timeout, cwd, options):
        self.argv.append(list(argv))
        self.effort_env.append(run_log.child_process_env().get(EFFORT_ENV))
        if len(self.argv) == self.write_on:
            self.h.result_file.write_text('{"status": "ok"}', encoding="utf-8")
        reply = self.replies.pop(0) if self.replies else claude.ClaudeReply(True, None, "", 0.0, launched=True, model_usage=MODELS)
        options.log.report(reply)
        return reply


def _handoff(tmp_path: Path, kind: str = "impl", **kw) -> worker.Handoff:
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True, exist_ok=True)
    return worker.Handoff(kind, "作業", tmp_path / "result.json", root, tmp_path / "state", **kw)


def _delegate(h: worker.Handoff, fake: Fake, tmp_path: Path) -> worker.Delivery:
    with worker_paths.open_workdir(tmp_path) as wd:
        return worker.delegate(h, "規則", root=tmp_path, wd=wd, call=fake, session="s-1")


def _value(argv: list[str], flag: str):
    return argv[argv.index(flag) + 1] if flag in argv else None


def _row(kind: str, model_source: str, effort_source: str, **fields) -> dict:
    """1 回で終わった起動の行のうち、起動ごとに変わる id・時刻と、子の回答から取る欄を除いた形。"""
    row = {"name": kind, "layer": "worker", "runtime": "claude", "model_source": model_source, "effort_source": effort_source}
    return {**row, "raised": False, "outcome": "ok", "request_try": 1, "session_id": "s-1", "session_seq": 0, **fields}


# 起動ごとに変わる欄と、子の回答から取る欄
VARYING = {"launch_id", "request_id", "launched_at", "seconds", "session_cost_usd", "model", "model_usage"}
RETRY = {"retry": "test_failed"}


@pytest.mark.parametrize(
    ("kind", "env", "request_", "row"),
    [
        ("impl", {}, {"mode": "light"}, _row("impl", "default", "default", mode="light")),
        ("design", {}, {}, _row("design", "base", "base", requested_model="opus", effort="high")),
        ("design", {"launch-model": "haiku"}, {}, _row("design", "environment", "base", requested_model="haiku", effort="high")),
        ("design", {}, RETRY, _row("design", "base", "base", requested_model="opus", effort="xhigh", raised=True)),
        ("design", {"launch-effort": "low"}, RETRY, _row("design", "base", "environment", requested_model="opus", effort="low")),
    ],
)
def test_the_values_reach_the_arguments_and_the_usage_row(tmp_path, monkeypatch, rows, kind, env, request_, row) -> None:
    table = overlaid({"stages": {"design": {"arms": {"claude": [{"model": "opus", "effort": "high"}]}}}})
    monkeypatch.setattr(model_choice, "table", lambda: table)
    for key, value in env.items():
        monkeypatch.setenv(identity.env_name(key), value)
    h = _handoff(tmp_path, kind, **request_)
    fake = Fake(h, [], write_on=1)
    _delegate(h, fake, tmp_path)
    assert (_value(fake.argv[0], "--model"), _value(fake.argv[0], "--effort")) == (row.get("requested_model"), row.get("effort"))
    assert [{k: v for k, v in r.items() if v is not None and k not in VARYING} for r in rows] == [row]


def test_the_resume_keeps_the_values_and_continues_the_request(tmp_path, monkeypatch, rows) -> None:
    monkeypatch.setenv(identity.env_name("launch-model"), "sonnet")
    h = _handoff(tmp_path)
    fake = Fake(h, [], write_on=2)
    done = _delegate(h, fake, tmp_path)
    assert done.cause is None and [_value(a, "--model") for a in fake.argv] == ["sonnet", "sonnet"]
    assert _value(fake.argv[1], "--resume") == "s-1"
    assert [(r["request_try"], r["outcome"]) for r in rows] == [(1, "no_result"), (2, "ok")] and len({r["request_id"] for r in rows}) == 1
    assert done.launch["model"] == "claude-sonnet-5-5" and done.launch["requested_model"] == "sonnet"


def test_the_inherited_effort_variable_is_kept_for_the_resume(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(EFFORT_ENV, "max")
    h = _handoff(tmp_path)
    fake = Fake(h, [], write_on=2)
    _delegate(h, fake, tmp_path)
    assert fake.effort_env == ["max", "max"] and not any("--effort" in a for a in fake.argv)


def test_a_manual_effort_removes_the_variable_from_the_child(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(EFFORT_ENV, "max")
    monkeypatch.setenv(identity.env_name("launch-effort"), "low")
    h = _handoff(tmp_path)
    fake = Fake(h, [], write_on=1)
    _delegate(h, fake, tmp_path)
    assert fake.effort_env == [None] and _value(fake.argv[0], "--effort") == "low"


def test_a_conversation_started_without_effort_does_not_pass_the_variable_to_the_resume(tmp_path, monkeypatch) -> None:
    """会話の最初の値を決めたときに変数が無ければ、親の環境に値があっても最初の起動と再開の子へ渡さない。"""
    picked = model_choice.launch_choice
    monkeypatch.setattr(model_chooser, "launch_choice", lambda *a, **kw: picked(*a, environ={}, **kw))
    monkeypatch.setenv(EFFORT_ENV, "max")
    h = _handoff(tmp_path)
    fake = Fake(h, [], write_on=2)
    _delegate(h, fake, tmp_path)
    assert fake.effort_env == [None, None]


def test_a_refused_launch_stops_with_the_place_to_fix(tmp_path, rows) -> None:
    h = _handoff(tmp_path)
    fake = Fake(h, [_refused()])
    done = _delegate(h, fake, tmp_path)
    assert done.cause == "precondition" and "NDF_LAUNCH" in done.detail and len(fake.argv) == 1
    assert [(r["model_refused"], r["outcome"]) for r in rows] == [(True, "unknown")]  # 拒否された起動を使用量ログで見分ける


def test_a_broken_effort_stops_before_any_launch(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(identity.env_name("launch-effort"), "huge")
    h = _handoff(tmp_path)
    fake = Fake(h, [])
    with pytest.raises(internal.InternalError) as got:
        _delegate(h, fake, tmp_path)
    assert got.value.kind == "precondition" and fake.argv == []


def test_a_broken_retry_cause_names_the_variable_but_not_the_value(tmp_path) -> None:
    h = _handoff(tmp_path, "fix", retry="sk-secret-value")
    fake = Fake(h, [])
    with pytest.raises(internal.InternalError) as got:
        _delegate(h, fake, tmp_path)
    assert identity.env_name("retry-cause") in str(got.value) and "sk-secret-value" not in str(got.value) and fake.argv == []


def test_run_reports_the_launch_values_in_its_metrics(tmp_path, monkeypatch, capsys) -> None:
    prompt = tmp_path / "prompt.md"
    prompt.write_text("作業", encoding="utf-8")
    h = _handoff(tmp_path)
    seen: list[worker.Handoff] = []

    def fake_deliver(handoff, system, root, wd):
        seen.append(handoff)
        launch = {"layer": "worker", "name": "impl", "model": "claude-sonnet-5-5"}
        return worker.Delivery(attempts=1, launch=launch), {"status": "ok", "summary": "済"}

    monkeypatch.setattr(worker, "_deliver", fake_deliver)
    monkeypatch.setenv(identity.env_name("retry-cause"), "test_failed")
    argv = ["run", "--kind", "impl", "--prompt-file", str(prompt), "--result-file", str(h.result_file), "--cwd", str(h.cwd)]
    worker.main([*argv, "--state-dir", str(h.state_dir), "--mode", "light"])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (seen[0].mode, seen[0].retry) == ("light", "test_failed")
    assert out["metrics"]["launch"] == {"layer": "worker", "name": "impl", "model": "claude-sonnet-5-5"}
