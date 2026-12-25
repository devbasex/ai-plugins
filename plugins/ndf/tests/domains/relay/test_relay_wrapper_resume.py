"""`--resume` で渡された会話を、最後に動かしたアカウントで開く（#6360）。

別のアカウントで `--resume` すると Claude Code が確認画面で止まる。偽の子と偽の時計は `tests/support/relay_children.py` にある。
値はすべて偽の値。
"""

from __future__ import annotations

import io
import json

import pytest

from ndf.domains.relay import account_choice, account_registry, launch_target, registry, wrapper
from ndf.domains.relay.account_decide import Usage
from relay_children import FakeChild, Spawner, clock_ticks, make_settings, put_usages, register, rows_of

SESSION = "0b5c1e2a-3d4f-4a5b-8c6d-7e8f90a1b2c3"
MOVED = "1c6d2f3b-4e5f-4b6c-9d7e-8f90a1b2c3d4"


@pytest.fixture(autouse=True)
def cli_version(monkeypatch):
    # ホストの本物の Claude Code の `--version` を子プロセスで打たない
    monkeypatch.setattr(account_choice, "claude_version", lambda env, cwd, exe_of=None: "2.1.330")
    monkeypatch.setattr(wrapper.cli_floor, "require", lambda *a, **k: False)


def _ran(tmp_path, name, at, account, session=SESSION):
    """ラッパー `name` が時刻 `at` に会話をアカウント `account` で動かした記録を置く。"""
    d = registry.wrapper_dir(tmp_path / "state", name)
    d.mkdir(parents=True, exist_ok=True)
    registry.append_log(d, {"at": at, "kind": "section", "section": 1, "session_id": session, "account": account})


def _usages(store, limited=()):
    # 空きの順では work1 が先に来る（7 日の窓のリセットが早い）
    rows = [Usage(n, 10.0, 10.0, 10.0, 4e9 + i, n in limited) for i, n in enumerate(("work1", "work2"))]
    put_usages(store, rows)


def _resume(tmp_path, session=SESSION, prompt="続きを頼む", **changes):
    s = make_settings(tmp_path, first_session=session, first_resume=True, **changes)
    spawn = Spawner([FakeChild([], 0)])
    w = wrapper.Wrapper(s, spawn=spawn, clock=clock_ticks(), out=io.BytesIO())
    try:
        ended = w.run(prompt)
    finally:
        for c in spawn.made + spawn.children:
            c.close()
    return ended, spawn, w


def _opened(spawn):
    ((argv, env),) = spawn.calls
    return argv, env.get("NDF_CLAUDE_ACCOUNT")


def test_resume_opens_on_the_account_that_last_ran_the_session(tmp_path):
    store = register(tmp_path, "work1", "work2")
    _usages(store)
    _ran(tmp_path, "a", "2026-12-16T10:00:00+00:00", "work1")
    _ran(tmp_path, "b", "2026-12-16T11:00:00+00:00", "work2")
    _, spawn, w = _resume(tmp_path)
    argv, account = _opened(spawn)
    assert argv[1:3] == ["--resume", SESSION] and argv[-1] == "続きを頼む" and account == "work2"
    (row,) = rows_of(w, "account_choice")
    assert row["account"] == "work2" and SESSION in row["reason"]


def test_resume_precedes_an_explicit_account(tmp_path):
    _usages(register(tmp_path, "work1", "work2"))
    _ran(tmp_path, "a", "2026-12-16T10:00:00+00:00", "work2")
    environ = {**make_settings(tmp_path).environ, "NDF_CLAUDE_ACCOUNT": "work1"}
    _, spawn, _ = _resume(tmp_path, environ=environ)
    assert _opened(spawn)[1] == "work2"


def test_resume_follows_a_session_id_moved_by_compaction(tmp_path):
    _usages(register(tmp_path, "work1", "work2"))
    _ran(tmp_path, "a", "2026-12-16T10:00:00+00:00", "work2")
    registry.append_log(registry.wrapper_dir(tmp_path / "state", "a"), {"kind": "session_moved", "from": SESSION, "to": MOVED})
    _, spawn, _ = _resume(tmp_path, session=MOVED)
    assert _opened(spawn)[1] == "work2"


def test_resume_opens_on_the_default_login_that_last_ran_the_session(tmp_path):
    _usages(register(tmp_path, "work1", "work2"))
    _ran(tmp_path, "a", "2026-12-16T10:00:00+00:00", None)
    _, spawn, _ = _resume(tmp_path)
    argv, account = _opened(spawn)
    assert argv[1:3] == ["--resume", SESSION] and account is None


def _assert_taken_over(tmp_path, spawn, w):
    """work2 の会話を開かず、work1 の新しい会話へ前の会話の記録の場所と入力を渡した。"""
    argv, account = _opened(spawn)
    assert account == "work1" and "--resume" not in argv and argv[1] == "--session-id" and argv[2] != SESSION
    assert str(wrapper.observe.transcript_path(w.s.environ, w.s.cwd, SESSION)) in argv[-1] and "続きを頼む" in argv[-1]
    (row,) = rows_of(w, "takeover")
    assert (row["from"], row["to"], row["account"]) == (SESSION, argv[2], "work2") and row["reason"]


@pytest.mark.parametrize("names", [("work1", "work2"), ("work1",)], ids=["limited", "unregistered"])
def test_an_unusable_last_account_is_taken_over_by_a_new_session(tmp_path, names):
    _usages(register(tmp_path, *names), limited=("work2",))
    _ran(tmp_path, "a", "2026-12-16T10:00:00+00:00", "work2")
    _, spawn, w = _resume(tmp_path)
    _assert_taken_over(tmp_path, spawn, w)
    (row,) = rows_of(w, "account_choice")
    assert row["account"] == "work1" and "work2" in row["reason"]


def test_a_last_account_that_fails_to_launch_is_taken_over_by_a_new_session(tmp_path, monkeypatch):
    _usages(register(tmp_path, "work1", "work2"))
    _ran(tmp_path, "a", "2026-12-16T10:00:00+00:00", "work2")
    real = launch_target.spawn

    def spawn_or_fail(fn, target, cwd, store):
        if target.account == "work2":
            raise launch_target.GateFailed("gate_timeout")
        return real(fn, target, cwd, store)

    monkeypatch.setattr(launch_target, "spawn", spawn_or_fail)
    _, spawn, w = _resume(tmp_path)
    _assert_taken_over(tmp_path, spawn, w)


def test_a_limited_last_account_with_no_other_reopens_the_same_session(tmp_path):
    _usages(register(tmp_path, "work2"), limited=("work2",))
    _ran(tmp_path, "a", "2026-12-16T10:00:00+00:00", "work2")
    spawn = Spawner([FakeChild([], None)])
    w = wrapper.Wrapper(make_settings(tmp_path, first_session=SESSION, first_resume=True), spawn=spawn, clock=clock_ticks())
    w.dir.mkdir(parents=True)
    assert w._first_start("続きを頼む") is None  # 見回りは上限が解けるまで待ち続けるので、起動だけを見る
    spawn.made[0].close()
    argv, account = _opened(spawn)
    assert argv[1:3] == ["--resume", SESSION] and account == "work2"


def test_an_unknown_last_account_keeps_the_usual_choice_and_logs_it(tmp_path):
    _usages(register(tmp_path, "work1", "work2"))
    _, spawn, w = _resume(tmp_path)
    argv, account = _opened(spawn)
    assert argv[1:3] == ["--resume", SESSION] and account == "work1"
    (row,) = rows_of(w, "account_choice")
    assert row["account"] == "work1" and "記録から分からない" in row["reason"]


# 会話ログのオーナー（#7183）。ID は偽の値で、記録と画面に出ないことも見る
ME, OTHER = "uuid-of-me", "uuid-of-other"
ORG, ORG2 = "uuid-of-org-1", "uuid-of-org-2"
PEOPLE = {"work1": (OTHER, ORG2), "work2": (ME, ORG)}


def _login(folder, account, org):
    who = {"emailAddress": f"{folder.name}@example.com", "accountUuid": account, "organizationUuid": org}
    (folder / account_registry.CONFIG_FILE).write_text(json.dumps({"oauthAccount": who}), encoding="utf-8")


def _registered(tmp_path, people=PEOPLE, limited=()):
    store = register(tmp_path, *people)
    for name, who in people.items():
        _login(store / name, *who)
    _usages(store, limited)
    return store


def _owner_line(account, org):
    return json.dumps({"type": "session-owner", "sessionId": SESSION, "accountUuid": account, "organizationUuid": org, "via": "login"})


def _transcript(tmp_path, *lines):
    s = make_settings(tmp_path)
    path = wrapper.observe.transcript_path(s.environ, s.cwd, SESSION)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")


def _assert_no_ids(w):
    seen = (w.dir / registry.LOG_FILE).read_text(encoding="utf-8") + w.out.getvalue().decode("utf-8")
    assert seen and not [i for i in (ME, OTHER, ORG, ORG2, "@example.com") if i in seen]


def test_a_session_without_a_record_opens_on_the_owner_in_its_transcript(tmp_path):
    _registered(tmp_path)
    _transcript(tmp_path, _owner_line(OTHER, ORG2), _owner_line(ME, ORG), '{"type":"user"}')
    _, spawn, w = _resume(tmp_path)
    argv, account = _opened(spawn)
    assert argv[1:3] == ["--resume", SESSION] and account == "work2"
    (row,) = rows_of(w, "account_choice")
    assert row["account"] == "work2" and "会話ログのオーナー" in row["reason"]
    _assert_no_ids(w)


def test_the_owner_in_the_transcript_precedes_a_differing_record(tmp_path):
    _registered(tmp_path)
    _ran(tmp_path, "a", "2026-12-16T10:00:00+00:00", "work1")
    _transcript(tmp_path, _owner_line(ME, ORG))
    _, spawn, w = _resume(tmp_path)
    assert _opened(spawn)[1] == "work2"
    assert "食い違う" in rows_of(w, "account_choice")[0]["reason"]


def test_a_record_whose_login_cannot_be_read_precedes_the_owner(tmp_path):
    _registered(tmp_path, {"work1": (None, None), "work2": (ME, ORG)})
    _ran(tmp_path, "a", "2026-12-16T10:00:00+00:00", "work1")
    _transcript(tmp_path, _owner_line(ME, ORG))
    assert _opened(_resume(tmp_path)[1])[1] == "work1"


def test_the_owner_on_the_default_login_reopens_there(tmp_path):
    _registered(tmp_path, {"work1": (OTHER, ORG2)})
    _login(tmp_path / "claude", ME, ORG)
    _transcript(tmp_path, _owner_line(ME, ORG))
    argv, account = _opened(_resume(tmp_path)[1])
    assert argv[1:3] == ["--resume", SESSION] and account is None


def test_an_unusable_owner_is_taken_over_by_a_new_session(tmp_path):
    _registered(tmp_path, limited=("work2",))
    _transcript(tmp_path, _owner_line(ME, ORG))
    _, spawn, w = _resume(tmp_path)
    _assert_taken_over(tmp_path, spawn, w)
    _assert_no_ids(w)


@pytest.mark.parametrize("work2", [("uuid-of-third", ORG), (ME, ORG2)], ids=["other_person", "same_person_in_other_org"])
@pytest.mark.parametrize("recorded", [False, True])
def test_an_unregistered_owner_is_taken_over_by_a_new_session(tmp_path, work2, recorded):
    _registered(tmp_path, {"work1": (OTHER, ORG2), "work2": work2})
    if recorded:
        _ran(tmp_path, "a", "2026-12-16T10:00:00+00:00", "work1")
    _transcript(tmp_path, _owner_line(ME, ORG))
    _, spawn, w = _resume(tmp_path)
    argv, account = _opened(spawn)
    assert account == "work1" and argv[1] == "--session-id" and argv[2] != SESSION
    assert "アカウントを使えないので" in argv[-1]
    assert str(wrapper.observe.transcript_path(w.s.environ, w.s.cwd, SESSION)) in argv[-1] and "続きを頼む" in argv[-1]
    (row,) = rows_of(w, "takeover")
    assert row["account"] is None and "登録されていない" in row["reason"]
    assert row["reason"] in w.out.getvalue().decode("utf-8")
    _assert_no_ids(w)


@pytest.mark.parametrize(
    "lines",
    [
        ['{"type":"user","message":"session-owner"}'],
        [_owner_line(ME, ORG), '{"type":"session-owner","accountUuid":"uuid-of-me'],
        [_owner_line(ME, None)],
        [_owner_line(["x"], ORG)],
        ['{"type":"session-owner"}'],
        # 末尾の決まった量だけを読む。大きな会話ログの頭にしか無いオーナーの行は探しに戻らない
        [_owner_line(ME, ORG), *(['{"type":"user"}'] * 1000)],
    ],
    ids=["none", "cut", "no_org", "odd_type", "empty", "beyond_the_tail"],
)
def test_an_unreadable_owner_keeps_the_usual_choice(tmp_path, lines):
    _registered(tmp_path)
    _transcript(tmp_path, *lines)
    _, spawn, w = _resume(tmp_path)
    argv, account = _opened(spawn)
    assert argv[1:3] == ["--resume", SESSION] and account == "work1"
    assert "記録から分からない" in rows_of(w, "account_choice")[0]["reason"]


def test_the_owner_is_found_at_the_end_of_a_large_transcript(tmp_path):
    _registered(tmp_path)
    _transcript(tmp_path, *(['{"type":"user"}'] * 100_000), _owner_line(ME, ORG))
    assert _opened(_resume(tmp_path)[1])[1] == "work2"


def test_an_owner_is_not_judged_missing_when_the_usual_login_cannot_be_read(tmp_path):
    _registered(tmp_path, {"work1": (None, None)})
    _transcript(tmp_path, _owner_line(ME, ORG))
    argv, account = _opened(_resume(tmp_path)[1])
    assert argv[1:3] == ["--resume", SESSION] and account == "work1"
