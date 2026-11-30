"""工程の `release-merge`（`ndf ci merge --production-gate stale`）が、CD の扱う PR で CD の判定と同じ関数で最新の SSOT を照らす（#4795 の Task 11）。

設計の「古い形の MVV 判定の SSOT」の箇条（`release-merge` は、PR を CD が扱うときに最新の SSOT を照らし、3 行を持たないか 3 行が今と違う
MVV 判定しか無ければ `approval_stale` で止まる）を確かめる。`approval_stale` の停止から工程の結果の `routes.retry` と `next` を組むのは
`progress.run.stale_routes`（`tests/progress/test_gate_answering.py`）である。
"""

from __future__ import annotations

from typing import Optional

import pytest

from ndf import ci_cli
from ndf.adapters import github
from ndf.adapters.github import Authored
from ndf.contracts import causes
from ndf.core import merge_approval, release_approval
from ndf.domains.release import approval_decide

import merge_hub
import strategy_fixture

CD = {"workflow": "ndf-release.yml", "merge_on": "approval_comment"}
# 工程の release-merge が打つコマンド（`contracts/templates/release.json`）
RELEASE_MERGE = ["merge", "--pr", "7", "--production-gate", "stale", "--approved-head", merge_hub.HEAD, "--approved-base", "main"]


def _section(cd: Optional[dict] = CD) -> dict:
    """本番が `main` で、`main` 宛ての PR を CD が扱う設定（`web-develop` は版上げの PR の head の書式を問わない）。"""
    got = strategy_fixture.section("web-develop")
    got["release"] = {**got["release"], "cd": cd}
    return got


def _mvv(judged: Optional[release_approval.Fixed]) -> Authored:
    body = approval_decide.render_trail("approved", merge_hub.HEAD, approval_decide.MVV_BY, judged=judged)
    return Authored("octocat", "OWNER", body, author_id=1, comment_id=3)


def _copy() -> Authored:
    """`ndf ci merge` が数える、今の承認の対象への承認の証跡（`ndf ci answer` が書く形。写しでない）。"""
    target = merge_approval.MergeTarget(merge_hub.REPO, 7, "main", merge_hub.HEAD)
    row = merge_approval.render_merge_row(merge_approval.MergeRow("approved", "user", target, True, "run:merge:p1"))
    return Authored("octocat", "OWNER", row, author_id=1, comment_id=4)


def _hub(monkeypatch: pytest.MonkeyPatch, comments: list[Authored], cd: Optional[dict] = CD) -> merge_hub.ReleaseHub:
    hub = merge_hub.ReleaseHub(
        pulls_of={7: merge_hub.pull(ref="develop")},
        files={"main": (merge_hub.project_text(_section(cd)), "c1")},
        comments_of={7: comments},
    )
    monkeypatch.setattr(ci_cli, "GitHub", lambda *_: hub)
    monkeypatch.setattr(github, "client", lambda **_: None)
    return hub


def _now(config: str = "c1") -> release_approval.Fixed:
    return release_approval.Fixed("main", True, config, "workflow")


@pytest.mark.parametrize("judged", [None, _now("c0")], ids=["without_the_three_lines", "with_other_three_lines"])
def test_an_old_mvv_judgment_of_a_cd_pull_stops_the_release_merge_as_stale(monkeypatch, capsys, last_result, judged) -> None:
    """古い MVV 判定の SSOT だけがある CD の PR は、`ndf ci merge` が数える証跡があっても `approval_stale` で止まり、マージしない。
    コメントの一覧は 1 回だけ読む（CD の照らし合わせと証跡の判定で同じ一覧を使う）。"""
    hub = _hub(monkeypatch, [_mvv(judged), _copy()])
    assert ci_cli.main(RELEASE_MERGE) == causes.exit_code(merge_approval.STALE_KIND)
    found = last_result(capsys.readouterr().out)
    assert found["cause"]["kind"] == merge_approval.STALE_KIND and "MVV 判定" in found["summary"]
    assert hub.merged == [] and hub.calls.count("comments") == 1


def test_a_current_mvv_judgment_of_a_cd_pull_does_not_stop_the_release_merge(monkeypatch) -> None:
    """3 行が今と同じ MVV 判定なら照らし合わせで止まらず、これまでどおり承認の証跡で決める。"""
    hub = _hub(monkeypatch, [_mvv(_now()), _copy()])
    assert ci_cli.main(RELEASE_MERGE) == 0
    assert hub.merged == [7]


@pytest.mark.parametrize("argv", [["merge", "--pr", "7"], RELEASE_MERGE], ids=["without_stale_gate", "pull_without_cd"])
def test_the_cd_check_is_only_for_the_release_merge_of_a_cd_pull(monkeypatch, argv) -> None:
    """`--production-gate stale` でない呼び出しと、CD の扱わない PR は照らさない（古い MVV 判定でも、証跡があればマージする）。"""
    hub = _hub(monkeypatch, [_mvv(None), _copy()], cd=CD if argv != RELEASE_MERGE else None)
    assert ci_cli.main(argv) == 0
    assert hub.merged == [7]
