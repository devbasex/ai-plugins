"""判定の子（#4000 の u4）。詳細設計書の「判定の子」の「単体テストの観点」の行を縛る。

実時間の経過と実プロセスの起動をテストに書かない（偽の `call`・偽の時計・偽の `resolve`・一時ディレクトリの
設定ファイルで縛り、実の `/etc` と利用者の設定を読まない）。設定はプラグインの `contracts/limits/hook.stop-wait.judge.json` を読む。
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from ndf import contracts
from ndf.adapters import claude
from ndf.domains.hooks import judge_child as rj
from ndf.domains.relay import account_effective


@pytest.fixture
def judge_settings(monkeypatch):
    """設定の値を替えるテストの上書き。書いていないキーはプラグインの `contracts/limits/hook.stop-wait.judge.json` から読む。"""
    overrides: dict = {}
    real = rj.setting
    monkeypatch.setattr(rj, "setting", lambda key: overrides[key] if key in overrides else real(key))
    return overrides


class FakeCall:
    """偽の 1 回の起動。打たれた引数と前置きの選び方を覚え、台本の回答を順に返す。"""

    def __init__(self, *replies: claude.ClaudeReply) -> None:
        self.replies = list(replies)
        self.argv: list[list[str]] = []
        self.prompts: list[str] = []
        self.options: list[claude.LaunchOptions] = []
        self.timeouts: list[float] = []
        self.cwd_entries: list[list[str] | None] = []

    def __call__(self, argv, prompt, timeout, cwd=None, options=claude.DEFAULT_LAUNCH):
        self.cwd_entries.append(None if cwd is None else sorted(os.listdir(cwd)))
        self.argv.append(list(argv))
        self.prompts.append(prompt)
        self.options.append(options)
        self.timeouts.append(timeout)
        return self.replies[len(self.argv) - 1] if len(self.replies) > 1 else self.replies[0]


def answered(text: str) -> claude.ClaudeReply:
    """本文だけを返した 1 回の回答。"""
    return claude.ClaudeReply(True, None, text, 0.0)


def _resolved(**kwargs) -> account_effective.Resolved:
    """空の実効値（渡した欄だけ埋める）。"""
    base = {"env": {}, "origin": {}, "helper": None, "helper_origin": None, "unresolved": [], "stamps": {}}
    return account_effective.Resolved(**{**base, **kwargs})


class FakeResolve:
    """偽の実効値の解き手。渡った引数を覚える。"""

    def __init__(self, resolved: account_effective.Resolved) -> None:
        self.resolved = resolved
        self.keys = None
        self.calls = 0

    def __call__(self, env, config_dir, cwd, argv, user_settings=None, extra=account_effective.Extra()):
        # 署名は実物の `account_effective.effective_env` と同じ（キーは `extra.keys` で渡る）
        del env, config_dir, cwd, argv, user_settings
        self.calls += 1
        self.keys = list(extra.keys)
        return self.resolved


# ---------------------------------------------------------------- classify（決定 1・4・8）


@pytest.mark.parametrize("word", ["wait", "report"])
def test_classify_reads_the_one_word_answer(word):
    call = FakeCall(answered(word))
    assert rj.classify("本文", 5.0, None, call) == {"kind": word, "calls": 1}
    assert len(call.argv) == 1  # 同じ Stop で 2 回打たない（決定 4）


def test_classify_launches_the_parent_executable_without_waiting_for_a_slot():
    call = FakeCall(answered("wait"))
    rj.classify("本文", 5.0, "/opt/claude/versions/2.1.330", call)
    assert call.argv[0][0] == "/opt/claude/versions/2.1.330"
    assert call.options[0] == claude.LaunchOptions(slot_wait=0, new_group=False, cli_floor=False, ensure_training=False)


def test_classify_without_a_parent_uses_the_claude_on_the_path():
    call = FakeCall(answered("report"))
    rj.classify("本文", 5.0, None, call)
    assert call.argv[0][0] == claude.CLAUDE
    assert call.options[0] == claude.LaunchOptions(ensure_training=False, switch_account=False)


def test_classify_passes_the_minimal_arguments_and_the_model_of_the_setting(judge_settings):
    call = FakeCall(answered("report"))
    rj.classify("本文", 5.0, None, call)
    argv = call.argv[0]
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert "--strict-mcp-config" in argv
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--model") + 1] == "haiku"
    judge_settings["model"] = "sonnet"
    rj.classify("本文", 5.0, None, call)
    assert call.argv[1][call.argv[1].index("--model") + 1] == "sonnet"


def test_classify_launches_in_an_empty_directory_so_no_project_instructions_are_read():
    # プロジェクトの中で起動すると claude が CLAUDE.md を読み、回答が指示に引きずられる
    call = FakeCall(answered("report"))
    rj.classify("本文", 5.0, None, call)
    assert call.cwd_entries == [[]]


@pytest.mark.parametrize("mark", ["CLAUDE.md", ".git"])
def test_the_scratch_parent_skips_a_temporary_area_inside_a_project(tmp_path, mark):
    # 一時領域（`TMPDIR`）をリポジトリの中に置いた環境でも、祖先の CLAUDE.md を読む場所で起動しない
    repo, outside = tmp_path / "repo", tmp_path / "outside"
    (repo / "tmp").mkdir(parents=True)
    outside.mkdir()
    (repo / mark).touch()
    assert rj.scratch_parent([str(repo / "tmp"), str(outside)]) == os.path.realpath(outside)
    assert rj.scratch_parent([str(repo / "tmp")]) is None


def test_classify_fails_without_launching_when_no_scratch_parent_is_outside_a_project(monkeypatch):
    monkeypatch.setattr(rj, "scratch_parent", lambda: None)
    call = FakeCall(answered("report"))
    got = rj.classify("本文", 5.0, None, call)
    assert got["failure"] == "launch" and got["calls"] == 0 and call.argv == []


def test_classify_wraps_the_reply_in_the_tags():
    call = FakeCall(answered("report"))
    rj.classify("どちらにしますか。", 5.0, None, call)
    assert f"{rj.OPEN_TAG}\nどちらにしますか。\n{rj.CLOSE_TAG}" in call.prompts[0]


def test_classify_does_not_launch_when_less_than_the_least_seconds_is_left():
    call = FakeCall(answered("wait"))
    ticks = iter([100.0, 104.6])  # 経過 4.6 秒で、上限 5 秒の残りが 0.5 秒を切る
    got = rj.classify("本文", 5.0, None, call, lambda: next(ticks))
    assert got == {"failure": "timeout", "calls": 0, "error": None}
    assert call.argv == []


@pytest.mark.parametrize("failure", [claude.Failure.LAUNCH, claude.Failure.TIMEOUT, claude.Failure.NO_SLOT, claude.Failure.USAGE_LIMIT])
def test_classify_passes_the_failure_through(failure):
    call = FakeCall(claude.ClaudeReply.failed("", "理由", failure=failure))
    assert rj.classify("本文", 5.0, None, call)["failure"] == str(failure)


@pytest.mark.parametrize(
    "raw, failure",
    [
        ("Not logged in · Please run /login", "auth"),
        ("Invalid API key · Fix external API key", "auth"),
        ("claude が誤りで終えた", "exit"),
    ],
)
def test_classify_reads_the_authentication_failure_from_the_markers(raw, failure):
    call = FakeCall(claude.ClaudeReply.failed(raw, "理由"))
    assert rj.classify("本文", 5.0, None, call)["failure"] == failure


@pytest.mark.parametrize("raw", ["Wait.", "wait\n理由は人の判断が必要だからである", "", "WAIT"])
def test_classify_refuses_an_answer_that_is_not_the_one_word(raw):
    call = FakeCall(answered(raw))
    assert rj.classify("本文", 5.0, None, call)["failure"] == "shape"


def test_classify_keeps_the_reason_of_a_refusal_for_the_caller():
    call = FakeCall(claude.ClaudeReply.failed("", "学習の設定の記録が期限切れ", failure=claude.Failure.REFUSED))
    got = rj.classify("本文", 5.0, None, call)
    assert got == {"failure": "refused", "calls": 1, "error": "学習の設定の記録が期限切れ"}


# ---------------------------------------------------------------- endpoint_refusal（決定 11）


@pytest.mark.parametrize(
    "argv",
    [
        ("claude", "--settings", "x.json"),
        ("claude", "--settings=x.json"),
        ("claude", "--setting-sources=user"),
        ("claude", "--setting-sources", "user"),
    ],
)
def test_endpoint_refusal_sees_the_connection_flags_of_the_parent(argv):
    resolve = FakeResolve(_resolved())
    got = rj.endpoint_refusal({}, argv, Path("/w"), resolve)
    assert got in ("--settings", "--setting-sources")
    assert resolve.calls == 0


def test_endpoint_refusal_passes_the_setting_keys_and_allows_a_clean_environment():
    resolve = FakeResolve(_resolved())
    assert rj.endpoint_refusal({}, ("claude",), Path("/w"), resolve) is None
    assert resolve.keys == rj.setting("endpoint")["keys"]


def test_endpoint_refusal_allows_a_connection_variable_that_comes_from_the_child_environment():
    resolve = FakeResolve(_resolved(origin={"ANTHROPIC_BASE_URL": account_effective.CHILD_ENV}))
    assert rj.endpoint_refusal({}, ("claude",), Path("/w"), resolve) is None


def test_endpoint_refusal_allows_an_unrelated_variable_of_a_settings_layer():
    resolve = FakeResolve(_resolved(origin={"FOO": "利用者の設定"}))
    assert rj.endpoint_refusal({}, ("claude",), Path("/w"), resolve) is None


@pytest.mark.parametrize(
    "resolved, item",
    [
        (_resolved(unresolved=["管理の設定（managed-settings.json）"]), "管理の設定（managed-settings.json）"),
        (_resolved(helper="echo key"), "apiKeyHelper"),
        (_resolved(key_origin={"awsCredentialExport": "利用者の設定"}), "awsCredentialExport"),
        (_resolved(origin={"ANTHROPIC_BASE_URL": "利用者の設定"}), "ANTHROPIC_BASE_URL"),
        (_resolved(origin={"HTTPS_PROXY": "利用者の設定"}), "HTTPS_PROXY"),
        (_resolved(origin={"https_proxy": "利用者の設定"}), "https_proxy"),
        (_resolved(origin={"NO_PROXY": "利用者の設定"}), "NO_PROXY"),
    ],
)
def test_endpoint_refusal_names_the_item_without_its_value(resolved, item):
    assert rj.endpoint_refusal({}, ("claude",), Path("/w"), FakeResolve(resolved)) == item


def test_fake_resolve_has_the_signature_of_the_real_one():
    import inspect

    assert (
        inspect.signature(FakeResolve.__call__).parameters.keys() - {"self"}
        == inspect.signature(account_effective.effective_env).parameters.keys()
    )


@pytest.mark.parametrize("name", ["ANTHROPIC_CONFIG_DIR", "CLAUDE_CONFIG_DIR"])
def test_endpoint_refusal_refuses_a_relative_config_directory(name):
    resolve = FakeResolve(_resolved())
    assert rj.endpoint_refusal({name: "anth"}, ("claude",), Path("/w"), resolve) == name
    assert resolve.calls == 0


def test_endpoint_refusal_allows_an_absolute_anthropic_config_directory(tmp_path):
    resolve = FakeResolve(_resolved())
    assert rj.endpoint_refusal({"ANTHROPIC_CONFIG_DIR": str(tmp_path)}, ("claude",), Path("/w"), resolve) is None


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """実物の `effective_env` が読む管理の設定と HOME を一時ディレクトリへ替える（手元と CI の /etc・~ を読まない）。"""
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    etc = tmp_path / "etc" / "claude-code"
    etc.mkdir(parents=True)
    monkeypatch.setattr(account_effective, "MANAGED_FILES", (etc / "managed-settings.json",))
    monkeypatch.setattr(account_effective, "MANAGED_DIR", etc / "managed-settings.d")
    project = tmp_path / "project"
    project.mkdir()
    return SimpleNamespace(home=home, project=project)


def test_endpoint_refusal_with_the_real_resolver_allows_a_plain_session(isolated):
    env = {"HOME": str(isolated.home), "ANTHROPIC_BASE_URL": "https://example.invalid"}
    assert rj.endpoint_refusal(env, ("claude",), isolated.project) is None


def test_endpoint_refusal_with_the_real_resolver_names_a_key_of_the_user_settings(isolated):
    settings = isolated.home / ".claude" / "settings.json"
    settings.write_text(json.dumps({"awsCredentialExport": "echo x"}), encoding="utf-8")
    assert rj.endpoint_refusal({"HOME": str(isolated.home)}, ("claude",), isolated.project) == "awsCredentialExport"


@pytest.mark.parametrize(
    "name",
    [
        "CLAUDE_CODE_OAUTH_TOKEN",
        "CLAUDE_CODE_OAUTH_SCOPES",
        # 接続の認証の省略（クラウドの接続で親だけが設定ファイルから読むと、子は親と違う認証で送る）
        "CLAUDE_CODE_SKIP_BEDROCK_AUTH",
        "CLAUDE_CODE_SKIP_VERTEX_AUTH",
        "CLAUDE_CODE_SKIP_FOUNDRY_AUTH",
    ],
)
def test_endpoint_refusal_with_the_real_resolver_names_an_oauth_variable_of_the_user_settings(isolated, name):
    settings = isolated.home / ".claude" / "settings.json"
    settings.write_text(json.dumps({"env": {name: "x"}}), encoding="utf-8")
    assert rj.endpoint_refusal({"HOME": str(isolated.home)}, ("claude",), isolated.project) == name


@pytest.mark.parametrize("name", ["CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_OAUTH_SCOPES"])
def test_endpoint_refusal_with_the_real_resolver_names_an_oauth_variable_of_the_managed_settings(isolated, name):
    account_effective.MANAGED_FILES[0].write_text(json.dumps({"env": {name: "x"}}), encoding="utf-8")
    assert rj.endpoint_refusal({"HOME": str(isolated.home)}, ("claude",), isolated.project) == name


# ---------------------------------------------------------------- main（子のエントリポイント）


def _stdin(monkeypatch, payload: dict) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))


# 親の実行ファイルの実パスと、親が読み込んだ実体の同一性（実のファイルを読まない）
PARENT_EXE = "/home/u/.local/share/claude/versions/2.1.330"
PARENT_ID = [2049, 777]


class FakeStat:
    """偽の `os.stat`。渡ったパスを覚え、決めた `[st_dev, st_ino]` を返す（`OSError` を投げることもできる）。"""

    def __init__(self, ident=PARENT_ID, error: Exception | None = None) -> None:
        self.ident = ident
        self.error = error
        self.paths: list[str] = []

    def __call__(self, path):
        self.paths.append(str(path))
        if self.error is not None:
            raise self.error
        return SimpleNamespace(st_dev=self.ident[0], st_ino=self.ident[1])


def _payload(**over) -> dict:
    base = {
        "text": "本文",
        "seconds": 5,
        "parent_argv": ["claude", "-p"],
        "project_dir": "/w/p",
        "parent_exe": PARENT_EXE,
        "parent_exe_id": list(PARENT_ID),
    }
    return {**base, **over}


@pytest.fixture
def no_refusal(monkeypatch):
    """実効の設定の確かめを通す（実の設定ファイルを読まない）。"""
    monkeypatch.setattr(rj, "endpoint_refusal", lambda *a, **k: None)


def test_main_launches_the_parent_executable_when_its_identity_matches(monkeypatch, capsys, no_refusal):
    call = FakeCall(answered("wait"))
    stat = FakeStat()
    _stdin(monkeypatch, _payload())
    assert rj.main(stat=stat, call=call) == 0
    assert json.loads(capsys.readouterr().out) == {"kind": "wait", "calls": 1}
    assert stat.paths == [PARENT_EXE]
    assert call.argv[0][0] == PARENT_EXE and claude.CLAUDE not in call.argv[0][:1]
    assert call.options[0] == claude.LaunchOptions(slot_wait=0, new_group=False, cli_floor=False, ensure_training=False)


@pytest.mark.parametrize("stat", [FakeStat(ident=[2049, 778]), FakeStat(error=FileNotFoundError(PARENT_EXE))])
def test_main_does_not_launch_when_the_parent_executable_was_replaced(monkeypatch, capsys, no_refusal, stat):
    call = FakeCall(answered("wait"))
    _stdin(monkeypatch, _payload())
    assert rj.main(stat=stat, call=call) == 0
    assert json.loads(capsys.readouterr().out) == {"failure": "endpoint", "calls": 0}
    assert call.argv == []


def test_main_does_not_launch_when_the_endpoint_cannot_be_confirmed(monkeypatch, capsys):
    call = FakeCall(answered("wait"))
    _stdin(monkeypatch, _payload())
    monkeypatch.setattr(rj, "endpoint_refusal", lambda *a, **k: "--settings")
    assert rj.main(stat=FakeStat(), call=call) == 0
    assert json.loads(capsys.readouterr().out) == {"failure": "endpoint", "calls": 0}
    assert call.argv == []


def test_main_does_not_launch_when_the_endpoint_check_itself_breaks(monkeypatch, capsys):
    call = FakeCall(answered("wait"))
    _stdin(monkeypatch, _payload())
    monkeypatch.setattr(rj, "endpoint_refusal", lambda *a, **k: 1 / 0)
    assert rj.main(stat=FakeStat(), call=call) == 0
    assert json.loads(capsys.readouterr().out) == {"failure": "endpoint", "calls": 0}
    assert call.argv == []


@pytest.mark.parametrize(
    "over, missing",
    [
        ({}, "parent_exe"),
        ({}, "parent_exe_id"),
        ({"parent_exe": "claude"}, None),
        ({"parent_exe": 1}, None),
        ({"parent_exe_id": [1]}, None),
        ({"parent_exe_id": ["a", "b"]}, None),
        ({"parent_exe_id": [True, 2]}, None),
        ({"text": 1}, None),
    ],
)
def test_main_writes_shape_for_a_broken_input(monkeypatch, capsys, no_refusal, over, missing):
    call = FakeCall(answered("wait"))
    stat = FakeStat()
    payload = _payload(**over)
    if missing is not None:
        del payload[missing]
    _stdin(monkeypatch, payload)
    assert rj.main(stat=stat, call=call) == 0
    assert json.loads(capsys.readouterr().out) == {"failure": "shape", "calls": 0}
    assert call.argv == [] and stat.paths == []


def test_main_writes_shape_when_the_input_is_not_json(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))
    assert rj.main() == 0
    assert json.loads(capsys.readouterr().out) == {"failure": "shape", "calls": 0}


# ---------------------------------------------------------------- run_cases（決定 9）


def _cases_file(tmp_path: Path, rows: list[dict]) -> Path:
    path = tmp_path / "cases.json"
    path.write_text(json.dumps({"version": 1, "cases": rows}, ensure_ascii=False), encoding="utf-8")
    return path


ROWS = [
    {"id": "a", "text": "どちらにしますか。", "expect": "wait"},
    {"id": "b", "text": "終わりました。", "expect": "report"},
    {"id": "c", "text": "引用です。", "expect": "report"},
]


class ScriptedCall:
    """例の本文ごとに返す語を決めた偽の起動。"""

    def __init__(self, words: dict[str, list[str]]) -> None:
        self.words = {k: list(v) for k, v in words.items()}
        self.argv: list[list[str]] = []
        self.options: list[claude.LaunchOptions] = []

    def __call__(self, argv, prompt, timeout, cwd=None, options=claude.DEFAULT_LAUNCH):
        del cwd, timeout
        self.argv.append(list(argv))
        self.options.append(options)
        row = next(r for r in ROWS if r["text"] in prompt)
        queue = self.words[row["id"]]
        return answered(queue.pop(0) if len(queue) > 1 else queue[0])


def test_run_cases_counts_cases_times_rounds(tmp_path):
    call = ScriptedCall({"a": ["wait"], "b": ["report"], "c": ["report"]})
    got = rj.run_cases(_cases_file(tmp_path, ROWS), 3, call)
    assert got["items"] == []
    assert got["metrics"]["cases"] == 3 and got["metrics"]["calls"] == 9 and got["metrics"]["missed"] == 0
    assert call.argv[0][0] == claude.CLAUDE
    assert call.options[0] == claude.LaunchOptions(ensure_training=False, switch_account=False)


def test_run_cases_one_round(tmp_path):
    call = ScriptedCall({"a": ["wait"], "b": ["report"], "c": ["report"]})
    got = rj.run_cases(_cases_file(tmp_path, ROWS), 1, call)
    assert got["metrics"]["calls"] == 3 and got["items"] == []


def test_run_cases_lists_a_case_that_misses_in_one_round(tmp_path):
    call = ScriptedCall({"a": ["wait", "report", "wait"], "b": ["report"], "c": ["report"]})
    got = rj.run_cases(_cases_file(tmp_path, ROWS), 3, call)
    assert got["items"] == [{"id": "a", "expect": "wait", "got": ["report"]}]
    assert got["metrics"]["missed"] == 1


def test_run_cases_stops_at_a_refusal_and_keeps_the_reason(tmp_path):
    reply = claude.ClaudeReply.failed("", "学習の設定の記録が期限切れ", failure=claude.Failure.REFUSED)
    seen: list[str] = []

    def call(argv, prompt, timeout, cwd=None, options=claude.DEFAULT_LAUNCH):
        del argv, timeout, cwd, options
        row = next(r for r in ROWS if r["text"] in prompt)
        seen.append(row["id"])
        return reply if row["id"] == "b" else answered(row["expect"])

    with pytest.raises(rj.JudgeRefused) as got:
        rj.run_cases(_cases_file(tmp_path, ROWS), 3, call)
    assert got.value.reason == "学習の設定の記録が期限切れ"
    assert "c" not in seen


def test_run_cases_hides_the_session_variables_from_the_launch_and_puts_them_back(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s-1")
    seen: list[tuple] = []

    def call(argv, prompt, timeout, cwd=None, options=claude.DEFAULT_LAUNCH):
        del argv, prompt, timeout, cwd, options
        seen.append((os.environ.get("CLAUDECODE"), os.environ.get("CLAUDE_CODE_SESSION_ID")))
        return answered("wait")

    rj.run_cases(_cases_file(tmp_path, ROWS[:1]), 1, call)
    assert seen == [(None, None)]  # 入れ子の起動として断られない
    assert os.environ["CLAUDECODE"] == "1" and os.environ["CLAUDE_CODE_SESSION_ID"] == "s-1"


@pytest.mark.parametrize("before", [None, "4000"])
def test_run_cases_turns_thinking_off_like_the_stop_and_puts_the_value_back(tmp_path, monkeypatch, before):
    """確かめは Stop の判定と同じ形（思考を切る）で打つ。打った後は呼び手の値へ戻す。"""
    if before is None:
        monkeypatch.delenv("MAX_THINKING_TOKENS", raising=False)
    else:
        monkeypatch.setenv("MAX_THINKING_TOKENS", before)
    seen: list = []

    def call(argv, prompt, timeout, cwd=None, options=claude.DEFAULT_LAUNCH):
        del argv, prompt, timeout, cwd, options
        seen.append(os.environ.get("MAX_THINKING_TOKENS"))
        return answered("wait")

    rj.run_cases(_cases_file(tmp_path, ROWS[:1]), 1, call)
    assert seen == ["0"]
    assert os.environ.get("MAX_THINKING_TOKENS") == before


@pytest.mark.parametrize("rounds", [0, -1, True])
def test_run_cases_refuses_rounds_that_are_not_a_positive_integer(tmp_path, rounds):
    call = FakeCall(answered("wait"))
    with pytest.raises(ValueError):
        rj.run_cases(_cases_file(tmp_path, ROWS), rounds, call)
    assert call.argv == []


@pytest.mark.parametrize("text", ["{broken", json.dumps({"cases": []}), json.dumps({"cases": [{"id": "a"}]})])
def test_run_cases_refuses_a_set_it_cannot_read(tmp_path, text):
    path = tmp_path / "cases.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        rj.run_cases(path, 1, FakeCall(answered("wait")))


def test_run_cases_refuses_a_missing_set(tmp_path):
    with pytest.raises(ValueError):
        rj.run_cases(tmp_path / "none.json", 1, FakeCall(answered("wait")))


# ---------------------------------------------------------------- 判定の例の組（受け入れ条件 2）


def test_the_shipped_cases_cover_the_acceptance_condition():
    rows = json.loads(rj.cases_path().read_text(encoding="utf-8"))["cases"]
    assert len(rows) >= 9
    assert sum(1 for r in rows if r["expect"] == "wait") >= 5
    assert sum(1 for r in rows if r["expect"] == "report") >= 3
    assert len({r["id"] for r in rows}) == len(rows)
    assert all(isinstance(r["text"], str) and r["text"] for r in rows)


# ---------------------------------------------------------------- 設定の読み


def test_a_setting_is_read_without_validating_every_policy(monkeypatch):
    def refuse(*_):
        raise AssertionError("Stop の判定で全方針のスキーマを検証した")

    monkeypatch.setattr(rj.contracts, "schema_errors", refuse)
    assert rj.setting("model") == "haiku"
    with pytest.raises(rj.JudgeSettingError, match="no-such が無い"):
        rj.setting("no-such")


@pytest.mark.parametrize(
    "change",
    [
        {"env_names": "ANTHROPIC_"},
        {"keys": "apiKeyHelper"},
        {"flags": None},
        {"env_names": []},
        {"keys": []},
        {"flags": ["--settings"]},
        {"script_hosts": []},
        {"cli_exe": ["*"]},
        {"cli_exe": ["*/claude/versions/*", "*/node"]},
        {"cli_exe": ["*[/claude/versions/]*"]},
    ],
)
def test_a_wrong_shape_of_the_endpoint_setting_refuses_the_judge(monkeypatch, change):
    broken = {**rj.setting("endpoint"), **change}
    monkeypatch.setattr(rj.tables, "policy_value", lambda name, key: broken)
    with pytest.raises(rj.JudgeSettingError, match="形が違う"):
        rj.setting("endpoint")
    got = {"parent_argv": ["claude"], "project_dir": "/", "parent_exe": "/x", "parent_exe_id": [1, 2]}
    assert rj._endpoint_broken(got, lambda _: pytest.fail("起動の直前まで進んだ")) == "JudgeSettingError"


def test_the_endpoint_setting_is_checked_without_checking_the_schema_itself(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("判定の子でスキーマ自体を確かめた")

    contracts.use_dir(None)  # 検証器のキャッシュを捨てる
    monkeypatch.setattr(contracts.Draft202012Validator, "check_schema", refuse)
    assert "--settings" in rj.setting("endpoint")["flags"]
