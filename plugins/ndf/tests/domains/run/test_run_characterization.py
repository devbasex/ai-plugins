"""`ndf run` の流れ・承認の材料・進める Issue の選び方の現状固定テスト（#6058）。構造を変える前の振る舞いをそのまま固定する。"""

from __future__ import annotations

import os
import socket
from pathlib import Path
from typing import Any

import pytest
from ndf import process_start
from ndf.adapters import git
from ndf.core import settings
from ndf.domains.release.checks_decide import Tally
from ndf.domains.run import advance, flow, gate, halt, leftover, steps, stops
from ndf.domains.run.outside import Outside

from .test_run import Fake, _with_phase, run_with_mode
from .test_run_switch import WORDING

STEPS = [{"id": "write", "label": "書く", "run": "write"}, {"id": "approve", "label": "承認", "run": "approve"}]


def _flow(*after: dict[str, Any]) -> dict[str, Any]:
    return {"steps": [*STEPS, *after], "repair": {}, "repairs": 0, "conflicts": 0}


def _job(tmp_path: Path, number: int = 7, **data: Any) -> flow.Job:
    return flow.Job(number, tmp_path, tmp_path, Outside(tmp_path, "o/r", "Read"), {**flow.first_record(number), **data})


def _raise(exc: Exception) -> None:
    raise exc


@pytest.mark.parametrize(("key", "exc"), [("reject", flow.Rejected("危険が無い")), ("approve", flow.Unapproved("先頭が進んだ"))])
def test_戻る先の無い工程では_承認の断りがそのまま止まりの理由になる(tmp_path: Path, key: str, exc: Exception) -> None:
    job = _job(tmp_path)
    flow.drive(job, _flow(), {"write": lambda *_: None, "approve": lambda *_: _raise(exc)})
    assert (job.data["status"], job.data["step"], job.data["reason"]) == ("stopped", "approve", str(exc))
    assert "feedback" not in job.data


@pytest.mark.parametrize(("key", "exc"), [("reject", flow.Rejected("危険が無い")), ("approve", flow.Unapproved("先頭が進んだ"))])
def test_戻る先のある工程では_そこから進め直し_却下の理由だけを_feedback_に残す(
    tmp_path: Path, key: str, exc: Exception, capsys: pytest.CaptureFixture[str]
) -> None:
    job = _job(tmp_path, pr=70)
    left = [exc]
    workflow = _flow()
    workflow["steps"] = [STEPS[0], {**STEPS[1], key: "write"}]
    flow.drive(job, workflow, {"write": lambda *_: None, "approve": lambda *_: _raise(left.pop()) if left else None})
    assert job.data["status"] == "done"
    assert [t["step"] for t in job.data["times"]] == ["write", "approve", "write", "approve"]
    assert job.data.get("feedback") == ("承認で却下された: 危険が無い" if key == "reject" else None)
    assert f"#7 {exc} → 書く\n" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("to", "reason"),
    [
        ({"mode": "無いモード", "step": "ai"}, "切り替える先のモード 無いモード の工程の定義を読めない（"),
        ({"mode": "strict", "step": "無い工程"}, "工程 無い工程 がモード strict の工程の定義に無い"),
    ],
)
def test_切り替える先を読めなければ_元のモードのまま止まる(tmp_path: Path, to: dict[str, str], reason: str) -> None:
    job = _job(tmp_path, mode="light")
    switched = {**to, "toward": "up", "reason": "危険"}
    flow.drive(job, _flow(), {"write": lambda j, *_: j.save(switch=switched), "approve": lambda *_: None})
    assert (job.data["status"], job.data["mode"], job.data["step"]) == ("stopped", "light", "write")
    assert "記録の形を読めないので続けない" in job.data["reason"] and reason in job.data["reason"]


def test_本番へのマージを却下すると_マージせずに却下の理由で止まる(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.issue_text = WORDING
    run_with_mode(repo, outside)
    flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), False)  # 理由を書かない却下
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"], data["answer"]) == ("stopped", "approve_merge", None)
    assert data["reason"] == "却下された: 理由なし" and "merge" not in outside.calls


def test_切り替えの判断に_追跡していないファイルも載せた作業場所の差分を渡す(repo: Path) -> None:
    _with_phase(repo, "early")

    class Adding(Fake):
        def ask(self, prompt: str, worktree: Path, *args: Any, **kwargs: Any) -> Any:
            (worktree / "new.txt").write_text("足した行\n")
            return super().ask(prompt, worktree, *args, **kwargs)

    outside = Adding(repo)
    outside.issue_text = WORDING
    run_with_mode(repo, outside)
    assert "+足した行" in outside.decided[0]


def test_Issue_の_PR_の承認の材料は_確かめていない所を危険に並べる() -> None:
    data = {
        "pr": 70, "base": "main", "mode": "light", "unmet": ["実機で確かめる"], "reask": "先頭が進んだ",
        "verify": {"qa": {"pr": 80, "deploy": "https://ci/1"}, "qb": {"pr": 81, "deploy": None}},
    }  # fmt: skip
    assert gate.merge_material(data, "o/r", "本番へのマージ", "abc", ["qa", "qb", "qc"]) == {
        "what": "本番へのマージ",
        "pulls": ["https://github.com/o/r/pull/70"],
        "diff": "https://github.com/o/r/pull/70/files",
        "head": "abc",
        "into": "承認すると main へマージし、本番へ反映され得る",
        "deploys_checked": ["qa: デプロイが通った https://ci/1（PR https://github.com/o/r/pull/80）"],
        "risks": [
            "クラウド検証環境での確かめ: qb へマージしたが、deploy の workflow の設定が無いのでデプロイを確かめていない",
            "クラウド検証環境での確かめ: モード light は検証ブランチの工程を持たないので、qc で確かめていない",
            "差分のレビュー: モード light はレビューの工程を持たないので、レビューしていない",
            "満たしていない受け入れ条件: 実機で確かめる",
        ],
        "reask": "先頭が進んだ",
    }


def test_版上げの_PR_の承認の材料は_無いものを名前で書く() -> None:
    pull = gate.Landing("https://github.com/o/r/pull/9", "abc", "main")
    records = [
        {"pr": 70, "verify": {"qa": {"deploy": "https://ci/1"}}, "unmet": ["実機で確かめる"]},
        {"pr": 71},
        {"pr": None},
    ]
    common = {
        "what": "本番へのリリース",
        "pr": "https://github.com/o/r/pull/9",
        "head": "abc",
        "into": "承認すると main へマージし、本番へ反映され得る",
    }
    assert gate.release_material("本番へのリリース", pull, "o/r", [70, 71, 72], records) == {
        **common,
        "pulls": [f"https://github.com/o/r/pull/{n}" for n in (70, 71, 72)],
        "deploys_checked": ["#70: デプロイが通った https://ci/1"],
        "risks": [
            "#70 の満たしていない受け入れ条件: 実機で確かめる",
            "#71: クラウド検証環境のデプロイの記録が無い",
            "#72: ndf run の記録が無いので、クラウド検証環境で確かめたかが分からない",
        ],
        "recommend": {
            "choice": "fix",
            "reason": "含む PR に直すコードが 1 件ある",
            "fixes": ["#70: 残りにコードの作業がある。Issue の続きを ndf run で流す"],
        },
    }
    assert gate.release_material("本番へのリリース", pull, "o/r", [], records) == {
        **common,
        "pulls": ["含む PR は見つからなかった（版上げのコミットだけ）"],
        "deploys_checked": [gate.NO_DEPLOY],
        "risks": [gate.NO_RISK],
        "recommend": {"choice": "approve", "reason": "直すコードも、確かめていない変更も無い"},
    }


def test_別のプロセスが進めている_Issue_は止まりとして返し_ほかの_Issue_だけ前の求めを消して進める(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = repo / ".ndf/run"
    folder.mkdir()
    parent = os.getppid()
    other = {"status": flow.RUNNING, "pid": parent, "pid_start": process_start.recorded_start(parent), "host": socket.gethostname()}
    busy = flow.Job.open(7, folder, repo, Fake(repo))
    busy.data.update(other)
    flow.keep(busy)
    for number in (7, 8):
        halt.request(folder, number)
        stops.write(folder, [number], {"kind": stops.INPUT_WAIT, "attach": "tmux attach"}, "前の止まり")
    ran: list[int] = []
    monkeypatch.setattr(git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: Fake(main))
    monkeypatch.setattr(flow, "run", lambda job, choose, actions: ran.append(job.number) or job.save(status=flow.DONE))
    jobs = advance.run_all([7, 8, 7], None, repo)
    assert [(j.number, j.data["status"]) for j in jobs] == [(7, "stopped"), (8, "done")]
    assert jobs[0].data["reason"] == f"別のプロセス（pid {parent}）が進めている"
    assert ran == [8]
    assert [halt.requested(folder, n) for n in (7, 8)] == [True, False]
    assert list(stops.read(folder, [7, 8])) == [7]


def test_承認を待っていない_Issue_が混じれば_どの_Issue_にも回答を記録しない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = repo / ".ndf/run"
    folder.mkdir()
    waiting = flow.Job.open(7, folder, repo, Fake(repo))
    waiting.data.update(status=flow.WAITING, step="approve_merge", approval={"what": "本番へのマージ"})
    flow.keep(waiting)
    monkeypatch.setattr(git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: Fake(main))
    with pytest.raises(flow.NotWaiting, match="承認を待っていない Issue がある: #8"):
        advance.run_all([7, 8], None, repo, (True, None))
    assert flow.Job.open(7, folder, repo, Fake(repo)).data["approvals"] == []


def test_工程の名前から実装を引く表は_定義の使う名前をすべて持つ() -> None:
    for name in ("prototype", "hotfix", "light", "standard", "strict"):
        workflow = flow.load(name)
        assert {s["run"] for s in [*workflow["steps"], *workflow["repair"].values()]} <= set(steps.ACTIONS)
        # 工程のフラグは設定のスキーマにあるものだけで、直す工程には付けない（#6709）
        assert {f"features.{s['feature']}" for s in workflow["steps"] if "feature" in s} <= set(settings.definitions())
        assert not [s for s in workflow["repair"].values() if "feature" in s]


def _tally(failed: tuple[str, ...] = (), pending: tuple[str, ...] = ()) -> Tally:
    return Tally(1, 0, failed, pending)


WAITING_BODY = "## 着手の条件\n\n- human: 実機で画面を確かめる\n- [x] human: 文言を確かめた\n"


@pytest.mark.parametrize(
    ("facts", "risks"),
    [
        (gate.Unrecorded(_tally(), "", []), []),  # 確かめが必要でない PR
        (gate.Unrecorded(_tally(), "", [{"state": "OPEN", "body": WAITING_BODY}]), ["#7: 確かめていない: human: 実機で画面を確かめる"]),
        (gate.Unrecorded(_tally(), "", [{"state": "CLOSED", "body": WAITING_BODY}]), []),  # Issue が閉じた
        (gate.Unrecorded(_tally(), "", [{"state": "OPEN", "body": WAITING_BODY + "## 進行\n\n実機で確かめた\n"}]), []),
        (gate.Unrecorded(_tally(pending=("test",)), "", []), ["#7: CI が終わっていない（test）"]),
    ],
    ids=["nothing", "human_left", "closed", "progress", "ci_running"],
)
def test_記録の無い_PR_は_PR_と_Issue_から確かめていないものだけを危険に出す(facts: gate.Unrecorded, risks: list[str]) -> None:
    pull = gate.Landing("https://github.com/o/r/pull/9", "abc", "main")
    got = gate.release_material("本番へのリリース", pull, "o/r", [7], [], gate.IncludedPulls({7: facts}))
    assert got["risks"] == (risks or [gate.NO_RISK])
    assert got["recommend"]["choice"] == "approve"


def test_記録の無い_PR_の_CI_の失敗と残りのコードの作業は_直す推奨にする() -> None:
    pull = gate.Landing("https://github.com/o/r/pull/9", "abc", "main")
    body = "要約\n\n" + leftover.pull_note({"unmet": ["未実装の画面"], "unmet_code": True, "conditions": "0" * 16})
    unrecorded = {7: gate.Unrecorded(_tally(failed=("lint",)), "", []), 8: gate.Unrecorded(_tally(), body, [])}
    got = gate.release_material("本番へのリリース", pull, "o/r", [7, 8], [], gate.IncludedPulls(unrecorded))
    assert got["risks"] == ["#8: 確かめていない: 未実装の画面"]
    assert got["recommend"]["choice"] == "fix"
    assert [f.split(":")[0] for f in got["recommend"]["fixes"]] == ["#7", "#8"]


@pytest.mark.parametrize("recorded", [True, False])
def test_設計だけの_PR_の残りは_記録の有無によらず危険にも直す中身にも入れず_1_行で書く(recorded: bool) -> None:
    pull = gate.Landing("https://github.com/o/r/pull/9", "abc", "main")
    left = {"unmet": ["未実装の画面", "未実装の API"], "unmet_code": True, "conditions": "0" * 16}
    records = [{"pr": 7, **left}] if recorded else []
    issue = {"state": "OPEN", "body": WAITING_BODY}
    unrecorded = {} if recorded else {7: gate.Unrecorded(_tally(), leftover.pull_note(left), [issue])}
    got = gate.release_material("本番へのリリース", pull, "o/r", [7], records, gate.IncludedPulls(unrecorded, {7}))
    assert got["risks"] == [gate.NO_RISK]
    assert got["recommend"]["choice"] == "approve"
    (line,) = got["design_only"]
    assert line.startswith("#7: 設計だけが入る")


def test_設計だけの_PR_も_CI_が落ちていれば直す推奨にする() -> None:
    pull = gate.Landing("https://github.com/o/r/pull/9", "abc", "main")
    read = gate.IncludedPulls({7: gate.Unrecorded(_tally(failed=("lint",)), "", [])}, {7})
    got = gate.release_material("本番へのリリース", pull, "o/r", [7], [], read)
    assert got["recommend"]["choice"] == "fix"
