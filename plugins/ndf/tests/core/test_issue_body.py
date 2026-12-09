"""Issue の本文の書き換え: 進捗記録・クリーンアップの記録・確認の記録が共に通る関数（#4735 の受け入れ条件 10）。"""

from __future__ import annotations

import json
import subprocess
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from filelock import FileLock, Timeout

from ndf.adapters.github import Authored, GitHubError
from ndf.core import issue_body, requirements_docs, run_trailer_decide
from ndf.core.requirements_decide import Lookup, RequirementsError, parse_doc
from ndf.domains.loop import acceptance
from ndf.domains.records import cleanup_stage
from ndf.progress import records

RUN = "5d1c9e0a44b7"
REQUIREMENTS = "元の Issue: https://github.com/o/r/issues/1\n\n## 受け入れ条件\n\n- [ ] 条件\n".encode()
# 差し替える前の確認の表の読み出し（`no_tables` が差し替える）
PR_TABLES = records.pr_tables
PROGRESS = f"本文\n\n{records.ISSUE_SECTION}\n\n- [ ] クリーンアップ\n{records.SECTION_END}\n"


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


@pytest.fixture(autouse=True)
def no_tables(monkeypatch: pytest.MonkeyPatch) -> None:
    """PR の書き先の確認の表を空にする（要求仕様書の読み出しは `test_pr_tables_*` が確かめる）。"""
    monkeypatch.setattr(records, "pr_tables", lambda v, cwd: [])


# --- 進捗記録とクリーンアップの記録の振る舞い（退行テスト） ---


def test_progress_records_read_once_and_write_only_a_changed_body(cwd: Path) -> None:
    store = Store()
    items, errors = records.sync_records(_view([1]), cwd, lambda _: store)
    assert (items, errors) == ([{"kind": "issue", "number": 1, "changed": True}], [])
    assert store.calls == [("read", 1), ("write", 1)]
    store.calls.clear()
    items, errors = records.sync_records(_view([1]), cwd, lambda _: store)
    assert (items, errors) == ([{"kind": "issue", "number": 1, "changed": False}], [])
    assert store.calls == [("read", 1)]


@pytest.mark.parametrize("broken", ["broken_read", "broken_write"])
def test_progress_records_report_a_failed_target_and_continue(cwd: Path, broken: str) -> None:
    store = Store(**{broken: {1}})
    items, errors = records.sync_records(_view([1, 2], pr=3), cwd, lambda _: store)
    assert [(i["kind"], i["number"]) for i in items] == [("issue", 2), ("pr", 3)]
    assert len(errors) == 1 and str(errors[0]).startswith("issue #1 の進捗記録を書けない: ")


def test_progress_records_report_a_store_that_cannot_be_made(cwd: Path) -> None:
    def make(_: Path) -> Store:
        raise GitHubError("認証が無い")

    items, errors = records.sync_records(_view([1]), cwd, make)
    assert (items, [str(e) for e in errors]) == ([], ["進捗記録を書けない: 認証が無い"])


def test_cleanup_record_reports_a_failed_write(cwd: Path) -> None:
    store = Store(bodies={1: PROGRESS}, broken_write={1})
    got = cleanup_stage.record_cleanup_stage(Hub(store), [10], cwd)  # type: ignore[arg-type]
    assert [(i["issue"], i["result"]) for i in got] == [(1, "failed")]
    assert store.calls == [("read", 1), ("write", 1)]


def test_a_batch_resolves_the_lock_folder_once(cwd: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 番号ごとに求めると、対象の件数だけ保存先の用意が増える
    resolved: list[Path] = []
    original = issue_body.places.prepare_locks

    def prepare_locks(where: Path) -> Path:
        resolved.append(where)
        return original(where)

    monkeypatch.setattr(issue_body.places, "prepare_locks", prepare_locks)
    store = Store()
    assert records.sync_records(_view([1, 2], pr=3), cwd, lambda _: store)[1] == []
    assert len(resolved) == 1

    class TwoIssues(Hub):
        def nodes(self, numbers: Any, node: str, fields: str) -> dict[int, dict]:
            return {n: {"closingIssuesReferences": {"nodes": [{"number": 1}, {"number": 2}]}} for n in numbers}

    resolved.clear()
    assert len(cleanup_stage.record_cleanup_stage(TwoIssues(store), [10], cwd)) == 2  # type: ignore[arg-type]
    assert len(resolved) == 1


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


def test_the_three_writers_take_the_same_lock_and_keep_each_others_sections(
    cwd: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # 確認の記録・進捗記録・クリーンアップの記録が同じ本文を書き換えても、どの内容も残る
    store = Watched(bodies={1: "## 受け入れ条件\n\n- [ ] 条件\n"}, cwd=cwd)
    monkeypatch.setattr(acceptance, "read_body", lambda _cwd, n: store.read(n))
    monkeypatch.setattr(acceptance, "write_body", lambda _cwd, n, body: store.write(n, body))
    stages = [SimpleNamespace(name="クリーンアップ")]
    view: Any = SimpleNamespace(
        rows={}, snap=SimpleNamespace(mode="standard", stages=stages), context=lambda: {"issues": [1]}, last_pr=lambda: None
    )
    assert records.sync_records(view, cwd, lambda _: store)[1] == []
    doc = parse_doc("issues/1/requirements.md", REQUIREMENTS, source="worktree", commit=None, repo="o/r")
    monkeypatch.setattr(acceptance, "find_docs", lambda _cwd, ns, base: {1: doc})
    record = SimpleNamespace(
        cwd=cwd, issue=1, run=RUN, criteria_digest=doc.criteria_digest, base=None, pre_merge=["1=pytest"], post_release=[]
    )
    assert acceptance._record(record)["status"] == "ok"  # type: ignore[arg-type]
    assert cleanup_stage.record_cleanup_stage(Hub(store), [10], cwd)[0]["result"] == "recorded"  # type: ignore[arg-type]
    assert store.unlocked == []
    assert [kind for kind, _ in store.calls].count("write") == 3
    for kept in (
        "## 受け入れ条件\n",
        records.ISSUE_SECTION,
        "- [x] クリーンアップ",
        f"| 1 | マージ前 | pytest | {doc.criteria[0].digest} |",
    ):
        assert kept in store.bodies[1]


@pytest.mark.parametrize("cause", ["busy", "unusable"])
@pytest.mark.parametrize("writer", ["progress", "cleanup"])
def test_an_unavailable_lock_is_reported_per_target_without_touching_the_body(
    cwd: Path, monkeypatch: pytest.MonkeyPatch, writer: str, cause: str
) -> None:
    monkeypatch.setattr(issue_body.limits, "seconds", lambda name: 0)
    store = Store(bodies={1: PROGRESS})
    if cause == "busy":
        held: Any = FileLock(str(_lock_path(cwd, 1)))
    else:
        (cwd / ".ndf").write_text("ディレクトリを作れない")
        held = nullcontext()
    with held:
        if writer == "progress":
            errors = records.sync_records(_view([1]), cwd, lambda _: store)[1]
            assert len(errors) == 1 and str(errors[0]).startswith("issue #1 の進捗記録を書けない: ")
        else:
            got = cleanup_stage.record_cleanup_stage(Hub(store), [10], cwd)  # type: ignore[arg-type]
            assert got[0]["result"] == "failed"
    assert store.calls == []


# --- スプリント PR の「通した工程」の実行の行（#4735 の Task 13） ---


def test_the_pr_section_puts_the_run_lines_before_the_stage_lines(cwd: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tables = [(1, "issues/1/requirements.md"), (2, "issues/2/requirements.md")]
    monkeypatch.setattr(records, "pr_tables", lambda v, cwd: tables)
    finished = records.model.RowState(records.FINISHED, 1, datetime(2026, 11, 29, 1, 0, tzinfo=timezone.utc))
    view = _view([1, 2], pr=3, stages=[SimpleNamespace(name="要求")])
    view.rows = {"要求": finished}
    store = Store()
    assert records.sync_records(view, cwd, lambda _: store)[1] == []
    body = store.bodies[3]
    assert f"{records.PR_SECTION}\n\n{run_trailer_decide.run_lines([1, 2], tables, RUN, 'standard')}\n\n- 要求 — 2026-11-29 10:00\n" in body
    assert run_trailer_decide.parse_trailer(body) == run_trailer_decide.Trailer((1, 2), tuple(tables), RUN, "standard")
    # 工程の表を書く課題の本文には、実行の行を書かない
    assert run_trailer_decide.parse_trailer(store.bodies[1]) is None


def test_a_pr_without_tables_writes_the_run_lines(cwd: Path) -> None:
    store = Store()
    assert records.sync_records(_view([1], pr=3, mode="legacy-refactor"), cwd, lambda _: store)[1] == []
    assert run_trailer_decide.parse_trailer(store.bodies[3]) == run_trailer_decide.Trailer((1,), (), RUN, "legacy-refactor")


def test_tables_that_cannot_be_read_stop_only_the_pr_target(cwd: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(v: Any, cwd: Path) -> list[tuple[int, str]]:
        raise RequirementsError("precondition", "起点が無い")

    monkeypatch.setattr(records, "pr_tables", broken)
    store = Store()
    items, errors = records.sync_records(_view([1], pr=3), cwd, lambda _: store)
    assert [(i["kind"], i["number"]) for i in items] == [("issue", 1)]
    assert [str(e) for e in errors] == ["pr #3 の進捗記録を書けない: 起点が無い"]
    assert ("read", 3) not in store.calls


def test_pr_tables_read_the_requirements_once_for_the_issues(cwd: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    doc = parse_doc("issues/1/requirements.md", REQUIREMENTS, source="worktree", commit=None, repo="o/r")
    calls: list[tuple[list[int], dict[str, Any]]] = []

    def lookup(numbers: Any, **place: Any) -> Lookup:
        calls.append((list(numbers), place))
        return Lookup({1: doc}, (2,))

    monkeypatch.setattr(requirements_docs, "lookup", lookup)
    monkeypatch.setattr(records, "_place", lambda cwd: {"root": cwd, "repo": "o/r", "base": "main", "remote": "origin"})
    # 要求仕様書の無い Issue は確認の表を持たない
    assert PR_TABLES(_view([2, 1], pr=3), cwd) == [(1, "issues/1/requirements.md")]
    assert [numbers for numbers, _ in calls] == [[1, 2]]


def test_pr_tables_of_legacy_refactor_read_nothing(cwd: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(requirements_docs, "lookup", lambda *a, **k: pytest.fail("要求仕様書を読んだ"))
    monkeypatch.setattr(records, "_place", lambda cwd: pytest.fail("読む場所を求めた"))
    assert PR_TABLES(_view([1], pr=3, mode="legacy-refactor"), cwd) == []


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
