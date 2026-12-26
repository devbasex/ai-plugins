"""Issue のテーマの組（#7231）: 分けた元・親子・待つ相手・題の「<名前> n/m」からスクリプトが組を作り、決まらない Issue だけを AI に問う。
済み・残り・日付を計画と判断の材料と `--status` に載せる。"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.queue import closed_themes, judge_diff, plan, shape, status, themes
from ndf.domains.run import record

from .test_queue_plan import MAIN, Fake, answer

REPO = "o/r"


def issue(
    number: int, title: str, body: str = "", closed: Optional[str] = None, parent: Optional[int] = None, **over: Any
) -> dict[str, Any]:
    """Issue の一覧の 1 件（REST の行）。`closed` は閉じた日。"""
    return {
        "number": number,
        "title": title,
        "body": body,
        "state": "closed" if closed else "open",
        "created_at": "2026-12-20T00:00:00Z",
        "closed_at": f"{closed}T00:00:00Z" if closed else None,
        "updated_at": "2026-12-26T00:00:00Z",
        "html_url": f"https://github.com/{REPO}/issues/{number}",
        "parent_issue_url": f"https://api.github.com/repos/{REPO}/issues/{parent}" if parent else None,
        **over,
    }


def split(origin: int) -> str:
    return f"作ること\n\n## 分けた元\n\n#{origin} から分けた（2/3）。この Issue だけでマージできる形で作る。\n"


def after(*numbers: int) -> str:
    return "## 着手の条件\n\n" + "".join(f"- [ ] after: #{n}\n" for n in numbers)


def themed(issues: Iterable[dict[str, Any]], **over: Any) -> dict[str, Any]:
    """Issue の行からテーマを作った後の計画のリポジトリ。"""
    entry = {**shape.new_entry(), "name": REPO, **over}
    themes.put_themes(entry, [themes.theme_row(i, REPO) for i in issues])
    return entry


def lefts(entry: dict[str, Any]) -> list[list[int]]:
    return [theme["left"] for theme in entry[shape.THEMES]]


def unknown(entry: dict[str, Any], *numbers: int) -> list[int]:
    found: list[int] = themes.theme_material(entry, [{"number": n} for n in numbers])[themes.UNKNOWN]
    return found


def plan_of_issue() -> list[dict[str, Any]]:
    """#7231 の表の計画（2026-12-26 の nd-factory）。親 #1 は、いくつものテーマの子を持つ改修のまとめ。"""
    panels = [issue(100 + n, f"パネルの配置 {n}/8: 作り", closed=f"2026-12-{min(20 + n, 24)}", parent=1) for n in range(1, 9)]
    panels += [issue(110 + n, f"パネルの配置 {9 + n}: 作り", closed="2026-12-23", parent=1) for n in range(29)]
    stopped = [issue(152, "パネルの配置 8/8 の 4: 使わなくなった欄のコードを消す", parent=1)]
    stopped += [issue(n, "文言と設計書を直す", split(152) + after(152)) for n in (153, 154, 155)]
    runtime = [issue(200 + n, f"nd ランタイムの分割 {n}/4: 作り", closed="2026-12-22" if n == 1 else None) for n in range(1, 5)]
    terminal = [issue(300 + n, f"ターミナルパネル {n}/4: 作り", after(300 + n - 1) if n > 1 else "", parent=1) for n in range(1, 5)]
    rest = [issue(400 + n, f"PC を休ませる {n}/6: 作り", closed="2026-12-23" if n < 3 else None) for n in range(1, 7)]
    toggles = [issue(500 + n, f"フィーチャートグル（nd-factory） {n}/5: 作り", closed="2026-12-22" if n < 5 else None) for n in range(1, 6)]
    return [
        issue(1, "フロントの改修のまとめ"),
        issue(2, "配色を選べるようにする", parent=1),
        *panels,
        *stopped,
        *runtime,
        *terminal,
        *rest,
        *toggles,
    ]


def test_Issue_の表の計画から_テーマごとの組と済みと残りの数が出る() -> None:
    entry = themed(plan_of_issue())
    counts = {t["name"]: (t["done"], len(t["left"])) for t in entry[shape.THEMES]}
    assert counts == {
        "フロントの改修のまとめ": (0, 2),
        "パネルの配置": (37, 4),
        "nd ランタイムの分割": (1, 3),
        "ターミナルパネル": (0, 4),
        "PC を休ませる": (2, 4),
        "フィーチャートグル（nd-factory）": (4, 1),
    }


def test_テーマの行に_始めた日と最後に進んだ日が載り_人の指示は空で用意する() -> None:
    entry = themed([issue(1, "棚 1/2", closed="2026-12-24", created_at="2026-12-19T00:00:00Z"), issue(2, "棚 2/2")])
    assert entry[shape.THEMES] == [
        {
            "issue": 1,
            "name": "棚",
            "done": 1,
            "left": [2],
            "started_at": "2026-12-19T00:00:00Z",
            "advanced_at": "2026-12-24T00:00:00Z",
            "instructed_at": None,
            "instruction": None,
        }
    ]


@pytest.mark.parametrize(
    "pair",
    [
        [issue(1, "甲"), issue(2, "乙", split(1))],
        [issue(1, "甲"), issue(2, "乙", parent=1)],
        [issue(1, "甲"), issue(2, "乙", after(1))],
        [issue(1, "棚 1/2: 甲"), issue(2, "棚 2/2（続き）: 乙")],
    ],
    ids=["分けた元", "親子", "after", "題"],
)
def test_つながりからテーマが決まる_Issue_は_AI_に問わず_決まらない_Issue_だけを問う(pair: list[dict[str, Any]]) -> None:
    entry = themed([*pair, issue(3, "丙")])
    assert lefts(entry) == [[1, 2]]
    assert unknown(entry, 1, 2, 3) == [3]


def test_blocked_by_の相手は_閉じて読めなくなった後も同じテーマに数える() -> None:
    rows = [issue(1, "甲"), issue(2, "乙")]
    fact = {"issue": 2, "title": "乙", "closed": False, "blocked_by": [{"repo": REPO, "number": 1}, {"repo": "o/other", "number": 9}]}
    entry = themed(rows, facts=[fact])
    assert lefts(entry) == [[1, 2]]
    entry[shape.FACTS] = [{**fact, "blocked_by": []}]
    themes.put_themes(entry, [themes.theme_row(i, REPO) for i in [issue(1, "甲", closed="2026-12-25"), rows[1]]])
    assert [(t["done"], t["left"]) for t in entry[shape.THEMES]] == [(1, [2])]


def test_待つ相手が_2_つのテーマにまたがる_Issue_は決めずに問う_テーマどうしもつながない() -> None:
    series = [issue(n, title) for n, title in ((1, "棚 1/2"), (2, "棚 2/2"), (3, "窓 1/2"), (4, "窓 2/2"))]
    entry = themed([*series, issue(5, "両方を使う", after(2, 4))])
    assert lefts(entry) == [[1, 2], [3, 4]]
    assert unknown(entry, 1, 2, 3, 4, 5) == [5]


def test_ほかの_Issue_の説明に出る分けた元と_日付のような題は_つながりにしない() -> None:
    body = "経緯: #1 から分けた #7 の続きを待つ（#1 から分けた）"
    entry = themed([issue(1, "甲"), issue(2, "乙", body), issue(3, "幅を 1/2 にする"), issue(4, "幅を 1/3 にする")])
    assert entry[shape.THEMES] == []


def test_確かめの_Issue_は組に入れず_問わない() -> None:
    verify = {"runs": [{"issue": 2, "state": shape.VERIFY_FILED}]}
    entry = themed([issue(1, "甲"), issue(2, "確かめ", after(1))], **{shape.VERIFY: verify})
    assert entry[shape.THEMES] == []
    assert unknown(entry, 1, 2) == [1]


def test_変わっていないテーマは_次の判断の材料に番号だけを載せる() -> None:
    entry = themed([issue(1, "棚 1/2"), issue(2, "棚 2/2")])
    rows = {"reasons": [], "wishes": [], "stocktake": False, "issues": [], "runs": [], "verifying": [], "verify_environments": {}}
    rows["plan"] = {"stuck": [], "escalated": [], "waits": [], "facts": []}
    materials = {**rows, **themes.theme_material(entry, [])}
    first = judge_diff.changed(materials, None)
    assert first.materials[shape.THEMES] == entry[shape.THEMES]
    again = judge_diff.changed(materials, {judge_diff.SHOWN: first.shown}).materials
    assert (again[shape.THEMES], again["unchanged"][shape.THEMES]) == ([], [1])


class Tracker:
    """Issue の一覧の変わった分を返す偽の管理先。"""

    repo = REPO

    def __init__(self) -> None:
        self.changed: list[dict[str, Any]] = []
        self.since: list[str] = []

    def changed_rows(self, since: str) -> list[dict[str, Any]]:
        self.since.append(since)
        return self.changed


def test_閉じた_Issue_は_2_回目から差分だけを読み_開き直したものは残りへ戻る() -> None:
    tracker, rows = Tracker(), closed_themes.ClosedThemes()
    pull = issue(9, "PR", closed="2026-12-24", html_url=f"https://github.com/{REPO}/pull/9")
    tracker.changed = [issue(1, "甲", closed="2026-12-24"), issue(2, "乙", closed="2026-12-24"), pull]
    assert {r["number"]: bool(r["closed_at"]) for r in rows.rows(tracker, [issue(3, "丙")])} == {1: True, 2: True, 3: False}
    tracker.changed = []
    assert {r["number"]: bool(r["closed_at"]) for r in rows.rows(tracker, [issue(1, "甲")])} == {1: False, 2: True}
    assert tracker.since[1] == "2026-12-26T00:00:00Z"


class Themed(Fake):
    """開いている Issue と、AI に渡した材料を持つ偽の外の口。"""

    issues = [issue(1, "棚 1/2"), issue(2, "棚 2/2", closed="2026-12-24"), issue(3, "棚を塗る"), issue(4, "窓を拭く")]

    def __init__(self, answers: list[dict[str, Any]]) -> None:
        super().__init__(answers)
        self.asked: list[list[int]] = []
        self.theme_rows = lambda main: [themes.theme_row(i, REPO) for i in self.issues]

    def materials(self, main: str, entry: Any, looked: Any, wishes: Any) -> dict[str, Any]:
        return {**super().materials(main, entry, looked, wishes), "issues": [{"number": n, "body": None} for n in (1, 3, 4)]}

    def judge(self, main: str, materials: Any, prior: Any = None) -> Any:
        self.asked.append(materials[themes.UNKNOWN])
        return super().judge(main, materials, prior)


def test_AI_の回答を計画に残し_同じ_Issue_を_2_度問わず_status_にテーマを出す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(status.places, "resolve", lambda kind, _main: tmp_path / kind)  # `MAIN` は実在しない
    world = Themed([answer(themes=[{"issue": 3, "with": 1}]), answer()])
    try:
        plan.turn(tmp_path, world, [MAIN])
        world.lines = 10**6  # もう一度判断させる
        plan.turn(tmp_path, world)
        got = status.state_result("queue", tmp_path, None)
    finally:
        record.stop_dbos()
    assert world.asked == [[3, 4], []]
    (theme,) = json.loads(json.dumps(got))["metrics"]["repos"][0]["themes"]
    assert (theme["name"], theme["done"], theme["left"]) == ("棚", 1, [1, 3])
    assert (theme["advanced_at"], theme["instructed_at"]) == ("2026-12-24T00:00:00Z", None)
