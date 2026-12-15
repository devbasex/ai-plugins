"""Issue の本文の書き換え: Issue の本文を書き換える処理が共に通る関数（#4735 の受け入れ条件 10）。"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import fake_redmine
import pytest
import tickets_world
from filelock import FileLock, Timeout

from ndf.adapters import redmine, run_log
from ndf.adapters.github import Authored, GitHubError
from ndf.core import issue_body
from ndf.core.tracker import CopyUnavailable, Overwrite, Ticket, WriteError, WriteResult
from ndf.domains import tickets
from ndf.domains.tickets import read as tickets_read

RUN = "5d1c9e0a44b7"
REQUIREMENTS = "元の Issue: https://github.com/o/r/issues/1\n\n## 受け入れ条件\n\n- [ ] 条件\n".encode()


@dataclass
class Store:
    """本文の保存先のダミー。呼び出しを順に残す。"""

    bodies: dict[int, str] = field(default_factory=dict)
    calls: list[tuple[str, int]] = field(default_factory=list)
    broken_read: set[int] = field(default_factory=set)
    broken_write: set[int] = field(default_factory=set)

    def read(self, number: int) -> str:
        self.calls.append(("read", number))
        if number in self.broken_read:
            raise GitHubError("読めない")
        return self.bodies.get(number, "本文\n")

    def write(self, number: int, body: str) -> None:
        self.calls.append(("write", number))
        if number in self.broken_write:
            raise GitHubError("書けない")
        self.bodies[number] = body


@dataclass
class Hub:
    """クリーンアップの記録が使う GitHub の面。本文の読み書きは `Store` へ流す。"""

    store: Store
    repo: str = "o/r"

    def nodes(self, numbers: Any, node: str, fields: str) -> dict[int, dict]:
        return {n: {"closingIssuesReferences": {"nodes": [{"number": 1}]}} for n in numbers}

    def issue_body(self, number: int) -> Authored:
        return Authored("octocat", "OWNER", self.store.read(number))

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        assert (method, path.rsplit("/", 1)[0]) == ("PATCH", "/repos/o/r/issues")
        self.store.write(int(path.rsplit("/", 1)[1]), payload["body"])


@pytest.fixture
def cwd(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    return tmp_path


def _view(issues: list[int], pr: int | None = None, mode: str = "standard", stages: Any = ()) -> Any:
    snap = SimpleNamespace(mode=mode, stages=list(stages))
    ctx: dict[str, Any] = {"issues": issues, **({"pr": pr} if pr else {})}
    return SimpleNamespace(rows={}, snap=snap, context=lambda: ctx, input_context=lambda: {**ctx, "run": RUN}, last_pr=lambda: None)


# --- 進捗記録とクリーンアップの記録の振る舞い（退行テスト） ---


# --- 共通の書き換え ---


def _lock_path(cwd: Path, issue: int) -> Path:
    return issue_body.BodyLocks(cwd).path(issue)


def _held(cwd: Path, issue: int) -> bool:
    """番号のロックを誰かが持っているか（待たずに取ってみる）。"""
    try:
        with FileLock(str(_lock_path(cwd, issue)), timeout=0):
            return False
    except Timeout:
        return True


@dataclass
class Watched(Store):
    """読み書きの時点で番号のロックが取られているかを残す保存先。"""

    cwd: Path = Path()
    unlocked: list[tuple[str, int]] = field(default_factory=list)

    def read(self, number: int) -> str:
        self._watch("read", number)
        return super().read(number)

    def write(self, number: int, body: str) -> None:
        self._watch("write", number)
        super().write(number, body)

    def _watch(self, kind: str, number: int) -> None:
        if not _held(self.cwd, number):
            self.unlocked.append((kind, number))


def _append(line: str) -> Any:
    return lambda body: body if line in body else f"{body}{line}\n"


def test_lock_path_is_shared_by_the_repository(cwd: Path) -> None:
    assert _lock_path(cwd, 7) == issue_body.places.resolve("ndf-locks", cwd) / "acceptance-7.lock"
    assert not _lock_path(cwd, 7).is_relative_to(cwd.resolve() / ".git")


def test_rewrite_reads_once_and_writes_nothing_when_the_body_does_not_change(cwd: Path) -> None:
    store = Store(bodies={7: "本文\n"})
    got = issue_body.rewrite(store, issue_body.BodyLocks(cwd), 7, lambda body: body)
    assert got == issue_body.Rewritten("本文\n", False, True)
    assert store.calls == [("read", 7)]


def test_rewrite_patches_a_changed_body_without_reading_it_again(cwd: Path) -> None:
    store = Store(bodies={7: "本文\n"})
    got = issue_body.rewrite(store, issue_body.BodyLocks(cwd), 7, _append("追記"))
    assert got == issue_body.Rewritten("本文\n追記\n", True, True)
    assert store.calls == [("read", 7), ("write", 7)]


def test_rewrite_reads_and_patches_only_while_holding_the_lock_of_the_number(cwd: Path) -> None:
    # ロックの外で読んだ本文を PATCH すると、並行する書き手のセクションが消える
    store = Watched(bodies={7: "本文\n"}, cwd=cwd)
    issue_body.rewrite(store, issue_body.BodyLocks(cwd), 7, _append("確認"), verify=lambda body: "確認" in body)
    assert [kind for kind, _ in store.calls] == ["read", "write", "read"] and store.unlocked == []
    assert not _held(cwd, 7)


def test_rewrite_does_not_write_a_body_that_is_already_settled(cwd: Path) -> None:
    store = Store(bodies={7: "確認\n"})
    got = issue_body.rewrite(store, issue_body.BodyLocks(cwd), 7, lambda body: f"{body}追記", verify=lambda body: "確認" in body, retries=3)
    assert got == issue_body.Rewritten("確認\n", False, True)
    assert store.calls == [("read", 7)]


@dataclass
class Reverted(Store):
    """ロックの外の書き手が、書いた直後の本文を `times` 回だけ元へ戻す保存先。"""

    times: int = 1

    def write(self, number: int, body: str) -> None:
        super().write(number, body)
        if self.times:
            self.times -= 1
            self.bodies[number] = "他の書き手\n"


@pytest.mark.parametrize(("times", "settled", "writes"), [(1, True, 2), (3, True, 4), (4, False, 4)])
def test_rewrite_reapplies_to_the_read_body_up_to_the_limit(cwd: Path, times: int, settled: bool, writes: int) -> None:
    store = Reverted(bodies={7: "本文\n"}, times=times)
    got = issue_body.rewrite(store, issue_body.BodyLocks(cwd), 7, _append("確認"), verify=lambda body: "確認" in body, retries=3)
    assert (got.wrote, got.settled) == (True, settled)
    assert [kind for kind, _ in store.calls].count("write") == writes
    assert got.body == ("他の書き手\n確認\n" if settled else "他の書き手\n")


def test_rewrite_is_not_settled_when_the_change_cannot_satisfy_the_check(cwd: Path) -> None:
    store = Store(bodies={7: "本文\n"})
    got = issue_body.rewrite(store, issue_body.BodyLocks(cwd), 7, lambda body: body, verify=lambda body: False, retries=3)
    assert got == issue_body.Rewritten("本文\n", False, False)
    assert store.calls == [("read", 7)]


def test_rewrite_leaves_a_busy_lock_to_the_caller(cwd: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(issue_body.limits, "seconds", lambda name: 0)
    path = _lock_path(cwd, 7)
    path.parent.mkdir(parents=True, exist_ok=True)
    store = Store()
    with FileLock(str(path)), pytest.raises(Timeout):
        issue_body.rewrite(store, issue_body.BodyLocks(cwd), 7, _append("追記"))
    assert store.calls == []


# --- スプリント PR の「通した工程」の実行の行（#4735 の Task 13） ---


# --- Redmine の本文の NDF のまとまり（#5418）---


@pytest.mark.parametrize(
    "text",
    [
        "## 進行\n\n- [ ] a\n",
        "",
        "中身に </pre> と & と <b> と &lt; と &amp;lt;",
        "a\r\nb\r\n",
        "ndf-block-end record AAAAAAAAAAAAAAAA\nndf-block-begin record BBBBBBBBBBBBBBBB",
    ],
)
def test_encode_then_decode_returns_the_kind_and_the_text(text: str) -> None:
    block = issue_body.decode_block(issue_body.encode_block(text, "retro"))
    assert block == ("retro", text.replace("\r\n", "\n"))


def test_encoded_block_never_closes_the_pre_early_and_takes_a_new_nonce() -> None:
    encoded = issue_body.encode_block("x </pre> y")
    assert encoded.count("</pre>") == 1 and encoded.startswith("<pre>\n") and encoded.endswith("\n</pre>")
    assert issue_body.encode_block("x") != issue_body.encode_block("x")


def test_decode_reads_a_block_whose_line_ends_were_turned_into_crlf() -> None:
    crlf = issue_body.encode_block("a\nb", "record").replace("\n", "\r\n")
    assert issue_body.decode_block(crlf) == ("record", "a\nb")


@pytest.mark.parametrize(
    "text",
    [
        "<pre>\nndf-block-begin record AAAAAAAAAAAAAAAA\nx\nndf-block-end record BBBBBBBBBBBBBBBB\n</pre>",
        "<pre>\nndf-block-begin record AAAAAAAAAAAAAAAA\nx\nndf-block-end retro AAAAAAAAAAAAAAAA\n</pre>",
        "ndf-block-begin record AAAAAAAAAAAAAAAA\nx\nndf-block-end record AAAAAAAAAAAAAAAA",
        "人が書いた文",
    ],
)
def test_decode_ignores_marks_that_do_not_pair_up(text: str) -> None:
    assert issue_body.decode_block(text) is None
    assert issue_body.split_body(text) == (text, "", "")


def test_split_puts_a_human_addition_after_the_block_into_after() -> None:
    block = issue_body.encode_block("## 進行\n")
    split = issue_body.split_body(f"説明\n\n{block}\n\n追記\n")
    assert split == ("説明\n\n", "## 進行\n", "\n\n追記\n")
    assert issue_body.join_body(split) == f"説明\n\n\n\n追記\n\n{issue_body.SECTIONS_SEPARATOR}\n## 進行\n"


def test_split_uses_the_last_block_and_keeps_the_others_as_human_text() -> None:
    first, last = issue_body.encode_block("古い"), issue_body.encode_block("新しい")
    split = issue_body.split_body(f"a\n{first}\nb\n{last}\nc")
    assert (split.before, split.sections, split.after) == (f"a\n{first}\nb\n", "新しい", "\nc")


def test_join_of_a_body_without_a_block_is_the_human_text() -> None:
    assert issue_body.join_body(issue_body.split_body("説明だけ\n")) == "説明だけ\n"


def test_id_line_goes_before_the_kept_last_line() -> None:
    mark = "<!-- ndf-cross-review-finding: abc -->"
    got = issue_body.with_id_line(f"題\n\n本文\n{mark}\n", "id1", keep_last=mark)
    assert got.rstrip("\n").splitlines()[-1] == mark
    assert got.index(issue_body.id_line("id1")) < got.index(mark)
    assert issue_body.with_id_line("本文\n", "id1", keep_last=mark) == f"本文\n\n{issue_body.id_line('id1')}\n"


# --- 管理先ごとの今の振る舞い（退行テスト。#5418）---


@pytest.mark.parametrize("primary", [None, "github", "markdown"])
def test_github_bodies_read_and_patch_the_issue_whatever_the_primary_is(cwd: Path, primary: str | None) -> None:
    """`issues.primary` が未設定・`github`・`markdown` のどれでも、本文は今と同じ GitHub の Issue の読み書きになる。"""
    if primary is not None:
        (cwd / ".ndf").mkdir()
        (cwd / ".ndf" / "project.json").write_text(json.dumps({"issues": {"primary": primary}}), encoding="utf-8")
    store = Store(bodies={7: "元"})
    bodies = issue_body.GitHubBodies(Hub(store))  # type: ignore[arg-type]
    assert bodies.read(7) == "元"
    bodies.write(7, "新")
    assert store.calls == [("read", 7), ("write", 7)] and store.bodies[7] == "新"


# --- Redmine の本文の保存先（#5418 の Task 5。受け入れ条件 4）---


# 本文の中の、終わりのマーカーを持つセクションの見出しと、そのマーカー
SECTION, SECTION_END = "## 進行", "<!-- ndf:section-end -->"


def _replace_section(body: str, heading: str, content: str) -> str:
    """セクションを書き直す。無ければ末尾へ足す。"""
    block = f"{heading}\n\n{content}\n{SECTION_END}\n"
    start = body.find(f"{heading}\n")
    if start >= 0:
        return body[:start] + block + body[body.index(SECTION_END, start) + len(SECTION_END) + 1 :]
    return f"{body.rstrip()}\n\n{block}" if body.strip() else block


@dataclass
class Tracker:
    """偽の Redmine と、その本文の保存先。"""

    fake: fake_redmine.FakeRedmine
    bodies: issue_body.BodyStore
    locks: issue_body.BodyLocks

    def record(self, number: int, content: str) -> issue_body.Rewritten:
        """終わりのマーカーを持つセクションの書き方で `## 進行` を差し替える。"""
        return issue_body.rewrite(self.bodies, self.locks, number, _progress(content))

    def stored(self, number: int) -> issue_body.SplitBody:
        return issue_body.split_body(self.fake.issues[number]["description"])


def _progress(content: str) -> Any:
    return lambda body: _replace_section(body, SECTION, content)


@pytest.fixture
def tracker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tracker:
    """`ticket_io` が作る文脈だけを偽の Redmine へ向ける。ロックは一時ディレクトリに置く（git を起動しない）。"""
    monkeypatch.setattr(redmine, "available", lambda: True)
    monkeypatch.setattr(run_log, "_extra_secrets", [])
    tickets_read.reset_cache()
    main = tmp_path / "main"
    (main / ".git").mkdir(parents=True)
    tickets_world.project(main)
    world = tickets_world.World(tmp_path, main, fake_redmine.FakeRedmine(), None)  # type: ignore[arg-type]
    monkeypatch.setattr(tickets, "context_of", lambda main: world.context())
    monkeypatch.setattr(issue_body.places, "prepare_locks", lambda where: tmp_path / "locks")
    return Tracker(world.fake, issue_body.body_store(main, tickets.ticket_io), issue_body.BodyLocks(main))


HUMAN = "人が書いた説明 <b> & </pre>\n\n"


def test_a_first_record_is_appended_and_a_second_replaces_only_the_section(tracker: Tracker) -> None:
    tracker.fake.add(5, description=HUMAN)
    first = tracker.record(5, "- [ ] 要求")
    assert (first.wrote, first.settled, first.overwritten) == (True, True, ())
    assert tracker.stored(5) == (HUMAN, f"{SECTION}\n\n- [ ] 要求\n{SECTION_END}\n", "")
    tracker.record(5, "- [x] 要求")
    assert tracker.stored(5) == (HUMAN, f"{SECTION}\n\n- [x] 要求\n{SECTION_END}\n", "")
    # 同じ中身なら書かない
    assert tracker.record(5, "- [x] 要求").wrote is False
    assert tracker.fake.count("PUT", "/issues/5.json") == 2


@pytest.mark.parametrize(
    ("human", "kept"), [("", ""), ("\n \n", "\n \n"), ("改行で終わらない", "改行で終わらない\n"), ("末尾\n\n\n", "末尾\n\n\n")]
)
def test_the_first_record_starts_the_block_on_its_own_line(tracker: Tracker, human: str, kept: str) -> None:
    tracker.fake.add(5, description=human)
    tracker.record(5, "- [ ] 要求")
    split = tracker.stored(5)
    assert (split.before, split.after) == (kept, "")
    assert split.sections.startswith(SECTION)


def test_a_human_addition_after_the_block_stays_and_the_block_stays_single(tracker: Tracker) -> None:
    tracker.fake.add(5, description=HUMAN)
    tracker.record(5, "- [ ] 要求")
    tracker.fake.human_edit(5, tracker.fake.issues[5]["description"] + "\n\n人の追記")
    got = tracker.record(5, "- [x] 要求")
    split = tracker.stored(5)
    assert (split.before, split.after) == (HUMAN, "\n\n人の追記") and "- [x] 要求" in split.sections
    assert tracker.fake.issues[5]["description"].count("ndf-block-begin") == 1
    # 先に済んだ人の編集は上書きでない
    assert got.overwritten == ()


def test_only_the_last_of_two_blocks_is_replaced(tracker: Tracker) -> None:
    section = _replace_section("", SECTION, "- [ ] 要求")
    old, new = issue_body.encode_block(section), issue_body.encode_block(section)
    tracker.fake.add(5, description=f"前\n{old}\n間\n{new}\n後")
    tracker.record(5, "- [x] 要求")
    split = tracker.stored(5)
    assert (split.before, split.after) == (f"前\n{old}\n間\n", "\n後") and "- [x] 要求" in split.sections


def test_other_sections_and_a_separator_written_by_a_human_are_kept(tracker: Tracker) -> None:
    human = f"説明\n{issue_body.SECTIONS_SEPARATOR}\n写した行\n"
    tracker.fake.add(5, description=human)
    tracker.record(5, "- [ ] 要求")
    issue_body.rewrite(tracker.bodies, tracker.locks, 5, _append("\n## 受け入れ条件の確認\n\n表"))
    tracker.record(5, "- [x] 要求")
    split = tracker.stored(5)
    assert split.before == human and "- [x] 要求" in split.sections and "## 受け入れ条件の確認\n\n表" in split.sections


@pytest.mark.parametrize("recorded", [False, True])
def test_a_change_to_the_human_part_is_not_written(tracker: Tracker, recorded: bool) -> None:
    tracker.fake.add(5, description=HUMAN)
    if recorded:
        tracker.record(5, "- [ ] 要求")
    before, puts = tracker.fake.issues[5]["description"], tracker.fake.count("PUT", "/issues/5.json")
    with pytest.raises(ValueError, match="人が書いた部分"):
        issue_body.rewrite(tracker.bodies, tracker.locks, 5, lambda body: body.replace("説明", "解説"))
    assert tracker.fake.issues[5]["description"] == before and tracker.fake.count("PUT", "/issues/5.json") == puts


def test_text_glued_to_the_last_human_line_is_not_written(tracker: Tracker) -> None:
    tracker.fake.add(5, description="説明")
    with pytest.raises(ValueError, match="人が書いた部分"):
        issue_body.rewrite(tracker.bodies, tracker.locks, 5, lambda body: f"{body}の続き")
    assert tracker.fake.count("PUT", "/issues/5.json") == 0


def test_the_written_body_is_checked_without_another_read(tracker: Tracker) -> None:
    tracker.fake.add(5, description=HUMAN)
    checked: list[str] = []

    def verify(body: str) -> bool:
        checked.append(body)
        return "- [x] 要求" in body

    got = issue_body.rewrite(tracker.bodies, tracker.locks, 5, _progress("- [x] 要求"), verify=verify, retries=3)
    # 読む・書く・update_body の読み直しの 1 回だけ
    assert [m for m, path, _, _ in tracker.fake.requests if path == "/issues/5.json"] == ["GET", "PUT", "GET"]
    assert got.settled and checked[-1] == got.body == tracker.bodies.read(5)


def test_an_edit_between_the_read_and_the_write_is_reported_as_overwritten(tracker: Tracker) -> None:
    tracker.fake.add(5, description=HUMAN)

    def change(body: str) -> str:
        tracker.fake.human_edit(5, "人が画面で直した", user=8)
        return _replace_section(body, SECTION, "- [x] 要求")

    got = issue_body.rewrite(tracker.bodies, tracker.locks, 5, change)
    assert got.overwritten == (Overwrite(1, 8, fake_redmine.STAMP),)
    assert tracker.stored(5).before == HUMAN


def _ticket(description: str) -> Ticket:
    return Ticket.of({"number": 5, "description": description, "is_closed": False, "journals": []}, "2026-12-09T00:00:00+00:00")


@dataclass
class Reported:
    """上書きの報告を順に返す口。書いた本文はそのまま残る。"""

    reports: list[tuple[Overwrite, ...] | None]
    description: str = "説明\n"

    def ticket(self, number: int) -> Ticket:
        return _ticket(self.description)

    def update_body(self, number: int, description: str, read: Ticket) -> WriteResult:
        assert read.description == self.description
        self.description = description
        return WriteResult(number, body=description, overwritten=self.reports.pop(0))


A, B = Overwrite(1, 8, None), Overwrite(2, 9, None)


@pytest.mark.parametrize(
    ("reports", "merged"),
    [([(A,), (B,)], (A, B)), ([(), (B,)], (B,)), ([None, ()], None), ([(A,), None], (A,)), ([(), ()], ())],
)
def test_retries_gather_the_overwrites_and_keep_an_unknown_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reports: Any, merged: Any
) -> None:
    """2 回目の書き込みも、直前に書いた本文から始める。確かめられない（None）は、上書きが見つからないときだけ残る。"""
    monkeypatch.setattr(issue_body.places, "prepare_locks", lambda where: tmp_path)
    bodies = issue_body.RedmineBodies(Reported(list(reports)))
    got = issue_body.rewrite(
        bodies, issue_body.BodyLocks(tmp_path), 5, lambda body: f"{body}\n回", verify=lambda body: body.count("回") == 2, retries=1
    )
    assert (got.settled, got.overwritten) == (True, merged)


def test_read_many_keeps_the_order_and_marks_a_missing_ticket(tracker: Tracker) -> None:
    tracker.fake.add(5, description="五")
    tracker.fake.add(3, description="三")
    got = tracker.bodies.read_many([5, 4, 3])
    assert list(got.items()) == [(5, "五"), (4, None), (3, "三")]


def test_a_process_without_the_key_reads_the_copy_and_never_writes(tracker: Tracker, monkeypatch: pytest.MonkeyPatch) -> None:
    tracker.fake.add(5, description=HUMAN)
    tracker.record(5, "- [ ] 要求")
    text, sent = tracker.bodies.read(5), len(tracker.fake.requests)
    monkeypatch.setattr(redmine, "available", lambda: False)
    assert tracker.bodies.read(5) == text
    with pytest.raises(CopyUnavailable):
        tracker.bodies.read_many([6])
    with pytest.raises(WriteError, match="redmine-cli"):
        tracker.record(5, "- [x] 要求")
    assert len(tracker.fake.requests) == sent


@pytest.mark.parametrize("primary", [None, "github", "markdown"])
def test_body_store_is_github_unless_the_primary_is_redmine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, primary: str | None) -> None:
    (tmp_path / ".ndf").mkdir()
    (tmp_path / ".ndf" / "project.json").write_text(json.dumps({"issues": {"primary": primary}}), encoding="utf-8")
    monkeypatch.setattr(issue_body.Git, "remote_repo", lambda self: "o/r")
    make = issue_body.client
    monkeypatch.setattr(issue_body, "client", lambda: make("dummy"))
    got = issue_body.body_store(tmp_path, lambda main: pytest.fail("チケットの口を作った"))
    assert isinstance(got, issue_body.GitHubBodies) and got.hub.repo == "o/r"
