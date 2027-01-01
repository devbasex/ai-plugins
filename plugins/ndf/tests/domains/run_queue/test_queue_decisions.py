"""`ndf supervisor` の決めるだけの条件: レフェリーが決められずにオーガナイザーへ上げた `decide:` の行を質問にして 1 回だけ出し、
回答で Issue を変えて流す（#6437・#6488）。"""

from __future__ import annotations

import base64

import subprocess
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.core import places
from ndf.domains.ask import cli as ask_cli
from ndf.domains.ask import approval_proof, store
from ndf.domains.queue import decisions, events, judge_materials, notices, observe, plan, referee, settle, shape, start_waits, status
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import world as world_mod

from ndf.domains.run import leftover, requirement_gate, start_conditions

from .test_queue_plan import Fake, _quick_rest, answer  # noqa: F401 周の休みを短くする
from .test_queue_verifications import Issues

DECIDE = "decide: オーナーが docs/design.md の設計を承認する"
BODY = f"本文\n\n## 着手の条件\n\n- {DECIDE}\n"


@pytest.fixture
def main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = tmp_path / "main"
    (repo / "docs").mkdir(parents=True)
    (repo / "docs/design.md").write_text("# 設計\n\n仕分けの表\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    monkeypatch.chdir(repo)
    return repo


class World(Fake):
    """条件待ちの Issue 123 を持つ偽の外の口。質問と回答は本物の状態の保存先に残し、本文は偽の Issue の管理先が持つ。"""

    def __init__(self, body: str = BODY) -> None:
        super().__init__([])
        self.issues = Issues(body)

    def waiting_rows(self, main: str) -> list[dict[str, Any]]:
        body = self.issues.bodies[123]
        return [] if 123 in self.issues.closed else [{"number": 123, "updated_at": str(hash(body)), "body": body}]

    def unlabel_waiting(self, main: str, number: int) -> None:
        self.calls.append(("unlabel", number))

    merged = True  # 設計の PR がマージ済みか

    def design_merged(self, main: str, number: int, design: str) -> bool:
        return self.merged

    def built_issues(self, main: str, numbers: Sequence[int], fresh: Sequence[int] = ()) -> set[int]:
        return set(numbers) if self.merged else set()

    def queued_rows(self, main: str, numbers: Any) -> list[dict[str, Any]]:
        return [{"number": n, "updated_at": None, "body": self.issues.bodies[n]} for n in numbers]

    design: Optional[decisions.Design] = None

    def ask_decision(self, main: str, number: int, condition: str, reason: Optional[str] = None) -> None:
        facts = decisions.Facts("キーの登録の画面", self.issues.body(number), reason, self.design)
        decisions.keep_decision(
            main, decisions.decision_question(main, number, self.issues.link(number), condition, facts), self.issues.body(number)
        )

    def apply_decision(self, main: str, question: dict[str, Any]) -> dict[str, Any]:
        return decisions.apply_answer(question, self.issues)


def _cycle(world: World, main: Path, entry: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """休みの読み直しのうち、回答を写す・条件待ちを読む・質問を出すを 1 回行う。レフェリーは決めることをどれも決められずに上げたとする。"""
    entry = entry if entry is not None else {**shape.new_entry(), "authors": "all"}
    observe.apply_decisions(world, str(main), entry)  # type: ignore[arg-type]
    observe.read_waits(world, str(main), entry)  # type: ignore[arg-type]
    for row in entry[shape.WAITS]:
        for c in start_waits.decisions_of(row):
            referee.escalate(entry, referee.DECIDE_KIND, row["issue"], c["text"], "指針と MVV で決まらない")
    observe.ask_decisions(world, str(main), entry)  # type: ignore[arg-type]
    return entry


def _answer(main: Path, option: Optional[str], note: Optional[str] = None) -> None:
    folder = places.prepare("ndf-ask", main)
    (asked,) = decisions.asked(str(main)).values()
    store.settle(folder, asked["id"], store.ANSWERED, {"option": option, "note": note, "by": "オーナー"})


def test_decide_の行は質問を_1_回だけ出し_選択肢と根拠のファイルを添え_周をまたいでも出し直さない(main: Path) -> None:
    world = World()
    entry = _cycle(world, main)
    entry = _cycle(world, main, entry)
    _cycle(world, main)  # 計画の値が無くなっても（起動し直し）、出した質問は状態の保存先から読む
    (asked,) = decisions.asked(str(main)).values()
    assert (asked["decide"]["issue"], asked["decide"]["condition"]) == (123, DECIDE) and asked["state"] == store.WAITING
    assert [o["label"] for o in asked["options"]] == [decisions.APPROVE, decisions.CHANGE, decisions.DROP]
    assert [e["kind"] for e in asked["evidence"]] == ["issue", "file"] and "仕分けの表" in asked["evidence"][1]["excerpt"]
    assert entry["queue"] == [] and start_waits.decisions_of(entry[shape.WAITS][0])


def test_status_はオーガナイザーへ上げた決めることを回答の仕方と一緒に出し_人へは知らせない(
    main: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = World(f"{BODY}- human: 実機で見る\n")
    entry = _cycle(world, main)
    (asked,) = decisions.asked(str(main)).values()
    state = {**shape.initial(), "repos": {str(main): entry}}
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    got = status.state_result("queue", main, None)
    assert queue_cli.result.emit(got) == 0  # 結果のスキーマに通る
    (item,) = [i for i in got["items"] if i["kind"] == "issue"]
    assert (item["name"], item["result"], item["asks"]) == ("#123", "escalated", [asked["id"]])  # 指す質問の ID を項目に持つ（#6475）
    assert f"ndf ask answer {asked['id']} --option {decisions.APPROVE}" in item["reason"]
    kinds = [n[2] for n in notices._repo_notices(str(main), entry)]
    assert kinds == ["human_work"]  # 決めることは人へ直に流さない（#6488）


def test_承認すると行にチェックを付けて回答を進行に書き_そのサイクルで流す(main: Path) -> None:
    world = World()
    entry = _cycle(world, main)
    _answer(main, decisions.APPROVE)
    entry = _cycle(world, main, entry)
    body = world.issues.bodies[123]
    assert f"- [x] {DECIDE}（承認する: オーナー・" in body
    assert f"## 進行\n\n- 承認する: {DECIDE}（オーナー・" in body
    assert (entry[shape.WAITS], entry["queue"], world.calls) == ([], [123], [("unlabel", 123)])


@pytest.mark.parametrize(
    ("note", "said"),
    [
        (" 承認する ", "承認する: "),  # 選択肢を落としたフロントが送る、文だけの承認（#6562）
        ("承認する\n名前は後で揃える", "承認する: "),  # 1 行目が選択肢の名前（nd-factory の今のバージョンが送る形）
        ("表の 3 行目の語を直す", "変更要求: "),  # どの選択肢でもない文は、今までどおり変更要求
    ],
)
def test_文だけの回答も_ndf_ask_answer_で選択肢の名前なら_その選択肢として写す(
    main: Path, capsys: pytest.CaptureFixture[str], note: str, said: str
) -> None:
    world = World()
    entry = _cycle(world, main)
    (asked,) = decisions.asked(str(main)).values()
    ask_cli.main(["answer", asked["id"], "--note", note])
    capsys.readouterr()
    _cycle(world, main, entry)
    assert f"## 進行\n\n- {said}{DECIDE}（" in world.issues.bodies[123]


def test_変更要求と直す所を本文に写して流す(main: Path) -> None:
    world = World()
    entry = _cycle(world, main)
    _answer(main, decisions.CHANGE, "表の 3 行目の語を直す")
    entry = _cycle(world, main, entry)
    assert "## 直す所\n\n- 表の 3 行目の語を直す（オーナー・" in world.issues.bodies[123]
    assert entry["queue"] == [123]


def test_作らないと回答を進行に書いて閉じ_流さない(main: Path) -> None:
    world = World()
    entry = _cycle(world, main)
    _answer(main, decisions.DROP)
    entry = _cycle(world, main, entry)
    assert world.issues.closed == [123] and "- 作らない: decide:" in world.issues.bodies[123]
    assert (entry[shape.WAITS], entry["queue"]) == ([], [])


def test_回答は_1_回だけ_Issue_へ写す(main: Path) -> None:
    world = World()
    entry = _cycle(world, main)
    _answer(main, decisions.CHANGE, "直す")
    _cycle(world, main, entry)
    _cycle(world, main, entry)
    assert world.issues.bodies[123].count("- 変更要求:") == 1 and decisions.unapplied_decisions(str(main)) == []


def test_画面で書き換えた改行の本文でも_回答は進行の見出し_1_つに_1_回だけ書き_2_回のサイクルと写し直しで重ねない(main: Path) -> None:
    # GitHub の画面で書き換えた本文は改行が `\r\n` になる。見出しを読めないと `## 進行` を末尾にもう 1 つ足していた（#6453）
    world = World(f"{BODY}\n## 進行\n\n- 済み: 前の作業\n".replace("\n", "\r\n"))
    entry = _cycle(world, main)
    _answer(main, decisions.APPROVE)
    entry = _cycle(world, main, entry)
    entry = _cycle(world, main, entry)
    (asked,) = decisions.asked(str(main)).values()
    decisions.apply_answer(asked, world.issues)  # 写した記録を残す前に落ち、次のサイクルで写し直したとき
    body = world.issues.bodies[123]
    assert body.count("## 進行") == 1 and body.count(f"- 承認する: {DECIDE}") == 1 and "- 済み: 前の作業" in body
    assert body.count(f"- [x] {DECIDE}") == 1 and entry["queue"] == [123]


def test_決めることの回答を進行に書いても_同じ_Issue_の_human_の行は人の作業待ちのまま(main: Path) -> None:
    world = World(f"{BODY}- human: 実機で見る\n")
    entry = _cycle(world, main)
    _answer(main, decisions.APPROVE)
    entry = _cycle(world, main, entry)
    (row,) = entry[shape.WAITS]
    assert [c["text"] for c in start_waits.human_work_of(row)] == ["human: 実機で見る"] and entry["queue"] == []


DESIGN = "decide: 設計の承認: https://github.com/o/r/pull/12"


def test_同じ設計の承認を古い形と新しい形で書いても_質問は_1_つで_status_の行も_1_つになり_設計の_PR_へのリンクを持つ(
    main: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # フロントに同じ設計の承認が 2 行（質問と承認）で出ない（devbasex/nd-factory#1309・#6490）
    world = World(f"本文\n\n## 着手の条件\n\n- {DESIGN}\n- decide: ndf-gate:1 設計 PR https://github.com/o/r/pull/12 のマージ\n")
    entry = _cycle(world, main)
    _cycle(world, main, entry)
    (asked,) = decisions.asked(str(main)).values()
    assert asked["decide"]["condition"] == DESIGN
    assert [(e["kind"], e["url"]) for e in asked["evidence"]] == [
        ("issue", world.issues.link(123)),
        ("issue", "https://github.com/o/r/pull/12"),
    ]
    state = {**shape.initial(), "repos": {str(main): entry}}
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    got = status.state_result("queue", main, None)
    (item,) = [i for i in got["items"] if i["kind"] == "issue"]
    assert (item["result"], item["asks"]) == ("escalated", [asked["id"]])  # 設計の承認はレフェリーが決めず、オーガナイザーへ上げる（#6488）


def test_古い形の行で出した承認待ちの質問は新しい形の行の質問と読み_出し直さず_回答で行にチェックを付ける(main: Path) -> None:
    old = "decide: ndf-gate:1 設計 PR https://github.com/o/r/pull/12 のマージ"
    world = World(f"本文\n\n## 着手の条件\n\n- {old}\n")
    question = decisions.decision_question(str(main), 123, world.issues.link(123), old)  # 古い形のまま残った質問
    decisions.keep_decision(str(main), question, world.issues.body(123))
    entry = _cycle(world, main)
    (asked,) = decisions.asked(str(main)).values()
    assert asked["decide"]["condition"] == old  # 新しい質問を出していない
    _answer(main, decisions.APPROVE)
    entry = _cycle(world, main, entry)
    assert f"- [x] {DESIGN}（承認する: オーナー・" in world.issues.bodies[123]
    assert entry["queue"] == [123]


# 受け入れ条件にも同じ設計の承認の行がある本文（ai-plugins#6510・#6518・nd-factory#1385）。受け入れ条件の文は着手の条件と書き方が違う
CRITERION = "decide: 設計の承認（オーナー）: 仕分けの表"
WITH_CRITERIA = (
    f"本文\n\n## 受け入れ条件\n\n- [ ] {CRITERION}\n- [ ] check: github-actions: 受け入れ条件の decide: の行を単体テストで見る\n"
    f"\n## 着手の条件\n\n- {DESIGN}\n"
)


def test_設計を承認すると受け入れ条件の同じ判断の_decide_の行も_x_になり回答者と時刻が添えられ_同じ承認の質問を出し直さない(
    main: Path,
) -> None:
    world = World(WITH_CRITERIA)
    entry = _cycle(world, main)
    _answer(main, decisions.APPROVE)
    entry = _cycle(world, main, entry)
    _cycle(world, main, entry)
    body = world.issues.bodies[123]
    assert f"- [x] {CRITERION}（承認する: オーナー・" in body
    assert "- [ ] check: github-actions: 受け入れ条件の decide: の行" in body  # 文の途中に decide: がある行は判断の行でない
    assert len(decisions.asked(str(main))) == 1
    assert entry["queue"] == [123]


def test_レフェリーが決めた_decide_の行は受け入れ条件の同じ行にも決めたことを添えて_x_を付ける() -> None:
    issues = Issues(f"本文\n\n## 受け入れ条件\n\n- [ ] {DECIDE}\n\n## 着手の条件\n\n- {DECIDE}\n")
    assert decisions.decide_in_issue(issues, 123, DECIDE, "承認する", "指針に沿う")  # type: ignore[arg-type]
    assert f"## 受け入れ条件\n\n- [x] {DECIDE}（{decisions.DECIDED}: 承認する）" in issues.bodies[123]


# 設計の PR だけがマージされ、`ndf run` が残りの設計の承認だけを着手の条件に書いた Issue（devbasex/nd-factory#1440・#6551）
LEFT_DESIGN = (
    "本文\n\n## 受け入れ条件\n\n- [ ] decide: 設計の承認: <この設計の PR の URL>\n- [ ] 画面でキーを登録できる\n\n"
    + start_conditions.conditions_section([DESIGN])
)


def test_設計の承認を待つ_Issue_は判断の_AI_がキューに入れても流さず_承認の質問を_1_件だけ出す(main: Path) -> None:
    world = World(LEFT_DESIGN)
    entry = _cycle(world, main)
    errors = settle.settle_answer(world, str(main), entry, {"answer": answer(queue=[123])}, [])
    entry = _cycle(world, main, entry)
    assert entry["queue"] == [] and errors == ["#123 は本文の着手の条件が揃うのを待つので流さない"]
    (asked,) = decisions.asked(str(main)).values()
    assert asked["decide"]["condition"] == DESIGN


def test_設計を承認すると受け入れ条件と着手の条件の両方にチェックが付き_残りの作りを流す(main: Path) -> None:
    world = World(LEFT_DESIGN)
    entry = _cycle(world, main)
    _answer(main, decisions.APPROVE)
    entry = _cycle(world, main, entry)
    body = world.issues.bodies[123]
    assert "- [x] decide: 設計の承認: <この設計の PR の URL>（承認する: オーナー・" in body
    assert f"- [x] {DESIGN}（承認する: オーナー・" in body and "- [ ] 画面でキーを登録できる" in body
    assert (entry[shape.WAITS], entry["queue"]) == ([], [123])


# 設計の PR がマージされ、設計の承認のほかに、マージ後の確かめと人の作業が残った Issue（devbasex/nd-factory#2045・#7192）
CHECK_LEFT = f"- [ ] {start_conditions.CHECK}: github-actions: 画面を開いて見る"
LEFT_CHECKS = f"{LEFT_DESIGN}{CHECK_LEFT}\n- [ ] human: 実機で見る\n"
FIXED_DESIGN = DESIGN.replace("/12", "/13")


def _changed(main: Path, world: World) -> dict[str, Any]:
    """設計の承認の質問に「変更要求」と回答した後のサイクルまで進めた計画。"""
    entry = _cycle(world, main)
    entry[shape.VERIFYING] = [{"issue": 123, "reason": "残りの条件"}]
    _answer(main, decisions.CHANGE, "表の 3 行目の語を直す")
    return _cycle(world, main, entry)


def test_マージ済みの設計への変更要求は_確かめの行が残っていても_確かめ待ちから外して流し_閉じない(main: Path) -> None:
    world = World(LEFT_CHECKS)
    entry = _changed(main, world)
    assert (entry[shape.WAITS], entry[shape.VERIFYING], entry["queue"]) == ([], [], [123])
    assert world.calls == [("unlabel", 123)] and world.issues.closed == []
    assert "## 直す所\n\n- 表の 3 行目の語を直す（オーナー・" in world.issues.bodies[123]
    assert not observe.hold_unready(world, str(main), entry, [123])  # type: ignore[arg-type]  # 始める直前にも条件待ちへ戻さない
    left = {"unmet": [DESIGN, CHECK_LEFT.removeprefix("- [ ] ")], "unmet_code": False, "conditions": None}
    assert not leftover.waits(left, world.issues.bodies[123])  # 判断の材料も確かめ待ちに載せない


def test_変更要求の回答が進行に写った_partial_は確かめ待ちの材料に入らず_設計を直す_Issue_として渡りキューに残る(main: Path) -> None:
    """回答の写しを確かめの結果と読むと、判断が確かめ待ちとしてキューから外す。材料の一覧に、条件待ちのラベルがまだ残る時点（#7489）。"""
    world = World(LEFT_CHECKS)
    entry = _changed(main, world)
    body = world.issues.bodies[123]
    assert f"## 進行\n\n- {decisions.CHANGE}: {DESIGN}" in body
    listed = {"number": 123, "title": "t", "labels": [{"name": start_conditions.LABEL}], "body": body,
              "html_url": "https://github.com/o/r/issues/123", "user": {"login": "o"}, "author_association": "OWNER"}  # fmt: skip
    unmet = [DESIGN, CHECK_LEFT.removeprefix("- [ ] ")]
    row = {"name": "#123", "result": "partial", "pr": 12, "unmet": unmet, "unmet_code": False, "conditions": None}
    (item,), verifying, _foreign = judge_materials.open_issues([listed], [row])
    assert verifying == []
    assert item["run"]["redesign"] == "https://github.com/o/r/pull/12"
    judged = {"answer": answer(queue=[123]), shape.VERIFYING: verifying}
    assert settle.settle_answer(world, str(main), entry, judged, []) == []
    assert (entry["queue"], entry[shape.VERIFYING]) == ([123], [])


def test_確かめの行だけが残る設計への変更要求は_確かめが済んでいても閉じずに流す(main: Path) -> None:
    world = World(f"{LEFT_DESIGN}{CHECK_LEFT.replace('[ ]', '[x]')}\n")
    assert _changed(main, world)["queue"] == [123] and world.issues.closed == []


def test_マージしていない設計への変更要求は_ほかの着手の条件が揃うまで待つ(main: Path) -> None:
    world = World(LEFT_CHECKS)
    world.merged = False
    entry = _changed(main, world)
    assert entry["queue"] == [] and [w["issue"] for w in entry[shape.WAITS]] == [123]


def test_設計を直した_PR_の承認を新しい質問で聞き_前の回答を承認と数えない(main: Path) -> None:
    world = World(LEFT_CHECKS)
    entry = _changed(main, world)
    assert "- [ ] decide: 設計の承認: <この設計の PR の URL>" in world.issues.bodies[123]  # 受け入れ条件は満たしたことにしない
    # 直した設計の PR がマージされ、`ndf run` が残りを着手の条件に書き直した
    world.issues.put_in_body(123, start_conditions.HEADING, start_conditions.conditions_section([FIXED_DESIGN]))
    entry["queue"] = []
    entry = _cycle(world, main, entry)
    first, second = decisions.asked(str(main)).values()
    assert (first["state"], second["state"]) == (store.ANSWERED, store.WAITING)
    assert second["decide"]["condition"] == FIXED_DESIGN and entry["queue"] == []
    assert leftover.design_waits([DESIGN], world.issues.bodies[123])
    store.settle(
        places.prepare("ndf-ask", main), second["id"], store.ANSWERED, {"option": decisions.APPROVE, "note": None, "by": "オーナー"}
    )
    entry = _cycle(world, main, entry)
    assert entry["queue"] == [123] and not leftover.design_waits([DESIGN], world.issues.bodies[123])


@pytest.mark.parametrize(("design", "merged"), [("#12", True), ("https://github.com/o/r/pull/12", False)])
def test_設計の_PR_がマージ済みかは_承認の行が指す_PR_から読む(monkeypatch: pytest.MonkeyPatch, design: str, merged: bool) -> None:
    read: list[tuple[str, int]] = []

    class Hub:
        def __init__(self, repo: str, client: object) -> None:
            self.repo = repo

        def pull(self, number: int) -> SimpleNamespace:
            read.append((self.repo, number))
            return SimpleNamespace(merged=merged)

    monkeypatch.setattr(world_mod.github, "GitHub", Hub)
    monkeypatch.setattr(world_mod.github, "client", lambda: None)
    monkeypatch.setattr(world_mod.World, "_issues", lambda self, main: SimpleNamespace(link=lambda n: f"https://github.com/o/r/issues/{n}"))
    world = world_mod.World.__new__(world_mod.World)
    assert world.design_merged("main", 123, design) is merged and read == [("o/r", 12)]


@pytest.mark.parametrize(
    ("text", "points"),
    [
        ("前置き\r\n\r\n## なぜ変えたか\r\n\r\n- [x] 一\r\n1. 二\r\n* 一\r\n", ["一", "二"]),
        ("## 変わること\n\n```\n## なぜ\n囲みの中\n```\n後\n\n| 表 |\n> 引用\nCloses: #1\n<!-- コメント -->\n🤖 署名\n", ["後"]),
        ("## 概要\n\n### 詳しく\n\n下の行\n\n## 理由\n\n理由の行\n", ["理由の行"]),
        ("## 概要\n\n## ほか\n\n行\n", []),
        ("前置き\n\n## ほか\n\n行\n\n## 着手の条件\n\n- 条件\n\n## 進行\n\n- 経過\n", ["前置き", "行"]),
        ("\n".join("abcdefg"), ["a", "b", "c", "d", "e"]),
        ("", []),
    ],
    ids=["記号を外して重ねない", "囲みと表と署名", "下の見出しは別のセクション", "空の見出し", "条件と経過", "上限", "空"],
)
def test_本文の要点の取り方(text: str, points: list[str]) -> None:
    # 現状固定（#7324）
    assert decisions.points_of(text) == points


# 設計の PR の本文（`ndf run` が AI の summary から組む形）。要点は「なぜ」「変わる」の見出しの下から取る（#6563）
DESIGN_BODY = """Issue: https://github.com/o/r/issues/123

## なぜ変えたか

- キーを画面で登録できず、毎回ファイルを書いている
- 書き間違いで起動が落ちる

## 何が変わるか

- 画面にキーの登録の欄を足す
- 登録したキーは暗号化して置く
- 古いファイルのキーは読み続ける
- キーの一覧を画面に出す

## 何を確かめたか

- test_キーを登録できる

Closes #123
"""
DESIGN_PR = decisions.Design(
    "https://github.com/o/r/pull/12", "キーの登録の設計", DESIGN_BODY, "abc123", ("issues/123/design.md", "src/app.py")
)


def _design_question(main: Path, reason: Optional[str] = "指針と MVV で決まらない") -> dict[str, Any]:
    world = World(f"本文\n\n## 着手の条件\n\n- {DESIGN}\n")
    world.design = DESIGN_PR
    world.ask_decision(str(main), 123, DESIGN, reason)
    (asked,) = decisions.asked(str(main)).values()
    return asked


def _shown(asked: dict[str, Any]) -> list[str]:
    """人が読む欄の文（決めること・なぜ聞くか・分かったこと・選択肢の説明・推す理由）。"""
    changes = [o["changes"] for o in asked["options"]]
    return [
        asked["question"],
        asked["premise"],
        asked["problem"],
        asked["to_decide"],
        *asked["findings"],
        *changes,
        asked["recommendation"]["reason"],
    ]


def test_設計の承認の質問は_Issue_の題で決めることを書き_URL_と行の文を出さない(main: Path) -> None:
    asked = _design_question(main)
    assert asked["question"] == "#123『キーの登録の画面』の設計を承認するか"
    assert "https://" not in asked["question"] and "decide:" not in asked["question"]


def test_設計の承認の質問は_PR_の本文の要点を_5_つまでと_PR_Issue_設計書へのリンクを持つ(main: Path) -> None:
    asked = _design_question(main)
    assert asked["findings"] == [
        "キーを画面で登録できず、毎回ファイルを書いている",
        "書き間違いで起動が落ちる",
        "画面にキーの登録の欄を足す",
        "登録したキーは暗号化して置く",
        "古いファイルのキーは読み続ける",
    ]
    assert [(link["kind"], link["url"]) for link in asked["links"]] == [
        ("issue", "https://github.com/o/r/issues/123"),
        ("pr", "https://github.com/o/r/pull/12"),
        ("doc", "https://github.com/o/r/blob/abc123/issues/123/design.md"),  # PR の先頭のコミットにある設計書だけ
    ]


def test_設計の_PR_を読めなければ_読めなかった理由を分かったことに書き_PR_と_Issue_のリンクで出す(main: Path) -> None:
    question = decisions.decision_question(
        str(main), 123, "https://github.com/o/r/issues/123", DESIGN, decisions.Facts("題", "", None, None, "HTTP 404")
    )
    assert question["findings"] == ["設計の PR を読めなかった（HTTP 404）。リンクから PR を開いて読む"]
    assert [link["kind"] for link in question["links"]] == ["issue", "pr"]


def test_選択肢の説明は選ぶと起きることを書き_見出しとコマンドの引数を出さず_名前は変えない(main: Path) -> None:
    for asked in (_design_question(main), decisions.decision_question(str(main), 123, "https://github.com/o/r/issues/123", DECIDE)):
        assert [o["label"] for o in asked["options"]] == [decisions.APPROVE, decisions.CHANGE, decisions.DROP]
        for option in asked["options"]:
            assert "##" not in option["changes"] and "--" not in option["changes"] and "`" not in option["changes"]
    assert [o["changes"] for o in _design_question(main)["options"]] == [
        "この設計で作り始める",
        "書いた点を直した設計をもう一度出す",
        "この Issue を閉じ、作らない",
    ]


def test_推す理由はレフェリーが上げた理由で_無ければ推す理由が無いと書く(main: Path) -> None:
    assert _design_question(main)["recommendation"] == {"option": decisions.APPROVE, "reason": "指針と MVV で決まらない"}
    question = decisions.decision_question(str(main), 123, "https://github.com/o/r/issues/123", DECIDE)
    assert question["recommendation"]["reason"] == decisions.NO_REASON


def test_同じ文を_2_つの欄に書かない(main: Path) -> None:
    shown = _shown(_design_question(main))
    assert len(shown) == len(set(shown))
    _cycle(World(), main)
    other = [q for q in decisions.asked(str(main)).values() if q["decide"]["condition"] == DECIDE][0]
    shown = _shown(other)
    assert len(shown) == len(set(shown)) and not [text for text in shown if "decide:" in text]
    assert other["findings"] == ["本文"]  # 着手の条件のセクションの行は要点にしない
    assert other["question"] == "#123『キーの登録の画面』について決める: オーナーが docs/design.md の設計を承認する"


class _Hub:
    """設計の PR #12 を返す GitHub の偽物。変えたファイルのうち 1 つは消したもの。`text` は設計書の本文。"""

    repo = "o/r"

    def __init__(self, text: str = "# 設計\n") -> None:
        self.text = text

    def pull(self, number: int) -> Any:
        return type("P", (), {"title": "キーの登録の設計", "body": DESIGN_BODY, "head_sha": "abc123"})()

    def rest(self, method: str, path: str, params: Any = None) -> Any:
        if path == "/repos/o/r/contents/issues/123/design.md" and params == {"ref": "abc123"}:
            return {"encoding": "base64", "content": base64.b64encode(self.text.encode()).decode()}
        assert path == "/repos/o/r/pulls/12/files"
        return [
            {"filename": "issues/123/design.md", "status": "added"},
            {"filename": "docs/old.md", "status": "removed"},
            {"filename": "docs/guide.md", "status": "modified"},
        ]


class _Tracker(Issues):
    def issue_facts(self, numbers: Any) -> list[dict[str, Any]]:
        return [{"issue": n, "title": "キーの登録の画面", "closed": False, "blocked_by": []} for n in numbers]

    def updated_at(self, number: int) -> str:
        return "2026-12-29T00:00:00Z"


def test_外の口は設計の_PR_の本文と消していない設計書を読み_レフェリーの理由と一緒に質問にする(
    main: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_issues", lambda _main: _Tracker(f"本文\n\n## 着手の条件\n\n- {DESIGN}\n"))
    monkeypatch.setattr(world_mod.github, "client", lambda: None)
    monkeypatch.setattr(world_mod.github, "GitHub", lambda repo, api: _Hub())
    world.ask_decision(str(main), 123, DESIGN, "設計の承認は人が決める")
    (asked,) = decisions.asked(str(main)).values()
    assert asked["question"] == "#123『キーの登録の画面』の設計を承認するか"
    assert [link["url"] for link in asked["links"] if link["kind"] == "doc"] == [
        "https://github.com/o/r/blob/abc123/issues/123/design.md",
        "https://github.com/o/r/blob/abc123/docs/guide.md",
    ]
    assert asked["recommendation"]["reason"] == "設計の承認は人が決める" and len(asked["findings"]) == 5
    assert "settings" not in asked["decide"] and "settings_unread" not in asked["decide"]


@pytest.mark.parametrize("value", ["early", "unknown"])
def test_設計書の移す先の設定を質問に残し_書ける値か読めない理由を分かったことに出す(
    main: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    text = f'## 移す先の設定\n\n| リポジトリ | キー | 項目 | 値 |\n|---|---|---|---|\n| o/tool | project.phase | — | `"{value}"` |\n'
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_issues", lambda _main: _Tracker(f"本文\n\n## 着手の条件\n\n- {DESIGN}\n"))
    monkeypatch.setattr(world_mod.github, "client", lambda: None)
    monkeypatch.setattr(world_mod.github, "GitHub", lambda repo, api: _Hub(text))
    world.ask_decision(str(main), 123, DESIGN)
    (asked,) = decisions.asked(str(main)).values()
    if value == "early":
        rows = [{"repository": "o/tool", "key": "project.phase", "value": "early"}]
        assert asked["decide"]["settings"] == {"path": "issues/123/design.md", "rows": rows}
        assert "o/tool" in asked["findings"][-1] and "early" in asked["findings"][-1]
    else:
        assert "settings" not in asked["decide"] and asked["decide"]["settings_unread"] in asked["findings"][-1]


def test_判断を待たずに出した設計の承認の質問は_要点_資料のリンク_選ぶと起きることがレフェリーが上げたときと同じ(
    main: Path,
) -> None:
    world = World(f"本文\n\n## 着手の条件\n\n- {DESIGN}\n")
    world.design = DESIGN_PR
    entry = {**shape.new_entry(), "authors": "all"}
    observe.read_waits(world, str(main), entry)  # type: ignore[arg-type]
    observe.ask_decisions(world, str(main), entry)  # type: ignore[arg-type] # レフェリーへ回さない
    (early,) = decisions.asked(str(main)).values()
    escalated = _design_question(main)  # 今までの形: レフェリーが決められずに上げた
    for key in ("question", "premise", "problem", "to_decide", "findings", "evidence", "options"):
        assert early[key] == escalated[key], key


# --- 回答の写し方（`apply_answer`）の現状固定（#7621）。期待値の根拠は、分ける前の実装の出力 -----------------------------------

AT = "2026-12-29T10:00:00+00:00"


@pytest.mark.parametrize("condition", [DECIDE, DESIGN, "decide: 要求の承認"], ids=["方針", "設計", "要求"])
@pytest.mark.parametrize("option", [decisions.APPROVE, decisions.CHANGE, decisions.DROP, None])
@pytest.mark.parametrize("note", ["表の語を直す", None])
def test_7621_回答は_選択肢と判断の種類で決まる章に写る(condition: str, option: Optional[str], note: Optional[str]) -> None:
    issues = Issues(f"本文\n\n## 受け入れ条件\n\n- [ ] {condition}\n- [ ] 動く\n\n## 着手の条件\n\n- {condition}\n")
    answered = {"answer": {"option": option, "note": note, "by": None, "at": AT}, "decide": {"issue": 123, "condition": condition}}
    got = decisions.apply_answer(answered, issues)
    said, stamp = option or decisions.CHANGE, f"回答した人の名前なし・{AT}"
    asks_again = said == decisions.CHANGE and condition != DECIDE  # 直した設計と要求の承認は、もう一度問う
    ticked = f"- [x] {condition}（{said}: {stamp}）"
    criterion = f"- [ ] {condition}" if asks_again else ticked
    progress = f"- {said}: {condition}（{stamp}）" + (f" {note}" if note else "")
    fixes = f"\n## 直す所\n\n- {note}（{stamp}）\n" if note and said == decisions.CHANGE else ""
    assert issues.bodies[123] == (
        f"本文\n\n## 受け入れ条件\n\n{criterion}\n- [ ] 動く\n\n## 着手の条件\n\n{ticked}\n\n## 進行\n\n{progress}\n{fixes}"
    )
    assert issues.closed == ([123] if said == decisions.DROP else [])
    assert got.pop("at")
    assert got == {
        "issue": issues.link(123),
        "number": 123,
        "option": said,
        "checked": True,
        "closed": said == decisions.DROP,
        "earlier": None,
        "before": None,
        "after": progress,
    }


@pytest.mark.parametrize(
    ("condition", "option", "added"),
    [(DECIDE, decisions.CHANGE, False), (DESIGN, decisions.APPROVE, False), (DESIGN, decisions.CHANGE, True)],
    ids=["方針の変更要求", "設計の承認", "設計の変更要求"],
)
def test_7621_着手の条件に行が無ければ_設計への変更要求だけを足し_閉じた_Issue_は閉じ直さない(
    condition: str, option: str, added: bool
) -> None:
    issues = Issues("本文\n\n## 着手の条件\n\n- human: 見る\n")
    issues.closed.append(123)
    question = {"answer": {"option": option, "note": None, "by": "オーナー", "at": AT}, "decide": {"issue": 123, "condition": condition}}
    got = decisions.apply_answer(question, issues)
    assert (f"- [x] {condition}（{option}: オーナー・{AT}）" in issues.bodies[123]) is added
    assert (got["checked"], got["closed"], issues.closed) == (False, False, [123])


# --- 質問の取り下げと、2 つの経路の承認の質問（#7639） ---------------------------------------------------------------------

EARLIER = {"issue": 123, "question": "直した設計を承認するか", "why": "approval"}


def _states(main: Path) -> list[str]:
    return [q["state"] for q in store.questions(places.prepare("ndf-ask", main), True)]


def _retract(main: Path, why: str) -> None:
    (waiting,) = store.questions(places.prepare("ndf-ask", main), False)
    decisions.retract_decision(str(main), waiting["id"], why)


@pytest.mark.parametrize("condition", [DECIDE, DESIGN], ids=["方針", "設計"])
def test_決まらないまま質問を取り下げても_行が残っていれば_1_件だけ出し直す(main: Path, condition: str) -> None:
    world = World(f"本文\n\n## 着手の条件\n\n- {condition}\n")
    entry = _cycle(world, main)
    _retract(main, "重なりとみて取り下げた")
    row = entry[shape.WAITS][0]
    assert decisions.decision_ids(row, decisions.asked(str(main))) == []  # 取り下げた質問への回答を案内しない
    entry = _cycle(world, main, entry)
    _cycle(world, main, entry)
    assert _states(main) == [store.RETRACTED, store.WAITING]


@pytest.mark.parametrize("why", [requirement_gate.WITHDRAWN, "先に作るかの判定で、この承認は必要でなくなった"], ids=["今の文", "前の文"])
def test_必要でなくなって取り下げた承認は_行が残っていても出し直さない(main: Path, why: str) -> None:
    world = World(f"本文\n\n## 着手の条件\n\n- {DESIGN}\n")
    entry = _cycle(world, main)
    _retract(main, why)
    _cycle(world, main, entry)
    assert _states(main) == [store.RETRACTED]


def _gate_cycle(world: World, main: Path, entry: dict[str, Any]) -> dict[str, Any]:
    """条件待ちを読んで質問を出すまで。人だけが回答する行を、判断の AI を待たずに上げる。"""
    observe.read_waits(world, str(main), entry)  # type: ignore[arg-type]
    observe.ask_decisions(world, str(main), entry)  # type: ignore[arg-type]
    return entry


@pytest.fixture
def proof_demanded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """本人の回答の証拠を求める所。文の回答には証拠が無いので、先の質問を行の質問へ引き継ぐ。"""
    (tmp_path / "approvals").mkdir()
    (tmp_path / "approvals/mode").touch()
    monkeypatch.setattr(approval_proof, "PLACE", tmp_path / "approvals")


@pytest.mark.usefixtures("proof_demanded")
def test_先に人へ出した承認の質問は_行の質問が人へ出るまで残り_出たら消えて_置き換えたことが捌く側へ届く(
    main: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(decisions.intake, "entry", lambda _env, issue, gate: {"state": store.files.HELD, "issue": issue, "gate": gate})
    world = World(f"本文\n\n## 着手の条件\n\n- {DESIGN}\n")
    entry = _gate_cycle(world, main, {**shape.new_entry(), "authors": "all", "asks": [EARLIER]})
    (asked,) = decisions.asked(str(main)).values()
    assert [a["question"] for a in shape.open_asks(entry)] == [EARLIER["question"]]  # 質問はまだ受け付けにある
    assert EARLIER["question"] in asked["recommendation"]["reason"]
    state = {**shape.initial(), "repos": {str(main): entry}}
    events.note_escalated(state, str(main), [])
    assert EARLIER["question"] in state[events.EVENTS][-1]["reason"]  # `--wait` で捌く側へ届く

    judged = {"answer": answer()}
    settle.settle_answer(world, str(main), entry, judged, [])  # type: ignore[arg-type]  # 判断が挟まっても消えない
    assert [a["question"] for a in shape.open_asks(entry)] == [EARLIER["question"]]

    monkeypatch.setattr(decisions.intake, "shown", lambda _question: True)  # 人へ出た
    entry = _gate_cycle(world, main, entry)
    assert entry["asks"] == [] and _states(main) == [store.WAITING]


@pytest.mark.usefixtures("proof_demanded")
def test_受け付けを通らない窓口では_行の質問を出した周に_先の承認の質問を消し_2_つ並べない(main: Path) -> None:
    world = World(f"本文\n\n## 着手の条件\n\n- {DESIGN}\n")
    other = {**EARLIER, "issue": 9}
    entry = _gate_cycle(world, main, {**shape.new_entry(), "authors": "all", "asks": [EARLIER, other]})
    assert entry["asks"] == [other] and _states(main) == [store.WAITING]


@pytest.mark.usefixtures("proof_demanded")
def test_行の質問を出せなければ_先の承認の質問を残す(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = World(f"本文\n\n## 着手の条件\n\n- {DESIGN}\n")

    def broken(*_args: Any) -> None:
        raise RuntimeError("届かない")

    monkeypatch.setattr(world, "ask_decision", broken)
    entry = _gate_cycle(world, main, {**shape.new_entry(), "authors": "all", "asks": [EARLIER]})
    assert [a["question"] for a in shape.open_asks(entry)] == [EARLIER["question"]]


def test_行の質問が待っている承認を_判断の_AI_が問うと返しても_質問を足さない(main: Path) -> None:
    world = World(f"本文\n\n## 着手の条件\n\n- {DESIGN}\n")
    entry = _gate_cycle(world, main, {**shape.new_entry(), "authors": "all"})
    settle.settle_answer(world, str(main), entry, {"answer": answer(ask=[EARLIER])}, [])  # type: ignore[arg-type]
    assert entry["asks"] == [] and _states(main) == [store.WAITING]


# --- 先に人へ出ている承認の質問で、行を決める（#7730） ---------------------------------------------------------------------

REQUIREMENT = "decide: 要求の承認"


def _waiting_on(*rows: str) -> World:
    return World("本文\n\n## 着手の条件\n\n" + "".join(f"- {row}\n" for row in rows))


def _asked_first(world: World, main: Path, question: str = EARLIER["question"]) -> dict[str, Any]:
    """先の質問が人へ出ている計画で、行が足された後の 1 周を回す。"""
    return _gate_cycle(world, main, {**shape.new_entry(), "authors": "all", "asks": [{**EARLIER, "question": question}]})


def _say(world: World, main: Path, entry: dict[str, Any], text: str, by: str = "person") -> dict[str, Any]:
    """`ndf supervisor --ask` の文 `text` が届き、次の周が回答を写して条件待ちを読み、質問を出すまで。"""
    state = {**shape.initial(), "repos": {str(main): entry}}
    plan._absorb(state, {"kind": "request", "repo": str(main), "text": text, "at": AT, "said_by": by})
    observe.apply_decisions(world, str(main), entry)  # type: ignore[arg-type]
    return _gate_cycle(world, main, entry)


@pytest.mark.parametrize(("condition", "question"), [(DESIGN, "直した設計を承認するか"), (REQUIREMENT, "要求を承認するか")])
def test_7730_同じ承認の質問が先に人へ出ていれば_行から質問を出さず_先の質問を残す(main: Path, condition: str, question: str) -> None:
    world = _waiting_on(condition)
    entry = _gate_cycle(world, main, _asked_first(world, main, question))
    settle.settle_answer(world, str(main), entry, {"answer": answer()}, [])  # type: ignore[arg-type]  # 判断が挟まっても消えない
    assert _states(main) == [] and entry[shape.ESCALATED] == []
    assert [a["question"] for a in shape.open_asks(entry)] == [question]
    (told,) = notices._repo_notices(str(main), entry)
    assert "#123 を承認する" in told[-1] and "--source person" in told[-1]  # 行を決められる回答の仕方が人へ届く


@pytest.mark.parametrize(
    ("text", "option", "note"),
    [
        ("#123 を承認する", decisions.APPROVE, None),
        ("#123 の設計を承認します。", decisions.APPROVE, None),
        ("#123 変更要求: 表の語を直す", decisions.CHANGE, "表の語を直す"),
        ("#123 は作らない", decisions.DROP, None),
        ("#123 を却下する。理由: 表の語を直す", decisions.CHANGE, "表の語を直す"),  # 承認待ちの画面から届く形（#8043）
    ],
)
def test_7730_先の質問への人の回答で_行が決まり_質問は出ない(main: Path, text: str, option: str, note: Optional[str]) -> None:
    world = _waiting_on(DESIGN)
    entry = _say(world, main, _asked_first(world, main), text)
    body = world.issues.bodies[123]
    assert f"- [x] {DESIGN}（{option}: 回答した人の名前なし・{AT}）" in body
    assert (note or "") in (start_conditions.section_text(body, decisions.FIXES) or "")
    assert world.issues.closed == ([123] if option == decisions.DROP else [])
    assert entry["asks"] == [] and _states(main) == []


@pytest.mark.parametrize(
    "text",
    [
        "#123 を承認するか迷う",
        "#123 は表を直したら承認する",
        "#123 を承認する。ただし表を直す",
        "#123 は承認しない",
        "#123 を却下する",
        "#123 を却下する。",
        "#123 を却下する。理由: \n",
        "#123 を却下するか迷う。理由: 表が古い",
    ],
)
def test_7730_決まった形でない回答は_承認と読まず_行を質問にする(main: Path, text: str) -> None:
    world = _waiting_on(DESIGN)
    entry = _say(world, main, _asked_first(world, main), text)
    assert "[x]" not in world.issues.bodies[123]
    assert entry["asks"] == [] and _states(main) == [store.WAITING]


def test_8043_画面からの却下は_複数の行の直す所を全文残して設計の直しへ流し_同じ承認をもう一度問わない(main: Path) -> None:
    fixes = "変更を要求する\n\n直す所:\n- 表の語を直す\n- 図を足す\n  - 矢印の向きも直す\n\n以上"
    world = _waiting_on(DESIGN)
    entry = _say(world, main, _asked_first(world, main), f"#123 を却下する。理由: {fixes}")
    assert f"## 直す所\n\n- {fixes}（回答した人の名前なし・{AT}）" in world.issues.bodies[123]
    for _ in range(2):  # 次の周でも条件待ちに戻らず、質問も出ない
        assert (entry[shape.WAITS], entry["queue"]) == ([], [123])
        assert entry["asks"] == [] and _states(main) == []
        observe.apply_decisions(world, str(main), entry)  # type: ignore[arg-type]
        entry = _gate_cycle(world, main, entry)


@pytest.mark.parametrize("text", ["#123 を承認する", "#123 を却下する。理由: 表の語を直す"])
def test_7730_オーガナイザーの文は_人の回答と読まない(main: Path, text: str) -> None:
    world = _waiting_on(DESIGN)
    entry = _say(world, main, _asked_first(world, main), text, "organizer")
    assert "[x]" not in world.issues.bodies[123] and _states(main) == [] and len(shape.open_asks(entry)) == 1


def _typed(world: World, main: Path, entry: dict[str, Any], patch: pytest.MonkeyPatch, text: str, *, in_ai: bool) -> dict[str, Any]:
    """`ndf supervisor --ask` を `--source` 無しで打つ所から、次の周が質問を出すまで。"""
    sent: list[dict[str, Any]] = []
    patch.setattr(queue_cli.runner, "send_or_wait", lambda _folder, message: sent.append(message) or "周")
    if in_ai:
        patch.setenv("CLAUDECODE", "1")
    assert queue_cli._send_wish(main, main, text, None) == 0
    state = {**shape.initial(), "repos": {str(main): entry}}
    for message in sent:
        plan._absorb(state, message)
    observe.apply_decisions(world, str(main), entry)  # type: ignore[arg-type]
    return _gate_cycle(world, main, entry)


def test_7730_人が端末からフラグ無しで打った承認でも_行が決まる(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = _waiting_on(DESIGN)
    entry = _typed(world, main, _asked_first(world, main), monkeypatch, "#123 を承認する", in_ai=False)
    assert f"- [x] {DESIGN}（{decisions.APPROVE}" in world.issues.bodies[123]
    assert entry["asks"] == [] and _states(main) == []
    assert entry[shape.INSTRUCTED] == []  # フラグの無い要望でテーマを上げない決まりは変えない


@pytest.mark.parametrize("text", ["#123 を承認する", "#123 を却下する。理由: 表の語を直す"])
def test_7730_AI_の会話からフラグ無しで届いた回答は_写さず_行を質問にする(main: Path, monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    world = _waiting_on(DESIGN)
    entry = _typed(world, main, _asked_first(world, main), monkeypatch, text, in_ai=True)
    assert "[x]" not in world.issues.bodies[123]
    assert entry["asks"] == [] and _states(main) == [store.WAITING]


def test_7730_受けた人の回答は_後から_AI_がフラグ無しで送った文で消えない(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = _waiting_on(DESIGN)
    entry = _asked_first(world, main)
    said = {"kind": "request", "repo": str(main), "text": "#123 を承認する", "at": AT, "said_by": "person"}
    plan._absorb({**shape.initial(), "repos": {str(main): entry}}, said)
    _typed(world, main, entry, monkeypatch, "#123 の様子を見る", in_ai=True)
    assert f"- [x] {DESIGN}（{decisions.APPROVE}" in world.issues.bodies[123] and _states(main) == []


def test_7730_先の質問への回答を_Issue_へ写せなければ_次の周で写し直す(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = _waiting_on(DESIGN)
    entry = _asked_first(world, main)
    with monkeypatch.context() as broken:
        broken.setattr(world, "apply_decision", lambda *_args: 1 / 0)
        entry = _say(world, main, entry, "#123 を承認する")
    assert "[x]" not in world.issues.bodies[123] and _states(main) == []
    observe.apply_decisions(world, str(main), entry)  # type: ignore[arg-type]
    assert f"- [x] {DESIGN}（{decisions.APPROVE}" in world.issues.bodies[123] and entry["asks"] == []


@pytest.mark.parametrize(
    ("rows", "question", "count"),
    [([DESIGN], None, 1), ([DESIGN], "要求を承認するか", 1), ([DESIGN, REQUIREMENT], "直した設計を承認するか", 2)],
    ids=["先の質問が無い", "別の承認を問うている", "どちらの行への質問か決まらない"],
)
def test_7730_同じ承認の質問が先に無い行は_1_つだけ質問が出る(main: Path, rows: list[str], question: Optional[str], count: int) -> None:
    world = _waiting_on(*rows)
    none = {**shape.new_entry(), "authors": "all"}
    entry = _gate_cycle(world, main, none) if question is None else _asked_first(world, main, question)
    _gate_cycle(world, main, entry)
    assert _states(main) == [store.WAITING] * count
