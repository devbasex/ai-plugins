"""`ndf supervisor` と `ndf run` が自分で組む質問と承認の行の、依頼の 6 見出し（#7577・#7795）。

組む関数を `BUILDERS` に並べ、1 本のテストで見出しと順番と、始めの 3 つの欄の中身を縛る。自分で質問か承認の行を組む関数を足したら、ここにも足す。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from ask_forms import HEADED_NAMES, assert_headed
from ndf import contracts
from ndf.core import approval_route
from ndf.domains.ask import brief, choose, files, permit, play, summary, window
from ndf.domains.queue import asked_issue, decisions, release_end, settle_release, status, stocktake_asks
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
# AI が書いた承認の材料。受け入れ条件は 2 件のうち 1 件を満たし、確かめていないことが 1 件ある
TOLD: dict[str, Any] = {
    "approval_material": {
        "behavior": {"before": "手で書く。", "after": "画面で足せる"},
        "impact": None,
        "criteria": [{"criterion": "足せる", "met": True, "test": "test_a"}, {"criterion": "消せる", "met": False, "test": "無い"}],
        "unverified": [{"what": "古い端末", "impact": "崩れる"}],
        "rollback": None,
    }
}
# 判断の AI が後から届ける、利用者への影響
IMPACT = {
    "level": "minor",
    "release_material": {
        "user_impact": {"features": ["検索できる"], "fixes": [], "compatibility": "変わらない"}, "level_reason": None, "rollback": None
    },
}  # fmt: skip


def _decision(condition: str, *design: Any) -> Rows:
    facts = decisions.Facts("登録の画面", BODY, None, *(design or (None, "")), UPDATED)
    return brief.headed(decisions.decision_question("/none", 7, LINK, condition, facts))


def _job(repo: Path) -> flow.Job:
    (repo / ".ndf/run").mkdir(parents=True, exist_ok=True)
    job = flow.Job.open(7, repo / ".ndf/run", repo, Fake(repo))
    job.data.update(pr=70, title="登録を足す", remote="origin", base="main", worktree=str(repo), mode="light", times=[{}])
    return job


def _merge(repo: Path, **told: Any) -> dict[str, Any]:
    job = _job(repo)
    job.data.update(told)
    return gate._merge_waiting(job, "本番へのマージ", HEAD, [], ROUTE).approval


def _staging(repo: Path, **told: Any) -> dict[str, Any]:
    job = _job(repo)
    job.data.update(told)
    return gate._waiting_on_github(job, "PR のマージ", 80, HEAD, HUMAN).approval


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


# 自分で質問か承認の行を組む関数 → 見出しと中身の並びと、どこかに出る実物と、始めの 3 つの欄に入る中身。
# Issue・コメント・守りのファイルの承認とフェーズの質問は、組むのに要る世界を持つそれぞれのテストが同じ検査で見る
BUILDERS: dict[str, tuple[Callable[[Path, pytest.MonkeyPatch], Rows], str, tuple[str, str, str]]] = {
    "設計の承認": (
        lambda repo, patch: _decision(f"decide: 設計の承認: {PULL}", DESIGN, ""),
        f"登録の設計（バージョン {HEAD[:12]}） {PULL}",
        ("『登録の画面』の話。毎回ファイルを書いている", "承認するまで #7 は作り始めない", "設計を承認するか。決まると、#7 の作業が始まる"),
    ),
    "要求の承認": (
        lambda repo, patch: _decision("decide: 要求の承認"),
        f"『登録の画面』（バージョン {UPDATED} に更新）",
        ("『登録の画面』の話", "承認するまで #7 は作り始めない", "要求を承認するか。決まると、#7 の作業が始まる"),
    ),
    "決めること": (
        lambda repo, patch: _decision("decide: 色を選ぶ"),
        "毎回ファイルを書いている",
        ("『登録の画面』の話", "決まるまで #7 は作業を始めない", "色を選ぶ。決まると、#7 の作業が始まる"),
    ),
    "マージの承認": (
        lambda repo, patch: _merge(repo, **TOLD)["brief"],
        f"登録を足す（バージョン {HEAD[:12]}）",
        ("の変更を入れる話", "手で書く。承認するまで、この変更は届かない", "PR をマージするか。マージすると、次の動作になる: 画面で足せる"),
    ),
    "クラウド検証環境への PR": (
        lambda repo, patch: _staging(repo, **TOLD)["brief"],
        "PR #80",
        ("クラウド検証環境で確かめるために入れる話", "手で書く。承認するまで、この変更は届かない", "クラウド検証環境のブランチへの PR をマージするか。マージすると、次の動作になる: 画面で足せる"),
    ),
    "リリースの承認": (
        lambda repo, patch: _release(patch)["brief"],
        "https://github.com/o/r/pull/5",
        ("PR 2 件をまとめて利用者へ出す話", "含む変更が利用者へ届かない", "バージョン 1.2.0 を出すか。出すと起きる利用者への影響"),
    ),
    "PR を作らないリリースの承認": (
        lambda repo, patch: _pinned(repo, patch)["brief"],
        f"https://github.com/o/r/commit/{HEAD}",
        ("PR 2 件をまとめて利用者へ出す話", "含む変更が利用者へ届かない", "バージョン 1.2.0 を出すか"),
    ),
    "本番ブランチを戻す PR": (
        lambda repo, patch: _return_pull(patch)["brief"],
        "版上げ（バージョン",
        ("main だけにある変更を develop へ戻す話", "リリースの残りの工程が進まない", "develop へ戻す PR をマージするか"),
    ),
    "バージョンを出すか": (
        lambda repo, patch: settle_release.release_brief(_release_ask(), "1.2.0"),
        "#5『検索』",
        ("v1.1.0 から 30 行・PR 1 件が変わった", "含む変更が利用者へ届かない", "バージョン 1.2.0（minor）を出すか。出すと回答すると、版上げの PR を作り始める"),
    ),
    "守りの質問": (
        lambda repo, patch: brief.headed(_guard(repo)),
        "git push",
        ("外へ出る操作をしようとした", "この操作だけが止まっている", "1 回だけ通してよいか"),
    ),
    "遊んで確かめる質問": (
        lambda repo, patch: brief.headed(_played(repo, "ask")),
        "ボールの ゲーム",
        ("あそべる ところまで できたよ", "こたえが 来るまで", "思ったとおりに できたかを きめてね"),
    ),
    "どこが違うかの質問": (
        lambda repo, patch: brief.headed(_played(repo, "where")),
        "ボールの ゲーム",
        ("思ったのと ちがった", "こたえが 来たら", "どこを なおすかを きめてね"),
    ),
    "理由を選ぶ質問": (
        lambda repo, patch: brief.headed(_reason()),
        "検索を足す",
        ("「期待と違う」と回答した", "確かめた結果が記録されない", "どれが一番近いか"),
    ),
    "チケットの抽出条件": (
        lambda repo, patch: brief.headed({**_filter_question(), "evidence": []}),
        "issues.redmine.filter",
        ("Redmine のチケットで管理している", "決まるまで、", "このリポジトリの対象にするか"),
    ),
    "棚卸しの質問": (
        lambda repo, patch: brief.headed(_stocktake()),
        f"『登録の画面』（バージョン {UPDATED} に更新）",
        ("対象は #7『登録の画面』", "目的が無くなった", "閉じてよいか"),
    ),
}  # fmt: skip


@pytest.mark.parametrize("name", BUILDERS)
def test_自分で組む質問と承認の行は_どれも同じ見出しと順で_始めの_3_つの欄に中身を持つ(
    repo: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    build, seen, subject = BUILDERS[name]
    rows = build(repo, monkeypatch)
    assert_headed(rows, *subject)
    assert any(seen in row["text"] for row in rows), rows


def _texts(approval: dict[str, Any]) -> dict[str, str]:
    return {row["key"]: row["text"] for row in approval["brief"]}


def test_承認の行は_先頭に対象の題を持ち_承認と却下で起きることを書く(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    merge, release = _merge(repo), _release(monkeypatch)
    assert (merge["what"], release["what"]) == ("『登録を足す』: 本番へのマージ", "『バージョン 1.2.0』: 本番へのリリース")
    assert _texts(merge)["effects"].splitlines() == [
        "承認する: main へマージし、本番へ反映され得る",
        "却下する: 理由を渡し、実装の工程からやり直す",
    ]
    assert release["into"].removeprefix("承認すると ") in _texts(release)["effects"]


def test_マージの承認は_満たした数と確かめていない数と_PR_を書く(repo: Path) -> None:
    facts = _texts(_staging(repo, **TOLD))["facts"].splitlines()
    assert facts == ["受け入れ条件: 2 件のうち 1 件を満たした", "確かめていないこと: 1 件", "PR: https://github.com/o/r/pull/80"]


def test_AI_が材料を書かなかったマージの承認は_読めなかったと書いて出る(repo: Path) -> None:
    texts = _texts(_merge(repo))
    assert f"変更前の動作は読めなかった（{NOT_TOLD}）" in texts["problem"]
    assert f"マージした後の動作は読めなかった（{NOT_TOLD}）" in texts["to_decide"]
    assert f"受け入れ条件は読めなかった（{NOT_TOLD}）" in texts["facts"]


def test_即時修正の前提は_同じ番号のチケットを読まずに_PR_の題を書く(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    job = _job(repo)
    job.data[record.QUICK_FIX] = {}
    monkeypatch.setattr(job.outside, "issue", lambda number: {"title": "無関係のチケット", "body": ""})
    assert "#7『登録を足す』" in _texts(gate._merge_waiting(job, "本番へのマージ", HEAD, [], ROUTE).approval)["premise"]


def test_利用者への影響は_後から届いたときだけリリースの承認に出る(monkeypatch: pytest.MonkeyPatch) -> None:
    release = _release(monkeypatch)
    assert f"利用者への影響は読めなかった（{NOT_TOLD}）" in _texts(release)["to_decide"]
    got = release_end.with_told("minor", release, IMPACT)
    for key in ("to_decide", "facts"):
        assert "新機能: 検索できる。修正: 無し。互換性: 変わらない" in _texts(got)[key]
    assert {k: got[k] for k in ("what", "into")} == {k: release[k] for k in ("what", "into")}
    old = {k: v for k, v in release.items() if k != gate_brief.KEY}  # 前の形の記録
    assert gate_brief.KEY not in release_end.with_told("minor", old, IMPACT)


def test_前の形の_4_件の承認の記録を_読んで聞ける(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    four = [{"name": name, "text": f"{name}の文"} for name in NAMES]
    old = {**_release(monkeypatch), "brief": four}
    assert contracts.schema_errors(four, "schemas/approval-material.schema.json#/$defs/brief") == []
    asked = window.of({}, repo).ask(window.Gate(7, old, "ndf run 7")).metrics["ask_user_question"]
    assert asked["questions"][0]["question"].splitlines()[:4] == [f"{name}: {name}の文" for name in NAMES]
    assert [row["name"] for row in release_end.with_told("minor", old, IMPACT)["brief"]] == HEADED_NAMES


def test_棚卸しの質問は_承認すると起きることを書く() -> None:
    text = {row["key"]: row["text"] for row in brief.headed(_stocktake())}
    assert "次の棚卸しが Issue を閉じる" in text["effects"]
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
    for rows in (*map(brief.headed, (*decided, asked)), merge["brief"], released):
        assert [row["name"] for row in rows] == HEADED_NAMES
        assert "読めなかった" in rows[1]["text"] and "読めなかった" in rows[2]["text"]
    assert all("HTTP 502" in brief.headed(q)[2]["text"] for q in decided)


def test_読めない_Issue_の棚卸しも_言い方や言語の検査で断られずに残る(repo: Path) -> None:
    row = {"issue": 7, "action": "やらない", "reason": "先ほどの話のとおり obsolete", "depth": "diff"}
    assert stocktake_asks.keep_stocktake_question(str(repo), row, LINK)
    (kept,) = stocktake_asks._stocktake_asked(str(repo))
    assert [line.split(":")[0] for line in brief.projected(kept)["findings"][:3]] == HEADED_NAMES[2:5]


def test_端末でも_質問と承認の文は_見出しの行から始まる(repo: Path) -> None:
    asking = {**_filter_question(), "evidence": []}  # 根拠の抜粋は、問う前に呼び出し元が実物から取る
    question = window.of({}, repo).ask(asking).metrics["ask_user_question"]
    asked = window.of({}, repo).ask(window.Gate(7, _merge(repo), "ndf run 7")).metrics["ask_user_question"]
    names = [[line.split(":")[0] for line in given["questions"][0]["question"].splitlines()] for given in (question, asked)]
    assert names[0][:3] == HEADED_NAMES[2:5]
    assert [name for name in names[1] if name in HEADED_NAMES] == HEADED_NAMES


def test_学ぶ問いには_4_項目を付けない() -> None:
    learn = contracts.load_schema("schemas/ask.schema.json")["$defs"]["learn"]["properties"]
    assert not {brief.TARGET, summary.PREMISE, brief.HAPPENS_NEXT, brief.ASKS_FOR} & set(learn)
    shown = brief.projected({"id": "0" * 32, "source": files.LEARN, "question": "何をした？"})
    assert "findings" not in shown


def test_マージの承認は_AI_が書いた_1_文をそのまま渡し_書かなければ付けない(repo: Path) -> None:
    told = {"approval_material": {**TOLD["approval_material"], "headline": "登録の画面を入れるか"}}
    assert (_merge(repo, **told)["headline"], _staging(repo, **told)["headline"]) == ("登録の画面を入れるか",) * 2
    empty = {"approval_material": {**TOLD["approval_material"], "headline": None}}
    assert ["headline" in _merge(repo, **data) for data in (TOLD, empty)] == [False, False]


def test_リリースと本番ブランチを戻す承認は_何を決めるかの_1_文を持つ(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    release, back = _release(monkeypatch), _return_pull(monkeypatch)
    assert (release["headline"], back["headline"]) == ("1.2.0 を出すか", "main の変更を戻すか")


@pytest.mark.parametrize(("versions", "headline"), [({"minor": "1.2.0"}, "1.2.0 を出すか"), ({}, None)])
def test_バージョンを出すかの質問の行は_バージョンが分かるときだけ_1_文を持つ(
    repo: Path, versions: dict[str, str], headline: str | None
) -> None:
    ask = {**_release_ask(), "question": "出すか", status.NEXT_VERSIONS: versions}
    (row,) = status._release_items(str(repo), {status.RELEASE_ASK: ask, status.RELEASE_RUN: None})
    assert row.get("headline") == headline
