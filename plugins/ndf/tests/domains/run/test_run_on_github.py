"""`ndf run` がブランチ戦略の設定の merge.actor・approval.via・approval.target に従ってマージと承認をする（#6011）。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.adapters.github_merge import MergeOutcome
from ndf.domains.run import flow, on_github
from ndf.domains.run.outside import Failed, Outside
from strategy_fixture import section

from .conftest import git
from .test_run import Fake, run_with_mode
from .test_run_verify import VerifyFake, _with_verify

LIGHT = {"title": "文言を直す", "body": "画面の文言だけを変える"}


class OnGitHub(Fake):
    """人の GitHub の上の操作を、`merged`（マージした）と `approved`（先頭を承認した）で表す。"""

    def __init__(self, main: Path):
        super().__init__(main)
        self.issue_text = LIGHT
        self.merged = self.approved = False

    def merged_by_human(self, pr: int, head: str, checks: object, seconds: float, interval: float) -> bool:
        self.calls.append("ci")
        if self.merge_errors:
            raise self.merge_errors.pop(0)
        return self.merged

    def reviewed(self, pr: int, head: str, since: Optional[str] = None, bots: Sequence[str] = ()) -> bool:
        return self.approved


def _declare(main: Path, kind: str, phase: str = "production", **over: dict) -> None:
    """種類 `kind` の設定へ `over` の値を足して、宛て先のブランチへ入れる。"""
    strategy = section(kind)
    for key, values in over.items():
        strategy[key] |= values
    path = main / ".ndf/project.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "branch_strategy": strategy, "phase": phase}))
    git(main, "commit", "-qam", "設定")
    git(main, "push", "-q", "origin", "HEAD:refs/heads/main")


@pytest.mark.parametrize("phase", ["initial", "production"])
def test_人がマージする設定では_NDF_はマージせず_人のマージを待って続く(repo: Path, phase: str) -> None:
    _declare(repo, "web-trunk", phase, merge={"actor": "human"})
    outside = OnGitHub(repo)
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "merge")
    assert "マージするのを待っている" in data["reason"]
    note = data["approval"]["on_github"]
    assert (note["wait"], note["url"]) == ("merge", "https://github.com/o/r/pull/70")
    assert data["approval"]["behavior_change"] and data["approval"]["risks"]  # 人が読む材料も添える
    assert data["approval"]["route"]["cause"]["key"] == "project.branch_strategy.merge.actor"  # 停止理由の設定（#7649）
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    with pytest.raises(flow.NotWaiting):
        flow.answer(job, True)  # 会話の承認の回答では進まない
    assert run_with_mode(repo, outside)["status"] == "waiting"  # マージされるまで待ち続ける
    outside.merged = True
    data = run_with_mode(repo, outside)
    assert (data["status"], "merge" in outside.calls, data["repairs"]) == ("done", False, 0)


def test_人がマージする設定でも_CI_の落ちは_AI_が直してから待つ(repo: Path) -> None:
    _declare(repo, "web-trunk", merge={"actor": "human"})
    outside = OnGitHub(repo)
    outside.merge_errors = [Failed("CI", "ログ")]
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"], data["repairs"]) == ("waiting", "merge", 1)


def test_人がマージする設定では_検証ブランチへの_PR_も人のマージを待つ(repo: Path, tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    _with_verify(repo, origin)
    path = repo / ".ndf/project.json"
    project = json.loads(path.read_text())
    project["branch_strategy"]["merge"]["actor"] = "human"
    path.write_text(json.dumps({**project, "phase": "production"}))
    git(repo, "commit", "-qam", "人がマージする")
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/main")
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/qa/epsilon")

    class Both(OnGitHub, VerifyFake):
        def __init__(self) -> None:
            VerifyFake.__init__(self, repo, origin)
            self.issue_text = LIGHT
            self.merged = self.approved = False

    outside = Both()
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "verify"), data.get("reason")
    assert data["approval"]["pulls"] == ["https://github.com/o/r/pull/80"]
    assert data["approval"]["route"]["cause"]["key"] == "project.branch_strategy.merge.actor"
    outside.merged = True
    assert run_with_mode(repo, outside)["status"] == "done"
    assert not {"merge", "merge qa"} & set(outside.calls)


def test_検証ブランチだけを_NDF_がマージする設定なら_人のマージを待つのは本番への_PR_だけ(repo: Path, tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    _with_verify(repo, origin)
    path = repo / ".ndf/project.json"
    project = json.loads(path.read_text())
    project["branch_strategy"]["merge"]["actor"] = "human"
    project["branch_strategy"]["branches"]["verify"][0]["merge_actor"] = "ndf"
    path.write_text(json.dumps({**project, "phase": "production"}))
    git(repo, "commit", "-qam", "検証ブランチは NDF がマージする")
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/main")

    class Both(OnGitHub, VerifyFake):
        def __init__(self) -> None:
            VerifyFake.__init__(self, repo, origin)
            self.issue_text = LIGHT
            self.merged = self.approved = False

    outside = Both()
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "merge"), data.get("reason")
    assert "merge qa" in outside.calls and "merge" not in outside.calls


def test_承認をレビューで取る設定では_回答でなく先頭のレビューの承認を待つ(repo: Path) -> None:
    _declare(repo, "web-trunk", approval={"via": "review"})
    outside = OnGitHub(repo)
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"], data["approval"]["on_github"]["wait"]) == ("waiting", "approve_merge", "review")
    assert (data["approval"]["route"]["waits_for"], data["approval"]["route"]["cause"]["kind"]) == ("review", "setting")
    assert "merge" not in outside.calls
    with pytest.raises(flow.NotWaiting):
        flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), True)
    outside.approved = True
    data = run_with_mode(repo, outside)
    assert (data["status"], outside.heads) == ("done", [data["merge_approved_head"]])


def test_必須のレビューの承認が無くて止まったマージを_AI_に直させず_レビューを待つ(repo: Path) -> None:
    _declare(repo, "web-trunk", "initial")
    outside = OnGitHub(repo)
    outside.merge_errors = [on_github.ReviewMissing("承認が無い")]
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"], data["repairs"]) == ("waiting", "merge", 0)
    assert data["approval"]["on_github"]["wait"] == "review"
    assert data["approval"]["route"]["cause"]["kind"] == "github"  # 設定でなく GitHub の ruleset の待ち（#7649）
    asked = outside.calls.count("ask")
    assert run_with_mode(repo, outside)["status"] == "done"
    assert outside.calls.count("ask") == asked


@pytest.mark.parametrize(("kind", "target", "asks"), [("web-trunk", "production_pr", True), ("plugin", "release_pr", False)])
def test_運用中の_trunk_は_approval_target_が示すときだけ_Issue_の_PR_で承認を取る(repo: Path, kind: str, target: str, asks: bool) -> None:
    """release_pr の承認は版上げの PR で取る（test_run_release.py の test_trunk_asks_on_the_bump_pull_when_the_target_is_release_pr）。"""
    _declare(repo, kind)
    assert section(kind)["approval"]["target"] == target
    data = run_with_mode(repo, OnGitHub(repo))
    assert (data["status"], "approval" in data) == (("waiting", True) if asks else ("done", False))


def test_7021_最新の_main_を求めない_trunk_の_main_へ_マージして終える(repo: Path) -> None:
    _declare(repo, "web-trunk", "initial", merge={"method": "direct"})
    outside = OnGitHub(repo)
    assert run_with_mode(repo, outside)["status"] == "done"
    assert "merge" in outside.calls


class Hub:
    """マージを断る GitHub。`sent` は送ったマージの数。"""

    repo = "o/r"

    def __init__(self, decision: Optional[str], kind: str = "not_ci"):
        self.decision, self.kind, self.sent = decision, kind, 0
        self.row = SimpleNamespace(number=70, merged=False, state="open", head_sha="a" * 40, base_ref="main", mergeable=True)
        self.approvals: list[str] = []
        self.contains = True  # PR の先頭が作業ブランチの先頭を含むか
        self.in_base = False  # マージ先が作業ブランチの先頭を含むか

    def compare_contains(self, base: str, head: str) -> bool:
        return self.in_base if head == "main" else self.contains

    def pull(self, number: int) -> Any:
        return self.row

    def in_merge_queue(self, number: int) -> bool:
        return False

    def merge_queue_place(self, number: int) -> None:
        return None

    def repository(self, query: str, variables: dict) -> dict:
        return {"pullRequest": {"reviewDecision": self.decision}}

    def reviews(self, number: int) -> list[dict]:
        return [{"state": "APPROVED", "user": {"login": "boss"}, "commit_id": c, "submitted_at": "t"} for c in self.approvals]

    def permission(self, login: str) -> str:
        return "write"

    def merge(self, number: int, expect_head: str, method: Optional[str]) -> MergeOutcome:
        self.sent += 1
        return MergeOutcome(False, self.kind, "断られた", expect_head)


@pytest.mark.parametrize(
    ("decision", "error", "sent"),
    [
        ("REVIEW_REQUIRED", on_github.ReviewMissing, 0),  # 管理者の権限で保護を迂回しないよう、送らない
        ("CHANGES_REQUESTED", on_github.ReviewMissing, 1),
        ("APPROVED", Failed, 1),
        (None, Failed, 1),
    ],
)
def test_レビューの承認が足りないマージは_ほかの断りと分ける(
    monkeypatch: pytest.MonkeyPatch, decision: Optional[str], error: type[Exception], sent: int
) -> None:
    hub, out = Hub(decision), Outside(Path("."), "o/r", "Read")
    monkeypatch.setattr(out, "_hub", lambda: hub)
    with pytest.raises(error):
        out.merge(70, "a" * 40, [], 60, 1)
    assert hub.sent == sent


def test_人のマージを読み_閉じられた_PR_では止まる(monkeypatch: pytest.MonkeyPatch) -> None:
    hub, out = Hub(None), Outside(Path("."), "o/r", "Read")
    monkeypatch.setattr(out, "_hub", lambda: hub)
    assert out.merged_by_human(70, "a" * 40, [], 60, 1) is False
    hub.row.merged, hub.row.head_sha = True, "b" * 40  # 人が足したコミットごとマージした
    assert out.merged_by_human(70, "a" * 40, [], 60, 1) is True
    hub.row.merged, hub.row.state = False, "closed"
    with pytest.raises(Failed, match="閉じられた"):
        out.merged_by_human(70, "a" * 40, [], 60, 1)
    assert hub.sent == 0


@pytest.mark.parametrize("human", [True, False])
def test_作業ブランチの先頭を含まないマージ済みの_PR_は_済んだと扱わない(monkeypatch: pytest.MonkeyPatch, human: bool) -> None:
    hub, out = Hub(None), Outside(Path("."), "o/r", "Read")
    monkeypatch.setattr(out, "_hub", lambda: hub)
    # 前の PR がマージされた後の続き（#6291）
    hub.row.merged, hub.row.state, hub.row.head_sha, hub.contains = True, "closed", "b" * 40, False
    with pytest.raises(Failed, match="含まない"):
        if human:
            out.merged_by_human(70, "a" * 40, [], 60, 1)
        else:
            out.merge(70, "a" * 40, [], 60, 1)
    assert hub.sent == 0


@pytest.mark.parametrize("human", [True, False])
def test_作業ブランチの先頭がマージ先に入っていれば_マージ済みの_PR_は済んだと読む(monkeypatch: pytest.MonkeyPatch, human: bool) -> None:
    hub, out = Hub(None), Outside(Path("."), "o/r", "Read")
    monkeypatch.setattr(out, "_hub", lambda: hub)
    # 作業ブランチの先頭が、PR のマージコミット（PR の先頭の子）へ進んでいた（#6468）
    hub.row.merged, hub.row.state, hub.row.head_sha, hub.contains, hub.in_base = True, "closed", "b" * 40, False, True
    if human:
        assert out.merged_by_human(70, "a" * 40, [], 60, 1) is True
    else:
        assert out.merge(70, "a" * 40, [], 60, 1) is None
    assert hub.sent == 0


def test_待ちが済んだかは_マージか閉じたか_先頭への承認で決まる() -> None:
    hub = Hub("REVIEW_REQUIRED")
    review, merge = (on_github.wait_note(w, "o/r", 70, "a" * 40) for w in (on_github.REVIEW, on_github.MERGE))
    hub.approvals = ["a" * 40]
    assert not on_github.settled(hub, review)  # 1 人の承認では足りない設定
    hub.decision = "APPROVED"
    assert on_github.settled(hub, review) and not on_github.settled(hub, merge)
    hub.approvals = ["b" * 40]  # 前の先頭への承認
    assert not on_github.settled(hub, review)
    hub.row.merged = True
    assert on_github.settled(hub, merge)


def test_7022_下限の時刻があれば_それより後の承認だけを数える(monkeypatch: pytest.MonkeyPatch) -> None:
    hub, head, at = Hub("APPROVED"), "a" * 40, "2026-12-22T10:00:00+09:00"
    review = {"state": "APPROVED", "user": {"login": "boss"}, "commit_id": head, "submitted_at": "2026-12-22T00:59:59Z"}
    monkeypatch.setattr(hub, "reviews", lambda number: [review])
    note = on_github.wait_note(on_github.REVIEW, "o/r", 70, head, at)
    assert at in note["how"]
    assert on_github.head_reviewed(hub, 70, head)
    assert not on_github.head_reviewed(hub, 70, head, at) and not on_github.settled(hub, note)
    review["submitted_at"] = "2026-12-22T01:00:01Z"
    assert on_github.head_reviewed(hub, 70, head, at) and on_github.settled(hub, note)


BOT = "github-actions[bot]"


class BotHub(Hub):
    """bot と人のレビューを持つ GitHub。権限の照会は、GitHub と同じく bot に `none` を返す（#7047）。"""

    def __init__(self, decision: Optional[str], *rows: tuple[str, str, str]):
        super().__init__(decision)
        self.rows = rows

    def reviews(self, number: int) -> list[dict]:
        return [
            {"state": state, "user": {"login": login}, "commit_id": commit, "submitted_at": f"2026-12-22T01:00:0{i}Z"}
            for i, (login, state, commit) in enumerate(self.rows)
        ]

    def permission(self, login: str) -> str:
        return "none" if login.endswith("[bot]") else "write"


HEAD, OLD = "a" * 40, "b" * 40


@pytest.mark.parametrize(
    ("decision", "rows", "bots", "want"),
    [
        ("APPROVED", [(BOT, "APPROVED", HEAD)], [BOT], True),
        ("APPROVED", [(BOT, "APPROVED", HEAD)], [], False),
        ("APPROVED", [(BOT, "APPROVED", HEAD)], ["other[bot]"], False),
        ("APPROVED", [(BOT, "APPROVED", OLD)], [BOT], False),  # 承認の後に先頭が進んだ
        ("APPROVED", [(BOT, "APPROVED", HEAD), (BOT, "DISMISSED", HEAD)], [BOT], False),
        ("CHANGES_REQUESTED", [(BOT, "APPROVED", HEAD), ("boss", "CHANGES_REQUESTED", HEAD)], [BOT], False),
        ("REVIEW_REQUIRED", [(BOT, "APPROVED", HEAD)], [BOT], False),
        (None, [(BOT, "APPROVED", HEAD)], [BOT], False),  # 必須のレビューが無いので、GitHub の側で足りたと言えない
        ("APPROVED", [("boss", "APPROVED", HEAD), (BOT, "APPROVED", OLD)], [BOT], True),  # 人の承認は bot の古い承認で消えない
    ],
)
def test_7047_設定した_bot_の承認は_先頭へのもので_reviewDecision_が足りるときだけ数える(
    decision: Optional[str], rows: list[tuple[str, str, str]], bots: list[str], want: bool
) -> None:
    hub = BotHub(decision, *rows)
    note = on_github.wait_note(on_github.REVIEW, "o/r", 70, HEAD, bots=bots)
    assert (on_github.head_reviewed(hub, 70, HEAD, bots=bots), on_github.settled(hub, note)) == (want, want)


def test_7047_宛て先を変える前の_bot_の承認は数えない() -> None:
    hub = BotHub("APPROVED", (BOT, "APPROVED", HEAD))
    assert on_github.head_reviewed(hub, 70, HEAD, "2026-12-22T00:59:59Z", [BOT])
    assert not on_github.head_reviewed(hub, 70, HEAD, "2026-12-22T01:00:01Z", [BOT])


@pytest.mark.parametrize("where", ["宛て先", "作業ブランチ"])
def test_7047_設定した_bot_の承認でマージへ進み_作業ブランチで足した_bot_は効かない(
    repo: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    trusted = where == "宛て先"
    _declare(repo, "web-trunk", approval={"via": "review"} | ({"bots": [BOT]} if trusted else {}))
    outside = OnGitHub(repo)
    monkeypatch.setattr(outside, "reviewed", lambda *args: Outside.reviewed(outside, *args))
    hub = BotHub("REVIEW_REQUIRED")
    monkeypatch.setattr(outside, "_hub", lambda: hub)
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge")
    assert data["approval"]["on_github"].get("bots") == ([BOT] if trusted else None)
    tree = repo / ".worktrees/run/7"
    if not trusted:
        path = tree / ".ndf/project.json"
        project = json.loads(path.read_text())
        project["branch_strategy"]["approval"]["bots"] = [BOT]
        path.write_text(json.dumps(project))
        git(tree, "commit", "-qam", "bot を足す")
    hub.decision, hub.rows = "APPROVED", ((BOT, "APPROVED", git(tree, "rev-parse", "HEAD").strip()),)
    assert run_with_mode(repo, outside)["status"] == ("done" if trusted else "waiting")
    assert ("merge" in outside.calls) == trusted


class QueuedChecks(Hub):
    """マージを、必須のチェック `e2e` が待機と断る GitHub。`e2e` は本番ブランチへの push の分（待機）と PR の分（通った）の 2 つがあり、
    `done` で push の分が終わり、マージを受ける。`pending` は断りの結果が持つ、待機の必須のチェックの名前（空ならほかの理由の断り）。"""

    def __init__(self, pending: tuple[str, ...] = ("e2e",)):
        super().__init__(None)
        self.done, self.pending = False, pending

    def branch_rules(self, branch: str) -> list[dict]:
        return [{"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": "e2e"}]}}]

    def check_runs(self, sha: str) -> list[dict]:
        push = {"id": 1, "name": "e2e", "status": "completed" if self.done else "queued", "conclusion": "success" if self.done else ""}
        pull = {"id": 2, "name": "e2e", "status": "completed", "conclusion": "success"}
        return [
            {**push, "started_at": "2026-12-21T19:30:00Z", "completed_at": "t" if self.done else ""},
            {**pull, "started_at": "2026-12-21T19:31:00Z", "completed_at": "t"},
        ]

    def merge(self, number: int, expect_head: str, method: Optional[str]) -> MergeOutcome:
        self.sent += 1
        if self.done:
            self.row.merged = True
            return MergeOutcome(True, None, "マージした", expect_head)
        return MergeOutcome(False, "not_ci", 'Required status check "e2e" is queued.', expect_head, pending=self.pending)


def test_6822_待機の必須のチェックで断られたマージは_待って送り直し_待つ間の理由を出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import datetime, timezone

    from ndf.domains.run import check_waits, children, order, report

    hub, out, folder, shown = QueuedChecks(), Outside(Path("."), "o/r", "Read"), tmp_path / "records", []
    monkeypatch.setattr(out, "_hub", lambda: hub)

    def sleep(_: float) -> None:  # 待つ間に `ndf supervisor --status` が読む理由を写し、push の `e2e` を終わらせる
        got = check_waits.checks_waiting(folder, 70)
        shown.append(order.waiting_text(got, datetime.now(timezone.utc)) if got else None)
        hub.done = True

    monkeypatch.setattr("ndf.domains.run.on_github.time.sleep", sleep)
    with children.owned_by_issue(folder, 70):  # マージの前に読んだ時は通っていた（push の `e2e` はその後に待機になった）
        out.merge(70, "a" * 40, [], 60, 1)
    assert (hub.row.merged, hub.sent) == (True, 2)
    assert shown and shown[0] is not None and "e2e" in shown[0] and "待機か実行中" in shown[0]
    assert check_waits.checks_waiting(folder, 70) is None  # 待ち終えたら理由を消す
    assert report._slot_wait(folder, 70) is None


def test_6822_ほかの理由で断られたマージは_待たずに止まる(monkeypatch: pytest.MonkeyPatch) -> None:
    hub, out = QueuedChecks(pending=()), Outside(Path("."), "o/r", "Read")
    monkeypatch.setattr(out, "_hub", lambda: hub)
    monkeypatch.setattr("ndf.domains.run.on_github.time.sleep", lambda _: pytest.fail("待たずに止まるはず"))
    with pytest.raises(Failed, match="マージできない"):
        out.merge(70, "a" * 40, [], 60, 1)
    assert hub.sent == 1
