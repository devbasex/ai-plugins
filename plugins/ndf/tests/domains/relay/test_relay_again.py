"""打ち直しの環境変数 `NDF_RELAY_AGAIN` の値と、`ndf relay run` の引数の作り直し・既定の名前（#5250 の受け入れ条件 3・4・9・10・11）。

設計書の「テスト設計」の、既定の名前の行と打ち直しの環境変数の行を縛る。子は起動せず、ラッパーと exec を偽物に替えて、
`cli._run` が作った設定（`wrapper.Settings`）と最初の入力・直接起動の引数を見る。値はすべて偽の値。
"""

from __future__ import annotations

import io
import json
import os
import sys

import pytest
from ndf import identity
from ndf.contracts import causes
from ndf.adapters.claude import CLAUDE
from ndf.domains.relay import again, claude_args, cli, registry, session_env, signals, switch_decide, wrapper, wrapper_again

U1 = "0b5c1e2a-3d4f-4a5b-8c6d-7e8f90a1b2c3"
U2 = "11111111-2222-4333-8444-555555555555"
SETTINGS_PATH = "/home/fake/secret-settings.json"
CARRIED = ["--settings", SETTINGS_PATH, "--disallowedTools", "Bash(rm:*)"]
SECRET_PROMPT = "SECRET-PROMPT-fake-token-123"
NAME = again.NAME

# 起動したときのコマンド（`ndf relay run` の後の引数）。権限の設定・claude の会話の表示名・最初の入力を持つ
RUN_WITH_PROMPT = ["run", "--name", "relay-a", "--prompt", SECRET_PROMPT, "--", *CARRIED, "--name", "display-a"]
RUN_WITHOUT_DASHES = ["run", "--name", "relay-a", SECRET_PROMPT, "--name", "display-a", *CARRIED]
CLAUDE_RESUME = ["run", "--", "--resume", "/home/fake/.claude/projects/x/old.jsonl", *CARRIED, "-n", "display-a", SECRET_PROMPT]
CLAUDE_SESSION = ["run", "--", "--session-id", U2, *CARRIED, "-n", "display-a", SECRET_PROMPT]

FORMS = [
    ("start", None, None),
    ("new", None, None),
    ("first", None, None),
    ("first:", U1, None),
    ("resume", U1, None),
    ("first", None, "work-a"),
    ("first:", U1, "work-a"),
    ("resume", U1, "work-a"),
]


@pytest.mark.parametrize(("kind", "session", "handover"), FORMS)
def test_every_form_reads_back_what_format_wrote(kind, session, handover):
    value = again.format(kind, session, handover)
    assert again.parse(value) == again.Again(kind, session, handover)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "later",
        "resume",
        "resume:",
        "first:" + U1.upper(),
        "resume:not-a-uuid",
        "start+handover:work-a",
        "new+handover:work-a",
        f"resume:{U1}+handover",
        f"resume:{U1}+handover:",
        f"resume:{U1}+handover:a b",
        f"resume:{U1}+handover:work-a\n",
        f"resume:{U1}\n",
    ],
)
def test_values_outside_the_forms_are_refused(value):
    with pytest.raises(again.AgainError):
        again.parse(value)


@pytest.mark.parametrize(
    ("kind", "session", "handover"),
    [
        ("resume", None, None),
        ("first:", None, None),
        ("new", U1, None),
        ("start", None, "work-a"),
        ("new", None, "work-a"),
        ("first", None, "a b"),
    ],
)
def test_format_refuses_pairs_that_do_not_fit(kind, session, handover):
    with pytest.raises(again.AgainError):
        again.format(kind, session, handover)


class Exec(Exception):
    """`os.execvp` の代わり（戻らない exec を例外で抜ける）。"""


def _launch(monkeypatch, argv, env=None, got=None):
    """偽のラッパーと偽の exec で `ndf relay run` を打つ。(終了コード, 設定, 最初の入力, 直接起動の引数) を返す。

    `got` を渡すと、記録（ラッパーが最初の子を起動する時点までに標準エラーへ出た文 `said` など）をそこへ書く。
    """
    got = {} if got is None else got
    real_parse = claude_args.parse
    monkeypatch.setattr(claude_args, "parse", lambda args, environ, tty: real_parse(args, environ, True))

    class FakeWrapper:
        def __init__(self, s, **kw):
            got["settings"] = s
            got["environ"] = dict(os.environ)

        def run(self, prompt):
            got["prompt"] = prompt
            got["said"] = getattr(sys.stderr, "getvalue", lambda: None)()
            return wrapper.Ended("", "")

    def execvp(file, args):
        got["exec"] = list(args)
        raise Exec

    monkeypatch.setattr(wrapper, "Wrapper", FakeWrapper)
    monkeypatch.setattr(cli.cli_floor, "require", lambda *a, **k: None)
    monkeypatch.setattr(cli.os, "execvp", execvp)
    for key, value in (env or {}).items():
        monkeypatch.setenv(key, value)
    try:
        code = cli.main(argv)
    except Exec:
        code = None
    return code, got.get("settings"), got.get("prompt"), got.get("exec"), got.get("environ")


def _said_before_launch(monkeypatch, argv, env):
    """標準エラーを差し替えて `_launch` を打ち、ラッパーが最初の子を起動する時点までに出た文を返す。"""
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    got: dict = {}
    code, _, _, _, _ = _launch(monkeypatch, argv, env, got)
    assert code == 0
    return got["said"]


def _wrappers() -> list[str]:
    base = registry.wrappers_dir(identity.load().state_dir)
    return sorted(p.name for p in base.iterdir()) if base.exists() else []


@pytest.mark.parametrize("argv", [RUN_WITH_PROMPT, RUN_WITHOUT_DASHES], ids=["prompt-option", "no-dashes"])
def test_start_keeps_the_original_command_but_not_the_wrapper_name(monkeypatch, argv):
    # 受け入れ条件 3・11: start は元の引数（権限の設定と最初の入力）のまま起動し、ラッパーの名前だけを使わない
    code, s, prompt, _, _ = _launch(monkeypatch, argv, {NAME: again.format("start"), "NDF_RELAY_NAME": "relay-b"})
    assert code == 0 and prompt == SECRET_PROMPT
    assert s.args == tuple(CARRIED) and s.first_args == ("--name", "display-a") and s.first_session is None
    assert s.name.startswith(f"w{os.getpid()}") and "relay-a" not in _wrappers() and "relay-b" not in _wrappers()
    assert s.again == "start" and s.handover is None


@pytest.mark.parametrize("argv", [RUN_WITH_PROMPT, RUN_WITHOUT_DASHES, CLAUDE_RESUME], ids=["prompt-option", "no-dashes", "claude"])
def test_new_keeps_only_the_permission_settings(monkeypatch, argv):
    # 受け入れ条件 4: 最初の入力・会話の指定・表示名を外し、権限の設定を元の順のまま残して新しい会話で始める
    code, s, prompt, _, _ = _launch(monkeypatch, argv, {NAME: again.format("new")})
    assert code == 0 and prompt == ""
    assert (s.args, s.first_args, s.first_session, s.first_resume) == (tuple(CARRIED), (), None, False)
    assert s.again == "new"


@pytest.mark.parametrize("argv", [RUN_WITH_PROMPT, RUN_WITHOUT_DASHES], ids=["prompt-option", "no-dashes"])
def test_first_with_an_id_resumes_it_and_keeps_the_display_name(monkeypatch, argv):
    # 受け入れ条件 9: first:<ID> は払い出した最初の会話を --resume で開き、最初の入力だけを外す
    code, s, prompt, _, _ = _launch(monkeypatch, argv, {NAME: again.format("first:", U1)})
    assert code == 0 and prompt == wrapper_again.CONTINUE_PROMPT
    assert (s.args, s.first_args, s.first_session, s.first_resume) == (tuple(CARRIED), ("--name", "display-a"), U1, True)
    assert s.name.startswith("w")


@pytest.mark.parametrize(("argv", "user"), [(CLAUDE_RESUME, CLAUDE_RESUME[3]), (CLAUDE_SESSION, U2)], ids=["resume", "session-id"])
def test_first_uses_the_users_own_conversation(monkeypatch, argv, user):
    # 受け入れ条件 9: first は利用者の --resume か --session-id の値の会話を --resume で開く（--session-id は --resume に替える）
    code, s, prompt, _, _ = _launch(monkeypatch, argv, {NAME: again.format("first")})
    assert code == 0 and prompt == wrapper_again.CONTINUE_PROMPT
    assert (s.args, s.first_args, s.first_session, s.first_resume) == (tuple(CARRIED), ("-n", "display-a"), user, True)


@pytest.mark.parametrize("argv", [RUN_WITH_PROMPT, RUN_WITHOUT_DASHES, CLAUDE_RESUME], ids=["prompt-option", "no-dashes", "claude"])
def test_resume_opens_the_id_and_drops_the_first_only_arguments(monkeypatch, argv):
    # 受け入れ条件 9: resume:<ID> は最初の入力・会話の指定・表示名を外す。display-a はラッパーの名前にならない
    code, s, prompt, _, environ = _launch(monkeypatch, argv, {NAME: again.format("resume", U1)})
    assert code == 0 and prompt == wrapper_again.CONTINUE_PROMPT
    assert (s.args, s.first_args, s.first_session, s.first_resume) == (tuple(CARRIED), (), U1, True)
    assert s.name not in ("relay-a", "display-a")
    # 受け入れ条件 11: 読んだ値は自分の環境から消し、子の環境へも渡さない
    assert NAME not in environ and NAME not in s.environ and NAME not in os.environ
    assert NAME not in session_env.child_env({**s.environ, NAME: "resume"}, s.state_dir)


@pytest.mark.parametrize("kind", ["first", "first:", "resume"])
def test_handover_opens_the_same_conversation_and_keeps_the_account_name(monkeypatch, kind):
    # 受け入れ条件 10: +handover:<名前> は前の値と同じ引数で開き、固定の文を引数にも最初の入力にも入れない
    argv = CLAUDE_RESUME if kind == "first" else RUN_WITH_PROMPT
    session = None if kind == "first" else U1
    code, plain, _, _, _ = _launch(monkeypatch, argv, {NAME: again.format(kind, session)})
    code, s, prompt, _, _ = _launch(monkeypatch, argv, {NAME: again.format(kind, session, "work-a")})
    assert code == 0 and prompt == "" and s.handover == "work-a"
    assert (s.args, s.first_args, s.first_session) == (plain.args, plain.first_args, plain.first_session)
    assert switch_decide.HANDOVER_PROMPT not in (*s.args, *s.first_args)


@pytest.mark.parametrize(
    ("argv", "value"),
    [
        (RUN_WITH_PROMPT, "resume:" + U1.upper()),
        (RUN_WITH_PROMPT, "new+handover:work-a"),
        (RUN_WITH_PROMPT, again.format("first")),  # 元のコマンドに会話の指定が無い
        (["run", "--", "-p", "do it", *CARRIED], again.format("resume", U1)),  # 元のコマンドが非対話の起動
        (["run", "--", "doctor"], again.format("new")),  # サブコマンド
    ],
    ids=["upper-uuid", "handover-on-new", "first-without-session", "non-interactive", "subcommand"],
)
def test_a_value_that_does_not_fit_stops_before_naming_or_launching(monkeypatch, capsys, last_result, argv, value):
    # 受け入れ条件 11: 状態ディレクトリを作らず、子も起動せず、値を写さずに invalid で止まる
    capsys.readouterr()
    code, s, _, ran, _ = _launch(monkeypatch, argv, {NAME: value})
    got = last_result(capsys.readouterr().out)
    assert code == causes.exit_code("invalid") and got["cause"]["kind"] == "invalid" and s is None and ran is None
    assert _wrappers() == [] and value not in json.dumps(got, ensure_ascii=False)


@pytest.mark.parametrize("handover", [None, "work-a"])
def test_direct_launch_gets_the_rebuilt_arguments_without_any_prompt(monkeypatch, handover):
    # 決定 3: NDF_RELAY=0 を足すと作り直した引数で claude を直接起動し、状態ディレクトリを作らない。固定の文も最初の入力も送らない
    code, s, _, ran, _ = _launch(monkeypatch, RUN_WITH_PROMPT, {NAME: again.format("resume", U1, handover), "NDF_RELAY": "0"})
    assert s is None and ran == [CLAUDE, "--resume", U1, *CARRIED] and _wrappers() == []


@pytest.mark.parametrize("argv", [RUN_WITH_PROMPT, CLAUDE_RESUME], ids=["prompt-option", "claude"])
def test_new_shows_the_paste_check_before_the_first_launch(monkeypatch, argv):
    # #5282 の受け入れ条件 9: 止まったラッパーのバージョンによらず、new で起動したラッパーが最初の子の前に貼る前の確かめを出す
    said = _said_before_launch(monkeypatch, argv, {NAME: again.format("new")})
    assert wrapper_again.NEW_PASTE_LINE in said and wrapper_again.MAJOR_AGAIN_PASTE in said


@pytest.mark.parametrize(
    ("argv", "env"),
    [
        (RUN_WITH_PROMPT, {NAME: again.format("start")}),
        (RUN_WITH_PROMPT, {NAME: again.format("resume", U1)}),
        (RUN_WITH_PROMPT, {NAME: again.format("first:", U1, "work-a")}),
        (CLAUDE_RESUME, {NAME: again.format("first")}),
        (RUN_WITH_PROMPT, {}),
    ],
    ids=["start", "resume", "first-id-handover", "first", "no-value"],
)
def test_only_new_shows_the_paste_check(monkeypatch, argv, env):
    # 既存の会話を開く値と、値の無い起動では出さない（ndf-next のブロックを貼る場面ではない）
    assert wrapper_again.MAJOR_AGAIN_PASTE not in _said_before_launch(monkeypatch, argv, env)


def test_without_the_value_the_name_and_the_prompt_are_used_as_before(monkeypatch):
    code, s, prompt, _, _ = _launch(monkeypatch, RUN_WITH_PROMPT)
    assert code == 0 and s.name == "relay-a" and prompt == SECRET_PROMPT and s.again is None


# ---------------------------------------------------------------- 既定の名前


def test_the_default_name_makes_a_new_dir_next_to_a_stopped_one(monkeypatch):
    # 受け入れ条件 11: w<pid> の状態ディレクトリが残っていれば番号を足し、残った wrapper.json と next.json に触れない
    state = identity.load().state_dir
    old = registry.wrapper_dir(state, f"w{os.getpid()}")
    old.mkdir(parents=True)
    (old / registry.STATE_FILE).write_text('{"name": "old"}', encoding="utf-8")
    (old / signals.NEXT_FILE).write_text('{"block": "old"}', encoding="utf-8")
    name = cli._default_name(state)
    assert name == f"w{os.getpid()}-2" and list(registry.wrapper_dir(state, name).iterdir()) == []
    assert (old / registry.STATE_FILE).read_text(encoding="utf-8") == '{"name": "old"}'
    assert (old / signals.NEXT_FILE).read_text(encoding="utf-8") == '{"block": "old"}'
    assert cli._default_name(state) == f"w{os.getpid()}-3"


def test_the_default_name_is_the_pid_when_nothing_is_left(monkeypatch):
    state = identity.load().state_dir
    assert cli._default_name(state) == f"w{os.getpid()}" and registry.wrapper_dir(state, f"w{os.getpid()}").is_dir()


def test_an_unnamed_run_does_not_reuse_a_stopped_wrapper_dir(monkeypatch):
    state = identity.load().state_dir
    registry.wrapper_dir(state, f"w{os.getpid()}").mkdir(parents=True)
    code, s, _, _, _ = _launch(monkeypatch, ["run", "--", *CARRIED])
    assert code == 0 and s.name == f"w{os.getpid()}-2"
