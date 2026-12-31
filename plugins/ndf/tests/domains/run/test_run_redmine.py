"""Issue の管理先が Redmine のリポジトリ（`issues.primary: redmine`）の `ndf run`（#6347）: チケットの本文を Redmine から読み、
PR を出してマージし、チケットを終了の状態にして、PR を書いた注記（`## 進行` に当たる記録）を残す。偽の redmine-cli で流す。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import fake_redmine
import httpx
import pytest
from ndf.adapters.github_create import Assignees
from ndf.adapters import redmine
from ndf.domains import tickets
from ndf.adapters.github import Pull
from ndf.domains.queue import start_waits
from ndf.domains.run import branches, criteria_edits, criteria_marks, requirement_gate, flow, record, report, restart, start_conditions
from ndf.domains.run import cli as run_cli
from ndf.domains.run.outside import Failed, Outside
from ndf.domains.run.spend import Spend
from ndf.domains.tickets import context_of, read
from ndf.domains.worktree import sweep

from .conftest import git
from .test_run import Fake, drive
from .test_run_split import _answer, _code

URL = "https://redmine.example.test"
REDMINE = {
    "primary": "redmine",
    "redmine": {"url": URL, "project": "sample", "statuses": {"done": 5, "rejected": 6, "reopen": 2}, "branch_prefix": "feature/"},
}
# conftest がテストの偽物の外で送らないようにした口の、本物（Issue の管理先のアダプターへ渡す）
_REAL = {name: getattr(Outside, name) for name in ("issue_closed", "append_to_issue", "mark_running")}


class RedmineFake(Fake):
    """AI・検査・PR は偽物で、チケットの読み書きだけは本物の `Outside`（管理先のアダプター）を通す。"""

    issue = Outside.issue
    close_issue = Outside.close_issue
    wait_on = Outside.wait_on
    start_settled = Outside.start_settled
    approval_required = Outside.approval_required
    note_in_issue = Outside.note_in_issue
    issue_closed = _REAL["issue_closed"]
    append_to_issue = _REAL["append_to_issue"]
    mark_running = _REAL["mark_running"]

    summaries = ("add-filter",)  # 作業ブランチの要約を作る AI の回答。呼ぶたびに次を返す

    def decide(self, prompt: str, cwd: Path, step: object, schema: str) -> tuple[dict, Spend, Optional[str]]:
        if not schema.endswith("branch.schema.json"):
            return super().decide(prompt, cwd, step, schema)
        self.named.append(prompt)
        return {"summary": self.summaries[len(self.named) - 1]}, Spend(), None

    def __init__(self, main: Path):
        super().__init__(main)
        self.named: list[str] = []
        self.pushed: list[str] = []

    def create_pr(self, branch: str, base: str, title: str, body: str, assignees: Assignees) -> int:
        self.calls.append("pr")
        self.pushed.append(branch)
        self.bodies.append(body)
        return self.next_pr


@pytest.fixture
def redmine_repo(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, fake_redmine.FakeRedmine]:
    """`issues.primary: redmine` を設定したリポジトリと、チケット 7 を持つ偽の Redmine。"""
    path = repo / ".ndf/project.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "issues": REDMINE}))
    git(repo, "commit", "-qam", "Redmine を Issue の管理先にする")
    git(repo, "push", "-q")
    fake = fake_redmine.FakeRedmine()
    fake.add(7, subject="一覧に絞り込みを足す", description="受け入れ条件: 絞り込みで件数が減る")
    monkeypatch.setattr(redmine, "available", lambda: True)
    read.reset_cache()
    env = {"HOME": str(tmp_path / "home")}
    monkeypatch.setattr(tickets, "context_of", lambda main: context_of(main, env=env, state=tmp_path / "state" / "o" / "r", runner=fake))
    return repo, fake


def test_チケットの本文で実装し_PR_をマージして_チケットを終了にし_PR_を注記に残す(
    redmine_repo: tuple[Path, fake_redmine.FakeRedmine],
) -> None:
    repo, fake = redmine_repo
    outside = RedmineFake(repo)
    data = drive(repo, outside)
    assert (data["status"], data["pr"]) == ("done", 70)
    assert outside.calls == ["ask", "check", "pr", "merge"]  # 閉じるのは偽物でなく Redmine
    assert "絞り込みで件数が減る" in outside.prompts[0]  # チケットの本文を AI へ渡す
    body = outside.bodies[0]
    assert body.startswith(f"Issue: {URL}/issues/7\n\n")
    assert "Refs #R7" in body and "Closes" not in body  # GitHub の #7 を閉じない
    ticket = fake.issues[7]
    assert ticket["status_id"] == 5  # 設定の done の状態
    assert any("https://github.com/o/r/pull/70" in j["notes"] for j in ticket["journals"])


def test_満たせなかった条件があれば_チケットを閉じず_着手の条件と待ちのマーカーを説明に書く(
    redmine_repo: tuple[Path, fake_redmine.FakeRedmine],
) -> None:
    repo, fake = redmine_repo
    outside = RedmineFake(repo)
    outside.unmet = (
        "human: 本番の画面で件数を確かめる 【開く所】 一覧の画面 【すること】 開き直す 【よい状態】 表が出る 【行える場所】 スマートフォン",
    )
    data = drive(repo, outside)
    assert data["status"] == "done" and fake.issues[7]["status_id"] == 1
    tracker = outside.tracker()
    body = tracker.body(7)
    assert "## 着手の条件" in body and "- human: 本番の画面で件数を確かめる" in body
    assert body.startswith("受け入れ条件: 絞り込みで件数が減る")  # 人の文は書き換えない
    assert not tracker.start_settled(7)  # 待ちのマーカーが付いている
    tracker.unlabel_waiting(7)
    assert tracker.start_settled(7)


def test_分けた残りのチケットは_先のチケットを待つ条件を持ち_先が閉じると揃う(
    redmine_repo: tuple[Path, fake_redmine.FakeRedmine],
) -> None:
    """#7086: 管理先の参照の形（`#R<番号>`）で書くと、着手の条件が読めずに人の作業待ちになる。"""
    repo, _fake = redmine_repo
    outside = RedmineFake(repo)
    outside.split_answer = _answer(_code(26), rest=2)
    data = drive(repo, outside)
    first, second = (int(url.rsplit("/", 1)[1]) for url in data["split"]["parts"])
    tracker = outside.tracker()

    def unmet() -> dict[int, list[tuple[str, int]]]:
        waits = start_waits.refreshed_waits(tracker.waiting_rows(), [])
        refs = [(None, number) for number in (7, first)]
        start_waits.mark_reads(waits, *tracker.condition_states(refs, []), "2026-12-23T00:00:00+00:00")
        return {w["issue"]: [(c["kind"], c.get("number")) for c in start_waits.unmet_of(w)] for w in waits}

    assert data["status"] == "done" and tracker.is_closed(7)
    assert unmet() == {first: [], second: [("after", first)]}  # 7 は閉じ、1 つ目の残りはまだ開いている
    tracker.close(first, "済んだ")
    assert unmet() == {second: []}


@pytest.mark.parametrize("since", ["2026-12-24T15:00:00+00:00", "2026-12-25T00:00:00+09:00", "2026-12-24T15:00:00Z"])
def test_時差の付いた日時の後に変わったチケットを_同じ時刻の_UTC_で読む(
    redmine_repo: tuple[Path, fake_redmine.FakeRedmine], since: str
) -> None:
    """#7154: Redmine は `updated_on` の時差の付いた日時を拒む。境い目の前後のチケットで、時刻がずれないことも見る。"""
    repo, fake = redmine_repo
    path = repo / ".ndf/project.json"
    config = json.loads(path.read_text())
    config["issues"]["redmine"]["filter"] = {"trackers": {"include": [{"id": 1}]}}
    path.write_text(json.dumps(config))
    fake.add(8, subject="前", tracker_id=1, updated_on="2026-12-24T14:59:59Z")
    fake.add(9, subject="後", tracker_id=1, updated_on="2026-12-24T15:00:00Z")
    fake.add(10, subject="前に外れた", tracker_id=2, updated_on="2026-12-24T14:59:59Z")
    fake.add(11, subject="後で外れた", tracker_id=2, updated_on="2026-12-24T15:00:00Z")
    tracker = RedmineFake(repo).tracker()
    assert [row["number"] for row in tracker.changed_rows(since)] == [9]
    assert tracker.left_target([8, 9, 10, 11], since) == {11}
    assert tracker.file("後", "本文", since) == f"{URL}/issues/9"  # 後に変わった同じ題は作り直さない
    assert tracker.file("前", "本文", since) != f"{URL}/issues/8"


def test_一覧を拒まれて止まった分割は_流し直すと残した分け方の続きから進み_重ねて起票しない(
    redmine_repo: tuple[Path, fake_redmine.FakeRedmine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """#7154: 1 件目を起票した後に止まり、時差の付いた日時が記録に残っている実行を続ける。"""
    repo, fake = redmine_repo
    outside = RedmineFake(repo)
    outside.split_answer = _answer(_code(26), rest=2)
    listing, calls = fake._list, []

    def refuse_second(query: dict[str, list[str]]) -> httpx.Response:
        if "updated_on" in query:
            calls.append(query)
            if len(calls) == 2:
                return httpx.Response(422, json={"errors": ["更新日 は不正な値です"]})
        return listing(query)

    monkeypatch.setattr(fake, "_list", refuse_second)
    stopped = drive(repo, outside)
    assert (stopped["status"], stopped["step"]) == ("stopped", "split")
    assert stopped["split"]["since"].endswith("+00:00")
    asked = len(outside.sized)
    for number in fake.issues.keys() - {7}:
        fake.issues[number]["updated_on"] = "2999-01-01T00:00:00Z"  # 偽物の既定の更新日は、起票した時刻より前
    data = drive(repo, outside)
    assert (data["status"], len(outside.sized)) == ("done", asked)
    assert sorted(i["subject"] for n, i in fake.issues.items() if n != 7) == ["残り 1", "残り 2"]


def test_元のチケットを待つチケットに_残りの最後を待つ条件を足し_残りを同じ親の子にする(
    redmine_repo: tuple[Path, fake_redmine.FakeRedmine],
) -> None:
    """#7095: 元のチケットは最初の範囲だけで閉じるので、待つ相手を残りの最後まで延ばす。"""
    repo, fake = redmine_repo
    fake.add(3, subject="親", description="親")
    fake.add(8, subject="待つチケット", description="先のチケットの後に作る")
    fake.issues[7]["parent"] = 3
    outside = RedmineFake(repo)
    outside.tracker().wait_on(8, ["after: #7"])
    outside.split_answer = _answer(_code(26), rest=2)
    data = drive(repo, outside)
    first, last = (int(url.rsplit("/", 1)[1]) for url in data["split"]["parts"])
    waiting = {r["number"]: [c["text"] for c in start_conditions.read_conditions(r["body"])] for r in outside.tracker().waiting_rows()}
    assert waiting == {8: ["after: #7", f"after: #{last}"], first: ["after: #7"], last: [f"after: #{first}"]}
    assert [fake.issues[n]["parent"] for n in (first, last)] == [3, 3]


def test_承認の前にマージしないマーカーは_説明のマーカーか本文の求めで読む(redmine_repo: tuple[Path, fake_redmine.FakeRedmine]) -> None:
    repo, _fake = redmine_repo
    tracker = RedmineFake(repo).tracker()
    assert not tracker.approval_required(7)
    tracker.require_approval(7)
    assert tracker.approval_required(7)


def test_受け入れ条件の行は_人の文を書き換えずに_NDF_のまとまりへ足し_条件として読める(
    redmine_repo: tuple[Path, fake_redmine.FakeRedmine],
) -> None:
    repo, _fake = redmine_repo
    tracker = RedmineFake(repo).tracker()
    before = tracker.body(7)
    tracker.add_criterion(7, requirement_gate.criterion())
    assert tracker.body(7).startswith(before.rstrip()) and criteria_marks.has_requirement(tracker.body(7))


def test_受け入れ条件の直しと質問は_人の文を書き換えずに_NDF_のまとまりへ残す(
    redmine_repo: tuple[Path, fake_redmine.FakeRedmine],
) -> None:
    repo, _fake = redmine_repo
    tracker = RedmineFake(repo).tracker()
    before = tracker.body(7)
    tracker.revise_criteria(7, [criteria_edits.Edit("速い", "1 秒で開く", "可否が決まらない")], ["decide: 上限を決める"])
    body = tracker.body(7)
    assert body.startswith(before.rstrip()) and "- 直した: 「速い」→「1 秒で開く」（理由: 可否が決まらない）" in body
    assert "- decide: 上限を決める" in body and not tracker.start_settled(7)  # 条件待ちのマーカーが付く


def _remote_heads(repo: Path) -> set[str]:
    return set(git(repo.parent / "origin.git", "for-each-ref", "--format=%(refname:short)", "refs/heads").split())


def _stop_at_merge(repo: Path) -> RedmineFake:
    outside = RedmineFake(repo)
    outside.merge_errors = [Failed("CI が終わらない")]
    assert drive(repo, outside)["step"] == "merge"
    return outside


def test_作業ブランチは接頭辞と番号と要約の名前になり_マージの後に手元とリモートから消える(
    redmine_repo: tuple[Path, fake_redmine.FakeRedmine],
) -> None:
    repo, fake = redmine_repo
    outside = RedmineFake(repo)
    data = drive(repo, outside)
    assert (data["status"], data["branch"], outside.pushed) == ("done", "feature/7-add-filter", ["feature/7-add-filter"])
    assert "一覧に絞り込みを足す" in outside.named[0]
    assert Path(data["worktree"]) == repo / ".worktrees/feature/7-add-filter" and not Path(data["worktree"]).exists()
    assert _remote_heads(repo) == {"main"} and not git(repo, "branch", "--list", "feature/*")
    assert outside.tracker().body(7).startswith("受け入れ条件: 絞り込みで件数が減る")  # 人の文は書き換えない


def test_中断した実行は_題が変わり記録を失っても_別のマシンでも_同じ名前のブランチから続ける(
    redmine_repo: tuple[Path, fake_redmine.FakeRedmine],
) -> None:
    repo, fake = redmine_repo
    _stop_at_merge(repo)
    head = git(repo.parent / "origin.git", "rev-parse", "feature/7-add-filter").strip()
    fake.issues[7]["subject"] = "別の題"
    read.reset_cache()
    git(repo.parent, "clone", "-q", str(repo.parent / "origin.git"), str(repo.parent / "b"))
    again = RedmineFake(repo.parent / "b")
    data = drive(repo.parent / "b", again)
    assert (data["status"], data["branch"], data["prior"], again.named) == ("done", "feature/7-add-filter", head, [])


def test_始めからやり直しても同じ名前を使う(redmine_repo: tuple[Path, fake_redmine.FakeRedmine]) -> None:
    repo, _fake = redmine_repo
    _stop_at_merge(repo)
    outside = RedmineFake(repo)
    outside.close_pull = lambda pr: None  # type: ignore[method-assign]
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    assert restart.start_over(job)["branch"] == "feature/7-add-filter"
    assert _remote_heads(repo) == {"main"}
    data = drive(repo, outside)
    assert (data["status"], data["branch"], outside.named) == ("done", "feature/7-add-filter", [])


def test_前のバージョンの_run_の名前がリモートに残っていれば_その名前のまま続ける(
    redmine_repo: tuple[Path, fake_redmine.FakeRedmine],
) -> None:
    repo, _fake = redmine_repo
    git(repo, "checkout", "-qb", "run/7")
    (repo / "b.txt").write_text("前の作業\n")
    git(repo, "add", "b.txt")
    git(repo, "commit", "-qm", "前の作業")
    git(repo, "push", "-q", "origin", "run/7")
    head = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "checkout", "-q", "main")
    git(repo, "branch", "-qD", "run/7")
    outside = RedmineFake(repo)
    data = drive(repo, outside)
    assert (data["status"], data["branch"], data["prior"], outside.named) == ("done", "run/7", head, [])


def test_マージ済みの_PR_は_残した名前でも前のバージョンの名前でも見つかる(
    redmine_repo: tuple[Path, fake_redmine.FakeRedmine],
) -> None:
    repo, _fake = redmine_repo
    outside = RedmineFake(repo)
    pulls: dict[str, Pull] = {}
    outside.merged_pull = pulls.get  # type: ignore[method-assign, assignment]

    def merged(number: int, ref: str) -> None:
        pulls[ref] = Pull(number, "closed", True, "h", ref, "main", "", "", "u", "MEMBER")

    def found() -> Optional[int]:
        pull = branches.merged_pull(outside, repo, 7)
        return pull.number if pull else None

    assert found() is None
    merged(60, "run/7")
    assert found() == 60
    drive(repo, outside)  # 名前をチケットに残す
    assert found() == 60
    merged(70, "feature/7-add-filter")
    assert found() == 70


def test_チケットの本文の名前は_この番号の形だけを受ける(redmine_repo: tuple[Path, fake_redmine.FakeRedmine]) -> None:
    repo, _fake = redmine_repo
    outside = RedmineFake(repo)
    outside.note_in_issue(7, branches.HEADING, "`feature/8-other`")
    assert drive(repo, outside)["branch"] == "feature/7-add-filter"


class SweepHub:
    """`merged` のブランチだけにマージ済みの PR がある GitHub。GitHub の Issue は読ませない。"""

    def __init__(self, *merged: str) -> None:
        self.merged = merged

    def pulls_by_head(self, names: Any) -> dict[str, list[Pull]]:
        return {b: [Pull(1, "closed", True, "", b, "main", "", "", "u", "MEMBER")] if b in self.merged else [] for b in names}


def test_片付けは_実行中のものを残し_マージ済みと閉じたチケットのものを消す(
    redmine_repo: tuple[Path, fake_redmine.FakeRedmine],
) -> None:
    repo, _fake = redmine_repo
    for name in ("feature/7-a", "feature/8-b", "feature/9-c", "feature/x"):
        git(repo, "branch", name)
    hub = SweepHub("feature/7-a", "feature/8-b")

    def left() -> set[str]:
        return set(git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads").split()) - {"main"}

    sweep.sweep(repo, hub, lambda b: b == "feature/7-a")  # type: ignore[arg-type]
    assert left() == {"feature/7-a", "feature/8-b", "feature/9-c", "feature/x"}  # 管理先を渡さなければ、GitHub の番号で代えない
    asked: list[int] = []
    sweep.sweep(repo, hub, lambda b: False, closed=lambda ns: set(asked.extend(ns) or asked))  # type: ignore[arg-type, func-returns-value]
    assert asked == [7, 8, 9] and left() == {"feature/x"}


def test_ndf_run_の始めの片付けは_閉じたチケットのものだけを消し_無いチケットのものは残す(
    redmine_repo: tuple[Path, fake_redmine.FakeRedmine], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, fake = redmine_repo  # チケット 7 は開いている
    fake.add(8, status=5)
    names = ("feature/7-a", "feature/8-b", "feature/9-c")
    for name in names:
        git(repo, "branch", name)
    monkeypatch.setattr(run_cli.github, "GitHub", lambda *_: SweepHub(*names))
    monkeypatch.setattr(run_cli.github, "client", lambda: None)
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")

    assert run_cli._sweep(repo) == []

    assert git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads/feature").split() == ["feature/7-a", "feature/9-c"]


def test_実行中のチケットのブランチは使っているとみなす(redmine_repo: tuple[Path, fake_redmine.FakeRedmine]) -> None:
    repo, _fake = redmine_repo
    seen: list[bool] = []

    class Asks(RedmineFake):
        def ask(self, *args: Any, **kwargs: Any) -> Any:
            folder = repo / ".ndf/run"
            seen.extend(report.branch_in_use(folder, b, repo) for b in ("feature/7-add-filter", "feature/8-x"))
            return super().ask(*args, **kwargs)

    job = flow.Job.open(7, repo / ".ndf/run", repo, Asks(repo))
    job.data["mode_reason"] = "テスト"
    (repo / ".ndf/run").mkdir(exist_ok=True)
    from ndf.domains.run import steps

    flow.run(job, lambda job, step: "prototype", steps.ACTIONS)
    assert job.data["status"] == "done" and seen == [True, False]


def test_作業の番号の名前は_チケットを_R_つきで_即時修正の_PR_と_GitHub_の_Issue_を番号だけで書く(
    redmine_repo: tuple[Path, fake_redmine.FakeRedmine],
) -> None:
    repo, _fake = redmine_repo
    folder = repo / ".ndf/run"
    ticket, fix = (flow.Job.open(n, folder, repo, RedmineFake(repo)) for n in (7, 70))
    fix.data[record.QUICK_FIX] = {}
    assert (ticket.name, ticket.ticket()) == ("#R7", ("#R7", f"{URL}/issues/7"))
    assert (fix.name, fix.ticket()) == ("#70", None)
    assert record.shown_number(folder, 7) == "#R7"
    (repo / ".ndf/project.json").write_text("{}")  # 管理先を決めていないリポジトリは GitHub と同じ
    assert (ticket.name, ticket.ticket(), record.shown_number(folder, 7)) == ("#7", None, "#7")
