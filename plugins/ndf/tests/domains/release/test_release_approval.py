"""承認の証跡（判定・回答の書き込みと読み戻し）と、証跡の後のマージ。"""

from __future__ import annotations

import argparse
import json
import subprocess
from collections.abc import Callable

import pytest

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ndf.adapters import ci
from ndf.adapters.github import MERGE_QUEUE_PENDING, Authored, GitHubError, MergeOutcome, Pull
from ndf.core.branch_strategy import Strategy
from ndf.core import merge_approval, release_approval
from ndf.domains.release import approval_decide, land, land_checks, notes_decide, trail
from ndf.domains.release import cli as release_cli

from ._fakes import HEAD, OTHER, FakeHub, pull, section, strategy

import merge_hub


MAT = trail.material_digest("資料")


def _trail(answer: str, sha: str, author: str = "octocat") -> Authored:
    return Authored(author, "OWNER", approval_decide.render_trail(answer, sha, trail.USER_BY, MAT))


def _asked(answer: str, sha: str, author: str = "octocat") -> list[Authored]:
    """利用者が提示された資料（`MAT`）へ回答した証跡（提示と回答の 2 件。#4446）。"""
    return [Authored(author, "OWNER", approval_decide.render_request("資料", sha, MAT)), _trail(answer, sha, author)]


def test_judge_counts_user_answers_to_the_latest_material_and_mvv_answers_by_head() -> None:
    # #4446: 利用者の回答は今の HEAD への最新の提示と同じ資料への、その提示より後の回答だけを数える。MVV 判定の回答は head だけで
    # 数え、その後に提示があれば、その提示への利用者の回答で判定する。信用しない書き手の証跡と提示は数えない
    other = trail.material_digest("別の資料")
    shown = ("octocat", approval_decide.render_request("資料", HEAD, MAT), True)
    mvv = ("octocat", approval_decide.render_trail("approved", HEAD, trail.MVV_BY), True)

    def user(answer: str, material: str | None = MAT, author: str = "octocat", trusted: bool = True) -> tuple[str, str, bool]:
        return (author, approval_decide.render_trail(answer, HEAD, trail.USER_BY, material), trusted)

    def judged(comments: list[tuple[str, str, bool]]) -> approval_decide.Judgment:
        return approval_decide.judge(approval_decide.trails(comments), approval_decide.presentations(comments), approval_decide.Now(HEAD))

    got = judged([shown, user("approved"), user("rejected"), user("approved", author="mallory", trusted=False)])
    assert got.state == approval_decide.REJECTED and got.trail is not None and got.trail.order == 2
    assert judged([shown, user("approved")]).approved
    # 前の資料への回答と、資料のハッシュの無いこの変更の前の形式の回答では承認にしない
    assert judged([shown, user("approved", other)]).state == approval_decide.STALE
    assert judged([shown, user("approved", None)]).state == approval_decide.STALE
    # 資料を差し替えて提示し直すと、前の資料への回答では進まない
    assert (
        judged([shown, user("approved"), ("octocat", approval_decide.render_request("別", HEAD, other), True)]).state
        == approval_decide.STALE
    )
    assert (
        judged([mvv]).approved and judged([mvv, shown]).state == approval_decide.STALE and judged([mvv, shown, user("approved")]).approved
    )
    # 旧いバージョンの提示と回答は資料の SHA-256 の行を持たない。SHA-256 を持つ提示が足されるまで数える
    old_shown = ("octocat", f"{approval_decide.REQUEST_MARK}\n{approval_decide.HEAD_LINE} `{HEAD}`\n", True)
    assert judged([old_shown, user("approved", None)]).approved
    assert judged([old_shown, user("approved", None), shown]).state == approval_decide.STALE
    # SHA-256 を持つ提示が一度でもあれば、後から行の無い提示が最新になっても旧い回答は数えない
    assert judged([old_shown, user("approved", None), shown, old_shown]).state == approval_decide.STALE


def test_judge_reports_stale_and_missing() -> None:
    found = approval_decide.trails([("octocat", approval_decide.render_trail("approved", OTHER, trail.MVV_BY), True)])
    stale = approval_decide.judge(found, [], approval_decide.Now(HEAD))
    assert stale.state == approval_decide.STALE and not stale.approved
    assert approval_decide.judge([], [], approval_decide.Now(HEAD)).state == approval_decide.MISSING
    with pytest.raises(ValueError):
        approval_decide.render_trail("maybe", HEAD, "x")


TRUNK = strategy("web-trunk")


def _material(head: str = HEAD) -> str:
    """対象のコミット・マージ先・設定のバージョン（`merge_hub` の既定の c1）の 3 行を持つ承認資料（#4795）。"""
    return "\n".join(release_approval.material_lines(head, "main", "c1")) + "\n"


def _answer_routes(hub: Any, material: str) -> trail.Shown:
    shown = trail.present(hub, 7, material, TRUNK)
    return trail.Shown(shown.head, trail.material_digest(material), shown.presentation, shown.after)


def test_known_bug_answer_after_reapproval_reaches_the_record() -> None:
    """リリース 8 の事例: HEAD が動いた後の承認し直しの回答が、今の HEAD への承認として判定に届く。"""
    hub = merge_hub.ReleaseHub(comments_of={7: _asked("approved", OTHER)})
    assert trail.read(hub, 7).judgment.state == approval_decide.STALE
    got = trail.answer(hub, 7, "approved", trail.USER_BY, _answer_routes(hub, _material()), TRUNK)
    assert got.approved and trail.read(hub, 7).judgment.approved


def test_answer_is_refused_when_it_does_not_reach_the_record() -> None:
    """書いた回答が読み直しで見えなければ、回答したつもりで進めずに止める。"""
    hub = FakeHub(pulls={7: pull(head=HEAD)}, drop_comments=True)
    with pytest.raises(trail.TrailError, match="届いていない"):
        trail.answer(hub, 7, "approved", trail.MVV_BY, trail.Shown(HEAD), TRUNK)


def test_the_same_answer_given_twice_posts_one_trail() -> None:
    """同じ回答の打ち直し（`ndf lanes answer` の再試行と MVV 判定の打ち直し）は証跡を重ねない。"""
    hub = merge_hub.ReleaseHub()
    shown = _answer_routes(hub, _material())
    first, again = (trail.answer(hub, 7, "approved", trail.USER_BY, shown, TRUNK) for _ in range(2))
    assert first.origin == again.origin

    mvv = merge_hub.ReleaseHub()
    first, again = (trail.answer(mvv, 7, "approved", trail.MVV_BY, trail.Shown(HEAD), TRUNK) for _ in range(2))
    assert first.origin == again.origin and len(mvv.comments(7)) == 1


def test_answer_is_refused_when_head_moved_or_the_material_is_not_the_latest_presented() -> None:
    hub = merge_hub.ReleaseHub()
    with pytest.raises(trail.TrailError, match="動いた"):
        trail.answer(hub, 7, "approved", trail.MVV_BY, trail.Shown(OTHER), TRUNK)
    # #4446: MVV 判定の回答は資料のハッシュを受けず、利用者の回答は最新の提示の資料のハッシュが要る
    with pytest.raises(trail.TrailError, match="受けない"):
        trail.answer(hub, 7, "approved", trail.MVV_BY, trail.Shown(HEAD, MAT), TRUNK)
    for given in (None, trail.material_digest("前の資料")):
        with pytest.raises(trail.TrailError, match="最新の"):
            trail.answer(hub, 7, "approved", trail.USER_BY, trail.Shown(HEAD, given, 1, 0), TRUNK)
    assert hub.comments(7) == []


def test_present_refuses_material_for_another_commit() -> None:
    """資料が対象にしたコミットが今の HEAD でなければ提示しない。HEAD と同じなら提示して HEAD を返す。"""
    for material in (_material(OTHER), "# 資料\n"):
        hub = merge_hub.ReleaseHub()
        with pytest.raises(trail.TrailError):
            trail.present(hub, 7, material, TRUNK)
        assert hub.comments_of == {}
    hub = merge_hub.ReleaseHub()
    material = _material()
    shown = trail.present(hub, 7, material, TRUNK)
    assert shown.head == HEAD and shown.asked
    assert approval_decide.REQUEST_MARK in hub.comments_of[7][0].body
    # #4446: 同じ資料に回答があれば提示し直さず、資料が違えば回答があっても提示し直し、前の資料への回答では進まない
    trail.answer(hub, 7, "approved", trail.USER_BY, trail.Shown(HEAD, trail.material_digest(material), shown.presentation, 0), TRUNK)
    assert not trail.present(hub, 7, material, TRUNK).asked
    assert trail.present(hub, 7, material + "足した判断の材料\n", TRUNK).asked and not trail.read(hub, 7).judgment.approved


@pytest.mark.parametrize("tail", ["", "（版上げの PR の HEAD）", " 組み立ての後に 1 件足した"])
def test_material_head_reads_the_sha_before_a_note(tail: str) -> None:
    """「提示したコミット:」の行の SHA の後ろに注記があっても SHA を読む。SHA の形でなければ読まない。"""
    assert approval_decide.material_head(f"{approval_decide.HEAD_LINE} `{HEAD}`{tail}\n") == HEAD
    assert approval_decide.material_head(f"{approval_decide.HEAD_LINE} `{HEAD}0`{tail}\n") is None


def test_check_posts_status_on_head() -> None:
    hub = FakeHub(pulls={7: pull(head=HEAD)}, comments_of={7: _asked("approved", HEAD)})
    trail.check(hub, 7)
    method, path, payload = hub.requests[-1]
    assert (method, path) == ("POST", f"/repos/o/r/statuses/{HEAD}")
    assert payload["state"] == "success" and payload["context"] == approval_decide.STATUS_CONTEXT


def _reading(failed: bool) -> ci.Reading:
    bad = [ci.Check("pytest", "done", "failure", 1)] if failed else []
    return ci.Reading(bad, [], [], [], [], [], True)


def _wait(failed: bool, calls: list[int]) -> Callable[[Callable[[], ci.Reading], float], ci.WatchResult]:
    def wait(reader: Callable[[], ci.Reading], budget: float) -> ci.WatchResult:
        calls.append(1)
        return ci.WatchResult(_reading(failed), 1, 0.0, 0.0)

    return wait


def _lander(hub: FakeHub, failed: bool, calls: list[int]) -> land.Lander:
    hub.responses[("GET", "/repos/o/r/rules/branches/main")] = [
        {
            "type": "required_status_checks",
            "parameters": {"required_status_checks": [{"context": "pytest"}, {"context": approval_decide.STATUS_CONTEXT}]},
        }
    ]
    hub.responses[("GET", "/repos/o/r/rules/branches/develop")] = []
    return land.Lander(hub, strategy(), 60.0, wait=_wait(failed, calls))


def test_production_merge_needs_approval() -> None:
    hub = FakeHub(pulls={7: pull()})
    done = _lander(hub, False, []).land(7)
    assert not done.merged and done.kind == "refused" and hub.merged == []


def test_issue_1983_failed_ci_stops_without_retry() -> None:
    """#1983: 必須のチェックが落ちたら、打ち直さずに 1 回で止めて人へ戻す（マージしない）。"""
    calls: list[int] = []
    hub = FakeHub(pulls={7: pull()}, comments_of={7: _asked("approved", HEAD)})
    done = _lander(hub, True, calls).land(7)
    assert not done.merged and done.kind == "test_failed" and calls == [1] and hub.merged == []


def test_production_merge_rechecks_approval_after_waiting() -> None:
    """必須のチェックを待つ間に変更要求が足されたら、マージしない（待ちの後に証跡を読み直す）。"""
    hub = FakeHub(pulls={7: pull()}, comments_of={7: _asked("approved", HEAD)})

    def wait(reader: Callable[[], ci.Reading], budget: float) -> ci.WatchResult:
        hub.comments_of[7].extend(_asked("rejected", HEAD))
        return ci.WatchResult(_reading(False), 1, 0.0, 0.0)

    lander = _lander(hub, False, [])
    done = land.Lander(hub, lander.strategy, lander.budget, wait=wait).land(7)
    assert not done.merged and done.kind == "refused" and hub.merged == []


def test_production_merge_then_sync_back_to_base() -> None:
    hub = FakeHub(pulls={7: pull(), 8: pull(number=8, base="develop")}, comments_of={7: _asked("approved", HEAD)})
    hub.responses[("POST", "/repos/o/r/pulls")] = {"number": 8}
    done = _lander(hub, False, []).land(7)
    assert done.merged and done.sync_pr == 8 and hub.merged == [7, 8]
    # 本番の PR は設定の merge.commit（web-develop は merge）、戻す PR は祖先の関係を保つ merge commit で入れる
    assert hub.merge_methods == ["merge", land.SYNC_METHOD] == ["merge", "merge"]
    # 本番へのマージは merge commit を必須とし、キューの方式が違えば入れない
    assert hub.merge_required == [True, True]
    assert land.Lander(hub, strategy(), 1.0).required("main").names == ["pytest"]


def test_required_includes_classic_branch_protection() -> None:
    """ruleset に加えて従来の保護（branch protection）の必須のチェックも待つ。"""
    hub = FakeHub()
    hub.responses[("GET", "/repos/o/r/branches/main")] = {
        "protection": {"required_status_checks": {"contexts": ["lint"], "checks": [{"context": "build"}]}}
    }
    assert land.Lander(hub, strategy(), 1.0).required("main").names == ["build", "lint"]


def test_commit_status_counts_as_required_check() -> None:
    """必須のチェックが外部の CI の commit status でも、通っていれば missing にしない。"""
    readers: list[Callable[[], ci.Reading]] = []

    def wait(reader: Callable[[], ci.Reading], budget: float) -> ci.WatchResult:
        readers.append(reader)
        return ci.WatchResult(reader(), 1, 0.0, 0.0)

    hub = FakeHub(pulls={8: pull(number=8, base="develop")})
    hub.responses[("GET", "/repos/o/r/branches/develop")] = {"protection": {"required_status_checks": {"contexts": ["ext-ci"]}}}
    hub.responses[("GET", f"/repos/o/r/commits/{HEAD}/status")] = {
        "statuses": [{"context": "ext-ci", "state": "success", "updated_at": "t1", "created_at": "t0", "id": 3}]
    }
    done = land.Lander(hub, strategy(), 1.0, wait=wait).land(8)
    reading = readers[0]()
    assert reading.missing == [] and reading.running == [] and done.merged and hub.merged == [8]


def _run(name: str, app: int, run_id: int = 1) -> dict:
    return {
        "name": name,
        "status": "completed",
        "conclusion": "success",
        "completed_at": "t1",
        "started_at": "t0",
        "id": run_id,
        "app": {"id": app},
    }


def test_required_check_with_a_named_app_counts_only_that_app() -> None:
    """#3506: 規則が発行元（ruleset の integration_id・従来の保護の app_id）を指定していれば、同じ名前でも別のアプリの
    check run と commit status を数えない（迂回で GitHub が拒むマージを通さない）。app_id の -1 は発行元を問わない。"""
    hub = FakeHub()
    hub.responses[("GET", "/repos/o/r/rules/branches/main")] = [
        {"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": "pytest", "integration_id": 15368}]}}
    ]
    hub.responses[("GET", "/repos/o/r/branches/main")] = {
        "protection": {"required_status_checks": {"checks": [{"context": "build", "app_id": 7}, {"context": "lint", "app_id": -1}]}}
    }
    lander = land.Lander(hub, strategy(), 1.0)
    assert lander.required("main") == land_checks.Required(
        ["build", "lint", "pytest"], {"pytest": frozenset({15368}), "build": frozenset({7})}
    )
    runs = [_run("pytest", 999, 1), _run("build", 7, 2), _run("lint", 42, 3)]
    hub.status_list = [_status("pytest", "someone", 4)]
    readers: list[Callable[[], ci.Reading]] = []

    def wait(reader: Callable[[], ci.Reading], budget: float) -> ci.WatchResult:
        readers.append(reader)
        return ci.WatchResult(reader(), 1, 0.0, 0.0)

    hub.runs = runs
    hub.pulls = {7: pull()}
    hub.comments_of = {7: _asked("approved", HEAD)}
    done = land.Lander(hub, strategy(), 1.0, wait=wait).land(7)
    assert readers[0]().missing == ["pytest"] and not done.merged and hub.merged == []
    hub.runs = [*runs, _run("pytest", 15368, 5)]
    assert readers[0]().missing == []


def _status(context: str, creator: str, status_id: int, state: str = "success") -> dict:
    return {"context": context, "state": state, "updated_at": "t1", "created_at": "t0", "id": status_id, "creator": {"login": creator}}


def _named_app_lander(hub: FakeHub) -> tuple[land.Lander, list[Callable[[], ci.Reading]]]:
    hub.responses[("GET", "/repos/o/r/rules/branches/main")] = [
        {"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": "pytest", "integration_id": 15368}]}}
    ]
    hub.pulls = {7: pull()}
    hub.comments_of = {7: _asked("approved", HEAD)}
    readers: list[Callable[[], ci.Reading]] = []

    def wait(reader: Callable[[], ci.Reading], budget: float) -> ci.WatchResult:
        readers.append(reader)
        return ci.WatchResult(reader(), 1, 0.0, 0.0)

    return land.Lander(hub, strategy(), 1.0, wait=wait), readers


def test_required_check_with_a_named_app_counts_that_apps_commit_status() -> None:
    """#3506: 発行元を指定された必須のチェックは、そのアプリの bot が付けた commit status でも満たす。別の書き手の status は数えない。"""
    hub = FakeHub(bot_apps={"github-actions[bot]": 15368, "other-app[bot]": 99})
    hub.status_list = [_status("pytest", "other-app[bot]", 1)]
    lander, readers = _named_app_lander(hub)
    assert not lander.land(7).merged and readers[0]().missing == ["pytest"]
    hub.status_list = [_status("pytest", "other-app[bot]", 1), _status("pytest", "github-actions[bot]", 2)]
    assert readers[0]().missing == [] and hub.merged == []


@pytest.mark.parametrize("name", ["other / pytest", "pytest (1/2)", "ci / pytest (0/2)"])
def test_named_app_check_is_matched_by_the_same_name_rule_as_the_wait(name: str) -> None:
    """#3506: 別の発行元の実行は、前置きや分割ジョブの末尾が付いていても、必須のチェックとして数えない（待ちと同じ検証で絞る）。"""
    hub = FakeHub(runs=[_run(name, 999, 1)])
    hub.status_list = [_status(name, "someone", 2)]
    lander, readers = _named_app_lander(hub)
    assert not lander.land(7).merged and readers[0]().missing == ["pytest"] and hub.merged == []
    hub.runs = [_run(name, 999, 1), _run(f"ci / {name.rpartition(' / ')[2]}", 15368, 3)]
    assert readers[0]().missing == []


def test_sync_pr_uses_production_branch_as_head() -> None:
    """戻す PR は本番ブランチを head にして作る（リリースのブランチはマージの後に消えることがある）。"""
    hub = FakeHub(pulls={7: pull(), 8: pull(number=8, base="develop")}, comments_of={7: _asked("approved", HEAD)})
    hub.responses[("POST", "/repos/o/r/pulls")] = {"number": 8}
    _lander(hub, False, []).land(7)
    made = [payload for method, path, payload in hub.requests if (method, path) == ("POST", "/repos/o/r/pulls")]
    assert [(m["head"], m["base"]) for m in made] == [("main", "develop")]


def test_merged_release_resumes_sync_with_open_pr() -> None:
    """本番 PR がマージ済みでも、開いている戻す PR を使い直してマージを再開する。"""
    hub = FakeHub(pulls={7: pull(merged=True), 9: pull(number=9, base="develop")})
    hub.responses[("GET", "/repos/o/r/pulls")] = [{"number": 9}]
    done = _lander(hub, False, []).land(7)
    assert done.merged and done.sync_pr == 9 and hub.merged == [9]
    assert not any((m, p) == ("POST", "/repos/o/r/pulls") for m, p, _ in hub.requests)


def test_sync_without_diff_is_done_but_other_422_raises() -> None:
    """差分が無い 422 だけを「戻す差分なし」とし、ほかの 422 は隠さずに停止で返す（本番のマージの SHA は残す。r6-5）。"""
    hub = FakeHub(pulls={7: pull(merged=True)._replace(merge_sha="m1")})
    hub.responses[("POST", "/repos/o/r/pulls")] = GitHubError("No commits between develop and main", 422)
    done = _lander(hub, False, []).land(7)
    assert done.merged and done.sync_pr is None and hub.merged == []
    hub.responses[("POST", "/repos/o/r/pulls")] = GitHubError("Validation Failed: head invalid", 422)
    done = _lander(hub, False, []).land(7)
    assert (done.merged, done.kind, done.production_sha) == (False, "github", "m1") and "head invalid" in done.detail


def test_sync_reuses_the_pr_a_parallel_run_made_between_read_and_create() -> None:
    """#4795: 別の PR の merge の実行が、読んでから作るまでの間に戻す PR を作ると、作る要求の 422 の後に読み直して使う。"""
    hub = FakeHub(pulls={7: pull(merged=True), 9: pull(number=9, base="develop")})
    listed = iter([[], [{"number": 9}]])
    rest = hub.rest

    def racing(method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        if (method, path) == ("GET", "/repos/o/r/pulls"):
            hub.requests.append((method, path, payload))
            return next(listed)
        return rest(method, path, payload, params)

    hub.rest = racing  # type: ignore[method-assign]
    hub.responses[("POST", "/repos/o/r/pulls")] = GitHubError("Validation Failed: A pull request already exists", 422)
    done = _lander(hub, False, []).land(7)
    assert done.merged and done.sync_pr == 9 and hub.merged == [9]


def test_sync_counts_the_pr_a_parallel_run_merged_first_as_done() -> None:
    """#4795: 並んだ実行が同じ戻す PR を先にマージし、こちらのマージの要求が断られても、PR が入っていれば成功と扱う。"""
    hub = FakeHub(pulls={7: pull(merged=True), 9: pull(number=9, base="develop")})
    hub.responses[("GET", "/repos/o/r/pulls")] = [{"number": 9}]

    def lost(number: int, **_: Any) -> MergeOutcome:
        hub.pulls[number] = pull(number=number, base="develop", merged=True)
        return MergeOutcome(False, "unknown", "Pull Request is not mergeable", HEAD)

    hub.merge = lost  # type: ignore[method-assign]
    done = _lander(hub, False, []).land(7)
    assert done.merged and done.kind is None and done.sync_pr == 9


def test_sync_merges_again_with_the_new_head_when_a_parallel_run_moved_it() -> None:
    """#4795: チェックを待つ間に並んだ実行の本番のマージで戻す PR の head が動き、マージが断られても、PR が開いたままなら
    新しい head で 1 度だけマージし直す。head が動いていなければ読み直すだけで、断られた結果のまま止まる。"""
    hub = FakeHub(pulls={7: pull(merged=True), 9: pull(number=9, base="develop")})
    hub.responses[("GET", "/repos/o/r/pulls")] = [{"number": 9}]
    merge = hub.merge
    heads: list[str | None] = []

    def moved(number: int, expect_head: str | None = None, **kw: Any) -> MergeOutcome:
        heads.append(expect_head)
        if len(heads) == 1:
            hub.pulls[number] = pull(number=number, head=OTHER, base="develop")
            return MergeOutcome(False, "unknown", "Head branch was modified", HEAD)
        return merge(number, expect_head=expect_head, **kw)

    hub.merge = moved  # type: ignore[method-assign]
    done = _lander(hub, False, []).land(7)
    assert done.merged and done.kind is None and done.sync_pr == 9 and heads == [HEAD, OTHER] and hub.merged == [9]

    hub = FakeHub(pulls={7: pull(merged=True), 9: pull(number=9, base="develop")})
    hub.responses[("GET", "/repos/o/r/pulls")] = [{"number": 9}]
    sent: list[str | None] = []

    def refused(number: int, expect_head: str | None = None, **_: Any) -> MergeOutcome:
        sent.append(expect_head)
        return MergeOutcome(False, "unknown", "Pull Request is not mergeable", HEAD)

    hub.merge = refused  # type: ignore[method-assign]
    done = _lander(hub, False, []).land(7)
    assert not done.merged and done.kind == "unknown" and sent == [HEAD]


# --- #3506: 迂回の設定（branch_strategy の merge.admin）のある本番のマージ ------------------------------------

REVIEW_RULE = {"type": "pull_request", "parameters": {"required_approving_review_count": 1}}


@dataclass
class AdminHub(FakeHub):
    """迂回のマージ（`merge_as_admin`）を数える偽物。`fail_record` なら迂回の記録のコメントを断る。"""

    admin_merged: list[int] = field(default_factory=list)
    fail_record: bool = False

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        if self.fail_record and method == "POST" and path.endswith("/comments") and trail.ADMIN_MARK in payload["body"]:
            raise GitHubError("書けない", 403)
        return super().rest(method, path, payload, params)

    def merge_as_admin(self, number: int, expect_head: str, method: str | None = None) -> MergeOutcome:
        self.admin_merged.append(number)
        self.merge_methods.append(method)
        return MergeOutcome(True, None, f"#{number} を迂回でマージした", self.pulls[number].head_sha)


def _admin_lander(hub: FakeHub, admin: bool = True, approvals: int = 1, failed: bool = False, wait: Any = None) -> land.Lander:
    base = _lander(hub, failed, [])
    rules = hub.responses[("GET", "/repos/o/r/rules/branches/main")]
    hub.responses[("GET", "/repos/o/r/rules/branches/main")] = [*rules, *([REVIEW_RULE] if approvals else [])]
    hub.responses[("POST", "/repos/o/r/pulls")] = {"number": 8}
    return land.Lander(hub, strategy(admin=admin), base.budget, wait=wait if wait is not None else base.wait)


def _mvv_trail(sha: str = HEAD) -> Authored:
    return Authored("octocat", "OWNER", approval_decide.render_trail("approved", sha, merge_approval.MVV_BY))


def _records(hub: FakeHub, number: int = 7) -> list[str]:
    return [c.body for c in hub.comments_of.get(number, []) if trail.ADMIN_MARK in c.body]


def test_admin_ndf_settings_merges_the_production_pr_with_the_bypass_and_records_it() -> None:
    """受け入れ条件 8・I7・I8: 設定があり承認数 1 なら、迂回でマージし、記録を置き、admin が真。戻す PR は迂回しない。"""
    hub = AdminHub(pulls={7: pull(), 8: pull(number=8, base="develop")}, comments_of={7: _asked("approved", HEAD)})
    done = _admin_lander(hub).land(7)
    assert done.merged and done.admin and done.admin_record == "https://example.invalid/7" and done.record_error is None
    assert hub.admin_merged == [7] and hub.merged == [8] and hub.merge_methods == ["merge", "merge"]
    (record,) = _records(hub)
    assert HEAD in record and approval_decide.TRAIL_MARK not in record


def test_a_resumed_admin_release_keeps_the_production_sha_when_the_trail_cannot_be_read() -> None:
    """迂回の設定のマージ済みからの再開で、戻す PR の検索も利用者の証跡の読み直しも GitHub に断られても、確定した本番の
    マージの SHA を停止の結果に残す（r13-7）。"""

    class _Limited(AdminHub):
        def comments(self, number: int) -> list[Authored]:
            raise GitHubError("API rate limit exceeded", 403, retry_after=30.0)

    hub = _Limited(pulls={7: pull(merged=True)._replace(merge_sha="m1")})
    lander = _admin_lander(hub)
    hub.responses[("GET", "/repos/o/r/pulls")] = GitHubError("API rate limit exceeded", 403, retry_after=30.0)
    done = lander.land(7)
    assert (done.merged, done.kind, done.production_sha) == (False, "infra_wait", "m1") and done.record_error is not None


def test_admin_ndf_settings_stops_like_the_plain_merge_without_merging() -> None:
    """受け入れ条件 8（条件 2〜4）: 証跡が無い・チェックが落ちた・待つ間に変更を要求されたら止まり、迂回しない。"""
    hub = AdminHub(pulls={7: pull()})
    done = _admin_lander(hub).land(7)
    assert not done.merged and done.kind == "refused" and hub.admin_merged == [] and not done.admin
    hub = AdminHub(pulls={7: pull()}, comments_of={7: _asked("approved", HEAD)})
    done = _admin_lander(hub, failed=True).land(7)
    assert not done.merged and done.kind == "test_failed" and hub.admin_merged == []
    hub = AdminHub(pulls={7: pull()}, comments_of={7: _asked("approved", HEAD)})

    def wait(reader: Callable[[], ci.Reading], budget: float) -> ci.WatchResult:
        hub.comments_of[7].extend(_asked("rejected", HEAD))
        return ci.WatchResult(_reading(False), 1, 0.0, 0.0)

    done = _admin_lander(hub, wait=wait).land(7)
    assert not done.merged and done.kind == "refused" and hub.admin_merged == [] and _records(hub) == []


def test_admin_ndf_settings_does_not_count_the_mvv_trail() -> None:
    """I9: 利用者の証跡が無く MVV 判定の証跡だけなら refused で止まり、迂回しない。再開の判断の判定（#4446）も同じで、何も書かない。"""
    hub = AdminHub(pulls={7: pull()}, comments_of={7: [_mvv_trail()]})
    hub.files = {"main": (json.dumps({"version": 1, "branch_strategy": _admin_lander(hub).strategy.section}), "c1")}
    assert not land.approval_state(hub, 7).read.judgment.approved
    assert all(method == "GET" for method, _, _ in hub.requests)  # 規則の読み取りだけで、何も書かない
    done = _admin_lander(hub).land(7)
    assert not done.merged and done.kind == "refused" and hub.admin_merged == [] and hub.merged == []


@pytest.mark.parametrize(
    "rejection",
    [
        Authored("octocat", "OWNER", approval_decide.render_trail("rejected", HEAD, merge_approval.MVV_BY)),  # MVV 判定の変更要求
        Authored("octocat", "OWNER", approval_decide.render_trail("rejected", HEAD, trail.USER_BY).replace("担い手: user\n", "")),
    ],
)
def test_admin_ndf_settings_counts_rejections_by_any_trusted_author(rejection: Authored) -> None:
    """I9: 利用者の承認の後の変更要求は、担い手が user でなくても数えて refused で止まり、迂回しない。"""
    hub = AdminHub(pulls={7: pull()}, comments_of={7: [*_asked("approved", HEAD), rejection]})
    done = _admin_lander(hub).land(7)
    assert not done.merged and done.kind == "refused" and hub.admin_merged == [] and hub.merged == []


@pytest.mark.parametrize(
    "comment",
    [
        Authored("octocat", "OWNER", approval_decide.render_trail("approved", HEAD, "x")),  # 担い手が user でない
        Authored("octocat", "OWNER", approval_decide.render_trail("approved", HEAD, trail.USER_BY).replace("担い手: user\n", "")),
        Authored("octocat", "OWNER", approval_decide.render_trail("approved", HEAD, trail.USER_BY), edited=True),  # 編集された
    ],
)
def test_admin_ndf_settings_counts_only_unedited_user_trails(comment: Authored) -> None:
    """I9: 担い手が user と明示されていない・編集された証跡では、迂回の前提に数えず refused で止まる。"""
    hub = AdminHub(pulls={7: pull()}, comments_of={7: [comment]})
    done = _admin_lander(hub).land(7)
    assert not done.merged and done.kind == "refused" and hub.admin_merged == [] and hub.merged == []


def test_admin_record_ignores_records_by_untrusted_or_edited_comments() -> None:
    """I7: 信用しない書き手か編集された、マーカーと HEAD の SHA を持つコメントがあっても、本物の記録を書く。"""
    fake = trail.render_admin_record(HEAD, "")
    hub = AdminHub(
        pulls={7: pull()},
        comments_of={7: [*_asked("approved", HEAD), Authored("mallory", "NONE", fake), Authored("octocat", "OWNER", fake, edited=True)]},
    )
    wrote, url = trail.write_admin_record(hub, 7, HEAD)
    assert wrote and url == "https://example.invalid/7" and len(_records(hub)) == 3
    assert trail.write_admin_record(hub, 7, HEAD)[0] is False


def test_authored_from_rest_marks_edited_comments() -> None:
    raw = {"user": {"login": "u"}, "author_association": "owner", "body": "b", "created_at": "t1", "updated_at": "t1"}
    assert not Authored.from_rest(raw).edited
    assert Authored.from_rest({**raw, "updated_at": "t2"}).edited


@pytest.mark.parametrize("admin", [True, False])
def test_without_the_bypass_the_merge_stays_as_it_was(admin: bool) -> None:
    """受け入れ条件 8（迂回しない）・I2b: 本番ブランチの承認数が 0 なら今のマージで、記録を置かず admin は偽。"""
    hub = AdminHub(pulls={7: pull(), 8: pull(number=8, base="develop")}, comments_of={7: _asked("approved", HEAD)})
    done = _admin_lander(hub, admin=admin, approvals=0).land(7)
    assert done.merged and not done.admin and done.admin_record is None
    assert hub.admin_merged == [] and hub.merged == [7, 8] and _records(hub) == []


def test_gate_with_a_ruleset_that_asks_for_review_stops_without_the_bypass() -> None:
    """#3672 の I10: approval.via が gate で迂回の設定が無いのに本番ブランチが承認を求めれば、食い違いとして止まる。"""
    hub = AdminHub(pulls={7: pull(), 8: pull(number=8, base="develop")}, comments_of={7: _asked("approved", HEAD)})
    done = _admin_lander(hub, admin=False, approvals=1).land(7)
    assert not done.merged and done.kind == "refused" and "approval.via" in done.detail
    assert hub.admin_merged == [] and hub.merged == []


def test_admin_ndf_settings_stops_when_the_ruleset_cannot_be_bypassed() -> None:
    """#3672 の I10: 迂回の設定があっても、本番ブランチの ruleset を越えられなければ（never・exempt）入れない。"""
    hub = AdminHub(pulls={7: pull()}, comments_of={7: _asked("approved", HEAD)}, bypass="exempt")
    done = _admin_lander(hub).land(7)
    assert not done.merged and done.kind == "refused" and "merge.admin" in done.detail and hub.admin_merged == []


def test_merged_admin_release_resume_writes_the_missing_record_once() -> None:
    """I7: マージ済みの本番の PR の打ち直しは、利用者の証跡がマージした HEAD と一致し記録が無いときだけ書く。何度打っても 1 件。"""
    hub = AdminHub(pulls={7: pull(merged=True), 9: pull(number=9, base="develop")}, comments_of={7: _asked("approved", HEAD)})
    hub.responses[("GET", "/repos/o/r/pulls")] = [{"number": 9}]
    first = _admin_lander(hub).land(7)
    second = _admin_lander(hub).land(7)
    assert first.admin and first.admin_record and second.admin and len(_records(hub)) == 1 and hub.admin_merged == []
    hub = AdminHub(pulls={7: pull(merged=True), 9: pull(number=9, base="develop")}, comments_of={7: _asked("approved", OTHER)})
    hub.responses[("GET", "/repos/o/r/pulls")] = [{"number": 9}]
    done = _admin_lander(hub).land(7)
    assert not done.admin and _records(hub) == []


def test_admin_record_failure_is_reported_apart_from_the_merge() -> None:
    """決定 7: 記録を書けなければ、マージは済んだまま record_error に理由を残す。"""
    hub = AdminHub(pulls={7: pull(), 8: pull(number=8, base="develop")}, comments_of={7: _asked("approved", HEAD)}, fail_record=True)
    done = _admin_lander(hub).land(7)
    assert done.merged and done.admin and done.admin_record is None and done.record_error and hub.admin_merged == [7]


def test_merge_reads_the_strategy_of_the_main_directory_not_the_worktree(tmp_path: Path) -> None:
    """I1: PR の作業場所の設定だけに迂回を足しても選べない。メインディレクトリの設定だけが効く（#2363・#3506）。"""
    main, wt = tmp_path / "main", tmp_path / "wt"

    def git(*args: str, cwd: Path = main) -> None:
        subprocess.run(["git", "-c", "user.email=t@e", "-c", "user.name=t", *args], cwd=cwd, check=True, capture_output=True)

    main.mkdir()
    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "init")
    git("worktree", "add", "-q", "--detach", str(wt))
    for root, admin in ((main, False), (wt, True)):
        doc = section("web-develop")
        doc["merge"]["admin"] = admin
        (root / ".ndf").mkdir()
        (root / ".ndf" / "project.json").write_text(json.dumps({"version": 1, "branch_strategy": doc}), encoding="utf-8")
    got = release_cli._strategy(argparse.Namespace(root=str(wt)))
    assert got.section["merge"]["admin"] is False


def test_issue_3487_production_merge_stops_before_merging_with_untrusted_token() -> None:
    """#3487: 書く token が信用されなければ、本番ブランチへ入れる前に止まる（マージの後の記録が必ず落ちる）。"""
    hub = FakeHub(pulls={7: pull()}, comments_of={7: _asked("approved", HEAD)})
    hub.trusted = set()
    done = _lander(hub, False, []).land(7)
    assert not done.merged and done.kind == "refused" and "NDF_RELEASE_TOKEN" in done.detail and hub.merged == []


class _QueueHub(FakeHub):
    """マージをキューへ入れ、`merge_after` 回の待ちの後にマージ済みにする（`leave_after` 回の待ちの後にキューが外す）。"""

    merge_after: int = 2
    leave_after: int = 10**6
    polls: int = 0
    # キューへ入れた後に PR を読んだ回数
    reads: int = 0

    def merge(
        self,
        number: int,
        expect_head: str | None = None,
        method: str | None = None,
        require_method: bool = False,
        jump: bool = False,
    ) -> MergeOutcome:
        self.merged.append(number)
        self.queued.add(number)
        return MergeOutcome(False, MERGE_QUEUE_PENDING, "キューへ入れた", self.pulls[number].head_sha, entry_at="2026-12-05T00:00:00Z")

    def pull(self, number: int) -> Pull:
        got = self.pulls[number]
        self.reads += number in self.merged
        if number in self.merged and self.polls >= self.merge_after:
            self.queued.discard(number)
            return got._replace(merged=True, merge_sha="c" * 40)
        if self.polls >= self.leave_after:
            self.queued.discard(number)
        return got


def _queue_lander(hub: _QueueHub, now: list[float], budget: float, on_poll: Callable[[], None] | None = None) -> land.Lander:
    base = _lander(hub, False, [])

    def sleep(seconds: float) -> None:
        now[0] += seconds
        hub.polls += 1
        if on_poll is not None:
            on_poll()

    return land.Lander(hub, base.strategy, budget, wait=base.wait, clock=lambda: now[0], sleep=sleep)


def test_merge_queue_waits_until_merged_then_syncs() -> None:
    """マージキューへ入れたら、マージされるまで待ってから戻す PR へ進む（記録とタグが走る）。"""
    hub = _QueueHub(pulls={7: pull()}, comments_of={7: _asked("approved", HEAD)})
    hub.responses[("POST", "/repos/o/r/pulls")] = GitHubError("No commits between develop and main", 422)
    now = [0.0]
    done = _queue_lander(hub, now, 600.0).land(7)
    assert done.merged and done.kind is None and now[0] == 2 * land.QUEUE_POLL_SECONDS


def test_the_merge_sha_read_from_the_queue_survives_a_failed_pull_read_afterwards() -> None:
    """キューのマージを確かめた応答のマージのコミットを結果に残し、後で PR を読み直せなくても production_sha を返す（r13-6）。"""

    class _Flaky(_QueueHub):
        landed = False

        def pull(self, number: int) -> Pull:
            if self.landed and number == 7:
                raise GitHubError("読めない", 502)
            got = super().pull(number)
            self.landed = got.merged
            return got

    hub = _Flaky(pulls={7: pull()}, comments_of={7: _asked("approved", HEAD)})
    hub.responses[("POST", "/repos/o/r/pulls")] = GitHubError("No commits between develop and main", 422)
    done = _queue_lander(hub, [0.0], 600.0).land(7)
    assert done.merged and done.kind is None and done.production_sha == "c" * 40


def test_merge_queue_stops_with_rerun_hint_when_budget_runs_out() -> None:
    """予算の内にキューがマージしなければ ci_pending で止まり、打ち直しを促す。"""
    hub = _QueueHub(pulls={7: pull()}, comments_of={7: _asked("approved", HEAD)})
    hub.merge_after = 10**6
    now = [0.0]
    done = _queue_lander(hub, now, 45.0).land(7)
    assert not done.merged and done.kind == MERGE_QUEUE_PENDING and "release-steps merge" in done.detail
    assert now[0] == 45.0
    # ループの 1 回ごとに PR を 1 回だけ読み、承認の判定にもその PR を使う（0 秒・30 秒・45 秒の 3 回）
    assert hub.reads == 3


def test_one_budget_is_shared_by_the_release_pr_and_the_sync_pr() -> None:
    """待ちの予算は land のエントリポイントで 1 つに決め、戻す PR のチェックの待ちには本番の PR の待ちの残りだけを渡す。"""
    hub = _QueueHub(pulls={7: pull(), 8: pull(number=8, base="develop")}, comments_of={7: _asked("approved", HEAD)})
    hub.responses[("POST", "/repos/o/r/pulls")] = {"number": 8}
    now = [0.0]
    lander = _queue_lander(hub, now, 600.0)
    budgets: list[float] = []

    def wait(reader: Callable[[], ci.Reading], budget: float) -> ci.WatchResult:
        budgets.append(budget)
        return ci.WatchResult(_reading(False), 1, 0.0, 0.0)

    done = land.Lander(hub, lander.strategy, 600.0, wait=wait, clock=lander.clock, sleep=lander.sleep).land(7)
    assert done.merged and done.sync_pr == 8
    assert budgets == [600.0, 600.0 - 2 * land.QUEUE_POLL_SECONDS]


def test_merge_queue_stops_at_once_when_the_queue_drops_the_pull() -> None:
    """キューが PR を外したら（merge_group の CI の失敗など）、予算を使い切らずに not_ci で止まる。"""
    hub = _QueueHub(pulls={7: pull()}, comments_of={7: _asked("approved", HEAD)})
    hub.merge_after, hub.leave_after = 10**6, 1
    now = [0.0]
    done = _queue_lander(hub, now, 3600.0).land(7)
    assert not done.merged and done.kind == "not_ci" and "merge_group" in done.detail
    assert now[0] == land.QUEUE_POLL_SECONDS


def test_merge_queue_dequeues_when_approval_is_revoked_while_waiting() -> None:
    """キューの待ちの間に変更要求が足されたら、キューから外して止まる（前の承認のままマージしない）。"""
    hub = _QueueHub(pulls={7: pull()}, comments_of={7: _asked("approved", HEAD)})
    hub.merge_after = 10**6
    now = [0.0]
    done = _queue_lander(hub, now, 3600.0, on_poll=lambda: hub.comments_of[7].extend(_asked("rejected", HEAD))).land(7)
    assert not done.merged and done.kind == "refused" and hub.dequeued == [7] and 7 not in hub.queued


# --- 本番の PR の確かめが読む merge queue（`Lander._queue_rows` の現状固定） ------------------------------------
_TIP, _H8, _H9 = "c" * 40, "8" * 40, "9" * 40


@dataclass
class _PagedQueueHub(FakeHub):
    """merge queue をページごとに返す偽物。`pages` の i 番目を `after` が `c<i>`（先頭は None）のときに返す。"""

    pages: list[Any] = field(default_factory=list)
    versions: dict[str, str] = field(default_factory=dict)
    contents: list[str] = field(default_factory=list)

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        if method == "GET" and path == "/repos/o/r/branches/main":
            self.requests.append((method, path, payload))
            return {"commit": {"sha": _TIP}}
        if method == "GET" and path.startswith("/repos/o/r/compare/"):
            self.requests.append((method, path, payload))
            return {"merge_base_commit": {"sha": _TIP}, "behind_by": 0}
        if method == "GET" and "/contents/" in path:
            self.contents.append(path)
            ref = params["ref"]
            if ref not in self.versions:
                return None
            import base64

            raw = json.dumps({"version": self.versions[ref]}).encode("utf-8")
            return {"encoding": "base64", "content": base64.b64encode(raw).decode("ascii")}
        return super().rest(method, path, payload, params)

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        self.requests.append(("GRAPHQL", query.split("{", 1)[0].strip(), dict(variables)))
        after = variables["after"]
        i = 0 if after is None else int(after[1:])
        page = self.pages[min(i, len(self.pages) - 1)]
        return {"repository": {"mergeQueue": page}}


def _queue_page(nodes: list[tuple[Any, str]], cursor: str | None) -> dict:
    return {
        "entries": {
            "nodes": [{"pullRequest": {"number": n, "headRefOid": h}} for n, h in nodes],
            "pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor},
        }
    }


def _paged_lander(pages: list[Any]) -> tuple[_PagedQueueHub, land.Lander]:
    hub = _PagedQueueHub(pages=pages, versions={_TIP: "1.0.0", HEAD: "1.0.1", _H8: "1.0.0", _H9: "1.0.1"})
    hub.responses[("GET", "/repos/o/r/rules/branches/main")] = [{"type": "merge_queue", "parameters": {"merge_method": "MERGE"}}]
    return hub, land.Lander(hub, strategy("plugin"), 60.0)


def _graphql_vars(hub: FakeHub) -> list[dict]:
    return [r[2] for r in hub.requests if r[0] == "GRAPHQL"]


def _compared_heads(hub: FakeHub) -> list[str]:
    return [r[1].rsplit("...", 1)[1] for r in hub.requests if r[0] == "GET" and r[1].startswith("/repos/o/r/compare/")]


def test_gate_reads_every_merge_queue_page_and_skips_its_own_pr() -> None:
    """現状固定: キューを全ページ読み、自分の PR を除いた行を版上げの比べにかける。後ろのページの版上げで止まる。"""
    hub, lander = _paged_lander([_queue_page([(8, _H8), (7, HEAD)], "c1"), _queue_page([("9", _H9)], None)])
    gate = lander._gate(pull())
    assert _graphql_vars(hub) == [
        {"owner": "o", "name": "r", "branch": "main", "after": None},
        {"owner": "o", "name": "r", "branch": "main", "after": "c1"},
    ]
    assert _compared_heads(hub) == [HEAD, _H8, _H9]  # 自分の PR の比べ → キューの行（自分を除く。番号の文字列も数にする）
    assert gate.stop is not None and gate.stop.kind == "refused"
    assert gate.stop.detail.startswith("#7: キューに別の版上げの PR（#9）がある。")
    assert gate.pr == {"number": 7, "bump": True, "cut_version": "1.0.0", "contains_tip": True, "tip": _TIP}


def test_gate_passes_when_the_queue_has_no_other_bump() -> None:
    """現状固定: キューの他の行が版上げでなければ通る（行は `_bump_facts` の形で比べる）。"""
    hub, lander = _paged_lander([_queue_page([(8, _H8)], None)])
    gate = lander._gate(pull())
    assert gate.stop is None and gate.bypass is False
    assert _compared_heads(hub) == [HEAD, _H8]
    assert len(_graphql_vars(hub)) == 1


def test_gate_reads_the_marketplace_once_and_skips_the_queue_without_a_version_store() -> None:
    """版数の保存先（マーケットプレイスの登録）は本番の HEAD で 1 度だけ読む。版数を持たない設定（version_store が none）は
    版上げの PR が無いため、キューと本番宛ての開いた PR を読まない。"""
    hub, lander = _paged_lander([_queue_page([(8, _H8)], "c1"), _queue_page([("9", _H9)], None)])
    lander._gate(pull())
    assert sum(p.endswith("marketplace.json") for p in hub.contents) == 1
    plain = section("plugin")
    plain["release"]["version_store"] = {"kind": "none"}
    hub2, _ = _paged_lander([_queue_page([(8, _H8)], None)])
    gate = land.Lander(hub2, Strategy(plain), 60.0)._gate(pull())
    assert gate.stop is None and _graphql_vars(hub2) == [] and _compared_heads(hub2) == [HEAD]


def test_gate_without_a_merge_queue_compares_only_its_own_pr() -> None:
    """現状固定: 本番ブランチにキューが無い（mergeQueue が null）なら、キューの行は空で 1 ページで止める。"""
    hub, lander = _paged_lander([None])
    gate = lander._gate(pull())
    assert gate.stop is None
    assert _compared_heads(hub) == [HEAD]
    assert len(_graphql_vars(hub)) == 1


def test_gate_gives_up_after_the_page_limit() -> None:
    """現状固定: `QUEUE_PAGES` ページで読み切れなければ GitHubError を上げる（キューの行の比べには進まない）。"""
    hub, lander = _paged_lander([_queue_page([(9, _H9)], "c1")] * (land.QUEUE_PAGES + 1))
    with pytest.raises(GitHubError, match=f"merge queue を {land.QUEUE_PAGES} ページで読み切れない"):
        lander._gate(pull())
    assert [v["after"] for v in _graphql_vars(hub)] == [None] + ["c1"] * (land.QUEUE_PAGES - 1)
    assert _compared_heads(hub) == [HEAD]


# --- 本文の変更点のブロックとコミットの値の照らし合わせ（#4882 の決定 3・不変条件 I3） ---

_BLOCK = notes_decide.render_block("ndf", "1.2.4", [5], ["- 変化した（#5）"], [])


def _noted(body: str = f"## 利用者向けの変化\n{_BLOCK}\n", block: str = _BLOCK, comments: list[Authored] | None = None) -> FakeHub:
    """版上げのコミットに `block` の SHA-256 の行を持ち、本文が `body` の PR #7（head は HEAD）。"""
    message = f"版上げ\n\n{notes_decide.notes_trailer('ndf', '1.2.4', notes_decide.digest(block))}\n"
    hub = FakeHub(pulls={7: pull(body=body)}, comments_of={7: list(comments or [])})
    hub.files = {"main": (json.dumps({"version": 1, "branch_strategy": TRUNK.section}), "c1")}
    hub.commits_of[HEAD] = [{"sha": HEAD, "commit": {"message": message}, "parents": [{"sha": OTHER}]}]
    return hub


def _with_body(hub: FakeHub, body: str) -> None:
    hub.pulls[7] = hub.pulls[7]._replace(body=body)


def _edited(body: str = _BLOCK) -> str:
    return body.replace("変化した", "変化しだ")


def test_judged_counts_the_answer_only_while_the_body_block_matches_the_commit() -> None:
    """I3: 本文のブロックを 1 字変えると証跡があっても stale、戻すと approved。改行と行末の空白の違いは一致に数える。"""
    hub = _noted(comments=_asked("approved", HEAD))
    assert trail.read(hub, 7).judgment.approved
    _with_body(hub, f"## 利用者向けの変化\n{_edited()}\n")
    got = trail.read(hub, 7).judgment
    assert got.state == approval_decide.STALE and "ndf 1.2.4" in got.detail
    _with_body(hub, f"## 利用者向けの変化\n{_BLOCK}\n".replace("\n", "  \r\n"))
    assert trail.read(hub, 7).judgment.approved


def test_judged_does_not_compare_a_pull_without_the_notes_line() -> None:
    """行の無い PR は照らさない（ブロックが無くても今の判定のまま）。"""
    hub = FakeHub(pulls={7: pull(body="本文")}, comments_of={7: _asked("approved", HEAD)})
    assert trail.read(hub, 7).judgment.approved


def test_recorded_notes_reads_the_commits_once_per_head_and_raises_api_errors() -> None:
    hub = _noted()
    first = trail.recorded_notes(hub, hub.pull(7))
    assert first == {("ndf", "1.2.4"): notes_decide.digest(_BLOCK)}
    assert trail.recorded_notes(hub, hub.pull(7)) == first and hub.compared == [("main", HEAD)]

    class Broken(FakeHub):
        def compare_commits(self, base: str, head: str) -> list[dict]:
            raise GitHubError("compare に失敗した")

    with pytest.raises(GitHubError):
        trail.recorded_notes(Broken(repo="o/broken", pulls={7: pull()}), pull())


def test_present_refuses_a_stale_material_or_body_block_and_an_oversized_request() -> None:
    material = f"{_material()}\n## 利用者向けの変化\n{_BLOCK}\n"
    for hub, given in ((_noted(), _edited(material)), (_noted(body=_edited(f"{_BLOCK}\n")), material)):
        with pytest.raises(trail.TrailError, match="ndf 1.2.4"):
            trail.present(hub, 7, given, TRUNK)
        assert hub.comments(7) == []
    hub = _noted()
    with pytest.raises(trail.TrailError, match="上限"):
        trail.present(hub, 7, material + "あ" * 70000, TRUNK)
    assert hub.comments(7) == []
    assert trail.present(hub, 7, material, TRUNK).asked and approval_decide.REQUEST_MARK in hub.comments(7)[0].body


def test_answer_does_not_write_when_the_body_block_differs() -> None:
    hub = _noted(body=_edited(f"{_BLOCK}\n"))
    with pytest.raises(trail.TrailError, match="ndf 1.2.4"):
        trail.answer(hub, 7, "approved", trail.MVV_BY, trail.Shown(HEAD), TRUNK)
    assert hub.comments(7) == []


def _review_lander(hub: FakeHub) -> land.Lander:
    s = section("web-develop")
    s["approval"]["via"] = "review"
    return land.Lander(hub, Strategy(s), 60.0)


def test_review_approval_is_not_counted_while_the_body_block_differs() -> None:
    """I3: GitHub のレビューの方式でも、本文のブロックが違えば承認と数えない。戻せば承認。"""
    hub = _noted()
    hub.reviews_of[7] = [{"state": "APPROVED", "commit_id": HEAD, "user": {"login": "octocat"}, "submitted_at": "2026-01-01T00:00:00Z"}]
    lander = _review_lander(hub)
    hub.files = {"main": (json.dumps({"version": 1, "branch_strategy": lander.strategy.section}), "c1")}
    assert land.approval_state(hub, 7).read.judgment.approved
    assert lander._review_refusal(pull(), hub.pull(7)) is None and lander._approved_at(7, HEAD)
    _with_body(hub, _edited(f"{_BLOCK}\n"))
    assert land.approval_state(hub, 7).read.judgment.state == approval_decide.STALE
    refused = lander._review_refusal(pull(), hub.pull(7))
    assert refused is not None and refused.kind == "refused" and "ndf 1.2.4" in refused.detail
    assert not lander._approved_at(7, HEAD)
    _with_body(hub, f"{_BLOCK}\n")
    assert land.approval_state(hub, 7).read.judgment.approved and lander._approved_at(7, HEAD)
