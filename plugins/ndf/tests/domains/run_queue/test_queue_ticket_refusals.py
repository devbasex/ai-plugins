"""見回り・判断の反映・止まりの捌き・運用の Issue の操作・健全さの見張りの、人が読む文の番号（#7220）: 管理先が Redmine ならチケットを `#R番号`、
PR を `#番号` で書き、JSON の番号と名前は変えない。管理先が GitHub の文は変わらない。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import events, health, observe, open_pulls, settle, shape
from ndf.domains.run import flow

from . import test_queue_health
from .test_queue_cli import repo  # noqa: F401 フィクスチャ
from .test_queue_health import Watching, _observe, _row
from .test_queue_operations import ALL_DONE, Tracker, _command
from .test_queue_plan import MAIN, Fake, _close, answer  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_release_run import Releasing
from .test_queue_ticket_marks import _declare, _entry

KINDS = pytest.mark.parametrize(("kind", "mark"), [("redmine", "#R"), ("github", "#")])


class Failing(Fake):
    """本文の追記・閉じる・依存の追加が失敗する偽の外の口。"""

    def close(self, *_args: Any) -> Any:
        raise RuntimeError("502")

    append = block = close


def _settled(world: Fake, entry: dict[str, Any], wish: str = "", **over: Any) -> list[str]:
    wishes = [{"text": wish}] if wish else []
    return settle.settle_answer(world, MAIN, entry, {"answer": answer(**over)}, wishes)  # type: ignore[arg-type]


@KINDS
def test_判断の反映の失敗の理由は_チケットを管理先の書き方で_PR_を番号だけで書く(kind: str, mark: str) -> None:
    entry = _entry(kind, running=[6, 7], **{open_pulls.PLANNED: [{"pr": 70, "why": "人の PR"}], shape.PARENTS: [8]})
    close = [{"issue": n, "why": "done", "evidence": "済み"} for n in (1, 70)]
    errors = _settled(
        Failing([]),
        entry,
        queue=[8],
        close=close,
        approvals=[{"issue": 3, "approved": True, "reason": "良い"}],
        merge=[{"issues": [5, 6, 7], "title": "題", "body": "本文", "evidence": "同じ"}],
        blocked_by=[{"issue": 4, "by": 9}],
        append=[{"issue": 2, "text": "補足"}],
        wait_human=[{"issue": 10, "work": "認証する"}],
    )
    for text in (
        f"{mark}1 を閉じられない: 502",
        "#70 は計画で流す PR なので閉じない",
        f"{mark}3 への承認の回答は、承認を待っていないか人の要望が {mark}3 を挙げていない",
        f"{mark}6, {mark}7 は流しているのでまとめない",
        f"{mark}4 の blocked by に {mark}9 を足せない: 502",
        f"{mark}2 の本文に追記できない: 502",
        f"{mark}8 は子の Issue を持ち",
        f"{mark}10 を人の作業待ちにする回答は、人の要望が {mark}10 を挙げていない",
    ):
        assert any(e.startswith(text) for e in errors), (text, errors)


@KINDS
def test_まだ出さないの条件の_Issue_を読めない理由は_管理先の書き方で書き_残す番号は変えない(kind: str, mark: str) -> None:
    class Unread(Fake):
        def issue_closed(self, main: str, number: int) -> bool:
            raise RuntimeError("502")

    waiting = shape.release_row("patch", shape.WAITING, approval={"version": "12.2.1", "pr": "https://github.com/o/r/pull/19"})
    entry = _entry(kind, **{shape.RELEASE_RUN: waiting})
    errors = _settled(Unread([]), entry, "12.2.1 は #12 が閉じるまで出さない", release=None, release_answered=True, release_until=12)
    assert f"「まだ出さない」に添えた条件の {mark}12 が閉じたかを読めない: 502" in errors
    assert entry[shape.RELEASE_STOP]["until"] == 12


@KINDS
def test_止まりの捌きの理由と閉じる根拠は_管理先の書き方で書き_番号の値は変えない(kind: str, mark: str) -> None:
    world, entry = Fake([]), _entry(kind, stuck=[{"issue": 1, "state": flow.STOPPED, "step": "s", "reason": "r"}])
    split = {"issue": 1, "action": "split", "reason": "広い", "issues": [{"title": "題", "body": "本文"}]}
    errors = _settled(
        world,
        entry,
        ask=[{"issue": 1, "question": "q", "why": "approval"}],
        stuck=[split, {"issue": 2, "action": "retry", "reason": "直る"}],
        decide=[{"issue": 3, "condition": "decide: 色", "choice": "赤", "reason": "指針"}],
        stocktake=[{"issue": 4, "choice": "反映しない", "reason": "必要"}],
    )
    for text in (
        f"{mark}1 は止まった Issue なので人に問わず",
        f"{mark}2 は止まった Issue に無い",
        f"{mark}3 の「decide: 色」は条件待ちの決まっていない",
        f"{mark}4 は棚卸しの判断待ちに無い",
    ):
        assert any(e.startswith(text) for e in errors), (text, errors)
    assert [(c[1], c[3]) for c in world.calls if c[0] == "close"] == [(1, f"範囲が大きいので {mark}900 に分けた: 広い")]


@KINDS
def test_見回りの出来事は_チケットを管理先の書き方で書き_計画の番号と事象の名前は変えない(kind: str, mark: str) -> None:
    world, entry = Fake([]), _entry(kind, running=[1, 2, 70], **{open_pulls.PLANNED: [{"pr": 70, "why": "人の PR"}]})
    world.states = {1: (flow.STOPPED, "test", "落ちた"), 2: (flow.PARTIAL, None, "残り"), 70: (flow.STOPPED, "test", "落ちた")}
    world.code_left = lambda main, numbers: {2: 3}
    world.kept_trees = [{"issue": 5, "name": "run/5", "worktrees": ["/w/5"], "reason": "未保存の変更がある"}]
    happened = observe.observe_repo(world, MAIN, entry, None)  # type: ignore[arg-type]
    assert [e.split(" ")[0] for e in happened if "止まった" in e or "続きがある" in e] == [f"{mark}2", f"{mark}1", "#70"]
    assert [s["issue"] for s in entry["stuck"]] == [1, 70]
    (asked,) = entry[shape.ESCALATED]
    assert (asked["issue"], asked["what"]) == (5, "run/5") and asked["reason"].startswith(f"Issue {mark}5 は閉じた")
    entry.update(queue=[], last={shape.INSIDE: []}, **{shape.INSIDE: [11]})
    assert observe.new_in_scope(entry) == [f"流してよい範囲に新しい Issue: {mark}11"]
    state: dict[str, Any] = {"repos": {MAIN: entry}}
    events.note_escalated(state, MAIN, [])
    assert [e["name"] for e in state["events"]] == ["#5"]


@KINDS
def test_失敗した版上げの理由が挙げる_PR_は_管理先によらず番号だけで書く(kind: str, mark: str) -> None:
    world, entry = Releasing([], []), _entry(kind, release_run=shape.release_row("patch", shape.FAILED, "#70 のマージが落ちた"))
    world.merged, world.left = {70}, ["タグ"]
    observe.observe_repo(world, MAIN, entry, None)  # type: ignore[arg-type]
    assert entry[shape.RELEASE_RUN]["reason"].startswith("#70 はマージ済みだが")


@KINDS
def test_運用の_Issue_の操作の結果は_管理先の書き方で書く(repo: Path, kind: str, mark: str) -> None:  # noqa: F811
    _declare(repo, kind)
    for tracker, argv, status in (
        (Tracker(ALL_DONE), ("--done", "123"), "ok"),
        (Tracker(ALL_DONE.replace("- [x] 一覧", "- [ ] 一覧")), ("--done", "123"), "stopped"),
        (Tracker(), ("--step-done", "123", "--steps", "1", "--result", "済み"), "ok"),
        (Tracker(), ("--step-done", "123", "--steps", "99", "--result", "済み"), "stopped"),
        (Tracker(), ("--later", "123"), "stopped"),
    ):
        got = _command(repo, tracker, *argv)
        assert (got["status"], got["summary"].split(" ")[0]) == (status, f"{mark}123")


@KINDS
def test_健全さの見張りの文は_管理先の書き方で書き_起票した番号の値は変えない(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, kind: str, mark: str
) -> None:
    _declare(tmp_path, kind)
    monkeypatch.setattr(test_queue_health, "MAIN", str(tmp_path))
    world, entry = Watching(_row(764)), _entry(kind)
    (event,) = _observe(world, entry)
    said = [entry[health.KEY]["said"]]
    for closed in (False, True, True):
        world.closed |= {901} if closed else set()
        _observe(world, entry)
        said.append(entry[health.KEY]["said"])
    assert f"Issue {mark}901 を作った" in event
    for text, want in zip(said, ("を作った", "が開いている", "が閉じたので", "の直しが入った後"), strict=True):
        assert f"{mark}901 {want}" in text
    assert 901 in entry[shape.DISCOVER_RANKS]
