"""CD の判定（`approval-check`・`release-steps merge`）が、提示の固定した値と判定の時点の設定を照らす（#4795 の Task 10）。

設計の「CD の workflow が SSOT を数える条件」の表と、テスト設計の「主体の値（CD）」「CD の対象とマージの設定」「MVV 判定の SSOT （CD）」
「I2（CD の判定）」「戻す PR のマージ」「古い形の MVV 判定」の行を確かめる。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Callable, Optional

import pytest
from ruamel.yaml import YAML

from ndf import identity
from ndf.adapters import ci
from ndf.adapters.github import Authored
from ndf.core import branch_strategy, merge_approval, release_approval
from ndf.domains.release import approval_decide, land, land_outcome, required_checks, trail
from ndf.domains.release import cli as release_cli

from ._fakes import HEAD, OTHER, FakeHub, pull, section

MAT = trail.material_digest("資料")
CD = {"workflow": "ndf-release.yml", "merge_on": "approval_comment"}


def _section(cd: Optional[dict] = CD, **merge: Any) -> dict:
    got = section("web-develop")
    got["release"]["cd"] = cd
    got["merge"].update(merge)
    return got


def _file(sec: dict) -> str:
    return json.dumps({"version": 1, "branch_strategy": sec})


def _fixed(merger: str = "workflow", config: str = "c1", base: str = "main") -> release_approval.Fixed:
    return release_approval.Fixed(base, True, config, merger)


def _shown(fixed: Optional[release_approval.Fixed] = None, head: str = HEAD, comment_id: int = 1) -> Authored:
    body = approval_decide.render_request("資料", head, MAT, fixed if fixed is not None else _fixed(), "o/r", 7)
    return Authored("octocat", "OWNER", body, author_id=1, comment_id=comment_id)


def _user(answer: str = "approved", presentation: int = 1, comment_id: int = 2, head: str = HEAD) -> Authored:
    body = approval_decide.render_trail(answer, head, trail.USER_BY, MAT, release_approval.Answering(presentation, 0))
    return Authored("octocat", "OWNER", body, author_id=1, comment_id=comment_id)


def _mvv(judged: Optional[release_approval.Fixed] = None, comment_id: int = 3) -> Authored:
    body = approval_decide.render_trail("approved", HEAD, trail.MVV_BY, judged=judged)
    return Authored("octocat", "OWNER", body, author_id=1, comment_id=comment_id)


def _judge(comments: list[Authored], now: release_approval.Fixed) -> approval_decide.Judgment:
    rows = [(c.author, c.body, True) for c in comments]
    found = [t._replace(comment_id=comments[t.order].comment_id) for t in approval_decide.trails(rows)]
    shown = [p._replace(comment_id=comments[p.order].comment_id) for p in approval_decide.presentations(rows)]
    return approval_decide.judge(found, shown, approval_decide.Now(HEAD, now))


# --- 判定（純粋な関数） ---


def test_cd_counts_a_user_approval_only_when_the_presentation_fixed_the_values_of_now() -> None:
    """主体の値（CD）・I2: 提示の 4 行が判定の時点と同じ利用者の承認だけを数える。設定のバージョン・主体・マージ先が違えば `stale`（user）。"""
    comments = [_shown(), _user()]
    assert _judge(comments, _fixed()).approved
    for now in (_fixed(config="c2"), _fixed(merger="workflow_dispatch"), _fixed(base="develop")):
        got = _judge(comments, now)
        assert got.state == approval_decide.STALE and got.stale == approval_decide.STALE_USER
    # 提示が workflow_dispatch で、判定の時点が ndf ci merge なら数えない（CD の主体でない）
    dispatch = [_shown(_fixed("workflow_dispatch")), _user()]
    assert _judge(dispatch, _fixed("workflow_dispatch")).approved
    assert not _judge(dispatch, _fixed("ndf_ci_merge")).approved


def test_cd_counts_an_mvv_judgment_by_its_three_lines_without_a_presentation() -> None:
    """MVV 判定の SSOT （CD）: 3 行を持つ MVV 判定を提示の ID なしで数え、3 行が今と違うか 3 行が無ければ `stale`（mvv）。"""
    assert _judge([_mvv(_fixed())], _fixed()).approved
    for comments in ([_mvv(_fixed(config="c0"))], [_mvv(None)]):
        got = _judge(comments, _fixed())
        assert got.state == approval_decide.STALE and got.stale == approval_decide.STALE_MVV


def test_cd_does_not_count_the_merge_approval_copy() -> None:
    """条件 9: `ndf:merge-approval` の写しを CD はリリースの承認と数えない。"""
    target = merge_approval.MergeTarget("o/r", 7, "main", HEAD)
    row = merge_approval.render_merge_row(merge_approval.MergeRow("approved", "user", target, True, "release-approval:2", 2))
    got = _judge([_shown(), Authored("octocat", "OWNER", row, author_id=1, comment_id=2)], _fixed())
    assert got.state == approval_decide.MISSING


def test_cd_still_counts_a_later_rejection() -> None:
    """条件 7: 承認の後の却下は、固定した値によらず数える。"""
    got = _judge([_shown(), _user(), _user("rejected", comment_id=3)], _fixed(config="c2"))
    assert got.state == approval_decide.REJECTED


# --- approval_state と approval-check ---


def _hub(comments: list[Authored], sec: Optional[dict] = None, oid: str = "c1", **kw: Any) -> FakeHub:
    hub = FakeHub(pulls={7: pull(), 8: pull(number=8, base="develop")}, comments_of={7: comments}, **kw)
    hub.files = {"main": (_file(sec if sec is not None else _section()), oid), "develop": (_file(_section()), "d1")}
    hub.responses[("GET", "/repos/o/r/rules/branches/main")] = []
    hub.responses[("GET", "/repos/o/r/rules/branches/develop")] = []
    return hub


def test_approval_state_reads_the_setting_of_the_merge_target() -> None:
    """判定の `Strategy` はマージ先の設定の本文から作る（手元の設定を読まない）。"""
    got = land.approval_state(_hub([_shown(), _user()]), 7)
    assert got.read.judgment.approved and got.strategy.section["release"]["cd"] == CD and got.pair.base.oid == "c1"


def test_i2_changing_only_the_target_setting_after_the_approval_stops_the_count() -> None:
    """I2（CD の判定）: HEAD を変えずにマージ先の `.ndf/project.json` だけを変えると、承認と数えない。"""
    got = land.approval_state(_hub([_shown(), _user()], oid="c2"), 7)
    assert got.read.judgment.state == approval_decide.STALE and got.read.judgment.stale == approval_decide.STALE_USER


def test_approval_state_with_an_approval_id_needs_that_answer() -> None:
    """`--approval` を受けたら、数えた SSOT がその ID のときだけ承認とする。"""
    hub = _hub([_shown(), _user()])
    assert land.approval_state(hub, 7, approval=2).read.judgment.approved
    other = land.approval_state(hub, 7, approval=9).read.judgment
    assert not other.approved and "指定された承認" in other.detail


def test_old_mvv_judgment_is_not_counted_by_approval_check_and_a_new_one_is(monkeypatch: pytest.MonkeyPatch) -> None:
    """古い形の MVV 判定: 3 行を持たない SSOT だけでは `approval-check` が数えず `stale: mvv`。3 行を持つ SSOT を書き直すと数える。"""
    hub = _hub([_mvv(None)])
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: hub)
    args = argparse.Namespace(repo="o/r", root=".", pr=7, production="main")
    got = release_cli.cmd_approval_check(args)
    assert got["outputs"]["state"] == approval_decide.STALE and got["outputs"]["stale"] == "mvv"
    assert hub.requests[-1][2]["state"] != "success"
    hub.comments_of[7].append(_mvv(_fixed(), comment_id=4))
    assert release_cli.cmd_approval_check(args)["outputs"]["state"] == approval_decide.APPROVED


# --- Lander（release-steps merge） ---


def _reading() -> ci.Reading:
    return ci.Reading([], [], [], [], [], [], True)


def _wait(on_wait: Optional[Callable[[], None]] = None) -> Callable[[Callable[[], ci.Reading], float], ci.WatchResult]:
    def wait(reader: Callable[[], ci.Reading], budget: float) -> ci.WatchResult:
        if on_wait is not None:
            on_wait()
        return ci.WatchResult(_reading(), 1, 0.0, 0.0)

    return wait


def _lander(hub: FakeHub, approval: Optional[int] = None, on_wait: Optional[Callable[[], None]] = None, **kw: Any) -> land.Lander:
    gauged = land.approval_state(hub, 7, approval)
    return land.Lander(hub, gauged.strategy, 60.0, _wait(on_wait), config_oid=gauged.pair.base.oid, approval=approval, **kw)


def test_lander_merges_with_the_setting_read_at_the_judgment() -> None:
    hub = _hub([_shown(), _user()])
    hub.responses[("POST", "/repos/o/r/pulls")] = {"number": 8}
    done = _lander(hub).land(7)
    assert done.merged and hub.merged == [7, 8]


def test_lander_stops_when_the_target_setting_changes_while_waiting() -> None:
    """I2: 判定の後（必須のチェックの待ちの間）にマージ先の設定が変わると、マージせずに承認待ちで止まる。"""
    hub = _hub([_shown(), _user()])

    def change() -> None:
        hub.files["main"] = (_file(_section()), "c2")

    done = _lander(hub, on_wait=change).land(7)
    assert not done.merged and done.kind == "refused" and done.stale == approval_decide.STALE_USER and hub.merged == []


def test_lander_refuses_a_pull_whose_target_moved_away_from_production() -> None:
    """CD の対象とマージの設定: 提示の後にマージ先を本番以外へ変えた PR を、照らし合わせを通さない非本番の経路でマージしない。"""
    hub = _hub([_shown(), _user()])
    lander = _lander(hub)
    hub.pulls[7] = pull(base="develop")
    done = lander.land(7)
    assert not done.merged and done.kind == "refused" and hub.merged == []


def test_lander_with_another_approval_waits() -> None:
    """承認 A で起動した `release-steps merge --approval A` は、判定の前に承認 B が記録されるとマージしない。
    このとき commit status は B で承認済みのまま付け、B で起動した実行が待つ必須のチェックを pending へ戻さない。"""
    hub = _hub([_shown(), _user()])
    lander = _lander(hub, approval=2)
    hub.comments_of[7] += [_shown(comment_id=5), _user(presentation=5, comment_id=6)]
    done = lander.land(7)
    assert not done.merged and done.kind == "refused" and hub.merged == []
    posted = [r[2] for r in hub.requests if r[0] == "POST" and r[1].startswith("/repos/o/r/statuses/")]
    assert posted and posted[-1]["state"] == "success"


def _queue_rules(method: str) -> list[dict]:
    return [{"type": "merge_queue", "parameters": {"merge_method": method.upper()}}]


@pytest.mark.parametrize(
    ("base_rules", "queue_only", "method"),
    [([], False, land.SYNC_METHOD), (_queue_rules("squash"), True, "squash"), (_queue_rules("merge"), True, "merge")],
)
def test_sync_pr_route_follows_the_queue_of_the_base_branch(base_rules: list[dict], queue_only: bool, method: str) -> None:
    """戻す PR のマージ: ベースブランチのキューを見て、キューがあればその方式でキューへの追加だけ、無ければ通常のマージ。"""
    hub = _hub([_shown(), _user()])
    hub.responses[("GET", "/repos/o/r/rules/branches/develop")] = base_rules
    hub.responses[("POST", "/repos/o/r/pulls")] = {"number": 8}
    _lander(hub).land(7)
    assert hub.enqueued_prs == ([8] if queue_only else []) and hub.merge_methods[-1] == method


# --- 後処理の完了の記録（--approval） ---


def test_merge_with_an_approval_records_the_release_before_the_sync_and_then_the_done_record(tmp_path: Path) -> None:
    """`--approval` を受けたら、リリース記録を戻す PR より先に書き、両方を終えた後に完了の記録を 1 件書いて `done_comment` を出す。"""
    hub = _hub([_shown(), _user()])
    hub.responses[("POST", "/repos/o/r/pulls")] = {"number": 8}
    order: list[str] = []
    out = tmp_path / "out"
    lander = _lander(hub, approval=2, output=out, run=(42, "https://example.invalid/runs/42"), record=lambda p, sha: order.append("record"))
    original = hub.merge

    def merge(number: int, **kw: Any) -> Any:
        order.append(f"merge-{number}")
        return original(number, **kw)

    hub.merge = merge  # type: ignore[method-assign]
    done = lander.land(7)
    assert done.merged and done.kind is None and order == ["merge-7", "record", "merge-8"]
    records = approval_decide.merge_done_candidates(hub.comments(7), 7, HEAD, 2)
    assert [r.run_id for r in records] == [42]
    assert out.read_text(encoding="utf-8") == f"done_comment={records[0].comment_id}\n"


def test_failed_release_record_writes_no_done_record(tmp_path: Path) -> None:
    hub = _hub([_shown(), _user()])
    hub.responses[("POST", "/repos/o/r/pulls")] = {"number": 8}
    out = tmp_path / "out"
    done = _lander(hub, approval=2, output=out, run=(42, "u"), record=lambda p, sha: "書けない").land(7)
    assert not approval_decide.merge_done_candidates(hub.comments(7), 7, HEAD, 2) and not out.exists()
    assert done.kind is not None and hub.merged == [7, 8]


def test_done_record_needs_the_same_pull_head_and_approval() -> None:
    body = approval_decide.render_merge_done(7, HEAD, 2, 42, "u")
    rows = [Authored("octocat", "OWNER", body, comment_id=9), Authored("octocat", "OWNER", body, edited=True, comment_id=10)]
    assert [r.comment_id for r in approval_decide.merge_done_candidates(rows, 7, HEAD, 2)] == [9]
    assert approval_decide.merge_done_candidates(rows, 8, HEAD, 2) == []
    assert approval_decide.merge_done_candidates(rows, 7, OTHER, 2) == []
    assert approval_decide.merge_done_candidates(rows, 7, HEAD, 3) == []


# --- release-steps merge の引数と merge_on ---


def _merge_args(approval: Optional[str]) -> argparse.Namespace:
    return argparse.Namespace(repo="o/r", root=".", pr=7, budget=60.0, approval=approval)


@pytest.mark.parametrize("value", ["x; echo", "-1", "1.5", ""])
def test_merge_refuses_an_approval_that_is_not_a_number(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    hub = _hub([_shown(), _user()])
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: hub)
    got = release_cli.cmd_merge(_merge_args(value))
    assert got["status"] == "stopped" and got["cause"]["kind"] == "invalid" and hub.merged == []


def test_merge_on_dispatch_needs_the_approval_id(monkeypatch: pytest.MonkeyPatch) -> None:
    """`merge_on: dispatch` で `--approval` が無ければ、有効な承認があってもマージせずに `invalid`。書かない設定は最新の承認で進む。"""
    hub = _hub([_shown(_fixed("workflow_dispatch")), _user()], sec=_section({"workflow": "ndf-release.yml", "merge_on": "dispatch"}))
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: hub)
    got = release_cli.cmd_merge(_merge_args(None))
    assert got["cause"]["kind"] == "invalid" and "dispatch-merge" in got["cause"]["detail"] and hub.merged == []


@pytest.mark.parametrize("merged", [True, False])
def test_merge_on_dispatch_lets_a_human_merged_pull_through_without_the_approval_id(monkeypatch: pytest.MonkeyPatch, merged: bool) -> None:
    """人がマージする設定では承認の ID が無いので、マージ済みの PR はベースブランチへ戻すために通す。未マージは `invalid` のまま。"""
    sec = _section({"workflow": "ndf-release.yml", "merge_on": "dispatch"}, actor="human")
    hub = _hub([], sec=sec)
    hub.pulls[7] = pull(merged=merged)
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: hub)
    monkeypatch.setattr(land.Lander, "land", lambda self, number: land.Landed(True, None, "戻した"))
    got = release_cli.cmd_merge(_merge_args(None))
    assert (got["status"] == "ok") is merged and hub.merged == []


def test_merge_on_dispatch_lets_a_review_approval_through_without_the_approval_id(monkeypatch: pytest.MonkeyPatch) -> None:
    """`approval.via: review` は承認の ID が無い（`dispatch-merge` も使えない）ので、`invalid` にせず `Lander` へ進む。"""
    sec = _section({"workflow": "ndf-release.yml", "merge_on": "dispatch"})
    sec["approval"]["via"] = "review"
    hub = _hub([], sec=sec)
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: hub)
    monkeypatch.setattr(land.Lander, "land", lambda self, number: land.Landed(True, None, "入れた"))
    assert release_cli.cmd_merge(_merge_args(None))["status"] == "ok"


def test_merge_on_is_declared_in_the_schema() -> None:
    sec = _section({"workflow": "ndf-release.yml", "merge_on": "dispatch"})
    assert branch_strategy.of_project({"version": 1, "branch_strategy": sec}).section["release"]["cd"]["merge_on"] == "dispatch"
    with pytest.raises(branch_strategy.StrategyError):
        branch_strategy.of_project({"version": 1, "branch_strategy": _section({"workflow": "x.yml", "merge_on": "push"})})


# --- workflow の入力 `prs`・`dispatch`（#5119 の Task 3） ---

_CD_WORKFLOW = identity.ROOT.parents[1] / ".github" / "workflows" / "release-cd.yml"
_REUSABLE_WORKFLOW = identity.ROOT.parents[1] / ".github" / "workflows" / "ndf-release-reusable.yml"
_TEMPLATE_WORKFLOW = identity.ROOT / "skills" / "release" / "assets" / "workflows" / "ndf-release.yml"


def _doc(path: Path) -> dict:
    return YAML(typ="safe").load(path.read_text(encoding="utf-8"))


def _on(doc: dict) -> dict:
    return doc[True] if True in doc else doc["on"]


def _assemble_run(doc: dict, job: str = "assemble") -> str:
    return "\n".join(str(s.get("run", "")) for s in doc["jobs"][job]["steps"] if "release-steps assemble" in str(s.get("run", "")))


def test_the_cd_workflow_takes_prs_and_dispatch_and_names_the_merge_run_by_them() -> None:
    """`release-cd.yml` は `prs`・`dispatch` を受け、`step` が merge のとき実行の名前に PR・承認の空欄・起動の識別子を `format(` で持つ。"""
    doc = _doc(_CD_WORKFLOW)
    inputs = _on(doc)["workflow_dispatch"]["inputs"]
    assert {"prs", "dispatch"} <= set(inputs)
    name = doc["run-name"]
    assert "inputs.step == 'merge'" in name and "format('ndf merge pr={0} approval= dispatch={1}'" in name
    assert "inputs.pr" in name and "inputs.dispatch" in name


def test_assemble_passes_prs_to_release_steps_in_the_three_workflows() -> None:
    """3 つの workflow が `prs` を env 経由で読み、`release-steps assemble --prs` へ渡す（`run:` へ式で展開しない）。"""
    for path, job in ((_CD_WORKFLOW, "assemble"), (_REUSABLE_WORKFLOW, "assemble")):
        doc = _doc(path)
        run = _assemble_run(doc, job)
        assert '--prs "${prs[@]}"' in run and "inputs.prs" not in run
        env = {k: v for s in doc["jobs"][job]["steps"] for k, v in (s.get("env") or {}).items()}
        assert env["PRS"] == "${{ inputs.prs }}"
    called = _on(_doc(_REUSABLE_WORKFLOW))["workflow_call"]["inputs"]
    assert called["prs"]["default"] == ""
    template = _doc(_TEMPLATE_WORKFLOW)
    assert "prs" in _on(template)["workflow_dispatch"]["inputs"]
    assert template["jobs"]["release"]["with"]["prs"] == "${{ inputs.prs || '' }}"


def _github_error(status: int, retry_after: Optional[float] = None, types: tuple[str, ...] = ()) -> land.GitHubError:
    exc = land.GitHubError("失敗", status, retry_after)
    exc.types = types
    return exc


@pytest.mark.parametrize("apps", [{}, {"pytest": frozenset({1})}])
def test_the_approval_status_alone_does_not_count_as_listed_checks(apps: dict) -> None:
    """CD が待つ前に書く承認のステータス（`ndf/release-approval`）だけの応答では、チェックが現れた・終わったとしない（r3-1）。"""
    status = {
        "context": approval_decide.STATUS_CONTEXT,
        "state": "success",
        "creator": {"login": "octocat"},
        "updated_at": "2026-12-05T00:00:00Z",
        "created_at": "2026-12-05T00:00:00Z",
        "id": 1,
    }
    hub = _hub([_shown(), _user()])
    hub.status_list = [status]
    hub.responses[("GET", f"/repos/o/r/commits/{HEAD}/status")] = {"statuses": [status]}
    runs = _lander(hub)._runs(HEAD, apps, {})
    got = ci.read(required_checks.from_sources(runs, apps), ["pytest"], [])
    assert not got.listed and not got.settled


def test_a_failure_while_finding_the_sync_pr_keeps_the_production_sha() -> None:
    """本番へのマージを確かめた後、戻す PR の検索・作成で GitHub が失敗しても、停止の結果に本番のマージの SHA を残す（r6-5）。"""
    hub = _hub([_shown(), _user()])
    hub.pulls[7] = pull(merged=True)._replace(merge_sha="m1")
    hub.responses[("POST", "/repos/o/r/pulls")] = _github_error(502)
    hub.responses[("GET", "/repos/o/r/pulls")] = _github_error(502)
    done = _lander(hub).land(7)
    assert (done.merged, done.kind, done.production_sha, done.sync_pr) == (False, "transient", "m1", None)


@pytest.mark.parametrize(
    ("exc", "kind", "wait"),
    [
        (_github_error(502), "transient", None),
        (_github_error(403, retry_after=30.0), "infra_wait", 30.0),
        (_github_error(403), "precondition", None),
        (_github_error(401), "precondition", None),
        (_github_error(0, types=("INSUFFICIENT_SCOPES",)), "precondition", None),
        (_github_error(404), "github", None),
    ],
)
def test_a_failed_sync_tells_a_retry_from_a_missing_permission(exc: land.GitHubError, kind: str, wait: Optional[float]) -> None:
    # 戻す PR を読めない・マージできない失敗のうち、権限の不足は打ち直しを促さず、上限は解除までの秒を運ぶ
    got = land_outcome.sync_stop(7, exc)
    assert (got.merged, got.kind, got.retry_after) == (False, kind, wait)
