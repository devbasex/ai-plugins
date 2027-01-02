"""棚卸しが、前回見てから変わっていない Issue・判断待ち・操作だけかの判定・`human:` の行を AI に渡さない（#8167）。"""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

import git_sandbox
import pytest
from ndf.domains.ask import store
from ndf.domains.backlog import state
from ndf.domains.queue import referee, shape, stocktake_asks, stocktake_run, stocktake_seen, take_ready
from ndf.domains.run import operation, start_conditions, trackers

from .test_queue_stocktake_material import HUMAN, Board, board  # noqa: F401 fixture も持ち込む
from .test_queue_stocktake_wanted import FROM_GUEST, ME, MINE, Issues

OTHER_ISSUE = 2
EARLIER = {"issue": MINE, "action": stocktake_asks.EARLIER, "reason": "利用先が待つ"}


@pytest.fixture(autouse=True)
def _mine(board: Board, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """本人の Issue 1 件を置く。ラベルを付ける口は、付けるよう求められた番号を `labeled` に残す。

    見積の記録が 1 件も無いと、見積の無い Issue を候補に集めない。場面に無い Issue の見積を置き、差分に当たらない Issue も、
    起点の後に作られて見積が無いことで候補に入るようにする。"""
    board.add(MINE)
    state.write(state.state_dir(board.main, "example/app"), "backlog-estimates", {"99": {"number": 99}})
    board.labeled = []  # type: ignore[attr-defined]

    def label(numbers: Collection[int]) -> Any:
        board.labeled.append(sorted(numbers))  # type: ignore[attr-defined]
        return stocktake_run.stocktake_operations.Labeled([])

    monkeypatch.setattr(stocktake_run, "label_of", lambda *_args: label)


def _advance(board: Board, subject: str, text: str = "変えた") -> None:  # noqa: F811
    """デフォルトブランチを 1 コミット進める。"""
    (board.main / "README").write_text(text, encoding="utf-8")
    git_sandbox.sh(board.main, "add", ".")
    git_sandbox.sh(board.main, "commit", "-q", "--allow-empty", "-m", subject, identity=True)
    board.head = git_sandbox.sh(board.main, "rev-parse", "HEAD").strip()


def _again(board: Board, ranks: Collection[int] = (), entry: Any = None) -> dict[str, Any]:  # noqa: F811
    """次のデフォルトブランチの先頭で、もう一度棚卸しを流す。"""
    board.stocktakes.clear()
    _advance(board, "別の変更")
    return board.run("HEAD~1", list(ranks), entry=entry)


def test_前回見てから変わっていない_Issue_だけなら_AI_を呼ばない(board: Board) -> None:  # noqa: F811
    board.run("HEAD~1", [])
    assert [r["number"] for r in board.candidates()] == [MINE]
    row = _again(board)
    assert board.stocktakes == [] and row["error"] is None and "1 件は AI に渡さなかった" in row["summary"]


@pytest.mark.parametrize(
    "changed",
    [{"title": "新しい題"}, {"body": "新しい本文"}, {"milestone": "01"}, {"labels": ["急ぎ"]}],
    ids=["題名", "本文", "マイルストーン", "ラベル"],
)
def test_要約値の欄が_1_つでも変わった_Issue_は_また渡す(board: Board, changed: dict[str, Any]) -> None:  # noqa: F811
    board.add(OTHER_ISSUE)
    board.run("HEAD~1", [])
    board.rows[MINE].update(changed)
    _again(board, [MINE] if "milestone" in changed else [])
    assert [r["number"] for r in board.candidates()] == [MINE]


def test_マイルストーンの付け替えだけでも要約値が変わる() -> None:
    issue = {"title": "題", "body": "", "state": "open", "milestone": None, "labels": []}
    assert stocktake_seen.issue_digest(issue) != stocktake_seen.issue_digest({**issue, "milestone": "01"})


def test_確かめの結果の章と_レフェリーが判断待ちに決めた行だけが増えた_Issue_は渡さない(board: Board) -> None:  # noqa: F811
    board.rows[MINE]["body"] = "前書き\n\n## 着手の条件\n\n- check: 画面を見る\n"
    board.run("HEAD~1", [])
    decided = referee._stocktake_line(EARLIER, stocktake_asks.EARLIER, "利用先が待つ")
    board.rows[MINE]["body"] += f"\n{start_conditions.RESULTS_HEADING}\n\n- 通った\n\n## 進行\n\n{decided}\n"
    _again(board)
    assert board.stocktakes == []
    board.rows[MINE]["body"] += "- 人が書いた行\n"
    _again(board)
    assert [r["number"] for r in board.candidates()] == [MINE]


def test_変わっていなくても_差分のパスか件名に当たるか番号を渡された_Issue_は渡す(board: Board) -> None:  # noqa: F811
    board.add(OTHER_ISSUE, body="guide.txt を直す")
    board.run("HEAD~1", [])
    _again(board, [MINE])
    assert [r["number"] for r in board.candidates()] == [MINE]
    board.stocktakes.clear()
    _advance(board, f"直す (#{MINE})")
    board.run("HEAD~1", [])
    assert [r["number"] for r in board.candidates()] == [MINE]
    board.stocktakes.clear()
    (board.main / "guide.txt").write_text("1", encoding="utf-8")
    _advance(board, "パスに当たる変更")
    board.run("HEAD~1", [])
    assert [r["number"] for r in board.candidates()] == [OTHER_ISSUE]


def test_変わっていない_Issue_は候補の上限に数えない(board: Board) -> None:  # noqa: F811
    numbers = range(10, 21)
    board.tracker.writers = {**Issues.writers, **{n: [ME] for n in numbers}}
    del board.rows[MINE]
    for number in numbers:
        board.add(number)
    board.run("HEAD~1", [])
    first = [r["number"] for r in board.candidates()]
    _again(board)
    assert len(first) == 10 and [r["number"] for r in board.candidates()] == [n for n in numbers if n not in first]


def test_確かめ待ちの_Issue_は本文を渡さず_本文が同じまま承認されたらまた渡す(board: Board) -> None:  # noqa: F811
    board.add(FROM_GUEST, body="ほかの人の本文")
    board.run("HEAD~1", [])
    shown = {r["number"]: r for r in board.candidates()}
    assert shown[FROM_GUEST]["result"] == "waiting" and "ほかの人の本文" not in board.stocktakes[0]
    _again(board)
    assert board.stocktakes == []
    board.tracker.writers = {**Issues.writers, FROM_GUEST: [ME]}
    _again(board)
    assert [(r["number"], r["result"]) for r in board.candidates()] == [(FROM_GUEST, "readable")]


@pytest.mark.parametrize("more", [{"blocked": "読めない"}, {"wanted": [FROM_GUEST]}], ids=["止まった", "確かめへ回せなかった"])
def test_判断を反映できなかった棚卸しの_Issue_は_次にまた渡す(
    board: Board,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    more: dict[str, Any],
) -> None:
    board.add(FROM_GUEST)
    monkeypatch.setattr(stocktake_run.issue_gate, "is_on", lambda _main: True)
    failed = stocktake_run.stocktake_wanted.Admitted([], note="届かない")
    monkeypatch.setattr(stocktake_run, "admit_of", lambda *_args: lambda _wanted: failed)
    board.answer = more
    board.run("HEAD~1", [])
    _again(board)
    assert FROM_GUEST in [r["number"] for r in board.candidates()]


def test_同じ_Issue_の同じ種類の判断待ちは_変わるまで渡し直さない(board: Board) -> None:  # noqa: F811
    board.answer = {"pending": [EARLIER]}
    assert board.run("HEAD~1", [MINE])["pending"] == [EARLIER]
    row = _again(board, [MINE])
    assert row["pending"] == [] and "渡し直さなかった" in row["summary"]
    later = {**EARLIER, "action": stocktake_asks.LATER}
    board.answer = {"pending": [EARLIER, later]}
    assert _again(board, [MINE])["pending"] == [later]
    board.rows[MINE]["body"] = "新しい本文"
    assert _again(board, [MINE])["pending"] == [EARLIER, later]


def test_やらないの判断待ちは_オーナーへの質問なので除かない(board: Board) -> None:  # noqa: F811
    wont = {**EARLIER, "action": stocktake_asks.WONT_DO}
    board.answer = {"pending": [wont]}
    board.run("HEAD~1", [MINE])
    assert _again(board, [MINE])["pending"] == [wont]


def test_決まっていない判断待ちの_Issue_は_回答に載らなくても本人に付けない(
    board: Board,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.undo()
    monkeypatch.setenv("NDF_STATE_HOME", str(board.main.parent / "state"))
    monkeypatch.setattr(trackers, "open_tracker", lambda *_args: board.tracker)
    skipped: list[set[int]] = []

    def take(_tracker: Any, _main: Any, _env: Any, skip: Collection[int], _held: Any) -> take_ready.Assigned:
        skipped.append(set(skip))
        return take_ready.Assigned([])

    monkeypatch.setattr(take_ready, "take_ready", take)
    main = str(board.main)
    stocktake_asks.keep_stocktake_question(
        main, {"issue": OTHER_ISSUE, "action": stocktake_asks.WONT_DO, "reason": "不要", "depth": "diff"}, "https://example.com/2"
    )
    assert store.ask_folder(main).is_dir()
    entry = {**shape.new_entry(), shape.STOCKTAKE_PENDING: [{**EARLIER, "depth": "diff"}]}
    stocktake_run.assign_of(board.main, None, entry)({9}, ())
    assert skipped == [{MINE, OTHER_ISSUE, 9}]


def test_操作だけかの前回の判定を使い_AI_に見分けさせない(board: Board, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(operation, "HANDS_OVER", True)
    board.add(OTHER_ISSUE)
    board.tracker.writers = {**Issues.writers, OTHER_ISSUE: [ME]}
    board.answer = {"operations": [MINE]}
    board.run("HEAD~1", [])
    assert "操作だけかを見分けない" not in board.stocktakes[0]
    board.answer = {}
    _again(board, [MINE, OTHER_ISSUE])
    assert f"操作だけかを見分けない: {MINE}, {OTHER_ISSUE}\n" in f"{board.stocktakes[0]}\n"
    _again(board)  # AI を呼ばない回も、前回の判定でラベルを付ける
    assert board.stocktakes == [] and board.labeled == [[MINE]] * 3  # type: ignore[attr-defined]
    board.rows[MINE]["body"] = "新しい本文"
    _again(board, [MINE])
    assert "操作だけかを見分けない" not in board.stocktakes[0] and board.labeled[-1] == []  # type: ignore[attr-defined]


def test_人の行は_文もデフォルトブランチの先頭も変わっていなければ渡さない(board: Board, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    rows = [{"issue": MINE, "text": HUMAN}]
    monkeypatch.setattr(stocktake_run.stocktake_unneeded, "open_human_rows", lambda _entry: list(rows))
    board.run("HEAD~1", [], entry=shape.new_entry())
    assert HUMAN in board.stocktakes[0]
    board.stocktakes.clear()
    rows.append({"issue": MINE, "text": "human: 別の画面を見る"})
    board.run("HEAD~1", [MINE], entry=shape.new_entry())
    assert HUMAN not in board.stocktakes[0] and "別の画面を見る" in board.stocktakes[0]
    _again(board, entry=shape.new_entry())  # 候補は無くても、先頭が進んだので前提を見させる
    assert HUMAN in board.stocktakes[0] and board.candidates_text() == "なし"
    board.stocktakes.clear()
    board.run("HEAD~1", [], entry=shape.new_entry())
    assert board.stocktakes == []
