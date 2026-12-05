"""打ち直しの環境変数 `NDF_RELAY_AGAIN` の値と、`ndf relay run` の引数の作り直し・既定の名前（#5250 の受け入れ条件 3・4・9・10・11）。

設計書の「テスト設計」の、既定の名前の行と打ち直しの環境変数の行を縛る。子は起動せず、ラッパーと exec を偽物に替えて、
`cli._run` が作った設定（`wrapper.Settings`）と最初の入力・直接起動の引数を見る。値はすべて偽の値。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest
from ndf import identity
from ndf.contracts import causes
from ndf.adapters.claude import CLAUDE
from ndf.domains.relay import again, again_ticket, claude_args, cli, registry, session_env, signals, switch_decide, wrapper

U1 = again_ticket.new_ticket(time.time())  # 預かりの ID は預けた時刻を持つ（PR 5269 の r3-3）
U2 = "11111111-2222-4333-8444-555555555555"
SETTINGS_PATH = "/home/fake/secret-settings.json"
CARRIED = ["--settings", SETTINGS_PATH, "--disallowedTools", "Bash(rm:*)"]
SECRET_PROMPT = "SECRET-PROMPT-fake-token-123"
NAME = again.NAME


def _stable_id(value):
    """テストの ID から U1 を外す。U1 は収集のたびに変わり、並列実行の各ワーカーで集めたテストが食い違うため。"""
    if isinstance(value, str):
        return value.replace(U1.upper(), "U1-upper").replace(U1, "U1")
    return None


# 起動したときのコマンド（`ndf relay run` の後の引数）。権限の設定・claude の会話の表示名・最初の入力を持つ
RUN_WITH_PROMPT = ["run", "--name", "relay-a", "--prompt", SECRET_PROMPT, "--", *CARRIED, "--name", "display-a"]
RUN_WITHOUT_DASHES = ["run", "--name", "relay-a", SECRET_PROMPT, "--name", "display-a", *CARRIED]
CLAUDE_RESUME = ["run", "--", "--resume", "/home/fake/.claude/projects/x/old.jsonl", *CARRIED, "-n", "display-a", SECRET_PROMPT]
CLAUDE_SESSION = ["run", "--", "--session-id", U2, *CARRIED, "-n", "display-a", SECRET_PROMPT]

FORMS = [
    ("start", None, None),
    ("new", U1, None),
    ("first", None, None),
    ("first:", U1, None),
    ("resume", U1, None),
    ("first", None, "work-a"),
    ("first:", U1, "work-a"),
    ("resume", U1, "work-a"),
]


@pytest.mark.parametrize(("kind", "session", "handover"), FORMS, ids=_stable_id)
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
        "new",
        f"new:{U1}+handover:work-a",
        f"resume:{U1}+handover",
        f"resume:{U1}+handover:",
        f"resume:{U1}+handover:a b",
        f"resume:{U1}+handover:work-a\n",
        f"resume:{U1}\n",
    ],
    ids=_stable_id,
)
def test_values_outside_the_forms_are_refused(value):
    with pytest.raises(again.AgainError):
        again.parse(value)


@pytest.mark.parametrize(
    ("kind", "session", "handover"),
    [
        ("resume", None, None),
        ("first:", None, None),
        ("new", None, None),
        ("start", None, "work-a"),
        ("new", U1, "work-a"),
        ("first", None, "a b"),
    ],
    ids=_stable_id,
)
def test_format_refuses_pairs_that_do_not_fit(kind, session, handover):
    with pytest.raises(again.AgainError):
        again.format(kind, session, handover)


class Exec(Exception):
    """`os.execvp` の代わり（戻らない exec を例外で抜ける）。"""


def _launch(monkeypatch, argv, env=None):
    """偽のラッパーと偽の exec で `ndf relay run` を打つ。(終了コード, 設定, 最初の入力, 直接起動の引数) を返す。"""
    got: dict = {}
    real_parse = claude_args.parse
    monkeypatch.setattr(claude_args, "parse", lambda args, environ, tty: real_parse(args, environ, True))

    class FakeWrapper:
        section = None

        def __init__(self, s, **kw):
            got["settings"] = s
            got["environ"] = dict(os.environ)

        def run(self, prompt):
            got["prompt"] = prompt
            self.section = None if (env or {}).get("LAUNCH_FAILS") else "started"  # 子を起動できたか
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


BLOCK = "/goal #1 次の会話"


def _state():
    return identity.load().state_dir


def _deposit(target=None, cwd=None) -> Path:
    """止まったラッパーが ID U1 で預けた ndf-next のブロック（既定は今の作業ディレクトリで預けた）。本文のファイルを返す。"""
    return again_ticket.deposit(_state(), U1, BLOCK, target, str(Path.cwd()) if cwd is None else cwd)


def _claim() -> dict:
    return json.loads((again_ticket.root(_state()) / U1 / again_ticket.CLAIM_FILE).read_text(encoding="utf-8"))


@pytest.mark.parametrize("argv", [RUN_WITH_PROMPT, RUN_WITHOUT_DASHES, CLAUDE_RESUME], ids=["prompt-option", "no-dashes", "claude"])
def test_new_keeps_only_the_permission_settings(monkeypatch, argv):
    # 受け入れ条件 4: 最初の入力・会話の指定・表示名を外し、権限の設定を元の順のまま残して新しい会話で始める。
    # PR 5269 の r1-8・r2-3: 最初の入力は預かったブロックで、止まる前の送り先（名前と世代）を渡し、受け取った起動の名前を書く
    _deposit(("work-a", "g1"))
    code, s, prompt, _, _ = _launch(monkeypatch, argv, {NAME: again.format("new", U1)})
    assert code == 0 and prompt == BLOCK
    assert (s.args, s.first_args, s.first_session, s.first_resume) == (tuple(CARRIED), (), None, False)
    assert s.again == "new" and s.again_value == again.format("new", U1) and s.deposit.target == ("work-a", "g1")
    assert _claim()["taken_by"] == s.name


def test_the_deposit_is_private_and_found_by_its_id(monkeypatch):
    # PR 5269 の r2-11・r2-7: 本文と受け取りは 0600 で、ID のディレクトリに置く（ほかの預かりを読まない）
    path = _deposit()
    again_ticket.deposit(_state(), U2, "other", None, str(Path.cwd()))
    assert path == again_ticket.root(_state()) / U1 / again_ticket.BLOCK_FILE
    _launch(monkeypatch, RUN_WITH_PROMPT, {NAME: again.format("new", U1)})
    for name in (again_ticket.BLOCK_FILE, again_ticket.CLAIM_FILE):
        assert (path.parent / name).stat().st_mode & 0o777 == 0o600
    assert not (again_ticket.root(_state()) / U2 / again_ticket.CLAIM_FILE).exists()


def test_new_twice_does_not_open_a_second_conversation(monkeypatch, capsys, last_result):
    # PR 5269 の r1-7: 同じ値を打ち直しても、受け取り中か受け取り済みなら起動せず、受け取った起動の名前を出す
    _deposit()
    code, first, _, _, _ = _launch(monkeypatch, RUN_WITH_PROMPT, {NAME: again.format("new", U1)})
    before = _wrappers()
    capsys.readouterr()
    code, s, _, ran, _ = _launch(monkeypatch, RUN_WITH_PROMPT, {NAME: again.format("new", U1)})
    got = last_result(capsys.readouterr().out)
    assert code == causes.exit_code("refused") and s is None and ran is None and first.name in got["cause"]["detail"]
    assert _wrappers() == before


def test_a_claim_left_by_a_dead_run_can_be_taken_again(monkeypatch):
    # PR 5269 の r2-5: 子を起動しないまま受け取った起動が居なくなっていれば、同じ値で取り直せる
    _deposit()
    again_ticket._write(
        again_ticket.root(_state()) / U1 / again_ticket.CLAIM_FILE,
        {"ticket": U1, "taken_by": "w1", "pid": 2**22 + 7, "state": again_ticket.TAKEN},
    )
    monkeypatch.setattr(again_ticket.psutil, "pid_exists", lambda pid: False)
    code, s, prompt, _, _ = _launch(monkeypatch, RUN_WITH_PROMPT, {NAME: again.format("new", U1)})
    assert code == 0 and prompt == BLOCK and _claim()["taken_by"] == s.name


def test_a_started_claim_is_never_taken_again(monkeypatch, capsys):
    _deposit()
    again_ticket.claim(_state(), U1, "w1", str(Path.cwd()), time.time())
    again_ticket.mark_started(_state(), U1, "w1", "0" * 32)
    again_ticket.mark_delivered(_state(), U1)
    monkeypatch.setattr(again_ticket.psutil, "pid_exists", lambda pid: False)
    code, s, _, _, _ = _launch(monkeypatch, RUN_WITH_PROMPT, {NAME: again.format("new", U1)})
    assert code == causes.exit_code("refused") and s is None
    # PR 5269 の r2-8: 送れた本文は消え、受け取りの記録だけが残る
    assert not (again_ticket.root(_state()) / U1 / again_ticket.BLOCK_FILE).exists()


def test_new_without_a_deposit_starts_without_the_block_and_a_failed_launch_gives_it_back(monkeypatch, capsys):
    # PR 5269 の r2-6: 預かりの本文が無ければ、作り直した引数（権限の設定を残す）で本文を送らずに起動し、貼り方を出す
    capsys.readouterr()
    code, s, prompt, _, _ = _launch(monkeypatch, RUN_WITH_PROMPT, {NAME: again.format("new", U1)})
    assert code == 0 and prompt == "" and s.args == tuple(CARRIED) and s.deposit.block == ""
    assert cli.AGAIN_NO_DEPOSIT in capsys.readouterr().err
    # 子を起動できずに終わった起動は受け取りを外す（同じ値で打ち直せる）
    (again_ticket.root(_state()) / U1 / again_ticket.CLAIM_FILE).unlink()
    _deposit()
    _launch(monkeypatch, RUN_WITH_PROMPT, {NAME: again.format("new", U1), "LAUNCH_FAILS": "1"})
    assert not (again_ticket.root(_state()) / U1 / again_ticket.CLAIM_FILE).exists()


def test_a_busy_deposit_stops_without_launching(monkeypatch, capsys, last_result):
    # PR 5269 の r2-6: 錠を取れないときは欠落と分け、起動せずに一時的な失敗として止まる
    _deposit()
    monkeypatch.setattr(again_ticket, "claim", lambda *a: again_ticket.BUSY)
    capsys.readouterr()
    code, s, _, _, _ = _launch(monkeypatch, RUN_WITH_PROMPT, {NAME: again.format("new", U1)})
    got = last_result(capsys.readouterr().out)
    assert code == causes.exit_code("transient") and s is None and got["cause"]["detail"] == cli.AGAIN_BUSY


def test_a_deposit_from_another_directory_is_neither_sent_nor_taken(monkeypatch, capsys, last_result):
    # PR 5269 の r3-2: 預けたときと違う作業ディレクトリの打ち直しは、本文を送らず、受け取りも書かずに止まる
    _deposit(cwd="/home/fake/other-repo")
    capsys.readouterr()
    code, s, _, _, _ = _launch(monkeypatch, RUN_WITH_PROMPT, {NAME: again.format("new", U1)})
    got = last_result(capsys.readouterr().out)
    assert code == causes.exit_code("refused") and s is None and "/home/fake/other-repo" in got["cause"]["detail"]
    assert not (again_ticket.root(_state()) / U1 / again_ticket.CLAIM_FILE).exists()


def test_an_expired_value_without_a_record_is_refused(monkeypatch, capsys, last_result):
    # PR 5269 の r3-3: 片付けた後の値は、預けられなかった値と取り違えずに断る（会話を 2 つ開かない）
    old = again_ticket.new_ticket(time.time() - 10**9)
    capsys.readouterr()
    code, s, _, _, _ = _launch(monkeypatch, RUN_WITH_PROMPT, {NAME: again.format("new", old)})
    got = last_result(capsys.readouterr().out)
    assert code == causes.exit_code("refused") and s is None and got["cause"]["detail"] == cli.AGAIN_EXPIRED


def test_an_unreadable_claim_is_not_overwritten(monkeypatch, capsys, last_result):
    # PR 5269 の r3-6: 読めない受け取りの記録は、無いとして上書きせずに止まる
    _deposit()
    claim = again_ticket.root(_state()) / U1 / again_ticket.CLAIM_FILE
    claim.write_text("{broken", encoding="utf-8")
    capsys.readouterr()
    code, s, _, _, _ = _launch(monkeypatch, RUN_WITH_PROMPT, {NAME: again.format("new", U1)})
    last_result(capsys.readouterr().out)
    assert code == causes.exit_code("config_broken") and s is None and claim.read_text(encoding="utf-8") == "{broken"


def test_a_launch_cut_short_is_not_taken_again_and_names_the_block(monkeypatch, capsys, last_result):
    # PR 5269 の r4-4: 起動の途中で終わった受け取りは、子の起動の記録が無くても取り直さない（記録は書けなくても会話を止めず、
    # 起動から記録までにも間がある）。確かめ方と本文の場所を出し、記録は書き換えない
    _deposit()
    record = {"ticket": U1, "taken_by": "w1", "pid": 2**22 + 7, "state": again_ticket.LAUNCHING, "launch": "a" * 32}
    again_ticket._write(again_ticket.root(_state()) / U1 / again_ticket.CLAIM_FILE, record)
    monkeypatch.setattr(again_ticket.psutil, "pid_exists", lambda pid: False)
    assert again_ticket.claim(_state(), U1, "w2", str(Path.cwd()), time.time()) == again_ticket.Unsure("w1")
    capsys.readouterr()
    code, s, _, _, _ = _launch(monkeypatch, RUN_WITH_PROMPT, {NAME: again.format("new", U1)})
    got = last_result(capsys.readouterr().out)
    block = again_ticket.root(_state()) / U1 / again_ticket.BLOCK_FILE
    assert code == causes.exit_code("refused") and s is None and str(block) in got["cause"]["detail"]
    assert _claim() == record and block.exists()


def test_an_expired_value_left_with_only_the_users_files_is_refused(monkeypatch, capsys, last_result):
    # PR 5269 の r4-1: 片付けが利用者のファイルのためにディレクトリを残しても、本文も有効な受け取りも無い期限切れの値は断る
    old = again_ticket.new_ticket(time.time() - 10**9)
    d = again_ticket.root(_state()) / old
    d.mkdir(parents=True)
    (d / "memo.txt").write_text("mine", encoding="utf-8")
    capsys.readouterr()
    code, s, _, _, _ = _launch(monkeypatch, RUN_WITH_PROMPT, {NAME: again.format("new", old)})
    got = last_result(capsys.readouterr().out)
    assert code == causes.exit_code("refused") and s is None and got["cause"]["detail"] == cli.AGAIN_EXPIRED
    assert not (d / again_ticket.CLAIM_FILE).exists()


def test_prune_removes_only_owned_files_of_finished_expired_deposits():
    # PR 5269 の r3-7・r3-9・r3-10: 期限を過ぎて役目を終えた預かりだけを片付け、利用者のファイルがあるディレクトリは残す
    state, now = _state(), time.time()
    done, mine, fresh = (again_ticket.new_ticket(t) for t in (now - 10**9, now - 10**9, now))
    for ticket in (done, mine, fresh):
        again_ticket._write(again_ticket.root(state) / ticket / again_ticket.CLAIM_FILE, {"state": again_ticket.STARTED})
    (again_ticket.root(state) / mine / "memo.txt").write_text("mine", encoding="utf-8")
    again_ticket.prune(state, now)
    assert not (again_ticket.root(state) / done).exists()
    assert (again_ticket.root(state) / mine / "memo.txt").exists()
    assert not (again_ticket.root(state) / mine / again_ticket.CLAIM_FILE).exists()
    assert (again_ticket.root(state) / fresh / again_ticket.CLAIM_FILE).exists()


def test_prune_skips_links_held_locks_and_live_claims_but_clears_abandoned_ones(tmp_path, monkeypatch):
    # PR 5269 の r4-2・r4-3・r4-7: 受け取りと同じ錠を取れない預かり・受け取った起動が居る預かり・リンクは片付けない。
    # 本文が無く、受け取った起動が居ない受け取りは片付ける
    state, now = _state(), time.time()
    base = again_ticket.root(state)
    dead, live, locked, link = (again_ticket.new_ticket(now - 10**9) for _ in range(4))
    for ticket, pid in ((dead, 2**22 + 7), (live, os.getpid()), (locked, 2**22 + 7)):
        row = {"ticket": ticket, "taken_by": "w1", "pid": pid, "state": again_ticket.TAKEN}
        again_ticket._write(base / ticket / again_ticket.CLAIM_FILE, row)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / again_ticket.CLAIM_FILE).write_text("{}", encoding="utf-8")
    (base / link).symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(again_ticket.psutil, "pid_exists", lambda pid: pid == os.getpid())
    with signals.held(base / locked / again_ticket._LOCK, 0) as got:
        assert got
        again_ticket.prune(state, now)
    assert not (base / dead).exists()
    assert (base / live / again_ticket.CLAIM_FILE).exists() and (base / locked / again_ticket.CLAIM_FILE).exists()
    assert (outside / again_ticket.CLAIM_FILE).exists() and (base / link).is_symlink()


@pytest.mark.parametrize("argv", [RUN_WITH_PROMPT, RUN_WITHOUT_DASHES], ids=["prompt-option", "no-dashes"])
def test_first_with_an_id_resumes_it_and_keeps_the_display_name(monkeypatch, argv):
    # 受け入れ条件 9: first:<ID> は払い出した最初の会話を --resume で開き、最初の入力だけを外す
    code, s, prompt, _, _ = _launch(monkeypatch, argv, {NAME: again.format("first:", U1)})
    assert code == 0 and prompt == ""
    assert (s.args, s.first_args, s.first_session, s.first_resume) == (tuple(CARRIED), ("--name", "display-a"), U1, True)
    assert s.name.startswith("w")


@pytest.mark.parametrize(("argv", "user"), [(CLAUDE_RESUME, CLAUDE_RESUME[3]), (CLAUDE_SESSION, U2)], ids=["resume", "session-id"])
def test_first_uses_the_users_own_conversation(monkeypatch, argv, user):
    # 受け入れ条件 9: first は利用者の --resume か --session-id の値の会話を --resume で開く（--session-id は --resume に替える）
    code, s, prompt, _, _ = _launch(monkeypatch, argv, {NAME: again.format("first")})
    assert code == 0 and prompt == ""
    assert (s.args, s.first_args, s.first_session, s.first_resume) == (tuple(CARRIED), ("-n", "display-a"), user, True)


@pytest.mark.parametrize("argv", [RUN_WITH_PROMPT, RUN_WITHOUT_DASHES, CLAUDE_RESUME], ids=["prompt-option", "no-dashes", "claude"])
def test_resume_opens_the_id_and_drops_the_first_only_arguments(monkeypatch, argv):
    # 受け入れ条件 9: resume:<ID> は最初の入力・会話の指定・表示名を外す。display-a はラッパーの名前にならない
    code, s, prompt, _, environ = _launch(monkeypatch, argv, {NAME: again.format("resume", U1)})
    assert code == 0 and prompt == ""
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
        (["run", "--", "doctor"], again.format("new", U1)),  # サブコマンド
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
