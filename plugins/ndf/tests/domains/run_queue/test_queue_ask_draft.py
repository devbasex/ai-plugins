"""バトラーと受け付けの消費を減らす、スクリプトの判定（#7658）: 重なった承認の質問をまとめ、済んだ質問を取り下げ、
人だけが回答する承認の資料を、材料を集めた 1 回の AI の呼び出しに書かせて人へ出す。外の AI と GitHub は偽にする。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from ask_forms import issue_answer, serve_github
from ndf import contracts
from ndf.domains.ask import cli as ask_cli
from ndf.domains.ask import brief, files, forwarding, intake, store
from ndf.domains.ask.summary import REPLACED_BY, SUBJECT
from ndf.domains.queue import ask_draft, ask_facts, decisions, history, observe, shape, token_talks, token_use
from ndf.domains.run import ai
from ndf.domains.run.spend import Spend

from .test_queue_decisions import World as DecisionWorld
from .test_queue_decisions import _cycle
from .test_queue_intake import main  # noqa: F401
from .test_queue_verifications import Issues

FIRST, AGAIN = "decide: 要求の承認", "decide: 要求の承認: 2 回目"
ANSWER: dict[str, Any] = {
    "headline": "保存の場所を移すか",
    "premise": "移行の計画を作り始める前に、要求を確かめる話",
    "problem": "要求が決まらず、移行の作業が止まっている",
    "to_decide": "この要求で作り始めるか。承認すると、移行の計画を作れる",
    "findings": ["移行の間は、保存が 1 時間止まる", "止める時間を減らす案は、費用が 2 倍になる"],
    "options": [
        {"label": decisions.APPROVE, "changes": "この要求で作り始める"},
        {"label": decisions.CHANGE, "changes": "書いた点を直した要求をもう一度確かめる"},
        {"label": decisions.DROP, "changes": "作らずに終える"},
    ],
    "recommendation": {"option": decisions.APPROVE, "reason": "止まる時間が夜間に収まり、費用が増えない"},
    "changes_if": "夜間に使う人が見つかったとき",
}

PULL: dict[str, Any] = {
    "number": 7, "html_url": "https://github.com/o/r/pull/7", "state": "open", "merged": False, "title": "移行の設計", "body": "", "mergeable": True, "mergeable_state": "clean",
    "head": {"sha": "a" * 40, "ref": "design", "repo": {"full_name": "o/r"}},
    "base": {"ref": "main", "repo": {"full_name": "o/r"}}, "user": {"login": "dev"}, "author_association": "OWNER",
    "merge_commit_sha": None, "updated_at": "2026-12-29T00:00:00Z", "created_at": "2026-12-29T00:00:00Z",
}  # fmt: skip


def _body(*rows: str, text: str = "保存の場所を移す") -> str:
    return f"{text}\n\n## 着手の条件\n\n" + "\n".join(f"- {row}" for row in rows) + "\n"


class Tracker(Issues):
    def is_closed(self, number: int) -> bool:
        return number in self.closed


class World(DecisionWorld):
    def __init__(self, body: str) -> None:
        super().__init__(body)
        self.issues = Tracker(body)

    def settled_reason(self, main: str, question: dict[str, Any]) -> Any:  # noqa: F811
        number = question["decide"]["issue"]
        return decisions.ask_overlap.settled_reason(question, self.issues.is_closed(number), self.issues.body(number))


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> None:
    serve_github(monkeypatch, {"/repos/o/r/issues/123": issue_answer(123, title="保存の場所を移す")})


@pytest.fixture
def asked_ai(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """AI の偽物。`answers` を順に返し（最後の 1 つは繰り返す）、受けた指示を `prompts` に残す。"""
    kept: dict[str, Any] = {"answers": [ANSWER], "prompts": []}

    def call(system: str, prompt: str, seconds: float, schema: str) -> tuple[Any, Spend, None]:
        kept["prompts"].append(prompt)
        found = kept["answers"][min(len(kept["prompts"]), len(kept["answers"])) - 1]
        return found, Spend(), None

    monkeypatch.setattr(ai, "call_without_tools", call)
    return kept


def _questions(main: Path, state: str = files.WAITING) -> list[dict[str, Any]]:  # noqa: F811
    return [q for q in decisions.asked(str(main)).values() if q["state"] == state]


def _draft(main: Path, world: World) -> dict[str, Any]:  # noqa: F811
    (question,) = _questions(main)
    return ask_draft.draft(main, question["id"], "ja", lambda _repo: world.issues)  # type: ignore[arg-type,return-value]


def _sent(main: Path, world: World) -> dict[str, Any]:  # noqa: F811
    """要求の承認の質問を出し、資料を付けて人へ出したもの。"""
    _cycle(world, main)
    (question,) = _questions(main)
    folder = decisions._folder(str(main))
    ready = forwarding.ready_for_person(question, ask_draft.with_script_fields(question, ANSWER), "ja", main)
    assert (ready.problems, ready.refused) == ([], None)
    forwarding.send_forward(folder, question, ready.question, "ja", main)
    return store.present_question(folder, question["id"])


# --- 重なった質問 ----------------------------------------------------------------


def test_行の文だけが書き直された同じ承認は_1_件にまとまり_人へ出した資料が付く(main: Path, github: None) -> None:  # noqa: F811
    world = World(_body(FIRST))
    first = _sent(main, world)
    world.issues.bodies[123] = _body(AGAIN)
    _cycle(world, main)
    (now,) = _questions(main)
    assert now["id"] != first["id"] and now["decide"]["condition"] == AGAIN
    assert now["findings"] == first["findings"] and now["recommendation"] == first["recommendation"]
    assert now["premise"] == first["premise"] == ANSWER["premise"]
    assert intake.shown(now)  # もう一度捌かせずに、フロントへ出る
    assert store.present_question(decisions._folder(str(main)), first["id"])["state"] == files.RETRACTED


def test_本文も変わった承認は_資料を付け替えずに_前の資料と変わったものを_AI_へ渡す(
    main: Path,  # noqa: F811
    github: None,
    asked_ai: dict[str, Any],
) -> None:
    world = World(_body(FIRST))
    first = _sent(main, world)
    world.issues.bodies[123] = _body(AGAIN, text="保存の場所を移し、費用は 2 倍になる")
    _cycle(world, main)
    (now,) = _questions(main)
    assert now["decide"]["replaces"] == first["id"] and not intake.shown(now)
    assert _draft(main, world)["status"] == "ok"
    (prompt,) = asked_ai["prompts"]
    assert "Issue の題か本文が変わった" in prompt and ANSWER["recommendation"]["reason"] in prompt
    assert ANSWER["premise"] in prompt.split("変わったもの", 1)[1]


def test_設計の_PR_の先頭のコミットが変わると_本文が同じでも資料を付け替えない() -> None:
    old, new = ({"decide": {"basis": decisions.ask_overlap.basis_of("題", "本文", head)}} for head in ("a" * 40, "b" * 40))
    assert decisions.ask_overlap.is_reusable(old, old) and not decisions.ask_overlap.is_reusable(old, new)
    assert not decisions.ask_overlap.is_reusable({"decide": {}}, {"decide": {}})  # 元を読めていなければ、同じと言えない


def test_先の行も残っている承認と_承認でない決めることは_まとめない(main: Path) -> None:  # noqa: F811
    designs = [f"decide: 設計の承認: https://github.com/o/r/pull/{n}" for n in (7, 8)]
    world = World(_body(designs[0]))
    _cycle(world, main)
    world.issues.bodies[123] = _body(*designs)
    _cycle(world, main)
    assert len(_questions(main)) == 2


# --- 済んだ質問 ------------------------------------------------------------------


@pytest.mark.parametrize("change", ["closed", "gone", "ticked", "open"])
def test_Issue_が閉じたか行が決まった質問だけを取り下げる(main: Path, change: str) -> None:  # noqa: F811
    world = World(_body(FIRST))
    _cycle(world, main)
    world.issues.closed = [123] if change == "closed" else []
    if change in ("gone", "ticked"):
        world.issues.bodies[123] = "本文\n" if change == "gone" else _body(f"[x] {FIRST}（承認する: 本人・2026-12-30）")
    observe.drop_settled(world, str(main), {**shape.new_entry(), shape.WAITS: []})  # type: ignore[arg-type]
    assert len(_questions(main, files.RETRACTED)) == (0 if change == "open" else 1)
    assert intake.unnoted(decisions._folder(str(main)), str(main)) == []  # オーガナイザーが取り下げたとは残さない


def test_もう必要でない質問の資料は_AI_を呼ばずに取り下げる(main: Path, asked_ai: dict[str, Any]) -> None:  # noqa: F811
    world = World(_body(FIRST))
    _cycle(world, main)
    world.issues.closed = [123]
    assert _draft(main, world)["status"] == "ok"
    assert asked_ai["prompts"] == [] and len(_questions(main, files.RETRACTED)) == 1


# --- 1 回の呼び出し --------------------------------------------------------------


def test_資料を_1_回で書かせて人へ出し_区分と対象は質問のものを使い_承認はしない(
    main: Path,  # noqa: F811
    github: None,
    asked_ai: dict[str, Any],
) -> None:
    world = World(_body(FIRST))
    _cycle(world, main)
    (before,) = _questions(main)
    got = _draft(main, world)
    (now,) = _questions(main)  # 回答を待ったまま
    assert got["status"] == "ok" and intake.shown(now) and len(asked_ai["prompts"]) == 1
    assert (now["source"], now["target"]["place"]) == (before["source"], before["target"]["place"])
    assert (now["recommendation"], now["headline"]) == (ANSWER["recommendation"], ANSWER["headline"])
    # 書かれた文が、それぞれの見出しの下に入る
    texts = {row["name"]: row["text"] for row in brief.headed(now)}
    assert {name: texts[name] for name in SUBJECT.values()} == {heading: ANSWER[key] for key, heading in SUBJECT.items()}
    assert "要求の承認である" in asked_ai["prompts"][0] and "設計の承認である" not in asked_ai["prompts"][0]


def test_設計の承認は_PR_の材料と設計の決まりを渡し_対象の_PR_を変えずに人へ出す(
    main: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    asked_ai: dict[str, Any],
) -> None:
    link = "https://github.com/o/r/pull/7"
    serve_github(monkeypatch, {"/repos/o/r/issues/7": issue_answer(7, pull=True), "/repos/o/r/pulls/7": PULL})
    world = World(_body(f"decide: 設計の承認: {link}"))
    world.design = decisions.Design(link, "移行の設計", "## なぜ\n\n保存が遅い", "a" * 40, ())
    _cycle(world, main)
    got = _draft(main, world)
    assert got["status"] == "ok", got["summary"]
    (now,) = _questions(main)
    (prompt,) = asked_ai["prompts"]
    assert now["target"]["place"] == link and intake.shown(now)
    assert "設計の承認である" in prompt and "要求の承認である" not in prompt
    assert "読めなかった" in prompt.partition("## PR")[2]  # PR の事実を読めなくても、理由を渡して続ける


def test_検査に当たった資料は直す所を添えて_3_回まで書かせ_通らなければ受け付けに残す(
    main: Path,  # noqa: F811
    github: None,
    asked_ai: dict[str, Any],
) -> None:
    world = World(_body(FIRST))
    _cycle(world, main)
    asked_ai["answers"] = [{**ANSWER, "findings": ["保存が止まる。費用も増える。"]}]
    got = _draft(main, world)
    assert got["status"] == "stopped" and len(asked_ai["prompts"]) == 3
    assert "findings/0" in asked_ai["prompts"][1]
    assert not intake.shown(_questions(main)[0])
    asked_ai["answers"] = [ANSWER]
    assert _draft(main, world)["status"] == "ok"


@pytest.mark.parametrize("name", SUBJECT)
def test_3_つの欄のどれかが無いか空の資料は_人へ出さない(
    main: Path,  # noqa: F811
    github: None,
    asked_ai: dict[str, Any],
    name: str,
) -> None:
    world = World(_body(FIRST))
    _cycle(world, main)
    lacking = [{k: v for k, v in ANSWER.items() if k != name}, {**ANSWER, name: ""}, {**ANSWER, name: " "}]
    for answer in lacking:
        assert contracts.schema_errors(answer, ask_draft.SCHEMA) != []  # AI の呼び出しが、返す形の誤りとして断る
        asked_ai.update(answers=[answer], prompts=[])
        got = _draft(main, world)
        assert got["status"] == "stopped" and f"- {name}: " in asked_ai["prompts"][1]
    assert not intake.shown(_questions(main)[0])
    assert contracts.schema_errors(ANSWER, ask_draft.SCHEMA) == []


def test_AI_への指示は_3_つの欄を書かせ_前の欄を書かせない(main: Path, github: None, asked_ai: dict[str, Any]) -> None:  # noqa: F811
    world = World(_body(FIRST))
    _cycle(world, main)
    _draft(main, world)
    (prompt,) = asked_ai["prompts"]
    assert all(f"- `{name}`: " in prompt for name in SUBJECT) and not any(f"`{old}`" in prompt for old in REPLACED_BY)


def test_選択肢の名前を変えた資料は人へ出さない(main: Path, github: None, asked_ai: dict[str, Any]) -> None:  # noqa: F811
    world = World(_body(FIRST))
    _cycle(world, main)
    renamed = [{**ANSWER["options"][0], "label": "進める"}, *ANSWER["options"][1:]]
    asked_ai["answers"] = [{**ANSWER, "options": renamed, "recommendation": {"option": "進める", "reason": "費用が増えない"}}]
    assert _draft(main, world)["status"] == "stopped"
    assert not intake.shown(_questions(main)[0])


def test_対象を開けない質問は_AI_を呼ばずに受け付けへ戻す(
    main: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    asked_ai: dict[str, Any],
) -> None:
    serve_github(monkeypatch, {})
    world = World(_body(FIRST))
    _cycle(world, main)
    assert _draft(main, world)["status"] == "stopped"
    assert asked_ai["prompts"] == [] and not intake.shown(_questions(main)[0])


def test_承認でない決めることは_1_回の呼び出しへ渡さず_会話が捌く(main: Path, asked_ai: dict[str, Any]) -> None:  # noqa: F811
    world = World(_body("decide: 保存の場所を東と西のどちらにするか"))
    _cycle(world, main)
    (question,) = _questions(main)
    assert _draft(main, world)["status"] == "stopped" and asked_ai["prompts"] == []
    how = intake.triage(question)
    assert how is not None and "ndf ask answer" in how and intake.DRAFT_OPTION not in how


def test_人だけが回答する承認の捌き方は_1_回の呼び出しを先に示す(main: Path) -> None:  # noqa: F811
    _cycle(World(_body(FIRST)), main)
    how = intake.triage(_questions(main)[0])
    assert how is not None and how.index(intake.DRAFT_OPTION) < how.index("ndf ask forward") and "ndf ask answer" not in how


def test_使った量はバトラーと受け付けに数える(main: Path, github: None, asked_ai: dict[str, Any]) -> None:  # noqa: F811
    world = World(_body(FIRST))
    _cycle(world, main)
    _draft(main, world)
    since = datetime.now(timezone.utc) - timedelta(minutes=1)
    assert [use.source for use in token_use.uses(main, since)] == [token_talks.BUTLER]
    assert history.ASK_DRAFT in history.END_ONLY


# --- 材料 ------------------------------------------------------------------------


def test_PR_の材料を番号から集め_読めない項目は理由を書いて続ける(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [{"filename": "docs/plan.md", "status": "added", "additions": 3, "deletions": 0, "patch": "+移行の手順"}]
    serve_github(monkeypatch, {"/repos/o/r/pulls/7": PULL, "/repos/o/r/pulls/7/files": rows})
    text = ask_facts.pull_material(ask_facts.github.GitHub("o/r", ask_facts.github.client()), 7)
    assert "docs/plan.md（added・+3 -0）" in text and "+移行の手順" in text and "衝突なし" in text
    assert "CI: 読めなかった" in text and "未解決の指摘: 読めなかった" in text


def test_CI_と指摘の件数を値から数える() -> None:
    done = ask_facts.ci.State.DONE
    checks = [ask_facts.ci.Check("test", done, "failure", 1), ask_facts.ci.Check("lint", done, "success", 2)]
    assert ask_facts.check_line(checks) == "2 件（failure 1 件・success 1 件）。失敗: test"
    assert ask_facts.check_line([]).startswith("チェックは 0 件")
    threads = {"nodes": [{"isResolved": True}, {"isResolved": False}], "pageInfo": {"hasNextPage": False}}
    assert ask_facts.thread_line({"reviewThreads": threads}) == "1 件"


# --- 捌きの記録 ------------------------------------------------------------------


def test_捌きの記録は推す案と時刻と決着だけを並べ_終わった質問は省いて_all_で読める(
    main: Path,  # noqa: F811
    github: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sent = _sent(main, World(_body(FIRST)))

    def listed(*args: str) -> list[dict[str, Any]]:
        ask_cli.main(["list", "--short", *args])
        return list(json.loads(capsys.readouterr().out)["items"])

    (row,) = listed()
    assert (row["issue"], row["recommended"], row["intake"], row["result"]) == (123, decisions.APPROVE, files.SENT_ON, None)
    assert row["forwarded_at"] is not None and "evidence" not in row
    assert listed("--intake") == []
    store.settle(decisions._folder(str(main)), sent["id"], files.ANSWERED, {"option": decisions.APPROVE, "note": None, "by": "本人"})
    assert listed() == []
    assert listed("--all")[0]["result"] == decisions.APPROVE
