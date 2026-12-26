"""受け入れ条件の見直しの工程（#7034）: 意味を変えない直しだけを本文へ書いて直した所を残し、意味を変える直しは人へ問う。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.run import claims, criteria_edits, flow, issues, start_conditions, steps

from .test_run import Fake, drive

BODY = """## 何をしたいか

一覧に絞り込みを足す

## 受け入れ条件

- [ ] 絞り込みが適切に動く
  - 名前で絞る
- [x] 一覧が開く
- [ ] 100 件まで出る
- [ ] decide: 並び順

```
- [ ] 100 件まで出る
```

## 着手の条件

- [x] after: #3
"""
CLEAR = "名前を入れて絞り込むと、名前に語を含む行だけが出る"


def _edit(row: Optional[int], text: str, changes: bool = False) -> dict[str, Any]:
    return {"row": row, "text": text, "why": "可否が決まらない", "changes_meaning": changes}


def _answer(*edits: dict[str, Any], ask: Optional[str] = None) -> dict[str, Any]:
    return {"edits": list(edits), "questions": [] if ask is None else [{"ask": ask, "why": "費用が変わる"}]}


class _Hub:
    """本文とラベルだけを持つ GitHub の偽物。"""

    repo = "o/r"

    def __init__(self, body: str) -> None:
        self.body = body
        self.wrote: list[str] = []
        self.labels: list[str] = []

    def issue_body(self, number: int) -> Any:
        return type("Body", (), {"body": self.body})

    def rest(self, method: str, path: str, payload: dict[str, Any]) -> dict:
        assert (method, path) == ("PATCH", "/repos/o/r/issues/7")
        self.body = payload["body"]
        self.wrote.append(self.body)
        return {}


class _Issue(Fake):
    """本文を GitHub の管理先のアダプターで書き換える Issue。"""

    __test__ = False

    def __init__(self, main: Path, body: str, *answers: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(main)
        self.github = _Hub(body)
        self.criteria_answers = list(answers)
        monkeypatch.setattr(issues.issues_gh, "add_labels", lambda hub, number, names: hub.labels.extend(names))

    def issue(self, number: int) -> dict:
        return {"title": "絞り込み", "body": self.github.body}

    def tracker(self) -> Any:
        return issues.GitHubIssues.of(self.github)  # type: ignore[arg-type]


def test_意味を変えない直しだけを本文へ書き_直した所を残し_見積もりと実装は直した後の条件を読む(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = _Issue(repo, BODY, _answer(_edit(1, CLEAR), _edit(None, "語が空なら全件が出る")), monkeypatch=monkeypatch)
    data = drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    [body] = outside.github.wrote
    criteria = start_conditions.section_text(body, "## 受け入れ条件")
    assert criteria is not None
    assert criteria.startswith(f"- [ ] {CLEAR}\n  - 名前で絞る\n- [x] 一覧が開く\n- [ ] 100 件まで出る\n- [ ] decide: 並び順\n")
    assert criteria.endswith("```\n- [ ] 100 件まで出る\n```\n- [ ] 語が空なら全件が出る")
    assert start_conditions.section_text(body, criteria_edits.NOTE_HEADING) == (
        f"- 直した: 「絞り込みが適切に動く」→「{CLEAR}」（理由: 可否が決まらない）\n- 足した: 「語が空なら全件が出る」（理由: 可否が決まらない）"
    )
    assert "1. 絞り込みが適切に動く\n2. 100 件まで出る\n\n" in outside.criteria_read[0]  # 済んだ条件と人へ問う条件は直させない
    assert CLEAR in outside.sized[0] and CLEAR in outside.prompts[0]


def test_意味を変える直しは本文を直さず_decide_の行で質問し_回答の後に決まったとおりに直して続ける(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    changed = _edit(2, "50 件まで出る", changes=True)
    first = _answer(changed, ask="絞り込みの履歴を残すか（残さないを推す）")
    outside = _Issue(repo, BODY, first, _answer(_edit(2, "50 件まで出る")), monkeypatch=monkeypatch)
    data = drive(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "review_criteria")
    assert claims.waits_added(data["reason"])  # ndf supervisor は失敗に数えずに回答を待つ
    assert (outside.github.labels, outside.sized, outside.calls) == ([start_conditions.LABEL], [], [])
    waits = start_conditions.read_conditions(outside.github.body)
    assert [(c["kind"], c["checked"]) for c in waits] == [("after", True), ("decide", False), ("decide", False)]
    assert "「100 件まで出る」を「50 件まで出る」に変えるか" in waits[1]["text"] and "履歴を残すか" in waits[2]["text"]
    assert outside.github.body.split("## 着手の条件")[0] == BODY.split("## 着手の条件")[0]  # 人の書いた条件は変えない

    assert drive(repo, outside)["status"] == "stopped" and len(outside.criteria_read) == 1  # 回答の前は AI を呼び直さない

    for condition in waits[1:]:
        answered = start_conditions.check_condition(outside.github.body, condition["text"], "承認する: 開発者・2026-12-23")
        assert answered is not None
        outside.github.body = answered
    data = drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    assert "- [ ] 50 件まで出る" in outside.github.body and "→「50 件まで出る」" in outside.github.body


def test_回答の済んだ質問は_AI_が返しても出し直さない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    same = _answer(_edit(2, "50 件まで出る", changes=True))
    outside = _Issue(repo, BODY, same, same, monkeypatch=monkeypatch)
    drive(repo, outside)
    [asked] = [c["text"] for c in start_conditions.read_conditions(outside.github.body) if c["kind"] == "decide"]
    outside.github.body = str(start_conditions.check_condition(outside.github.body, asked, "変えない: 開発者・2026-12-23"))
    before = outside.github.body
    assert drive(repo, outside)["status"] == "done"
    assert outside.github.body == before


@pytest.mark.parametrize(
    ("mode", "criteria", "reviews"),
    [
        ("prototype", "## 受け入れ条件\n\n- [ ] 100 件まで出る\n", False),
        ("prototype", "## 期待する結果\n\n- 100 件まで出る\n", False),
        ("prototype", "## 期待する結果\n\n- 使いやすくなる\n", True),
        ("prototype", "条件はまだ無い\n", True),
        # 条件の無い決めごとが残りやすい本文（#7199）。NDF が足す章の行は数えない
        ("prototype", "## 何をするか\n\n- 一覧に出す\n- 名前を添える\n\n## 受け入れ条件\n\n- [ ] 一覧に出る\n- [x] 開く\n", True),
        ("prototype", "## 何をするか\n\n- 一覧に出す\n\n## 受け入れ条件\n\n- [ ] 一覧に出る\n- [x] 開く\n", False),
        ("prototype", "## 受け入れ条件\n\n- [ ] 100 件まで出る\n\n## 着手の条件\n\n- [x] after: #3\n- [x] after: #4\n", False),
        ("standard", "## 受け入れ条件\n\n- [ ] 100 件まで出る\n", True),
        ("strict", "## 受け入れ条件\n\n- [ ] 100 件まで出る\n", True),
    ],
)
def test_prototype_は条件がほかの章の箇条書きより少ないか確かめられない文のときだけ_standard_と_strict_はいつも見直す(
    repo: Path, monkeypatch: pytest.MonkeyPatch, mode: str, criteria: str, reviews: bool
) -> None:
    outside = _Issue(repo, criteria, monkeypatch=monkeypatch)
    folder = repo / ".ndf/run"
    folder.mkdir()
    job = flow.Job.open(7, folder, repo, outside)
    flow.drive(job, flow.load(mode), steps.ACTIONS)
    assert (len(outside.criteria_read), outside.github.wrote) == (int(reviews), [])
    assert job.data["status"] in ("done", "waiting"), job.data["reason"]


@pytest.mark.parametrize("mode", ["light", "hotfix"])
def test_light_と_hotfix_は見直さない(mode: str) -> None:
    assert "review_criteria" not in {s["run"] for s in flow.load(mode)["steps"]}


def test_条件の章が無ければ作って足し_見直しの間に人が書き換えた条件は直さない() -> None:
    added = criteria_edits.Edit(None, "一覧が出る", "条件が無い")
    body, done = criteria_edits.revised("本文", [added, criteria_edits.Edit("消えた条件", "x", "y")])
    assert (body, done) == ("本文\n\n## 受け入れ条件\n\n- [ ] 一覧が出る\n", [added])


def test_直しは両方の章の同じ文に当て_済んだ条件と無くなった行には当てず_漏れた条件は始めの章へ足す() -> None:
    # 現状固定（#7110）: 構造を直す前の出力をそのまま期待値にした
    swap, done, gone = (criteria_edits.Edit(old, new, "理由") for old, new in (("乙", "乙2"), ("丙", "丙2"), ("無い", "x")))
    added, known = (criteria_edits.Edit(None, new, "理由") for new in ("丁", "甲"))
    both = "## 受け入れ条件\n\n- [ ] 甲\n- [ ] 乙\n\n## 期待する結果\n\n- [ ] 乙\n- [x] 丙\n\n## メモ\n\nx\n"
    assert criteria_edits.revised(both, [swap, done, gone, added, known]) == (
        "## 受け入れ条件\n\n- [ ] 甲\n- [ ] 乙2\n- [ ] 丁\n\n## 期待する結果\n\n- [ ] 乙2\n- [x] 丙\n\n## メモ\n\nx\n",
        [swap, swap, added, known],
    )
    second = "## 期待する結果\n\n- [ ] 乙\n"
    assert criteria_edits.revised(second, [added, swap]) == ("## 期待する結果\n\n- [ ] 乙2\n- [ ] 丁\n", [swap, added])
    none = "## メモ\n\nx\n"
    assert criteria_edits.revised(none, [added]) == ("## メモ\n\nx\n\n## 受け入れ条件\n\n- [ ] 丁\n", [added])
    assert criteria_edits.revised(none, [swap]) == (none, [])
