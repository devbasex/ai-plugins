"""状態・待ちの要約・知らせ・決めることの質問の、人が読む文の番号（#7219）: 管理先が Redmine ならチケットを `#R番号`、計画で流す PR を `#番号` で書き、
JSON と事象の名前・知らせのキーは `#番号` のまま。管理先が GitHub の文は変わらない。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from approval_evidence import Proofs
from ndf.core import places
from ndf.domains.ask import cli as ask_cli
from ndf.domains.ask import store, verify
from ndf.domains.queue import (
    answers,
    decisions,
    events,
    failures,
    holds,
    notices,
    open_pulls,
    operations,
    plan,
    shape,
    start_waits,
    wait,
)
from ndf.domains.run import advance

from .test_queue_cli import _last
from .test_queue_cli import repo as repo  # フィクスチャ
from .test_queue_operations import _request
from .test_queue_plan import Fake, _close, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_planned_pulls import PullFake
from .test_queue_ticket_marks import HEAD, _declare, _entry
from .test_queue_ticket_names import KINDS, main  # noqa: F401 フィクスチャ
from .test_queue_waits import _items

LINK = "https://redmine.example/issues/12"
PLANNED = {open_pulls.PLANNED: [{"pr": 70, "why": "人の PR"}]}
HUMAN = {"issue": 13, "awaiting": [{"kind": "human", "text": "human: 設定を見る", "checked": False, "met": False}]}


def _approval(number: int) -> dict[str, Any]:
    material = {"head": HEAD, "pulls": ["https://github.com/o/r/pull/9"]}
    return {"issue": number, "step": "approve_merge", "question": "承認するか", "approval": material}


@KINDS
def test_知らせの文はチケットを管理先の書き方で書き_キーと名前は変えない(main: Path, kind: str, mark: str) -> None:  # noqa: F811
    repeated = {"kind": "check: 落ちた", "step": "check", "reason": "落ちた", "issues": [14, 15], "version": "1"}
    entry = _entry(kind, approvals=[_approval(12), _approval(70)], waits=[HUMAN], repeated=[repeated], **PLANNED)
    state = {**shape.initial(), "repos": {str(main): entry}}
    world = Fake([])
    notices.notify_people(world, state, None)  # type: ignore[arg-type]
    texts = [str(e["reason"]) for e in state["events"]]
    assert [t.partition(" の")[0].partition(":")[0] for t in texts[:3]] == [f"{mark}12", "#70", f"{mark}13"]
    assert f"で {mark}14 {mark}15 を流すのをやめた" in texts[3]
    assert [e["name"] for e in state["events"]] == ["#12", "#70", "#13", "#14"]
    what = start_waits.human_work_text(HUMAN)
    assert state["notified"] == [
        f"{main}|approval|12|https://github.com/o/r/pull/9|{HEAD}",
        f"{main}|approval|70|https://github.com/o/r/pull/9|{HEAD}",
        f"{main}|human|13|{what}",
        f"{main}|repeated|check: 落ちた|#14 #15",
    ]


@KINDS
def test_待ちの要約は_済んで計画から外れた_PR_を番号だけで_チケットを管理先の書き方で書く(
    main: Path,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    mark: str,
) -> None:
    _declare(main, kind)
    monkeypatch.setattr(plan, "new_entry", lambda: _entry(kind, **PLANNED))
    folder = tmp_path / "queue"
    folder.mkdir()
    world = PullFake([answer(queue=[1, 70])])
    plan.turn(folder, world, [str(main)])
    world.states = {1: ("done", None, None), 70: ("done", None, None)}
    world.merged.add(70)
    state = plan.turn(folder, world)
    assert open_pulls.planned(state["repos"][str(main)]) == {}
    events.add_event(state, events.WISH_REFUSED, str(main), "#5", "断った")  # 要望の文は書き換えない
    state["repos"][str(main)]["running"] = [3]
    got = wait.wait_result("supervisor", wait.Seen(state, events.events_of(state), 0, events.last_number(state), wait.EVENT))
    assert f"終わった: {mark}1（題 1） #70。" in got["summary"] and "断った要望（理由は reason）: #5" in got["summary"]
    assert [i["name"] for i in got["items"] if i["result"] in ("done", "running")] == ["#1", "#70", "#3"]


@KINDS
def test_状態の理由と要約とリンクは管理先の書き方で書き_項目の名前と番号は変えない(
    main: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    mark: str,
) -> None:
    _declare(main, kind)
    held = [
        {"issue": 6, "repo": "o/r", "number": 8, "until": holds.CLOSES},
        {"issue": 6, "repo": "o/x", "number": 9, "until": holds.CLOSES},
    ]
    counted = {"limit": 6, "pulls": [], "skipped": [{"pr": 71, "issue": 12, "why": open_pulls.CLOSED}]}
    got = _items(
        main,
        monkeypatch,
        name="o/r",
        holds=held,
        approvals=[_approval(12), _approval(70)],
        release_stop={"until": 5},
        **{shape.TRACKER: kind, open_pulls.KEY: counted, **PLANNED},
    )
    items = {i["name"]: i for i in got["items"]}
    own = "このリポジトリの #R8" if kind == "redmine" else "o/r#8"
    assert items["#6"]["reason"].startswith(f"{own} が閉じる・o/x#9 が閉じる")
    assert f"#71（{mark}12。" in got["summary"]
    (row,) = got["metrics"]["repos"]
    assert f"{mark}5 が閉じると" in row["next_release"]["reason"] and row["next_release"]["until"] == 5
    titles = {n: [k["title"] for k in items[n]["approval"]["links"] if k["kind"] == "issue"] for n in ("#12", "#70")}
    assert titles == {"#12": [] if kind == "redmine" else ["Issue #12"], "#70": ["Issue #70"]}  # GitHub の同じ番号の Issue を指さない


@KINDS
@pytest.mark.parametrize(
    ("condition", "asks", "problem"),
    [
        ("decide: 設計の承認: https://github.com/o/r/pull/70", "の設計を承認するか", "承認するまで {} は作り始めない"),
        ("decide: 要求の承認", "の要求を承認するか", "承認するまで {} は作り始めない"),
        ("decide: #12 の色を選ぶ", "について決める: #12 の色を選ぶ", "決まるまで {} は作業を始めない"),
    ],
    ids=["設計", "要求", "ほか"],
)
def test_決めることの質問は組み立てる文だけを管理先の書き方で書き_引用と番号の値は変えない(
    main: Path,  # noqa: F811
    kind: str,
    mark: str,
    condition: str,
    asks: str,
    problem: str,
) -> None:
    _declare(main, kind)
    got = decisions.decision_question(str(main), 12, LINK, condition, decisions.Facts("検索", "## なぜ\n\n今の #12 が遅い\n"))
    assert got["question"] == f"{mark}12『検索』{asks}"
    assert got["problem"] == problem.format(f"{mark}12")
    assert got["links"][0]["title"] == f"Issue {mark}12"
    assert (got["decide"]["issue"], got["decide"]["condition"], got["evidence"][0]["excerpt"]) == (12, condition, condition)
    if "色" in condition:
        assert got["findings"] == ["今の #12 が遅い"]
        bare = decisions.decision_question(str(main), 12, LINK, condition)
        assert bare["question"].startswith(f"{mark}12について") and bare["findings"] == [f"{mark}12 の本文に要点として読める文が無い"]
    if "設計" in condition:
        assert [k["title"] for k in got["links"][1:]] == ["設計の PR #70"]


@KINDS
def test_渡している運用の_Issue_の案内は管理先の書き方で書く(main: Path, kind: str, mark: str) -> None:  # noqa: F811
    row = operations.brief(12, "キーを替える", None)
    state = {"repos": {str(main): _entry(kind, operations=[row], handed=[{"issue": 12, "answer": None}])}}
    (told,) = operations.handed_notes(state)
    assert told.startswith(f"運用の Issue {mark}12（")


@KINDS
def test_運用の_Issue_を読めない知らせは管理先の書き方で書く(
    main: Path,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
    kind: str,
    mark: str,
) -> None:
    _declare(main, kind)

    class Unread:
        def lock_operation(self, *_args: Any) -> bool:
            return True

        def issue_closed(self, *_args: Any) -> bool:
            raise RuntimeError("届かない")

        operation = issue_closed

    operations.take_operation(Unread(), str(main), 12)  # type: ignore[arg-type]
    operations.read_row(Unread(), str(main), 12)  # type: ignore[arg-type]
    assert [line.split(" ")[0] for line in capsys.readouterr().err.splitlines()] == [f"{mark}12"] * 2


@KINDS
def test_検証リクエストを読む文と重ねて出すのを断る文は管理先の書き方で書き_対象の値は変えない(
    repo: Path,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
    kind: str,
    mark: str,
) -> None:
    _declare(repo, kind)
    ident = _request(repo, 12)
    assert ask_cli.main(["show", ident]) == 0
    got = _last(capsys)
    assert f"- 対象: {mark}12「" in got["summary"]
    assert got["items"][0]["request"]["target"]["ref"] == "#12"
    (asked,) = store.questions(places.prepare("ndf-ask", repo), False)
    refused = verify.together_problem(asked["request"], [asked])
    assert refused is not None and refused.startswith(f"{mark}12 の作業のリクエスト {ident}")


@KINDS
def test_本人の承認の証拠が無い理由は_チケットを管理先の書き方で_PR_を番号だけで書く(
    main: Path,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    mark: str,
) -> None:
    Proofs(tmp_path / "approvals", monkeypatch).demand()
    monkeypatch.setattr(answers.Git, "remote_repo", lambda _self: "o/r")
    entry = _entry(kind, approvals=[_approval(12), _approval(70)], **PLANNED)
    for number, name in ((12, f"{mark}12"), (70, "#70")):
        refused = answers.proof_refusal(main, entry, number)
        assert refused is not None and refused.startswith(f"{name} の先頭 {HEAD[:12]} を本人が承認した証拠が無い")


@KINDS
def test_ndf_run_が承認を受けない理由も_チケットを管理先の書き方で書く(
    main: Path,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    mark: str,
) -> None:
    _declare(main, kind)
    Proofs(tmp_path / "approvals", monkeypatch).demand()
    job = advance.flow.Job.__new__(advance.flow.Job)
    job.main, job.number, job.data = main, 12, {"approval": {"head": HEAD}}
    monkeypatch.setattr(job, "outside", type("Outside", (), {"repo": "o/r"})(), raising=False)
    monkeypatch.setattr(advance.flow, "takes_answer", lambda _job: True)
    with pytest.raises(advance.Unproven, match=f"^{mark}12 の先頭"):
        advance._answer_all([job], True, None)


@KINDS
def test_待たせる理由の出来事は_チケットを管理先の書き方で_PR_を番号だけで書く(main: Path, kind: str, mark: str) -> None:  # noqa: F811
    entry = _entry(kind, waits=[HUMAN], people=[13], **PLANNED)
    world = Fake([])
    told = [t for n in (12, 70) for t in failures.count_failure(world, str(main), entry, n, "check", "落ちた")]  # type: ignore[arg-type]
    joined = failures.count_failure(world, str(main), entry, 15, "check", "落ちた")  # type: ignore[arg-type]
    assert f"。{mark}12 #70 を流すのをやめた" in told[0]
    assert joined[0].endswith(f"に {mark}15 が加わった")
    assert start_waits.rejudge_people(entry, [13]) == []
    assert entry[shape.UNJUDGED] == [f"{mark}13 の人の作業の結果が本文に書かれた"]
    errors: list[str] = []
    row = {"issue": 6, "repo": None, "number": 8, "until": holds.STARTS}
    holds.settle_holds(entry, {"hold": [row]}, set(), [], None, errors)
    assert errors == [f"{mark}6 を待たせる回答は、人の要望が {mark}6 を挙げていないので記録しない"]
