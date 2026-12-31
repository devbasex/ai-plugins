"""オーガナイザーの受け付け（#6518）: 窓口がフロントのとき、`ndf supervisor` が人へ出す質問はまず受け付けに入り、
オーガナイザーが人へ出したものと、捌かれずに時間を過ぎたものだけがフロントに出る。回答した・取り下げた質問は Issue に 1 行残る。
設計の承認と、フロントが回答する承認（`ndf supervisor --approve`）は、オーガナイザーが代わりに承認できない。"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from ask_forms import ASKED, issue_answer, serve_github
from approval_evidence import Proofs
from ndf.core import issue_body, places
from ndf.domains.ask import cli as ask_cli
from ndf.domains.ask import files, intake, store, window
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import decisions, observe, shape, stocktake_asks
from ndf.domains.run import leftover, start_conditions

from .test_queue_decisions import World as DecisionWorld
from .test_queue_decisions import _cycle

LINK = "https://github.com/o/r/issues/123"
STOCKTAKE = {"issue": 123, "action": "やらない", "reason": "目的が無くなった", "depth": "review"}
DESIGN = "decide: 設計の承認: https://github.com/o/r/pull/7"
DECIDE_LINE = "decide: オーナーが docs/design.md の表を選ぶ"


@pytest.fixture
def main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = tmp_path / "main"
    (repo / "docs").mkdir(parents=True)
    (repo / "docs/design.md").write_text("# 設計\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    monkeypatch.chdir(repo)
    monkeypatch.setenv("NDF_ASK_SCREEN", "1")  # フロントの会話から計画を回す
    monkeypatch.delenv("CLAUDECODE", raising=False)  # 人（フロント）が打つ。オーガナイザーの手は `organizer` で切り替える
    return repo


@pytest.fixture
def organizer(monkeypatch: pytest.MonkeyPatch) -> None:
    """ここからのコマンドは、フロントの会話の AI（オーガナイザー）が打つ。人へ出す前に確かめる対象の Issue は、偽の GitHub が返す。"""
    serve_github(monkeypatch, {"/repos/o/r/issues/123": issue_answer(123, title="古い画面を消す")})
    monkeypatch.setenv("CLAUDECODE", "1")


class World(DecisionWorld):
    """決めることの質問を Issue 123 から出し、オーガナイザーが捌いた質問の 1 行を偽の Issue の管理先へ書く。"""

    def note_progress(self, main: str, number: int, line: str) -> None:
        start_conditions.add_line(self.issues, number, leftover.PROGRESS_SECTION, line)


def _ask(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    ask_cli.main(list(argv))
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _listed(capsys: pytest.CaptureFixture[str], *flags: str) -> list[str]:
    return [q["id"] for q in _ask(capsys, "list", *flags)["items"]]


def _stocktake_question(main: Path) -> dict[str, Any]:
    assert stocktake_asks.keep_stocktake_question(str(main), STOCKTAKE, LINK)
    (asked,) = store.questions(places.prepare("ndf-ask", main), True)
    return asked


def _reshaped(asked: dict[str, Any], **changed: Any) -> dict[str, Any]:
    """オーガナイザーが形を直した質問: 何が起きるかと材料を足し、利用者の言語（日本語）で書く。
    頼んでいることと対象は変えられないので、受け付けの質問が持てば書かない（NDF が補う）。"""
    return {
        "source": asked["source"],
        "question": "#123「古い画面を消す」は目的が無くなったので閉じてよいか",
        "findings": ["棚卸しの判断: 目的が無くなった", "#123 を参照する Issue は無い"],
        "evidence": [{"kind": "output", "ref": "docs/design.md:1", "command": "cat docs/design.md"}],
        **{k: v for k, v in ASKED.items() if k not in asked or k not in ("asks_for", "target")},
        "problem": "承認があるまで、#123 は開いたまま棚卸しの対象に残る",
        "options": [
            {"label": stocktake_asks.APPROVE, "changes": "次の棚卸しが #123 を閉じる。開き直せば戻せる"},
            {"label": stocktake_asks.REJECT, "changes": "#123 は開いたまま残り、次の棚卸しがまた判断する"},
        ],
        "recommendation": {"option": stocktake_asks.APPROVE, "reason": "目的が無くなり、参照も無い"},
        **changed,
    }


def _forward(capsys: pytest.CaptureFixture[str], asked: dict[str, Any], reshaped: dict[str, Any], language: str = "ja") -> dict[str, Any]:
    Path("forward.json").write_text(json.dumps(reshaped, ensure_ascii=False), encoding="utf-8")
    return _ask(capsys, "forward", asked["id"], "--file", "forward.json", "--language", language)


def test_フロントではワーカーとレフェリーの質問がまず受け付けに入り_フロントの一覧と_status_の_asks_に出ない(
    main: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    asked = _stocktake_question(main)
    world = World(f"本文\n\n## 着手の条件\n\n- {DECIDE_LINE}\n")
    entry = _cycle(world, main)
    (decided,) = decisions.asked(str(main)).values()
    assert _listed(capsys) == []  # フロントが読む一覧には出ない
    assert set(_listed(capsys, "--intake")) == {asked["id"], decided["id"]}  # オーガナイザーは受け付けを読む
    (row,) = entry[shape.WAITS]
    assert decisions.decision_ids(row, decisions.asked(str(main))) == []  # status の asks にも持たない
    assert "オーガナイザーの受け付けにある" in decisions.decisions_text(row, decisions.asked(str(main)), {})


def test_フロントの無い会話では今の道のまま直に人へ出す(
    main: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NDF_ASK_SCREEN")
    asked = _stocktake_question(main)
    assert asked.get("intake") is None
    assert _listed(capsys) == [asked["id"]]


def test_ndf_supervisor_が組む質問は言い方で止めず_forward_で人へ出すときは止める(
    main: Path, capsys: pytest.CaptureFixture[str], organizer: None
) -> None:
    world = World("本文\n\n## 着手の条件\n\n- decide: 前回の件のとおり、この案と #9 で進めるか\n")
    _cycle(world, main)
    (decided,) = decisions.asked(str(main)).values()
    assert "この案と #9" in json.dumps(decided, ensure_ascii=False)
    listed = _ask(capsys, "list", "--intake")
    assert [q["id"] for q in listed["items"]] == [decided["id"]] and "notices" not in listed["metrics"]
    # オーガナイザーが直さずに出そうとすると、open と同じ検査で止まる
    same = _reshaped(decided, question="前回の件のとおり、この案と #9 で進めるか", to_decide=decided["to_decide"])
    same["options"] = [{"label": o["label"], "changes": o["changes"]} for o in decided["options"]]
    same["recommendation"]["option"] = decided["options"][0]["label"]
    got = _forward(capsys, decided, same)
    assert got["status"] == "stopped" and _listed(capsys) == []
    in_question = {(row["kind"], row["found"]) for row in got["items"] if row["name"] == "question"}
    assert in_question == {("history", "前回の件"), ("vague", "この案"), ("number", "#9")}
    assert all(row["rewrite"] for row in got["items"])
    assert "to_decide" in {row["name"] for row in got["items"]}  # 行の文は決めたいことにも入るので、両方を直す
    fixed = _forward(capsys, decided, {**same, "question": "「移行の計画」の案で進めるか", "to_decide": "「移行の計画」の案を採るか"})
    assert fixed["status"] == "ok" and _listed(capsys) == [decided["id"]]
    (shown,) = fixed["items"]
    assert (shown["premise"], shown["problem"]) == (same["premise"], same["problem"])


def test_forward_で渡さなかった項目も_受け付けの質問の文のまま検査する(
    main: Path, capsys: pytest.CaptureFixture[str], organizer: None
) -> None:
    kept = window.put_question(
        {**_reshaped({"source": "ndf-ask:cost"}), "changes_if": "先ほどの話の続き", "evidence": []},
        main,
        main,
        None,
        intake={"state": files.HELD, "issue": None, "gate": False},
    )
    left_out = _forward(capsys, kept, _reshaped(kept))
    assert [(row["kind"], row["name"]) for row in left_out["items"]] == [("history", "changes_if")]
    assert _forward(capsys, kept, _reshaped(kept, changes_if="画面を使う人が見つかったとき"))["status"] == "ok"


def test_人へ出した質問だけがフロントに出て_選択肢と材料と利用者の言語の文を持ち_記述欄で回答できる(
    main: Path, capsys: pytest.CaptureFixture[str], organizer: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = _stocktake_question(main)
    english = _forward(capsys, asked, _reshaped(asked, question="Close #123?"))
    assert english["status"] != "ok" and "利用者の言語" in english["cause"]["detail"]
    renamed = _reshaped(asked)
    renamed["options"][0]["label"] = "閉じる"
    assert _forward(capsys, asked, renamed)["status"] != "ok"  # 名前で回答を写すので、選択肢の名前は変えない
    assert _listed(capsys) == []  # 断った間はフロントに出ない
    assert _forward(capsys, asked, _reshaped(asked))["status"] == "ok"
    (shown,) = _ask(capsys, "list")["items"]
    assert shown["question"] == "#123「古い画面を消す」は目的が無くなったので閉じてよいか"
    assert [o["label"] for o in shown["options"]] == [stocktake_asks.APPROVE, stocktake_asks.REJECT]
    # 材料は実物から取る。始めの 7 行（3 つの欄・頼んでいること・対象・すぐ起きること・ID）は NDF が足し、対象の Issue は受け付けの質問のものを確かめて出す
    assert shown["target"]["place"] == LINK and shown["target"]["opened"] == "confirmed"
    assert shown["findings"][7:] == _reshaped(asked)["findings"] and shown["evidence"][0]["excerpt"] == "# 設計"
    assert (shown["intake"]["state"], shown["intake"]["language"]) == (files.SENT_ON, "ja")
    assert _listed(capsys, "--intake") == []
    monkeypatch.delenv("CLAUDECODE")  # フロントの人が、選択肢でない記述欄の文だけで回答する
    answered = _ask(capsys, "answer", asked["id"], "--note", "来月まで残す", "--by", "オーナー")
    assert answered["status"] == "ok" and answered["items"][0]["answer"]["note"] == "来月まで残す"


@pytest.mark.parametrize("settle", ["answer", "retract"])
def test_オーガナイザーが回答した_取り下げた質問はフロントに出ず_Issue_に_1_行だけ残る(
    main: Path, capsys: pytest.CaptureFixture[str], organizer: None, settle: str
) -> None:
    asked = _stocktake_question(main)
    if settle == "answer":
        got = _ask(capsys, "answer", asked["id"], "--option", stocktake_asks.REJECT)
        assert got["items"][0]["answer"]["by"] == intake.ORGANIZER
        expected = f"- {intake.ORGANIZER}が回答した: {asked['question']} → {stocktake_asks.REJECT}"
    else:
        _ask(capsys, "retract", asked["id"], "--reason", "#123 はもう閉じた")
        expected = f"- {intake.ORGANIZER}が取り下げた: {asked['question']}（理由: #123 はもう閉じた"
    assert _listed(capsys, "--all") == [asked["id"]] and _listed(capsys) == []
    world = World("本文\n")
    observe.note_intake(world, str(main))  # type: ignore[arg-type]
    observe.note_intake(world, str(main))  # type: ignore[arg-type] 次のサイクルは残し直さない
    progress = start_conditions.section_text(world.issues.bodies[123], leftover.PROGRESS_SECTION).splitlines()
    assert len(progress) == 1 and progress[0].startswith(expected)
    assert issue_body.human_progress(progress[0]) == []  # 人の作業の結果と読まれない（#7102）


def test_オーガナイザーが決めることに回答すると_回答の行がオーガナイザーの名で_1_行だけ残る(
    main: Path, capsys: pytest.CaptureFixture[str], organizer: None
) -> None:
    world = World(f"本文\n\n## 着手の条件\n\n- {DECIDE_LINE}\n")
    entry = _cycle(world, main)
    (decided,) = decisions.asked(str(main)).values()
    assert _ask(capsys, "answer", decided["id"], "--option", decisions.APPROVE)["status"] == "ok"
    entry = _cycle(world, main, entry)
    observe.note_intake(world, str(main))  # type: ignore[arg-type]
    progress = start_conditions.section_text(world.issues.bodies[123], leftover.PROGRESS_SECTION).splitlines()
    assert len(progress) == 1 and progress[0].startswith(f"- {decisions.APPROVE}: {DECIDE_LINE}（{intake.ORGANIZER}・")
    assert entry["queue"] == [123]


@pytest.mark.parametrize("mission", ["", "1"], ids=["開発", "ミッションのセッション"])  # #7163
@pytest.mark.parametrize(
    "line", [DESIGN, "decide: リリースの承認をする", "decide: 取り返しのつかない操作（本番のデータを消す）をしてよいか"]
)
def test_設計の承認_リリースの承認_取り返しのつかない操作は_オーガナイザーが代わりに承認できず_人へ出せる(
    main: Path, capsys: pytest.CaptureFixture[str], organizer: None, line: str, mission: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NDF_MISSION_SESSION", mission)
    world = World(f"本文\n\n## 着手の条件\n\n- {line}\n")
    _cycle(world, main)
    (decided,) = decisions.asked(str(main)).values()
    assert decided["intake"]["gate"] is True
    refused = _ask(capsys, "answer", decided["id"], "--option", decisions.APPROVE)
    assert refused["status"] != "ok" and refused["cause"]["kind"] == "refused"
    assert decided["state"] == store.WAITING and store.question_of(places.prepare("ndf-ask", main), decided["id"])["answer"] is None
    assert "ndf ask answer" not in str(intake.triage(decided))  # 捌き方の案内にも、回答する道を出さない


@pytest.mark.parametrize("mission", ["", "1"], ids=["開発", "ミッションのセッション"])  # #7163
def test_フロントの会話の_AI_は_ndf_supervisor_の承認を打てない(
    main: Path, capsys: pytest.CaptureFixture[str], organizer: None, mission: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NDF_MISSION_SESSION", mission)
    assert queue_cli.main(["--approve", "release", "--head", "0123456789abcdef"]) != 0
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert got["cause"]["kind"] == "refused" and "代わりに承認しない" in got["cause"]["detail"]


def test_オーガナイザーが時間内に捌かない質問はフロントに出る(
    main: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = _stocktake_question(main)
    at = datetime.fromisoformat(asked["asked_at"])
    limit = timedelta(seconds=intake.limits.seconds(intake.LIMIT))
    assert not intake.shown(asked, at + limit - timedelta(seconds=1))
    assert intake.shown(asked, at + limit)
    monkeypatch.setattr(intake.limits, "seconds", lambda name: 0.0)  # 時間を過ぎた後にフロントが一覧を読む
    assert _listed(capsys) == [asked["id"]]
    assert _listed(capsys, "--intake") == [asked["id"]]  # オーガナイザーはまだ捌ける


def test_証拠を求める所でも_オーガナイザーは承認でない決めることと棚卸しの質問に回答できる(
    main: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], organizer: None
) -> None:
    Proofs(tmp_path / "approvals", monkeypatch).demand()
    asked = _stocktake_question(main)
    assert _ask(capsys, "answer", asked["id"], "--option", stocktake_asks.APPROVE)["items"][0]["answer"]["by"] == intake.ORGANIZER
    _cycle(World(f"本文\n\n## 着手の条件\n\n- {DECIDE_LINE}\n"), main)
    (decided,) = decisions.asked(str(main)).values()
    assert _ask(capsys, "answer", decided["id"], "--option", decisions.APPROVE)["items"][0]["answer"]["by"] == intake.ORGANIZER


@pytest.mark.parametrize("screen", ["1", ""], ids=["受け付けを通る", "受け付けを通らない"])
def test_証拠を求める所では_設計の承認の質問に証拠の無い回答を受けない(
    main: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], screen: str
) -> None:
    Proofs(tmp_path / "approvals", monkeypatch).demand()
    monkeypatch.setenv("NDF_ASK_SCREEN", screen)
    _cycle(World(f"本文\n\n## 着手の条件\n\n- {DESIGN}\n"), main)
    (decided,) = decisions.asked(str(main)).values()
    assert _ask(capsys, "answer", decided["id"], "--option", decisions.APPROVE)["cause"]["kind"] == "refused"
