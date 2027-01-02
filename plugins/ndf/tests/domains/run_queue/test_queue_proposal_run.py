"""Vision への提案の回（`ndf discover --aspect vision`。#7960）: Vision の文ごとの差から、根拠のそろった提案を 3 件まで残し、リクエストも起票もせずに返す。
外の口（git・AI・GitHub）は偽物に差し替える。"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest
from ndf.adapters import github
from ndf.domains.queue import discover_cli as dc
from ndf.domains.queue import discover_run as dr
from ndf.domains.queue import proposal_materials as pm
from ndf.domains.queue import proposal_run as pr
from ndf.domains.queue.proposal_ledger import Ledger, Proposal
from ndf.domains.run import ref_notes
from ndf.domains.run.ai import Failed
from ndf.domains.run.spend import Spend

MVV = "# MVV\n\n## Mission\n\n速く届ける。\n\n## Vision\n\n人は判断だけをする。待ちは無い。\n\n- 使われないものは減っていく\n\n## Value\n\n1. **安い**\n"
URL = "https://example.com/news"
ENV = {"metric": None, "environment": "staging", "how": "画面を開いて数える"}
RIVAL = (pm.Target("競合", None, ()),)


def idea(title: str = "一覧の画面を速くする", sentence: int = 1, **more: Any) -> dict[str, Any]:
    """項目のそろった提案。対象は題と同じにし、`more` で項目を差し替える。"""
    base = {
        "title": title,
        "kind": "change",
        "target": title,
        "vision": {"sentence": sentence, "how": "待ちが減る"},
        "grounds": [{"kind": "value", "source": "lead_seconds_median", "text": "7200"}],
        "expected_change": {"now": "7,200", "to": "3600"},
        "measure": {"metric": "lead_seconds_median", "environment": None, "how": ""},
        "size": {"added": 10, "removed": 200, "issues": 2},
        "replaces": [{"what": "古い画面", "place": "src/old.py"}],
        "origin": None,
        "later": None,
    }
    return {**base, **more}


# 効き目の無かった「前に入れたもの」を、スクリプトが消す提案の題
REMOVAL = "効き目の無かった変更「前に入れたもの」を消す"


def old(state: str, title: str, ident: str = "p1", issue: Optional[int] = None) -> Proposal:
    """提案の台帳の提案。"""
    event = {"state": state, "at": "2026-12-30T00:00:00+00:00", "reason": "使う人がいる"}
    vision = pm.Sentence(1, "人は判断だけをする。").mark()
    measure = {"metric": "lead_seconds_median", "environment": None, "how": "", "now": "9000", "to": "7000"}
    return Proposal(ident, pr.proposal_key(idea(title)), title, "change", vision, measure, [{**event, "value": 7300.0}], issue=issue)


class Outside:
    """偽の外の口。`called` は呼んだ AI、`gaps` は文の番号の順の差、`same` は題 → 確かめの AI が同じと言ったもの。"""

    def __init__(self, *ideas: dict[str, Any], gaps: Sequence[str] = ("large", "medium", "small")) -> None:
        self.ideas = list(ideas)
        self.gaps = [{"sentence": n, "actual": "7200 秒", "source": "記録", "gap": g} for n, g in enumerate(gaps, 1)]
        self.mvv: Optional[str] = MVV
        self.held: Any = Ledger()
        self.opened: list[dict[str, str]] = []
        self.closed: list[dict[str, str]] = []
        self.same: dict[str, list[str]] = {}
        self.refuted: set[str] = set()
        self.materials = pm.Materials({"lead_seconds_median": 7200.0, "usd_median": 3.0}, {"skill-usage": "一覧: 0 回\n保存: 1234 回"})
        self.changes = [{"what": "競合が一覧を無料にした", "url": URL}]
        self.usd = 0.0
        self.called: list[str] = []
        self.given: Mapping[str, str] = {}
        self.known: list[str] = []
        self.failing: set[str] = set()

    def mvv_text(self) -> Optional[str]:
        return self.mvv

    def ledger(self) -> Ledger:
        if isinstance(self.held, Exception):
            raise self.held
        return self.held

    def open_items(self) -> list[dict[str, str]]:
        return self.opened

    def gather(self, seconds: float) -> pm.Materials:
        return self.materials

    def has_line(self, path: str, line: int) -> bool:
        return (path, line) == ("src/old.py", 3)

    def has_place(self, place: str) -> bool:
        return place == "src/old.py"

    def environments(self) -> list[str]:
        return ["staging"]

    def closed_matches(self, words: Sequence[str]) -> list[dict[str, str]]:
        return self.closed

    def _call(self, name: str) -> Spend:
        self.called.append(name)
        if name in self.failing:
            raise Failed("落ちた", spent=Spend(self.usd))
        return Spend(self.usd)

    def ask_outside(self, targets: Sequence[pm.Target], seconds: float) -> tuple[list[dict[str, str]], Spend]:
        return self.changes, self._call("outside")

    def ask_proposals(self, given: Mapping[str, str], seconds: float) -> tuple[dict[str, Any], Spend]:
        self.given = given
        return json.loads(json.dumps({"gaps": self.gaps, "proposals": self.ideas})), self._call("propose")

    def ask_judge(
        self, candidates: Sequence[Mapping[str, Any]], known: Sequence[Mapping[str, str]], seconds: float
    ) -> tuple[list[dict[str, Any]], Spend]:
        self.known = [k["id"] for k in known]
        rows = [(c["index"], c["title"]) for c in candidates]
        verdicts = [{"index": i, "holds": t not in self.refuted, "same": self.same.get(t, []), "reason": "読んだ"} for i, t in rows]
        return verdicts, self._call("judge")


def run(outside: Outside, clock: Any = lambda: 0.0) -> dict[str, Any]:
    """提案の回を、3 件・1,800 秒・5 USD の上限で 1 回流した metrics。"""
    got = pr.propose(outside, "human", dr.Budget(3, 1800, 5, clock))
    assert (got["tool"], got["status"]) == ("discover", "ok")
    found: dict[str, Any] = got["metrics"]["proposals"]
    return found


def titles(got: Mapping[str, Any]) -> list[str]:
    return [p["title"] for p in got["proposals"]]


# --- Vision の文ごとの差 ---


def test_Vision_の章だけを_箇条書きと句点で文に分ける() -> None:
    found = pm.vision_sentences(MVV)
    assert found is not None
    assert [(s.number, s.text) for s in found] == [(1, "人は判断だけをする。"), (2, "待ちは無い。"), (3, "使われないものは減っていく")]


def test_文ごとの差が_1_行ずつ返り_提案は差の大きい順に並ぶ() -> None:
    got = run(Outside(idea("小", 1), idea("大", 2), idea("中", 3), gaps=("small", "large", "medium")))
    assert titles(got) == ["大", "中", "小"]
    rows = [(1, "人は判断だけをする。", "small"), (2, "待ちは無い。", "large"), (3, "使われないものは減っていく", "medium")]
    assert [(g["sentence"], g["text"], g["gap"]) for g in got["gaps"]] == rows


@pytest.mark.parametrize("numbers", [[1, 2], [1, 2, 2], [1, 2, 4], [1, 2, 3, 3]])
def test_差の行が_1_文でも足りないか重なる回答は受けない(numbers: list[int]) -> None:
    outside = Outside(idea())
    outside.gaps = [{"sentence": n, "actual": "a", "source": "b", "gap": "large"} for n in numbers]
    got = run(outside)
    assert (got["proposals"], got["gaps"], outside.called) == ([], [], ["propose"])
    assert got["errors"]


def test_差の分からない文と_実績の出所の無い文からの提案は残さず_調べられなかった文として返す() -> None:
    outside = Outside(idea("a", 1), idea("b", 2), idea("c", 3), gaps=("unknown", "large", "large"))
    outside.gaps[1]["source"] = " "
    got = run(outside)
    assert titles(got) == ["c"]
    assert got["dropped_counts"] == {pr.UNKNOWN_GAP: 2}
    assert got["unexamined"] == ["人は判断だけをする。", "待ちは無い。"]


# --- 欠けた提案 ---


@pytest.mark.parametrize(
    ("item", "more"),
    [
        ("題と対象", {"target": "・"}),
        ("効く Vision の文", {"vision": {"sentence": 9, "how": "効く"}}),
        ("効く Vision の文", {"vision": {"sentence": 1, "how": " "}}),
        ("根拠", {"grounds": []}),
        ("根拠", {"grounds": [{"kind": "file_line", "source": "", "text": "src/old.py:99"}]}),
        ("根拠", {"grounds": [{"kind": "value", "source": "lead_seconds_median", "text": "7201"}]}),
        ("根拠", {"grounds": [{"kind": "value", "source": "skill-usage", "text": "123"}]}),
        ("根拠", {"grounds": [{"kind": "url", "source": "", "text": URL}]}),
        ("期待する変化", {"expected_change": {"now": "7200", "to": ""}}),
        ("期待する変化", {"expected_change": {"now": "7100", "to": "3600"}}),
        ("期待する変化", {"expected_change": {"now": "7200", "to": "半分"}}),
        ("期待する変化", {"expected_change": {"now": "7200", "to": "7200"}}),
        ("測り方", {"measure": {"metric": "無い数値", "environment": None, "how": ""}}),
        ("測り方", {"measure": {**ENV, "environment": "production"}}),
        ("測り方", {"measure": {**ENV, "how": ""}}),
        ("作る量の見込み", {"size": {"added": None, "removed": 0, "issues": 1}}),
        ("代わりにやめるもの", {"replaces": []}),
        ("代わりにやめるもの", {"replaces": [{"what": "古い画面", "place": "src/none.py"}]}),
    ],
)
def test_項目が_1_つでも欠けるか確かめられない提案は_欠けた項目の名前とともに落とす(item: str, more: dict[str, Any]) -> None:
    got = run(Outside(idea("欠けた", **more), idea("そろった")))
    assert titles(got) == ["そろった"]
    assert got["dropped"] == [{"title": "欠けた", "reason": f"{pr.LACKING}（{item}）"}]


def test_残った提案は_すべての項目と費用の見込みを持つ() -> None:
    grounds = [{"kind": "file_line", "source": "", "text": "src/old.py:3"}, {"kind": "value", "source": "skill-usage", "text": "0 回"}]
    (got,) = run(Outside(idea(grounds=grounds, measure=ENV, expected_change={"now": "1,240 行", "to": "0 行"})))["proposals"]
    assert {"vision", "grounds", "expected_change", "measure", "size", "replaces"} <= got.keys()
    assert (got["size"]["usd"], got["vision"]["head"], got["gap"]) == (6.0, "人は判断だけをする。", "large")


def test_5_件そろっても_残すのは_3_件まで() -> None:
    got = run(Outside(*(idea(str(n)) for n in range(5))))
    assert titles(got) == ["0", "1", "2"]
    assert got["dropped_counts"] == {pr.OVER_COUNT: 2}


# --- 断った提案・重なり・後で ---


def test_断った提案は_同じキーでも言い換えでも残さない() -> None:
    outside = Outside(idea("一覧を　速くする"), idea("表を高速にする"), idea("別の案"))
    outside.held = Ledger("c1", (old("declined", "一覧を 速くする"),))
    outside.same = {"表を高速にする": ["declined:p1"]}
    got = run(outside)
    assert titles(got) == ["別の案"]
    assert got["dropped_counts"] == {pr.DECLINED: 2}
    assert "使う人がいる" in outside.given["declined"] and "declined:p1" in outside.known


def test_この回のほかの提案とキーか後での_ID_が同じ提案は_先に出たものだけを残す() -> None:
    outside = Outside(idea("一覧を　速くする"), idea("一覧を 速くする"), idea("前の案", later="p1"), idea("前の案の言い換え", later="p1"))
    outside.held = Ledger("c1", (old("later", "後での案"),))
    got = run(outside)
    assert titles(got) == ["一覧を　速くする", "前の案"]
    reason = f"{pr.DUPLICATE}（この回のほかの提案）"
    assert got["dropped"] == [{"title": "一覧を 速くする", "reason": reason}, {"title": "前の案の言い換え", "reason": reason}]


def test_開いている_Issue_と_閉じた_Issue_と_開いている_PR_と重なる提案を落とす() -> None:
    outside = Outside(idea("a"), idea("b"), idea("c"), idea("d"))
    outside.opened = [{"id": "issue:1", "title": "A", "state": "open"}, {"id": "pull:2", "title": "B の設計", "state": "open"}]
    outside.closed = [{"id": "issue:3", "title": "C", "state": "closed"}]
    outside.same = {"a": ["issue:1"], "b": ["pull:2"], "c": ["issue:3"]}
    got = run(outside)
    assert (titles(got), got["dropped_counts"]) == (["d"], {pr.DUPLICATE: 3})
    assert outside.known == ["issue:1", "pull:2", "issue:3"]


@pytest.mark.parametrize(
    ("same", "opened", "kept"),
    [
        (["issue:7"], [], True),  # 閉じている元の Issue とだけ重なる
        (["issue:7", "issue:8"], ["issue:8"], False),  # 別の開いている Issue とも重なる
        (["issue:7"], ["issue:7"], False),  # 元の Issue がまた開いている
        (["issue:6"], [], False),  # 別の閉じた Issue と重なる
    ],
)
def test_効き目の無かったものを消す提案は_閉じている元の_Issue_との重なりだけでは落とさない(
    same: list[str], opened: list[str], kept: bool
) -> None:
    outside = Outside(idea("消す", kind="remove", origin=7))
    outside.held = Ledger("c1", (old("ineffective", "前に入れたもの", issue=7),))
    outside.opened = [{"id": i, "title": "x", "state": "open"} for i in opened]
    outside.same = {"消す": same, REMOVAL: same}
    assert titles(run(outside)) == (["消す"] if kept else [])


def test_効き目の無かったものを消す提案を_差の大きい提案より先に選ぶ() -> None:
    outside = Outside(idea("大", 1), idea("消す", 3, kind="remove", origin=7))
    outside.held = Ledger("c1", (old("ineffective", "前に入れたもの", issue=7),))
    assert titles(run(outside)) == ["消す", "大"]


@pytest.mark.parametrize("missing", ["返さない", "欠けた", "成り立たない", "AI が落ちた"])
def test_効き目の無かったものへの_AI_の提案が残らなければ_消す提案をスクリプトが組んで先頭に置く(missing: str) -> None:
    fix = {"欠けた": [idea("直す", origin=7, grounds=[])], "成り立たない": [idea("直す", 3, origin=7)]}
    outside = Outside(idea("大", 1), *fix.get(missing, []))
    outside.held = Ledger("c1", (old("ineffective", "前に入れたもの", issue=7),))
    outside.refuted = {"直す", REMOVAL}  # 測った結果が根拠なので、成り立たないと読まれても残す
    outside.failing = {"propose"} if missing == "AI が落ちた" else set()
    got = run(outside)
    assert titles(got) == [REMOVAL, *([] if missing == "AI が落ちた" else ["大"])]
    removal = got["proposals"][0]
    assert (removal["kind"], removal["origin"], removal["measure"]["metric"]) == ("remove", 7, "lead_seconds_median")
    assert removal["expected_change"] == {"now": "7200", "to": "7200 以下（今より悪くならない）"}
    assert pm.goal_of(**removal["expected_change"]) == pm.Goal(7200, True)  # 消した後も、同じ数値で測れる


def test_効き目の無かったものを直す提案を_AI_が返せば_消す提案は組まない() -> None:
    outside = Outside(idea("直す", 3, origin=7))
    outside.held = Ledger("c1", (old("ineffective", "前に入れたもの", issue=7),))
    got = run(outside)
    assert titles(got) == ["直す"] and got["dropped"] == []


@pytest.mark.parametrize("state", ["filed", "effective", "unmeasured", "followed"])
def test_効き目が無かったと決まっていないものは_消す提案にしない(state: str) -> None:
    outside = Outside(idea("大", 1))
    outside.held = Ledger("c1", (old(state, "前に入れたもの", issue=7),))
    assert titles(run(outside)) == ["大"] and "前に入れたもの" not in outside.given["ineffective"]


def test_環境で確かめたものを消す提案は_同じ確かめ方で_今より悪くならないことを期待する() -> None:
    outside = Outside()
    failed = old("ineffective", "前に入れたもの", issue=7)
    outside.held = Ledger(
        "c1", (replace(failed, measure={**ENV, "now": "40 回", "to": "0 回"}, events=[{**failed.events[0], "value": None}]),)
    )
    (got,) = run(outside)["proposals"]
    assert (got["measure"], got["expected_change"]) == (ENV, {"now": "40 回", "to": "今より悪くならない"})


def test_後でにした直すか消す提案は_元の_Issue_を持ち続ける() -> None:
    outside = Outside(idea("前の案", later="p1"))
    outside.held = Ledger("c1", (replace(old("later", "後での案"), origin=7),))
    outside.same = {"前の案": ["issue:7"]}
    assert [p["origin"] for p in run(outside)["proposals"]] == [7]


def test_提案の台帳に効き目の無かった記録の無い番号を_origin_に書いても_重なりを除かない() -> None:
    outside = Outside(idea("消す", kind="remove", origin=7))
    outside.same = {"消す": ["issue:7"]}
    assert titles(run(outside)) == []


def test_後での提案は_今の値で見直され_元の_ID_で候補に戻る() -> None:
    outside = Outside(idea("前より速くする", 1, later="p1"), idea("大", 1), idea("中", 2), idea("小", 3))
    outside.held = Ledger("c1", (old("later", "一覧を速くする"), old("later", "返らなかった案", "p2")))
    got = run(outside)
    assert [(p["title"], p["later"]) for p in got["proposals"]] == [("前より速くする", True), ("大", False), ("中", False)]
    assert got["proposals"][0]["id"] == "p1" and "一覧を速くする" in outside.given["later"]
    assert {"title": "返らなかった案", "reason": pr.NOT_AGAIN} in got["dropped"]


def test_後での提案も_今の値が前のままなら残さない() -> None:
    outside = Outside(idea("一覧を速くする", later="p1", expected_change={"now": "9000", "to": "3600"}))
    outside.held = Ledger("c1", (old("later", "一覧を速くする"),))
    got = run(outside)
    assert got["proposals"] == [] and got["dropped_counts"] == {pr.LACKING: 1}


# --- 消す提案・何も残らない回・上限 ---


def test_今ある機能を消す提案も残る() -> None:
    (got,) = run(Outside(idea("使われない画面を消す", 3, kind="remove")))["proposals"]
    assert (got["kind"], got["gap"]) == ("remove", "small")


def test_1_件も残らない回は_提案を返さず_落とした理由ごとの件数を返す() -> None:
    outside = Outside(idea("a", grounds=[]), idea("b", replaces=[]), idea("c"), idea("d"), idea("e"))
    outside.held = Ledger("c1", (old("declined", "c"),))
    outside.same, outside.refuted = {"d": ["issue:3"]}, {"e"}
    got = run(outside)
    assert got["proposals"] == []
    assert got["dropped_counts"] == {pr.LACKING: 2, pr.DECLINED: 1, pr.DUPLICATE: 1, pr.UNPROVEN: 1}


def test_上限の仮の値は_3_件と_1800_秒と_5_USD() -> None:
    budget = pr.proposal_budget()
    assert (budget.count, budget.seconds, budget.usd) == (3, 1800, 5)


@pytest.mark.parametrize(("usd", "called", "dropped"), [(5.0, ["outside"], {}), (3.0, ["outside", "propose"], {pr.OVER_LIMIT: 1})])
def test_費用の上限に当たったら_次の_AI_を呼ばず_確かめていない提案を返さない(
    usd: float, called: list[str], dropped: dict[str, int]
) -> None:
    outside = Outside(idea())
    outside.materials = pm.Materials({"lead_seconds_median": 7200.0}, targets=RIVAL)
    outside.usd = usd
    got = run(outside)
    assert (outside.called, got["proposals"], got["dropped_counts"]) == (called, [], dropped)


def test_秒の上限に当たったら_次の_AI_を呼ばず_確かめていない提案を返さない() -> None:
    outside = Outside(idea())
    got = run(outside, lambda: 1800.0 if outside.called else 0.0)  # 提案を作る AI が上限の秒まで掛かった
    assert (outside.called, got["proposals"], got["dropped_counts"]) == (["propose"], [], {pr.OVER_LIMIT: 1})


def test_確かめの_AI_が落ちたら_提案を返さない() -> None:
    outside = Outside(idea())
    outside.failing, outside.usd = {"judge"}, 1.0
    got = run(outside)
    assert (got["proposals"], got["dropped_counts"], got["usd"]) == ([], {pr.UNPROVEN: 1}, 2.0)


# --- 外の変化・AI を呼ばない回 ---


def test_市場か環境の設定があるときだけ外の変化を調べ_URL_のある変化だけを根拠に使える() -> None:
    outside = Outside(idea(grounds=[{"kind": "url", "source": "", "text": URL}]))
    assert titles(run(outside)) == [] and "outside" not in outside.called
    outside.materials = pm.Materials({"lead_seconds_median": 7200.0}, targets=RIVAL)
    outside.changes.append({"what": "出典が無い", "url": ""})
    got = run(outside)
    assert titles(got) == ["一覧の画面を速くする"] and got["changes"] == [{"what": "競合が一覧を無料にした", "url": URL}]


def test_外の変化を調べられなくても_足りない材料に残して提案を作る() -> None:
    outside = Outside(idea())
    outside.materials = pm.Materials({"lead_seconds_median": 7200.0}, targets=RIVAL)
    outside.failing = {"outside"}
    got = run(outside)
    assert len(got["proposals"]) == 1 and [m["name"] for m in got["missing"]] == ["外の変化"]


@pytest.mark.parametrize(
    ("mvv", "why"), [(None, pr.NO_MVV), ("# MVV\n\n## Mission\n\n速く。\n", pr.NO_VISION), ("## Vision\n\n", pr.NO_VISION)]
)
def test_MVV_か_Vision_の章が無ければ_AI_を呼ばずに理由を返す(mvv: Optional[str], why: str) -> None:
    outside = Outside(idea())
    outside.mvv = mvv
    got = run(outside)
    assert (got["stopped"], outside.called, got["proposals"]) == (why, [], [])


@pytest.mark.parametrize("held", [Ledger("c1", (old("asked", "待っている案"),)), ref_notes.NoteError("届かない")])
def test_回答を待つ提案があるか_提案の台帳を読めなければ_AI_を呼ばずに理由を返す(held: Any) -> None:
    outside = Outside(idea())
    outside.held = held
    got = run(outside)
    assert got["stopped"] and outside.called == []


# --- 本物の外の口 ---


def _commit(main: Path) -> None:
    git_sandbox.sh(main, "add", ".")
    git_sandbox.sh(main, "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "x")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """材料の場所の設定が無いリポジトリ（リモートは手元の空のリポジトリ）。"""
    git_sandbox.sh(tmp_path, "init", "-q", "--bare", "origin.git")
    git_sandbox.sh(tmp_path, "clone", "-q", "origin.git", "main")
    main = tmp_path / "main"
    (main / "src").mkdir()
    (main / "src" / "old.py").write_text("a\n", encoding="utf-8")
    _commit(main)
    return main


def _configure(main: Path, **project: Any) -> None:
    (main / ".ndf").mkdir(exist_ok=True)
    (main / ".ndf" / "project.json").write_text(json.dumps(project), encoding="utf-8")
    _commit(main)


def test_材料の設定が無くても_開発の記録だけで提案を作り_足りない材料を添えて返す(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    row = {"week": "9999-W01", "lead_seconds": 7200, "pr_to_merge_seconds": 60, "usd": 3.0, "causes": [], "reverted_by": None}
    monkeypatch.setattr(pr.outcome, "recorded_rows", lambda _folder: [row])
    monkeypatch.setattr(pr.report, "issue_records", lambda _folder: [{"approvals": [{"at": "9999-01-01T00:00:00+00:00"}]}])
    monkeypatch.setattr(pr.reverts, "marked", lambda items, _main: (items, None))
    outside = Outside(idea(), gaps=("large", "unknown", "small"))
    outside.materials = pr.RealOutside(repo).gather(10)
    got = run(outside)
    assert titles(got) == ["一覧の画面を速くする"] and got["unexamined"] == ["待ちは無い。"]
    metrics = outside.materials.metrics
    assert (metrics["lead_seconds_median"], metrics["usd_median"], metrics[pm.APPROVALS]) == (7200, 3.0, 1)
    assert {m["setting"] for m in got["missing"]} >= {pm.USAGE, pm.MARKET, pm.ENVIRONMENT, f"{pm.UNUSED}.file"}


def test_人が回答した回数は_このリポジトリの質問への_人の回答だけを数える(
    repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def asked(repo_path: Path, by_ai: Optional[bool]) -> dict[str, Any]:
        answer = {"at": "9999-01-01T00:00:00+00:00", **({} if by_ai is None else {"by_ai": by_ai})}
        return {"state": "answered", "repo": str(repo_path), "answer": answer}

    rows = [asked(repo, False), asked(repo, True), asked(repo, None), asked(tmp_path, False)]
    monkeypatch.setattr(pr.store.places, "resolve", lambda _name, _main: tmp_path)
    monkeypatch.setattr(pr.store, "questions", lambda _folder, _every: rows)
    assert pr.RealOutside(repo).gather(10).metrics[pm.ANSWERS] == 1


def test_利用の記録は_集計だけを出すコマンドの出力を_伏せ字を通して読む(repo: Path) -> None:
    def usage(name: str, command: str, aggregate: bool) -> dict[str, Any]:
        return {"name": name, "command": command, "scope": {"aggregate_only": aggregate, "days": 90, "mask": ["taro"]}}

    rows = [usage("集計", 'echo "taro $NDF_USAGE_DAYS"', True), usage("個人", "echo secret", False), usage("失敗", "exit 3", True)]
    _configure(repo, materials={"needs": {"usage": rows}})
    got = pr.RealOutside(repo).gather(10)
    assert got.usage == {"集計": "*** 90\n"}
    assert {"使われ方（個人）", "使われ方（失敗）"} <= {m.name for m in got.missing}


def test_利用統計のコマンドが書いた使われない機能の数を_同じ回の材料に毎回載せる(repo: Path) -> None:
    script = """import json, pathlib
n = len(pathlib.Path("calls").read_text()) if pathlib.Path("calls").exists() else 0
pathlib.Path("calls").write_text("x" * (n + 1))
pathlib.Path("unused.json").write_text(json.dumps({"counted_at": "2027-01-02T00:00:00+00:00", "unused": n}))
print(f"pr {n} 回")
"""
    (repo / "count.py").write_text(script, encoding="utf-8")
    row = {"name": "集計", "command": "python3 count.py", "scope": {"aggregate_only": True}}
    watched = {"enabled": False, "file": "unused.json"}
    _configure(repo, materials={"needs": {"usage": [row]}}, workflow={"health": {"items": {"unused-features": watched}}})
    for turn in range(2):
        got = pr.RealOutside(repo).gather(10)
        assert (got.metrics[pm.UNUSED_COUNT], got.usage) == (turn, {"集計": f"pr {turn} 回\n"})
        assert not {pm.METRICS[pm.UNUSED_COUNT], "使われ方"} & {m.name for m in got.missing}


def test_外の変化を調べる_AI_には_Web_の_Tool_だけと設定の相手だけを渡す(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, Path, Any]] = []

    def call(prompt: str, cwd: Path, _seconds: float, _schema: str, launch: Any) -> tuple[dict[str, Any], Spend, None]:
        seen.append((prompt, cwd, launch))
        return {"changes": [{"what": "x", "url": URL}]}, Spend(), None

    monkeypatch.setattr(pr, "call_ai", call)
    market, environment = [{"name": "競合 A", "viewpoints": ["価格"]}], [{"name": "個人情報保護法"}]
    _configure(repo, materials={"needs": {"market": market}, "seeds": {"environment": environment}})
    outside = pr.RealOutside(repo)
    targets = outside.gather(10).targets
    assert [t.name for t in targets] == ["競合 A", "個人情報保護法"]
    assert outside.ask_outside(targets, 10) == ([{"what": "x", "url": URL}], Spend())
    ((prompt, cwd, launch),) = seen
    assert set(launch.tools.split(",")) == {"WebSearch", "WebFetch"}
    assert "競合 A" in prompt and str(repo) not in prompt
    assert not any(p.is_relative_to(repo) for p in (cwd, *launch.readable))


def test_提案を作る_AI_と確かめる_AI_には_手元を読む_Tool_だけを渡す(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tools: list[str] = []

    def call(_prompt: str, _cwd: Path, _seconds: float, _schema: str, launch: Any) -> tuple[dict[str, Any], Spend, None]:
        tools.append(launch.tools)
        return {"gaps": [], "proposals": [], "verdicts": []}, Spend(), None

    monkeypatch.setattr(pr, "call_ai", call)
    outside = pr.RealOutside(repo)
    outside.ask_proposals(dict.fromkeys(("vision", "gathered", "testbeds", "later", "ineffective", "declined"), "x"), 10)
    outside.ask_judge([], [], 10)
    assert tools == ["Read,Grep,Glob"] * 2


def test_場所は_リポジトリの中に実際にあるものだけ(repo: Path) -> None:
    outside = pr.RealOutside(repo)
    assert outside.has_place("src/old.py:1") and outside.has_place("src")
    assert not any(outside.has_place(p) for p in ("", ".", "../origin.git", "src/none.py"))


def test_閉じた_Issue_は_対象と題で検索し_検索の絞りとして読まれる記号を除く(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def search(_hub: github.GitHub, words: str, _most: int) -> tuple[list[dict[str, Any]], bool]:
        asked.append(words)
        return [{"number": len(asked), "title": words, "state": "closed"}, {"number": 9, "title": "開いた", "state": "open"}], True

    monkeypatch.setattr(pr.issues_gh, "search_issues", search)
    monkeypatch.setattr(pr.RealOutside, "hub", lambda _self: None)
    got = pr.RealOutside(repo).closed_matches(("一覧", "repo:x/y 速く"))
    assert asked == ["一覧 is:closed", "repo x y 速く is:closed"]
    assert [m["id"] for m in got] == ["issue:1", "issue:2"]


# --- エントリポイントとトグル ---


@pytest.fixture
def entry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Outside:
    """`ndf discover` を偽の外の口で打てるようにしたもの。トグルの On・Off は環境変数で決める。"""
    outside = Outside(idea())
    monkeypatch.setattr(dr.places, "main_dir", lambda _cwd: tmp_path)
    monkeypatch.setattr(dr, "discover_folder", lambda _main: tmp_path)
    monkeypatch.setattr(pr, "RealOutside", lambda _main: outside)
    return outside


@pytest.mark.parametrize("more", [[], [dr.PLAN]])
def test_設定が無くても_aspect_vision_は_提案の回だけを流し_材料を返して終わる(
    entry: Outside, more: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(dr, "discover", lambda *_a: pytest.fail("4 つの観点を調べた"))
    assert dc.main(["--aspect", "vision", *more]) == 0
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert titles(got["metrics"]["proposals"]) == ["一覧の画面を速くする"] and "discover" not in got["metrics"]


def test_トグルを_Off_にすると_aspect_vision_は引数の誤りで_提案の回を呼ばない(
    entry: Outside, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("NDF_FEATURE_VISION_PROPOSALS", "false")
    with pytest.raises(SystemExit) as stopped:
        dc.main(["--aspect", "vision"])
    assert (stopped.value.code, entry.called) == (2, [])
    assert "features.vision_proposals" in capsys.readouterr().err


@pytest.mark.parametrize("switch", ["true", "false"])
def test_aspect_の無い_discover_は_トグルによらず今の_4_つの観点を今の順番で調べる(
    entry: Outside, switch: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NDF_FEATURE_VISION_PROPOSALS", switch)
    asked: list[list[str]] = []

    def discover(_folder: Path, _outside: Any, aspects: Sequence[str], *_rest: Any) -> dict[str, Any]:
        asked.append(list(aspects))
        return dr.result.result("discover", "ok", "x")

    monkeypatch.setattr(dr, "RealOutside", lambda _main: None)
    monkeypatch.setattr(dr, "discover", discover)
    assert dc.main([]) == 0 and dc.main([dr.PLAN]) == 0
    assert asked == [["design", "bug", "nonfunctional", "development"], ["design"]]
    assert entry.called == []
