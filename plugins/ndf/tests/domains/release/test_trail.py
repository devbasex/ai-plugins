"""マージの承認の証跡（`merge_approval.MergeRow` の読み書きと判定）を確かめる（#4409 の決定 7）。"""

from __future__ import annotations

import pytest

from ndf.adapters.github import Authored, Viewer
from ndf.core import merge_approval
from ndf.domains.release import approval_decide, trail

from ._fakes import HEAD, OTHER, FakeHub, pull

import scenes

TARGET = merge_approval.MergeTarget("o/r", 7, "main", HEAD)
# token の利用者（`FakeHub` が書いたコメントの書き手と同じアカウント ID 1）
ME = Viewer("octocat", 1)


def _row(
    answer: str = "approved", by: str = "user", target: merge_approval.MergeTarget = TARGET, production: bool = True, record: str = "q1"
):
    return merge_approval.MergeRow(answer, by, target, production, record)


def _hub(*bodies: str, author: str = "octocat", edited: bool = False, author_id: int = 1) -> FakeHub:
    hub = FakeHub(pulls={7: pull()})
    hub.comments_of[7] = [Authored(author, "OWNER", b, "", edited, author_id) for b in bodies]
    return hub


def _rendered_row_reads_back():
    row = _row()
    hub = _hub(merge_approval.render_merge_row(row))
    assert merge_approval.merge_rows(hub, 7, ME) == [row]


def _rendered_row_does_not_carry_the_release_approval_mark():
    body = merge_approval.render_merge_row(_row())
    assert merge_approval.MERGE_MARK in body
    assert "ndf:release-approval" not in body


def _merge_rows_skip_edited_and_other_writers():
    body = merge_approval.render_merge_row(_row())
    assert merge_approval.merge_rows(_hub(body, edited=True), 7, ME) == []
    # 書き込み権限を持つ別のアカウントの証跡も数えない（同じアカウントだけ）
    hub = _hub(body, author="someone", author_id=2)
    hub.trusted.add("someone")
    assert merge_approval.merge_rows(hub, 7, ME) == []


def _an_unread_viewer_neither_counts_nor_writes_and_a_same_named_account_does_not_match():
    """r1-10・r2-1: token の利用者のアカウント ID が読めなければ数えも書きもせずに TrailError。
    ボット `ndf-app[bot]` と同じ名前の個人アカウント `ndf-app` の証跡は、アカウント ID が違うので数えない。"""
    body = merge_approval.render_merge_row(_row())
    with pytest.raises(merge_approval.TrailError, match="アカウント ID"):
        merge_approval.merge_rows(_hub(body), 7, Viewer("", 0))
    hub = FakeHub(pulls={7: pull()})
    with pytest.raises(merge_approval.TrailError):
        merge_approval.write_merge_row(hub, _row(), Viewer("", 0))
    assert not [r for r in hub.requests if r[0] == "POST"]
    bot = Viewer("ndf-app[bot]", 41)
    assert merge_approval.merge_rows(_hub(body, author="ndf-app", author_id=42), 7, bot) == []
    assert merge_approval.merge_rows(_hub(body, author="ndf-app[bot]", author_id=41), 7, bot) == [_row()]


def _merge_rows_skip_release_approval_trails_and_broken_rows():
    release = approval_decide.render_trail("approved", HEAD, "user")
    broken = f"{merge_approval.MERGE_MARK}\n回答: approved\n"
    assert merge_approval.merge_rows(_hub(release, broken), 7, ME) == []


def _mvv_rows_count_only_inside_the_mvv_note():
    alone = merge_approval.render_merge_row(_row(by="mvv"))
    with_note = "## MVV 判定（リリース承認ゲート）\n\n- 判定: 従う\n\n" + alone
    assert merge_approval.merge_rows(_hub(alone), 7, ME) == []
    assert [r.by for r in merge_approval.merge_rows(_hub(with_note), 7, ME)] == ["mvv"]


def _judgment_takes_the_latest_answer_for_the_same_target():
    approve, reject = _row(), _row("rejected", record="q2")
    assert merge_approval.merge_judgment([approve], TARGET) == approve
    assert merge_approval.merge_judgment([approve, reject], TARGET) is None
    assert merge_approval.merge_judgment([reject, _row(record="q3")], TARGET) == _row(record="q3")


def _judgment_needs_the_same_target(now):
    assert merge_approval.merge_judgment([_row()], now) is None


def _judgment_ignores_rows_without_production_and_compares_repo_case_insensitively():
    assert merge_approval.merge_judgment([_row(production=False)], TARGET) is None
    # 本番へ反映されない期間の却下は、先の本番の承認を取り消す
    assert merge_approval.merge_judgment([_row(), _row("rejected", record="q2", production=False)], TARGET) is None
    assert merge_approval.merge_judgment([_row()], TARGET._replace(repo="O/R")) == _row()


def _write_merge_row_posts_once_per_record():
    hub = FakeHub(pulls={7: pull()})
    assert merge_approval.write_merge_row(hub, _row(), ME) is True
    assert merge_approval.write_merge_row(hub, _row(), ME) is False
    posts = [r for r in hub.requests if r[0] == "POST"]
    assert len(posts) == 1


def _write_merge_row_refuses_bad_values(answer, by):
    hub = FakeHub(pulls={7: pull()})
    with pytest.raises(merge_approval.TrailError):
        merge_approval.write_merge_row(hub, _row(answer, by), ME)
    assert not [r for r in hub.requests if r[0] == "POST"]


def _release_check_does_not_count_merge_rows():
    """CD の workflow が読む既存の判定（`trail.read`）は、マージの承認の証跡を数えない。"""
    hub = _hub(merge_approval.render_merge_row(_row()))
    assert trail.read(hub, 7).judgment.state not in approval_decide.ANSWERS


@pytest.mark.parametrize(
    scenes.ARGS,
    [
        scenes.scene(_rendered_row_reads_back, id="rendered_row_reads_back"),
        scenes.scene(_rendered_row_does_not_carry_the_release_approval_mark, id="rendered_row_does_not_carry_the_release_approval_mark"),
        scenes.scene(_merge_rows_skip_edited_and_other_writers, id="merge_rows_skip_edited_and_other_writers"),
        scenes.scene(
            _an_unread_viewer_neither_counts_nor_writes_and_a_same_named_account_does_not_match,
            id="an_unread_viewer_neither_counts_nor_writes_and_a_same_named_account_does_not_match",
        ),
        scenes.scene(
            _merge_rows_skip_release_approval_trails_and_broken_rows, id="merge_rows_skip_release_approval_trails_and_broken_rows"
        ),
        scenes.scene(_mvv_rows_count_only_inside_the_mvv_note, id="mvv_rows_count_only_inside_the_mvv_note"),
        scenes.scene(_judgment_takes_the_latest_answer_for_the_same_target, id="judgment_takes_the_latest_answer_for_the_same_target"),
        *[
            scenes.scene(_judgment_needs_the_same_target, id=f"judgment_needs_the_same_target-{label}", now=v)
            for label, v in zip(
                ["other-head", "other-base", "other-repo", "other-number"],
                [
                    TARGET._replace(head=OTHER),
                    TARGET._replace(base="develop"),
                    TARGET._replace(repo="o/other"),
                    TARGET._replace(number=8),
                ],
                strict=True,
            )
        ],
        scenes.scene(
            _judgment_ignores_rows_without_production_and_compares_repo_case_insensitively,
            id="judgment_ignores_rows_without_production_and_compares_repo_case_insensitively",
        ),
        scenes.scene(_write_merge_row_posts_once_per_record, id="write_merge_row_posts_once_per_record"),
        *[
            scenes.scene(
                _write_merge_row_refuses_bad_values,
                id=scenes.label("write_merge_row_refuses_bad_values", i, v),
                **dict(zip(("answer", "by"), v)),
            )
            for i, v in enumerate([("approved", "conductor"), ("maybe", "user")])
        ],
        scenes.scene(_release_check_does_not_count_merge_rows, id="release_check_does_not_count_merge_rows"),
    ],
)
def test_merge_row_scenes(request, scene, values):
    """マージの承認の証跡の読み書きと判定の場面（#4409 の決定 7）。"""
    scenes.play(request, scene, values)


# --- #4795 の Task 4: マージする主体・写しの書き込み・写しを数える条件 ------------------------------------------------

from typing import Any  # noqa: E402

from ndf.adapters.github import GitHubError  # noqa: E402
from ndf.contracts import result  # noqa: E402
from ndf.core import release_approval  # noqa: E402
from ndf.core.branch_strategy import Strategy  # noqa: E402
from ndf.domains.release import cli as release_cli  # noqa: E402
from ndf.domains.release import route_decide  # noqa: E402

import merge_hub  # noqa: E402

from ._fakes import section  # noqa: E402

Merger = route_decide.Merger


def _strategy(kind: str, **changed: Any) -> Strategy:
    """種類 `kind` の設定に、`approval`・`merge`・`release` の値を足した設定。"""
    got = section(kind)
    for key, value in changed.items():
        got[key] = {**got[key], **value}
    return Strategy(got)


@pytest.mark.parametrize(
    ("kind", "changed", "base", "ref", "want"),
    [
        ("web-develop", {"approval": {"via": "review"}}, "main", "develop", Merger.REVIEW),
        ("web-develop", {"merge": {"actor": "human"}}, "main", "develop", Merger.HUMAN),
        # cd があり workflow が扱う PR。merge_on を書かなければ手で起動する workflow
        ("web-develop", {}, "main", "develop", Merger.WORKFLOW_DISPATCH),
        (
            "web-develop",
            {"release": {"cd": {"workflow": "deploy.yml", "merge_on": "approval_comment"}}},
            "main",
            "develop",
            Merger.WORKFLOW,
        ),
        # cd があっても本番ブランチ宛てでない PR は workflow が扱わない
        ("web-develop", {}, "develop", "sprint/x", Merger.NDF_CI_MERGE),
        # trunk でバージョンを上げない main 宛ての PR（#4621 の 2 つ目の症状）は ndf ci merge がマージする
        ("plugin", {}, "main", "sprint/x", Merger.NDF_CI_MERGE),
        ("plugin", {}, "main", "release/v1.2.4", Merger.WORKFLOW_DISPATCH),
        ("web-trunk", {}, "main", "sprint/x", Merger.NDF_CI_MERGE),
    ],
)
def test_merger_of_takes_the_first_row_of_the_table(kind, changed, base, ref, want) -> None:
    assert route_decide.merger_of(_strategy(kind, **changed), base, ref) == want


def test_write_answer_row_writes_once_and_skips_an_approval_that_does_not_reach_production() -> None:
    hub = FakeHub(pulls={7: pull()})
    assert merge_approval.write_answer_row(hub, _row(), ME, reaches=True) == "written"
    assert merge_approval.write_answer_row(hub, _row(), ME, reaches=True) == "already"
    # 本番へ反映されない承認は読む側が無いので書かない。却下は反映されるかによらず書く（I4）
    assert merge_approval.write_answer_row(hub, _row(record="q2", production=False), ME, reaches=False) == "not_required"
    assert merge_approval.write_answer_row(hub, _row("rejected", record="q3", production=False), ME, reaches=False) == "written"
    assert len([r for r in hub.requests if r[0] == "POST"]) == 2
    with pytest.raises(merge_approval.TrailError):
        merge_approval.write_answer_row(hub, _row(record="q4"), Viewer("", 0), reaches=True)


def test_a_copy_row_reads_back_with_its_origin() -> None:
    row = _row(record="release-approval:5")._replace(origin=5)
    hub = _hub(merge_approval.render_merge_row(row))
    assert merge_approval.merge_rows(hub, 7, ME) == [row]


def _origin(counts: bool, order: int, rejected: bool = False, effective: bool = True) -> merge_approval.OriginState:
    return merge_approval.OriginState(counts, rejected, order, effective)


def test_merge_judgment_counts_a_copy_only_when_its_origin_counts() -> None:
    copy = _row(record="release-approval:5")._replace(origin=5, comment_id=6)
    assert merge_approval.merge_judgment([copy], TARGET, {}) is None
    assert merge_approval.merge_judgment([copy], TARGET, {5: _origin(False, 5)}) is None
    assert merge_approval.merge_judgment([copy], TARGET, {5: _origin(True, 5)}) == copy
    # 写しでない証跡（工程の承認ゲート・MVV 判定・ndf ci answer）は今のまま数える
    gate = _row(record="run:step:p")._replace(comment_id=3)
    assert merge_approval.merge_judgment([gate], TARGET, {}) == gate


def test_a_rejection_in_the_release_trail_revokes_earlier_approvals_by_the_order_of_the_origin() -> None:
    gate = _row(record="run:step:p")._replace(comment_id=3)
    # SSOT の却下（写しが無くても）は、それより前に投稿された承認を取り消す
    assert merge_approval.merge_judgment([gate], TARGET, {4: _origin(False, 4, rejected=True)}) is None
    # 却下より後の承認は取り消さない
    later = _row(record="run:step:q")._replace(comment_id=9)
    assert merge_approval.merge_judgment([gate, later], TARGET, {4: _origin(False, 4, rejected=True)}) == later
    # 写しの位置は写しのコメントでなく元の回答の投稿の順で比べる
    copy = _row(record="release-approval:2")._replace(origin=2, comment_id=10)
    assert merge_approval.merge_judgment([copy], TARGET, {2: _origin(True, 2), 4: _origin(False, 4, rejected=True)}) is None


def _answers(*answers: tuple[str, int]) -> list[release_approval.Trail]:
    return [release_approval.Trail(cid, "octocat", value, HEAD, "user", "m" * 64, cid, 1, False) for value, cid in answers]


def test_answer_chain_follows_the_order_of_posting_without_the_previous_answer_line() -> None:
    shown = release_approval.Presentation(1, HEAD, "m" * 64, True, 1, 1, False)
    got = release_approval.answer_chain(_answers(("approved", 2), ("rejected", 3), ("approved", 4)), shown)
    assert got.latest is not None and got.latest.comment_id == 4 and got.members == frozenset({2, 3, 4})


def test_answer_chain_takes_the_earliest_rejection_when_answers_share_a_parent() -> None:
    shown = release_approval.Presentation(1, HEAD, "m" * 64, True, 1, 1, False)
    a, b, c = _answers(("approved", 2), ("rejected", 3), ("approved", 4))
    # 規則 3: 同じ親（前の回答が無い）の承認と却下が混じれば、最も早い却下が有効
    got = release_approval.answer_chain([a._replace(after=0), b._replace(after=0)], shown)
    assert got.latest is not None and got.latest.comment_id == 3
    # 規則 2: 子の回答（B は A の子）より後に届いた同じ親の回答（C）を除く
    got = release_approval.answer_chain([a._replace(after=0), b._replace(after=2), c._replace(after=0)], shown)
    assert got.latest is not None and got.latest.comment_id == 3 and 4 not in got.members


# --- answer と present の結果（release-steps の CLI） --------------------------------------------------------------

MATERIAL = f"# 承認資料\n\n{approval_decide.HEAD_LINE} `{HEAD}`\n"
CI_MERGE = _strategy("web-trunk")


def _release_hub(monkeypatch: pytest.MonkeyPatch, strategy: Strategy = CI_MERGE, **hub_args: Any) -> merge_hub.ReleaseHub:
    """`release-steps` の CLI が、`hub` と手元の設定 `strategy` を使うようにする。"""
    hub = merge_hub.ReleaseHub(**hub_args)
    monkeypatch.setattr(release_cli, "_hub", lambda *_a, **_k: hub)
    monkeypatch.setattr(release_cli, "_strategy", lambda _args: strategy)
    return hub


def _steps(capsys, last_result, *argv: str) -> dict:
    release_cli.main(list(argv))
    got = last_result(capsys.readouterr().out)
    assert result.errors(got) == [] and result.answer_errors(got.get("routes")) == []
    return got


def _presented_answer(capsys, last_result, tmp_path, value: str = "approved", merger: str = "ndf_ci_merge") -> dict:
    path = tmp_path / "material.md"
    path.write_text(MATERIAL, encoding="utf-8")
    shown = _steps(capsys, last_result, "present", "--pr", "7", "--material", str(path))
    assert shown["status"] == "gate" and shown["outputs"]["merger"] == merger and shown["outputs"]["writer"] == "answer"
    argv = shown["routes"][value]["argv"][2:] + ["--by", "user"]
    return _steps(capsys, last_result, *argv)


def _copies(hub: merge_hub.MergeHub) -> list[merge_approval.MergeRow]:
    return [r for r in merge_approval.merge_rows(hub, 7, hub.viewer()) if r.origin is not None]


def _canonicals(hub: merge_hub.MergeHub) -> list[str]:
    return [c.body for c in hub.comments_of.get(7, []) if approval_decide.parse(0, c.author, c.body) is not None]


def test_answer_writes_the_copy_and_returns_the_merge_command(monkeypatch, capsys, last_result, tmp_path) -> None:
    """条件 5・8: 主体が ndf ci merge の設定で、answer --by user が写しを書き、written とマージのコマンドを返す。"""
    hub = _release_hub(monkeypatch)
    got = _presented_answer(capsys, last_result, tmp_path)
    assert got["status"] == "ok" and got["outputs"]["merge_approval"] == "written" and got["outputs"]["state"] == "approved"
    assert got["next"]["argv"][:3] == ["ndf", "ci", "merge"] and "--approved-head" in got["next"]["argv"]
    copies = _copies(hub)
    assert len(copies) == 1 and copies[0].production and copies[0].record_id == f"release-approval:{copies[0].origin}"
    # 回答済みの present は、写しがあるのでマージのコマンドを返す
    path = tmp_path / "material.md"
    again = _steps(capsys, last_result, "present", "--pr", "7", "--material", str(path))
    assert again["status"] == "ok" and again["outputs"]["merger"] == "ndf_ci_merge" and again["next"]["argv"][:3] == ["ndf", "ci", "merge"]


def test_a_rejection_is_copied_and_returns_no_next(monkeypatch, capsys, last_result, tmp_path) -> None:
    hub = _release_hub(monkeypatch)
    got = _presented_answer(capsys, last_result, tmp_path, "rejected")
    assert got["outputs"]["merge_approval"] == "written" and got["outputs"]["state"] == "rejected" and "next" not in got
    assert [r.answer for r in _copies(hub)] == ["rejected"]


@pytest.mark.parametrize(
    ("strategy", "want"),
    [
        (_strategy("web-develop", approval={"via": "gate"}), "workflow_dispatch"),
        (_strategy("plugin"), "ndf_ci_merge"),
    ],
)
def test_the_copy_follows_the_merger_not_the_presence_of_cd(monkeypatch, capsys, last_result, tmp_path, strategy, want) -> None:
    """マージする主体: cd があり workflow が扱う PR では写しを書かず、cd があっても workflow が扱わない PR では書く。"""
    hub = _release_hub(monkeypatch, strategy, pulls_of={7: merge_hub.pull(ref="develop" if want != "ndf_ci_merge" else "sprint/x")})
    got = _presented_answer(capsys, last_result, tmp_path, merger=want)
    assert got["outputs"]["merger"] == want
    assert got["outputs"]["merge_approval"] == ("written" if want == "ndf_ci_merge" else "not_required")
    assert len(_copies(hub)) == (1 if want == "ndf_ci_merge" else 0)


@pytest.mark.parametrize("kind", ["review", "human"])
def test_present_returns_no_routes_when_answer_does_not_record_the_approval(monkeypatch, capsys, last_result, tmp_path, kind) -> None:
    strategy = _strategy("web-trunk", approval={"via": "review"}) if kind == "review" else _strategy("web-trunk", merge={"actor": "human"})
    _release_hub(monkeypatch, strategy)
    path = tmp_path / "material.md"
    path.write_text(MATERIAL, encoding="utf-8")
    got = _steps(capsys, last_result, "present", "--pr", "7", "--material", str(path))
    assert got["status"] == "ok" and "routes" not in got and got["outputs"]["merger"] == kind


@pytest.mark.parametrize(
    ("files", "value", "want"),
    [
        ({"main": (merge_hub.project_text(merge_hub.strategy(deliveries="manual")), "c1")}, "approved", "not_required"),
        ({"main": (merge_hub.project_text(merge_hub.strategy(deliveries="manual")), "c1")}, "rejected", "written"),
        ({"main": (merge_hub.project_text(merge_hub.strategy(production="release")), "c1")}, "approved", "not_required"),
        # 設定を読めない（unknown）ときは反映されるとみなして書く
        ({}, "approved", "written"),
        ({"main": (merge_hub.project_text(merge_hub.strategy()), "c1")}, "approved", "written"),
    ],
)
def test_i4_the_copy_is_written_only_when_the_merge_reaches_production(
    monkeypatch, capsys, last_result, tmp_path, files, value, want
) -> None:
    hub = _release_hub(monkeypatch, files=files)
    got = _presented_answer(capsys, last_result, tmp_path, value)
    assert got["outputs"]["merge_approval"] == want and len(_copies(hub)) == (1 if want == "written" else 0)


def test_i4_the_head_config_that_adds_an_automatic_delivery_counts_as_reaching(monkeypatch, capsys, last_result, tmp_path) -> None:
    manual = merge_hub.project_text(merge_hub.strategy(deliveries="manual"))
    automatic = merge_hub.project_text(merge_hub.strategy())
    hub = _release_hub(monkeypatch, files={"main": (manual, "c1")}, head_files={HEAD: (automatic, "c2")})
    got = _presented_answer(capsys, last_result, tmp_path)
    assert got["outputs"]["merge_approval"] == "written" and len(_copies(hub)) == 1


def test_an_mvv_answer_writes_only_the_canonical_record(monkeypatch, capsys, last_result) -> None:
    """条件 5（MVV 判定）: 提示が無くても SSOT だけを書き、写しは書かずに not_required。"""
    hub = _release_hub(monkeypatch)
    got = _steps(capsys, last_result, "answer", "--pr", "7", "--answer", "approved", "--presented", HEAD, "--by", "mvv")
    assert got["status"] == "ok" and got["outputs"]["merge_approval"] == "not_required"
    assert len(_canonicals(hub)) == 1 and _copies(hub) == []


def test_i3_an_unreadable_viewer_stops_before_writing_either_record(monkeypatch, capsys, last_result, tmp_path) -> None:
    hub = _release_hub(monkeypatch, account_id=0)
    path = tmp_path / "material.md"
    path.write_text(MATERIAL, encoding="utf-8")
    shown = _steps(capsys, last_result, "present", "--pr", "7", "--material", str(path))
    got = _steps(capsys, last_result, *shown["routes"]["approved"]["argv"][2:], "--by", "user")
    assert got["status"] == "stopped" and _canonicals(hub) == [] and len(hub.comments_of[7]) == 1


def test_i3_a_failed_copy_keeps_the_canonical_record_and_resume_writes_it_once(monkeypatch, capsys, last_result, tmp_path) -> None:
    """写しの失敗からの再開: failed と写しを補うコマンドを返し、打つと written、もう 1 回打つと already。SSOT は増えない。"""
    hub = _release_hub(monkeypatch, failing_posts=(merge_approval.MERGE_MARK,))
    got = _presented_answer(capsys, last_result, tmp_path)
    assert got["status"] == "stopped" and got["outputs"]["merge_approval"] == "failed" and "--resume" in got["next"]["argv"]
    assert len(_canonicals(hub)) == 1 and _copies(hub) == []
    hub.failing_posts = ()
    # 回答済みの present も、写しが欠けていれば写しを補うコマンドを返す
    shown = _steps(capsys, last_result, "present", "--pr", "7", "--material", str(tmp_path / "material.md"))
    assert shown["next"]["argv"] == got["next"]["argv"]
    resume = [*got["next"]["argv"][2:], "--by", "user"]
    assert _steps(capsys, last_result, *resume)["outputs"]["merge_approval"] == "written"
    assert _steps(capsys, last_result, *resume)["outputs"]["merge_approval"] == "already"
    assert len(_canonicals(hub)) == 1 and len(_copies(hub)) == 1


def test_i3_resume_fails_again_without_next(monkeypatch, capsys, last_result, tmp_path) -> None:
    hub = _release_hub(monkeypatch, failing_posts=(merge_approval.MERGE_MARK,))
    got = _presented_answer(capsys, last_result, tmp_path)
    again = _steps(capsys, last_result, *got["next"]["argv"][2:], "--by", "user")
    assert again["status"] == "stopped" and again["outputs"]["merge_approval"] == "failed" and "next" not in again
    assert "--resume" in again["cause"]["detail"] and len(_canonicals(hub)) == 1


def test_resume_refuses_an_origin_that_is_no_longer_the_latest_answer(monkeypatch, capsys, last_result, tmp_path) -> None:
    """打ち直しの前に却下が記録されると、元の承認を指す --resume は書かずに止まる。"""
    hub = _release_hub(monkeypatch, failing_posts=(merge_approval.MERGE_MARK,))
    got = _presented_answer(capsys, last_result, tmp_path)
    hub.failing_posts = ()
    argv = got["next"]["argv"][2:]
    trail.answer(hub, 7, "rejected", "user", trail.Shown(HEAD, trail.material_digest(MATERIAL)))
    refused = _steps(capsys, last_result, *argv, "--by", "user")
    assert refused["status"] == "stopped" and [r.answer for r in _copies(hub)] == []


def test_answer_without_resume_needs_the_answer_and_the_presented_head(monkeypatch, capsys, last_result) -> None:
    _release_hub(monkeypatch)
    got = _steps(capsys, last_result, "answer", "--pr", "7", "--by", "user")
    assert got["status"] == "stopped" and got["cause"]["kind"] == "invalid"


def test_answer_raises_when_the_copy_cannot_be_posted() -> None:
    hub = merge_hub.ReleaseHub(failing_posts=(merge_approval.MERGE_MARK,))
    trail.present(hub, 7, MATERIAL)
    with pytest.raises(trail.CopyFailed) as caught:
        trail.answer(hub, 7, "approved", "user", trail.Shown(HEAD, trail.material_digest(MATERIAL)), strategy=CI_MERGE)
    assert caught.value.origin > 0 and isinstance(caught.value.__cause__, GitHubError)
