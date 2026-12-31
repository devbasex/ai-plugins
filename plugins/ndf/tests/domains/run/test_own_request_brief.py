"""`ndf supervisor` と `ndf run` が自分で組む質問と承認の行の、依頼の 4 項目（#7577）。

組む関数を `BUILDERS` に並べ、1 本のテストで 4 項目の見出しと順番を縛る。自分で質問か承認の行を組む関数を足したら、ここにも足す。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from ndf import contracts
from ndf.core import approval_route
from ndf.domains.ask import brief, choose, files, permit, play, window
from ndf.domains.ask.summary import SUBJECT
from ndf.domains.queue import asked_issue, decisions, release_end, settle_release, stocktake_asks
from ndf.domains.run import flow, gate, gate_brief, record
from ndf.domains.run import release as run_release
from ndf.domains.run.material import NOT_TOLD
from ndf.domains.tickets import scan
from ndf.domains.tickets.scan_rules import Candidate, Picked, Pool

from .test_run import Fake

NAMES = ["頼んでいること", "対象", "背景", "すぐ起きること"]
LINK, PULL = "https://github.com/o/r/issues/7", "https://github.com/o/r/pull/12"
HEAD = "a" * 40
BODY = "## なぜ\n\n- 毎回ファイルを書いている\n"
UPDATED = "2026-12-29T00:00:00Z"
DESIGN = decisions.Design(PULL, "登録の設計", "設計の本文", HEAD, ("issues/7/design.md",))
FORM = flow.load("game")["steps"]
ROUTE = approval_route.issue_route({}, "main")
HUMAN = {**ROUTE, "waits_for": approval_route.MERGE}
Rows = list[dict[str, str]]


def _decision(condition: str, *design: Any) -> Rows:
    facts = decisions.Facts("登録の画面", BODY, None, *(design or (None, "")), UPDATED)
    return brief.rows(decisions.decision_question("/none", 7, LINK, condition, facts))


def _job(repo: Path) -> flow.Job:
    (repo / ".ndf/run").mkdir(parents=True, exist_ok=True)
    job = flow.Job.open(7, repo / ".ndf/run", repo, Fake(repo))
    job.data.update(pr=70, title="登録を足す", remote="origin", base="main", worktree=str(repo), mode="light", times=[{}])
    return job


def _merge(repo: Path) -> dict[str, Any]:
    return gate._merge_waiting(_job(repo), "本番へのマージ", HEAD, [], ROUTE).approval


def _run(monkeypatch: pytest.MonkeyPatch, tip: str = HEAD) -> Any:
    """版上げの材料を読む口だけを差し替えた実行。"""
    monkeypatch.setattr(
        run_release,
        "_release_material",
        lambda run, version, landing, records: {
            "version": version, **gate.release_material("本番へのリリース", landing, "o/r", [5, 6], [])
        },
    )  # fmt: skip
    monkeypatch.setattr(run_release.release_pinned, "unreleased_note", lambda run, head: "無し")
    return SimpleNamespace(hub=SimpleNamespace(repo="o/r"), tip=tip, target="main", strategy=None)


def _version_pull() -> Any:
    return SimpleNamespace(number=12, head_sha=HEAD, title="版上げ", base_ref="develop")


def _release(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    return run_release._pull_material(_run(monkeypatch), "1.2.0", _version_pull(), [])


def _pinned(repo: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    return run_release._commit_material(_run(monkeypatch), repo / "approval.json", "1.2.0", "v1.2.0", HEAD)


def _return_pull(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    return run_release._held_on_github(_run(monkeypatch), _version_pull(), None, HUMAN).approval


def _release_ask(**changed: Any) -> dict[str, Any]:
    ask = {"level": "minor", "since": "v1.1.0", "lines": 30, "pulls": [{"number": 5, "title": "検索"}], "release_material": None}
    return {**ask, **changed}


def _filter_question() -> dict[str, Any]:
    one = Candidate({}, "トラッカー: 機能", 0, 0, 0, frozenset(), frozenset())
    found = scan.Found(Picked(None, (one,), True), Pool({}, (), (), (), 0), frozenset(), {}, {})
    return scan._filter_question(SimpleNamespace(filter=None), found, "report.json")  # type: ignore[arg-type]


def _reason() -> dict[str, Any]:
    request = {"title": "検索", "steps": [{}], "target": {"ref": "#7", "title": "検索を足す"}}
    return choose.reason_question({"id": "0" * 32, "request": request}, "期待と違う", None)


def _guard(repo: Path) -> dict[str, Any]:
    return permit.open_permit_question(repo / "ask", permit.stopped_operation(("push",), "git push", "x"), repo, None)


def _played(repo: Path, name: str) -> dict[str, Any]:
    form = next(step[name] for step in FORM if step["id"] == "play")
    return play.open_question(repo, form, 7, "ボールの ゲーム", "http://localhost:8000")


def _stocktake() -> dict[str, Any]:
    row = {"issue": 7, "action": "やらない", "reason": "目的が無くなった", "depth": "diff"}
    return stocktake_asks.stocktake_question(row, LINK, "#7", asked_issue.AskedIssue("登録の画面", UPDATED))


# 自分で質問か承認の行を組む関数 → 4 項目の並びと、対象か背景に出る実物
BUILDERS: dict[str, tuple[Callable[[Path, pytest.MonkeyPatch], Rows], str]] = {
    "設計の承認": (lambda repo, patch: _decision(f"decide: 設計の承認: {PULL}", DESIGN, ""), f"登録の設計（バージョン {HEAD[:12]}） {PULL}"),
    "要求の承認": (lambda repo, patch: _decision("decide: 要求の承認"), f"『登録の画面』（バージョン {UPDATED} に更新）"),
    "決めること": (lambda repo, patch: _decision("decide: 色を選ぶ"), "毎回ファイルを書いている"),
    "マージの承認": (lambda repo, patch: _merge(repo)["brief"], f"登録を足す（バージョン {HEAD[:12]}）"),
    "検証環境への PR": (
        lambda repo, patch: gate._waiting_on_github(_job(repo), "PR のマージ", 80, HEAD, HUMAN).approval["brief"], "PR #80"
    ),
    "リリースの承認": (lambda repo, patch: _release(patch)["brief"], "PR 2 件"),
    "PR を作らないリリースの承認": (lambda repo, patch: _pinned(repo, patch)["brief"], f"https://github.com/o/r/commit/{HEAD}"),
    "本番ブランチを戻す PR": (lambda repo, patch: _return_pull(patch)["brief"], "版上げ（バージョン"),
    "バージョンを出すか": (lambda repo, patch: settle_release.release_brief(_release_ask(), "1.2.0"), "#5『検索』"),
    "守りの質問": (lambda repo, patch: brief.rows(_guard(repo)), "git push"),
    "遊んで確かめる質問": (lambda repo, patch: brief.rows(_played(repo, "ask")), "ボールの ゲーム"),
    "どこが違うかの質問": (lambda repo, patch: brief.rows(_played(repo, "where")), "ボールの ゲーム"),
    "理由を選ぶ質問": (lambda repo, patch: brief.rows(_reason()), "検索を足す"),
    "チケットの抽出条件": (lambda repo, patch: brief.rows(_filter_question()), "issues.redmine.filter"),
}  # fmt: skip


@pytest.mark.parametrize("name", BUILDERS)
def test_自分で組む質問と承認の行は_どれも同じ見出しと順番の_4_項目を持つ(repo: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    build, seen = BUILDERS[name]
    rows = build(repo, monkeypatch)
    assert [row["name"] for row in rows] == NAMES
    assert contracts.schema_errors(rows, "schemas/approval-material.schema.json#/$defs/brief") == []
    assert any(seen in row["text"] for row in rows), rows


def test_承認の行は_先頭に対象の題_into_にすぐ起きることを持つ(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    merge, release = _merge(repo), _release(monkeypatch)
    assert (merge["what"], release["what"]) == ("『登録を足す』: 本番へのマージ", "『バージョン 1.2.0』: 本番へのリリース")
    assert [a["into"] for a in (merge, release)] == [a["brief"][3]["text"] for a in (merge, release)]
    assert "変更前の動作は読めなかった" in merge["brief"][2]["text"]


def test_即時修正の背景は_同じ番号のチケットを読まずに_PR_の題を書く(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    job = _job(repo)
    job.data[record.QUICK_FIX] = {}
    monkeypatch.setattr(job.outside, "issue", lambda number: {"title": "無関係のチケット", "body": ""})
    assert "#7『登録を足す』" in gate._merge_waiting(job, "本番へのマージ", HEAD, [], ROUTE).approval["brief"][2]["text"]


def test_利用者への影響は_後から届いたときだけリリースの背景に出る(monkeypatch: pytest.MonkeyPatch) -> None:
    release = _release(monkeypatch)
    assert f"利用者への影響は読めなかった（{NOT_TOLD}）" in release["brief"][2]["text"]
    impact = {"features": ["検索できる"], "fixes": [], "compatibility": "変わらない"}
    told = {"level": "minor", "release_material": {"user_impact": impact, "level_reason": None, "rollback": None}}
    got = release_end.with_told("minor", release, told)
    assert "新機能: 検索できる。修正: 無し。互換性: 変わらない" in got["brief"][2]["text"]
    assert {k: got[k] for k in ("what", "into")} == {k: release[k] for k in ("what", "into")}
    old = {k: v for k, v in release.items() if k != gate_brief.KEY}  # 前の形の記録
    assert gate_brief.KEY not in release_end.with_told("minor", old, told)


HEADINGS = [*SUBJECT.values(), "推す回答と理由", "選ぶとどうなるか", "分かったこと・資料"]


def test_棚卸しの質問は_6_つの見出しの順で見える() -> None:
    rows = brief.headed(_stocktake())
    assert [row["name"] for row in rows] == [*NAMES[:2], *HEADINGS]
    text = {row["key"]: row["text"] for row in rows}
    assert "#7『登録の画面』" in text["premise"] and "目的が無くなった" in text["problem"]
    assert "閉じてよいか" in text["to_decide"] and "次の棚卸しが Issue を閉じる" in text["effects"]
    assert all(text.values())


class _Unreadable:
    """どの読み取りも失敗する Issue の管理先。"""

    def __getattr__(self, name: str) -> Any:
        def fail(*_given: Any) -> Any:
            raise RuntimeError("HTTP 502")

        return fail


def test_実物を読めなくても_読めなかったと書いた質問と承認の行が出る(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    found = asked_issue.read_asked(_Unreadable(), 7)  # type: ignore[arg-type]
    assert (found.title, found.updated, found.body) == ("", None, "")
    facts = decisions.Facts(found.title, found.body, None, None, "HTTP 502", found.updated, found.unread)
    decided = [decisions.decision_question("/none", 7, LINK, c, facts) for c in (f"decide: 設計の承認: {PULL}", "decide: 色を選ぶ")]
    asked = stocktake_asks.stocktake_question({"issue": 7, "action": "やらない", "reason": "古い", "depth": "diff"}, LINK, "#7", found)
    job = _job(repo)
    job.data["title"] = None
    monkeypatch.setattr(job.outside, "issue", _Unreadable().issue)
    merge = gate._merge_waiting(job, "本番へのマージ", HEAD, [], ROUTE).approval
    released = settle_release.release_brief(_release_ask(since=None, lines=None, pulls=[]), None)
    for rows in (*(brief.rows(q) for q in decided), merge["brief"], released):
        assert [row["name"] for row in rows] == NAMES
        assert "読めなかった" in rows[1]["text"]
    assert all("読めなかった" in row["text"] for row in brief.headed(asked)[1:3])  # 対象と前提
    assert all("HTTP 502" in brief.rows(q)[2]["text"] for q in decided)


def test_読めない_Issue_の棚卸しも_言い方や言語の検査で断られずに残る(repo: Path) -> None:
    row = {"issue": 7, "action": "やらない", "reason": "先ほどの話のとおり obsolete", "depth": "diff"}
    assert stocktake_asks.keep_stocktake_question(str(repo), row, LINK)
    (kept,) = stocktake_asks._stocktake_asked(str(repo))
    assert [line.split(":")[0] for line in brief.projected(kept)["findings"][:3]] == HEADINGS[:3]


def test_端末でも_質問と承認の文は_4_項目から始まる(repo: Path) -> None:
    asking = {**_filter_question(), "evidence": []}  # 根拠の抜粋は、問う前に呼び出し元が実物から取る
    question = window.of({}, repo).ask(asking).metrics["ask_user_question"]
    asked = window.of({}, repo).ask(window.Gate(7, _merge(repo), "ndf run 7")).metrics["ask_user_question"]
    for given in (question, asked):
        assert [line.split(":")[0] for line in given["questions"][0]["question"].splitlines()[:4]] == NAMES


def test_学ぶ問いには_4_項目を付けない() -> None:
    learn = contracts.load_schema("schemas/ask.schema.json")["$defs"]["learn"]["properties"]
    assert not {brief.TARGET, brief.BACKGROUND, brief.HAPPENS_NEXT, brief.ASKS_FOR} & set(learn)
    shown = brief.projected({"id": "0" * 32, "source": files.LEARN, "question": "何をした？"})
    assert "findings" not in shown
