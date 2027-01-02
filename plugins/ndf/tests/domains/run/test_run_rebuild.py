"""止まった Issue を実装の工程からやり直す: `--reject` の理由を渡すか、本文が人の手で変わった続きを始める（#6252）。"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import pytest
from ndf.domains.run import advance, flow, leftover

from .test_run import Fake, _commit_hook, _with_phase

BODY = "表を出す\n\n## 受け入れ条件\n\n- [ ] 一覧に出る\n"


@pytest.fixture
def run(repo: Path, monkeypatch: pytest.MonkeyPatch):
    """偽の GitHub と回答（承認か・理由）を渡すと、初期開発のフェーズのリポジトリで Issue 7 を流して記録を返す。"""
    _with_phase(repo, "initial")
    monkeypatch.setattr(advance.git.Git, "remote_repo", lambda self: "o/r")

    def go(outside: Fake, answer: Optional[tuple[bool, Optional[str]]] = None) -> dict:
        monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: outside)
        return advance.run_all([7], 1, repo, answer)[0].data

    return go


def _outside(repo: Path, body: str = BODY) -> Fake:
    outside = Fake(repo)
    outside.issue_text = {"title": "直す", "body": body}
    return outside


@pytest.mark.parametrize("stop", ["check", "pr"])
def test_check_か_pr_で止めた_Issue_を_理由を渡して実装の工程からやり直せる(run, repo: Path, stop: str) -> None:
    first = _outside(repo)
    if stop == "check":
        first.failing = 99
    else:
        _commit_hook(repo, "true")
    stopped = run(first)
    assert (stopped["status"], stopped["step"]) == ("stopped", stop)
    _commit_hook(repo, "false")
    again = _outside(repo)
    data = run(again, (False, "前提が変わった"))
    assert data["status"] == "done"
    checked = ["check"] if stop == "check" else []  # pr で止まったときは、同じ中身で検査を通っている
    assert again.calls == ["ask", *checked, "pr", "merge", "close"]  # 止まった工程でなく、実装から流れる
    assert "利用者がやり直しを求めた: 前提が変わった" in again.prompts[0] and "直すか捨てるかを決める" in again.prompts[0]
    assert data["feedback"] is None


def test_実装の前で止まった_Issue_は実装からやり直せない(run, repo: Path) -> None:
    job = flow.Job.open(7, repo / ".ndf/run", repo, _outside(repo))
    job.data.update(status=flow.STOPPED, mode="prototype", step="prepare")
    flow.keep(job)
    assert flow.build_step(job) is None
    with pytest.raises(flow.NotWaiting, match="承認を待っていない Issue がある: #7"):
        run(_outside(repo), (False, "前提が変わった"))


def test_本文が人の手で変わった_Issue_の続きを始めると_実装の工程から流れる(run, repo: Path) -> None:
    first = _outside(repo)
    first.failing = 99
    assert run(first)["step"] == "check"
    again = _outside(repo, BODY.replace("一覧に出る", "一覧に出ない"))
    data = run(again)
    assert data["status"] == "done"
    assert again.calls == ["ask", "check", "pr", "merge", "close"]
    assert "Issue の本文が人の手で書き換えられた" in again.prompts[0]


def test_マージの承認が済んだ_Issue_は_本文が変わっても実装からやり直さず_止まった工程から続く(run, repo: Path) -> None:
    """承認した中身を書き換えない（#6350）。却下の後なら承認の前に戻っているので、やり直す。"""
    first = _outside(repo)
    first.failing = 99
    assert run(first)["step"] == "check"
    job = flow.Job.open(7, repo / ".ndf/run", repo, first)
    job.data["approvals"] = [{"step": "approve_merge", "approved": True, "reason": None, "at": "2026-12-16T13:00:00+00:00"}]
    flow.keep(job)
    again = _outside(repo, BODY.replace("一覧に出る", "一覧に出ない"))
    assert run(again)["status"] == "done"
    assert again.calls == ["check", "pr", "merge", "close"]


def test_承認が済んだかは最後の回答で決まり_却下の後は済んでいない() -> None:
    given = {"step": "approve_merge", "reason": None, "at": "2026-12-16T13:00:00+00:00"}
    assert flow.approved({"approvals": [{**given, "approved": True}]})
    assert not flow.approved({"approvals": [{**given, "approved": True}, {**given, "approved": False}]})
    assert not flow.approved({"approvals": []})


def test_ndf_queue_の追記だけなら_止まった工程から続く(run, repo: Path) -> None:
    first = _outside(repo)
    first.failing = 99
    assert run(first)["step"] == "check"
    added = f"{BODY}\n## ndf supervisor の追記（工程 check の止まり）\n\n検査の出力を読む\n\n## ndf run がロックを取り直した\n\n- 前のオーナー: a\n"
    again = _outside(repo, added)
    assert run(again)["status"] == "done"
    assert again.calls == ["check", "pr", "merge", "close"]


def test_承認やマージを待つ_Issue_は_本文が変わっても実装からやり直さない(repo: Path) -> None:
    job = flow.Job.open(7, repo / ".ndf/run", repo, _outside(repo))
    job.data.update(status=flow.WAITING, mode="standard", step="merge", approval={"what": "マージ", "on_github": {}})
    assert flow.build_step(job) is None  # 承認の回答と GitHub の上の手続きは、やり直しで済んだことにしない


def test_人が書いた所のハッシュ値は_NDF_が足す章と空白では変わらない() -> None:
    base = leftover.authored_hash(BODY)
    assert leftover.authored_hash(f"{BODY}\n\n## 着手の条件\n\n- [ ] human: 見る\n\n## 再発（2026-12-15）\n\n同じ\n") == base
    assert leftover.authored_hash(BODY.replace("\n\n", "\n \n")) == base
    assert leftover.authored_hash(f"{BODY}\n## 補足\n\n前提が変わった\n") != base
