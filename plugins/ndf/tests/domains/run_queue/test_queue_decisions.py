"""`ndf supervisor` の決めるだけの条件: レフェリーが決められずにオーガナイザーへ上げた `decide:` の行を質問にして 1 回だけ出し、
回答で Issue を変えて流す（#6437・#6488）。"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.core import places
from ndf.domains.ask import cli as ask_cli
from ndf.domains.ask import store
from ndf.domains.queue import decisions, notices, observe, plan, referee, settle, shape, start_waits, status
from ndf.domains.queue import cli as queue_cli

from ndf.domains.run import start_conditions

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

    def ask_decision(self, main: str, number: int, condition: str) -> None:
        decisions.keep_decision(main, decisions.decision_question(main, number, self.issues.link(number), condition))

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
    assert asked["decide"] == {"issue": 123, "condition": DECIDE} and asked["state"] == store.WAITING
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
        (" 承認する ", "承認する: "),  # 選択肢を落とした画面が送る、文だけの承認（#6562）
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
    # 画面に同じ設計の承認が 2 行（質問と承認）で出ない（devbasex/nd-factory#1309・#6490）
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
    decisions.keep_decision(str(main), question)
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
