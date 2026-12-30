"""受け入れ条件の行のチェック（#6457）: マージの後に確かめた条件を `- [x]` に写し、流し直して AI が何も変えなかった Issue は、
条件がマージ済みの PR とテストで満たされていれば閉じ、満たされない行があればその行を理由に添えて止まる。

実例は devbasex/nd-factory#1016・#995: `human:` の行が済んで流し直すと、テストで確かめる行が `[ ]` のまま残り、
「AI が何も変えなかった」で止まった。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping, Optional

import pytest
from ndf.adapters.github import Pull
from ndf.domains.queue import failures
from ndf.domains.run import criteria_marks, flow, issues, leftover, requirement_gate, stops
from ndf.domains.run.outside import Answer
from ndf.domains.run.spend import Spend

from .test_run import Fake, drive

BODY = """## 何が困るか

止まる

## 受け入れ条件

- [ ] マージの後、行が `[x]` になる（単体テスト）
- [ ] 流し直すと閉じる（単体テスト）
- human: 開発役が見る

## 着手の条件

- [ ] human: 開発役が見る
"""

MET = [
    {"criterion": "マージの後、行が `[x]` になる", "met": True, "test": "test_マージの後にチェックが付く"},
    {"criterion": "流し直すと閉じる（単体テスト）", "met": True, "test": "test_流し直すと閉じる"},
    {"criterion": "開発役が見る", "met": False, "test": "人が確かめる"},
]


class _Issue(Fake):
    """本文とチェックを持つ Issue の管理先の偽物。`changes` が偽なら AI は何も変えない。"""

    __test__ = False

    def __init__(self, main: Path, criteria: list[dict], changes: bool = True) -> None:
        super().__init__(main)
        self.issue_text = {"title": "直す", "body": BODY}
        self.criteria, self.changes = criteria, changes
        self.appended: list[str] = []
        self.merged_pr: Optional[Pull] = Pull(60, "closed", True, "abc", "run/7", "main", "", "", "u", "MEMBER")

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        if self.changes:
            return super().ask(prompt, worktree, step, env)._replace(material={"criteria": self.criteria})
        self.calls.append("ask")
        return Answer(self.summary, "題", Spend(0.5), self.unmet, material={"criteria": self.criteria})

    def check_criteria(self, number: int, done: Mapping[str, str]) -> None:
        changed = criteria_marks.checked_body(self.issue_text["body"], done)
        if changed is not None:
            self.issue_text = {**self.issue_text, "body": changed}

    def append_to_issue(self, number: int, section: str) -> None:
        self.appended.append(section)

    def merged_pull(self, branch: str) -> Optional[Pull]:
        return self.merged_pr


def test_マージの後_確かめたと書いた受け入れ条件の行が_x_になり_ほかの行は変えない(repo: Path) -> None:
    outside = _Issue(repo, MET)
    outside.unmet = ("human: 開発役が見る",)
    data = drive(repo, outside)
    assert data["status"] == flow.DONE
    body = outside.issue_text["body"]
    assert "- [x] マージの後、行が `[x]` になる（単体テスト）" in body
    assert "- [x] 流し直すと閉じる（単体テスト）" in body
    assert "- [ ] human: 開発役が見る" in body  # 着手の条件の行は人の確かめを待つ
    assert outside.waited == [(7, ["human: 開発役が見る"])]


class _BodyHub:
    """本文を読み書きする GitHub の偽物。"""

    repo = "o/r"

    def __init__(self, body: str) -> None:
        self.body = body
        self.patches: list[dict[str, Any]] = []

    def issue_body(self, number: int) -> SimpleNamespace:
        return SimpleNamespace(body=self.body)

    def rest(self, method: str, path: str, payload: dict[str, Any]) -> dict:
        assert (method, path) == ("PATCH", "/repos/o/r/issues/7")
        self.patches.append(payload)
        self.body = payload["body"]
        return {}


def test_GitHub_の_Issue_の本文の受け入れ条件の行にチェックを付け_変える行が無ければ書かない() -> None:
    hub = _BodyHub(BODY)
    tracker = issues.GitHubIssues.of(hub)  # type: ignore[arg-type]
    tracker.check_criteria(7, criteria_marks.tested_criteria(MET))
    assert criteria_marks.open_criteria(hub.body) == []
    assert hub.body.replace("- [x]", "- [ ]", 2) == BODY
    tracker.check_criteria(7, criteria_marks.tested_criteria(MET))
    assert len(hub.patches) == 1


def test_満たしていないと回答した条件とテストの無い条件にはチェックを付けない() -> None:
    done = criteria_marks.tested_criteria([{"criterion": "流し直すと閉じる", "met": True, "test": ""}, *MET[2:]])
    assert criteria_marks.checked_body(BODY, done) is None


def test_受け入れ条件が実装とテストで満たされた_Issue_を流し直すと_止まらずに根拠を書いて閉じる(repo: Path) -> None:
    outside = _Issue(repo, MET, changes=False)
    data = drive(repo, outside)
    assert (data["status"], data["step"]) == (flow.DONE, "pr")
    assert "close" in outside.calls and "pr" not in outside.calls and "merge" not in outside.calls
    assert criteria_marks.open_criteria(outside.issue_text["body"]) == []
    [why] = outside.appended
    assert "https://github.com/o/r/pull/60" in why
    assert "test_マージの後にチェックが付く" in why and "test_流し直すと閉じる" in why


def test_満たされない行が残れば今まで通り止まり_どの行かを理由に書く(repo: Path) -> None:
    outside = _Issue(repo, MET[1:], changes=False)
    data = drive(repo, outside)
    assert (data["status"], data["step"]) == (flow.STOPPED, "pr")
    assert data["reason"].startswith(stops.NO_CHANGE)
    assert "マージの後、行が `[x]` になる（単体テスト）" in data["reason"]
    assert "close" not in outside.calls and outside.appended == []
    assert criteria_marks.open_criteria(outside.issue_text["body"]) == criteria_marks.open_criteria(BODY)


def test_AI_が満たせないと回答した条件が残れば止まる(repo: Path) -> None:
    outside = _Issue(repo, MET, changes=False)
    outside.unmet = ("性能を測る",)
    data = drive(repo, outside)
    assert data["status"] == flow.STOPPED and "性能を測る" in data["reason"]
    assert "close" not in outside.calls


def test_マージした_PR_が無ければ閉じずに止まる(repo: Path) -> None:
    outside = _Issue(repo, MET, changes=False)
    outside.merged_pr = None
    data = drive(repo, outside)
    assert data["status"] == flow.STOPPED and data["reason"].startswith(stops.NO_CHANGE)
    assert "close" not in outside.calls


def test_満たされない行を添えた止まりも_同じ失敗として数えない() -> None:
    entry = {"failures": [], "repeated": []}
    reason = f"{stops.NO_CHANGE}（満たされない受け入れ条件: a）"
    assert failures.count_failure(None, "m", entry, 7, "pr", reason) == []  # type: ignore[arg-type]
    assert entry == {"failures": [], "repeated": []}


# 文書で満たす行（#6491）: 根拠がファイルの場所と Issue・PR の URL の回答。`a.txt` は既定のブランチ（main）にある
DOCS = [
    {"criterion": "マージの後、行が `[x]` になる", "met": True, "test": "a.txt の「セクション」"},
    {"criterion": "流し直すと閉じる", "met": True, "test": "https://github.com/o/r/pull/6459"},
]


def test_根拠がファイルの場所と_URL_の行だけが残る_Issue_を流し直すと_止まらずに根拠と種類を書いて閉じる(repo: Path) -> None:
    outside = _Issue(repo, DOCS, changes=False)
    data = drive(repo, outside)
    assert (data["status"], data["step"]) == (flow.DONE, "pr")
    assert "close" in outside.calls
    assert criteria_marks.open_criteria(outside.issue_text["body"]) == []
    [why] = outside.appended
    assert f"a.txt の「セクション」（{criteria_marks.FILE}）" in why
    assert f"https://github.com/o/r/pull/6459（{criteria_marks.LINK}）" in why


def test_根拠のファイルが既定のブランチに無ければ今まで通り止まる(repo: Path) -> None:
    outside = _Issue(repo, [{**DOCS[0], "test": "docs/無い.md#セクション"}, DOCS[1]], changes=False)
    data = drive(repo, outside)
    assert (data["status"], data["step"]) == (flow.STOPPED, "pr")
    assert data["reason"].startswith(stops.NO_CHANGE)
    assert "マージの後、行が `[x]` になる（単体テスト）" in data["reason"]
    assert "close" not in outside.calls and outside.appended == []


def test_テストの名前の根拠は種類をテストとして閉じた理由に書く() -> None:
    why = criteria_marks.grounds(BODY, criteria_marks.tested_criteria(MET), "https://github.com/o/r/pull/60")
    assert f"test_流し直すと閉じる（{criteria_marks.TEST}）" in why
    assert criteria_marks.kind("tests/test_x.py::test_y") == criteria_marks.TEST


# 承認済みの decide: の行だけが残る Issue（ai-plugins#6518）。承認は要望で受け、本文の追記に `ndf ask` の回答と同じ形で書いた（#6597）
APPROVED = """## 受け入れ条件

- [ ] decide: 設計の承認（オーナー）: 仕分けの表

## ndf supervisor の追記

- 承認する: decide: 設計の承認: #12（オーナー・2026-12-19T10:17Z） 要望「#7 を承認する」で受けた
"""


def test_承認の記録のある_decide_の行だけが残る_Issue_を流し直すと_止まらずに承認の記録を根拠に閉じる(repo: Path) -> None:
    outside = _Issue(repo, [], changes=False)
    outside.issue_text = {"title": "直す", "body": APPROVED}
    data = drive(repo, outside)
    assert (data["status"], data["step"]) == (flow.DONE, "pr")
    assert "close" in outside.calls
    assert criteria_marks.open_criteria(outside.issue_text["body"]) == []
    [why] = outside.appended
    assert f"（{criteria_marks.RECORD}）" in why and "2026-12-19T10:17Z" in why


def test_承認の記録の無い_decide_の行が残れば今まで通り止まる(repo: Path) -> None:
    outside = _Issue(repo, [], changes=False)
    outside.issue_text = {
        "title": "直す",
        "body": "## 受け入れ条件\n\n- [ ] decide: 文面に英語を足すか\n\n## 進行\n\n- decide: 文面に英語を足すか を問うた\n",
    }
    data = drive(repo, outside)
    assert data["status"] == flow.STOPPED and "decide: 文面に英語を足すか" in data["reason"]
    assert "close" not in outside.calls


def test_着手の条件の同じ判断の行が承認で済んでいれば_受け入れ条件の_decide_の行も満たす() -> None:
    body = "## 受け入れ条件\n\n- [ ] decide: 文面に英語を足すか\n\n## 着手の条件\n\n- [x] decide: 文面に英語を足すか（承認する: オーナー・t）\n"
    assert list(criteria_marks.approved_decisions(body, ("## 進行",))) == ["decide文面に英語を足すか"]
    unchecked = body.replace("- [x]", "- [ ]").replace("（承認する: オーナー・t）", "")
    assert criteria_marks.approved_decisions(unchecked, ("## 進行",)) == {}


# マージの後に実機で確かめる残り（#6687 の起点の #6675。環境の名前に空白と括弧がある）
CHECK_LEFT = "check: ai-plugins の ndf supervisor（実機）: 続きを流さない"


@pytest.mark.parametrize("unmet", [(CHECK_LEFT,), (CHECK_LEFT, "human: 開発役が見る")])
def test_満たされない条件が_check_と_human_だけの何も変えなかった_Issue_は止まらず_閉じずに確かめ待ちになる(
    repo: Path, unmet: tuple[str, ...]
) -> None:
    outside = _Issue(repo, MET, changes=False)
    outside.unmet = unmet
    data = drive(repo, outside)
    assert flow.issue_result(data) == flow.PARTIAL  # stuck（stopped）でなく、マージ済みで確かめが残る
    assert data["unmet"] == list(unmet) and not leftover.code_left(data)  # ndf supervisor は続きの build に戻さない
    assert outside.waited == [(7, list(unmet))]  # 本文の着手の条件に書き、ndf verify に回す
    assert "close" not in outside.calls and "pr" not in outside.calls
    assert criteria_marks.open_criteria(outside.issue_text["body"]) == []  # 確かめた条件にはチェックを付ける


def test_満たされない条件に_check_と_human_の形でない行が混ざれば今まで通り止まる(repo: Path) -> None:
    outside = _Issue(repo, MET, changes=False)
    outside.unmet = (CHECK_LEFT, "性能を測る")
    data = drive(repo, outside)
    assert data["status"] == flow.STOPPED and data["reason"].startswith(stops.NO_CHANGE)
    assert outside.waited == []


# --- 直すべき設計の PR（`redesign_of`）の現状固定（#7621）。期待値の根拠は、分ける前の実装の出力 -----------------------------

OLD, NEW = ("decide: 設計の承認: https://github.com/o/r/pull/" + n for n in ("70", "71"))
EARLY, MIDDLE, LATE = (f"オーナー・2026-12-29T{at}:00+00:00" for at in ("10:00", "11:00", "12:00"))
ASKED_CHANGE = f"- [x] {OLD}（変更要求: {MIDDLE}）"


def _said(*rows: str, progress: tuple[str, ...] = ()) -> str:
    """着手の条件の行が `rows` で、`## 進行` の行が `progress` の本文。"""
    return "\n".join(["本文", "", "## 着手の条件", "", *rows, "", "## 進行", "", *progress, ""])


@pytest.mark.parametrize(
    ("body", "design"),
    [
        (None, None),
        ("本文\n", None),
        (_said("- [x] human: 開発役が見る", progress=(f"- 変更要求: {OLD}（{MIDDLE}）",)), None),
        (_said(f"- [x] {OLD}（承認する: {MIDDLE}）"), None),
        (_said(ASKED_CHANGE), "https://github.com/o/r/pull/70"),
        (_said(ASKED_CHANGE, "- human: 開発役が見る"), "https://github.com/o/r/pull/70"),
        (_said(ASKED_CHANGE, f"- {NEW}"), None),
        (_said(ASKED_CHANGE, f"- {OLD}"), "https://github.com/o/r/pull/70"),
        (_said(f"- [x] {OLD}（{requirement_gate.REPLACED}）", progress=(f"- 変更要求: {OLD}（{MIDDLE}）",)), None),
        (_said(f"- [x] {OLD}（{requirement_gate.WITHDRAWN}）", progress=(f"- 変更要求: {OLD}（{MIDDLE}）",)), None),
        (_said(f"- [x] {OLD}（承認する: {EARLY}）", progress=(f"- 変更要求: {NEW}（{MIDDLE}）",)), None),
        (_said(ASKED_CHANGE, progress=(f"- 承認する: {OLD}（{LATE}）",)), None),
        (
            _said(ASKED_CHANGE, progress=(f"- 承認する: {OLD}（{MIDDLE}）", f"- 変更要求: {OLD}（{LATE}）")),
            "https://github.com/o/r/pull/70",
        ),
        (
            _said(f"- [x] {OLD}（変更要求: {EARLY}）", progress=(f"- 承認する: {OLD}（{MIDDLE}）", f"- 変更要求: {OLD}（{LATE}）")),
            "https://github.com/o/r/pull/70",
        ),
    ],
    ids=[
        "本文が無い",
        "着手の条件が無い",
        "設計の承認の行が無い",
        "承認だけ",
        "変更要求だけ",
        "設計でない条件だけが回答待ち",
        "直した設計の承認が回答待ち",
        "同じ設計のチェックの無い行が残る",
        "要求の承認へ移した",
        "取り下げた",
        "別の設計への変更要求",
        "変更要求の後に承認",
        "承認が変更要求と同じ時刻",
        "承認の後にもう一度変更要求",
    ],
)
def test_7621_直すべき設計の_PR_は_回答の行と時刻で決まる(body: Optional[str], design: Optional[str]) -> None:
    assert criteria_marks.redesign_of(body) == design
