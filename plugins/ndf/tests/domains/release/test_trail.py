"""マージの承認の証跡（`merge_approval.MergeRow` の読み書きと判定）を確かめる（#4409 の決定 7）。"""

from __future__ import annotations

import pytest

from ndf.adapters import ci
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

import json  # noqa: E402
from typing import Any, Optional  # noqa: E402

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


def _material(head: str = HEAD, base: str = "main", config: str = "c1", extra: str = "") -> str:
    """`materials_decide.render` と同じく、対象のコミット・マージ先・設定のバージョンの 3 行を持つ承認資料。"""
    return "# 承認資料\n\n" + "\n".join(release_approval.material_lines(head, base, config)) + "\n" + extra


MATERIAL = _material()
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
        # 設定を読めない（unknown）ときは反映されるとみなして書く（資料の「設定のバージョン:」と照らせるよう oid は持たせる）
        ({"main": ("{", "c1")}, "approved", "written"),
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
    reask = _steps(capsys, last_result, "present", "--pr", "7", "--material", str(tmp_path / "material.md"), "--reask")
    _steps(capsys, last_result, *reask["routes"]["rejected"]["argv"][2:], "--by", "user")
    refused = _steps(capsys, last_result, *argv, "--by", "user")
    # 書かれた写しは後の却下のものだけで、元の承認の写しは補わない
    assert refused["status"] == "stopped" and [r.answer for r in _copies(hub)] == ["rejected"]


def test_answer_without_resume_needs_the_answer_and_the_presented_head(monkeypatch, capsys, last_result) -> None:
    _release_hub(monkeypatch)
    got = _steps(capsys, last_result, "answer", "--pr", "7", "--by", "user")
    assert got["status"] == "stopped" and got["cause"]["kind"] == "invalid"


def test_answer_raises_when_the_copy_cannot_be_posted() -> None:
    hub = merge_hub.ReleaseHub(failing_posts=(merge_approval.MERGE_MARK,))
    shown = trail.present(hub, 7, MATERIAL, CI_MERGE)
    with pytest.raises(trail.CopyFailed) as caught:
        trail.answer(hub, 7, "approved", "user", _shown(shown), CI_MERGE)
    assert caught.value.origin > 0 and isinstance(caught.value.__cause__, GitHubError)


# --- #4795 の Task 5: 提示に固定した値で回答を照らす ---------------------------------------------------------------

from ndf.domains.release import merge_rejudge  # noqa: E402


def _shown(presented: trail.Presented, material: str = MATERIAL) -> trail.Shown:
    """`present` の結果から、回答のコマンドが運ぶ値（`routes` と同じ）。"""
    return trail.Shown(presented.head, trail.material_digest(material), presented.presentation, presented.after)


def _present(capsys, last_result, tmp_path, material: str = MATERIAL, *extra: str) -> dict:
    path = tmp_path / "material.md"
    path.write_text(material, encoding="utf-8")
    return _steps(capsys, last_result, "present", "--pr", "7", "--material", str(path), *extra)


def _run(capsys, last_result, command: dict, by: str = "user") -> dict:
    return _steps(capsys, last_result, *command["argv"][2:], "--by", by)


def _ci_counts(hub: merge_hub.MergeHub, base: str = "main") -> Optional[merge_approval.MergeRow]:
    """`ndf ci merge` が今の対象への承認と数える証跡（`merge_rejudge.approval`）。"""
    return merge_rejudge.approval(hub, merge_approval.MergeTarget(hub.repo, 7, base, hub.pulls_of[7].head_sha))


def _presentations(hub: merge_hub.MergeHub) -> list[release_approval.Presentation]:
    return [p for i, c in enumerate(hub.comments_of.get(7, [])) if (p := release_approval.request_in(c, i)) is not None]


def _canonical_rows(hub: merge_hub.MergeHub) -> list[release_approval.Trail]:
    return [t for i, c in enumerate(hub.comments_of.get(7, [])) if (t := release_approval.trail_of(c, i)) is not None]


def _post_canonical(hub: merge_hub.MergeHub, value: str, presentation: int, after: int) -> int:
    """回答の前の照らし合わせを通った後に届いた回答（並行した `answer` の投稿）を、照らし合わせを通さずに置く。"""
    body = release_approval.render_trail(
        value, HEAD, "user", trail.material_digest(MATERIAL), release_approval.Answering(presentation, after)
    )
    return trail.Publisher(hub).comment(7, body).comment_id


def test_present_fixes_the_four_values_the_repo_and_the_pr(monkeypatch, capsys, last_result, tmp_path) -> None:
    """結果のコントラクト・リポジトリの固定: 提示のコメントに 4 行とリポジトリ・PR 番号を固定し、回答のコマンドが --repo・--presentation・
    --after を持つ。結果は writer・merger・repo を返す。"""
    hub = _release_hub(monkeypatch, repo="up/stream")
    got = _present(capsys, last_result, tmp_path)
    (shown,) = _presentations(hub)
    expected = {"head": HEAD, "writer": "answer", "merger": "ndf_ci_merge", "repo": "up/stream"}
    assert got["status"] == "gate" and got["outputs"] == {**expected, "presentation": shown.comment_id, "after": 0}
    assert shown.fixed == release_approval.Fixed("main", True, "c1", "ndf_ci_merge") and (shown.repo, shown.number) == ("up/stream", 7)
    argv = got["routes"]["approved"]["argv"]
    assert argv[argv.index("--repo") + 1] == "up/stream" and argv[argv.index("--presentation") + 1] == str(shown.comment_id)
    assert argv[argv.index("--after") + 1] == "none"
    answered = _run(capsys, last_result, got["routes"]["approved"])
    assert (
        answered["outputs"]["repo"] == "up/stream" and answered["next"]["argv"][answered["next"]["argv"].index("--repo") + 1] == "up/stream"
    )
    (canonical,) = _canonical_rows(hub)
    assert (canonical.presentation, canonical.after) == (shown.comment_id, 0)


@pytest.mark.parametrize(
    ("material", "why"),
    [
        (_material(base="develop"), "マージ先"),
        (_material(config="c0"), "設定のバージョン"),
        (_material(head=OTHER), "提示したコミット"),
        # 決定 4: 工程の承認ゲートの資料（「マージ先:」「設定のバージョン:」の行が無い）は提示しない
        (f"- 見る head: `{HEAD}`\n{approval_decide.HEAD_LINE} `{HEAD}`\n", "行が無い"),
    ],
)
def test_present_refuses_a_material_that_does_not_match_now(monkeypatch, capsys, last_result, tmp_path, material, why) -> None:
    """I2（資料と提示）・決定 4: 資料の HEAD・マージ先・設定のバージョンが今と違えば、提示せず回答の経路も返さない。"""
    hub = _release_hub(monkeypatch)
    got = _present(capsys, last_result, tmp_path, material)
    assert got["status"] == "stopped" and why in got["cause"]["detail"] and "routes" not in got
    assert hub.comments_of.get(7, []) == []


@pytest.mark.parametrize("change", ["config", "base", "production"])
def test_i2_answer_refuses_when_a_fixed_value_changed_after_presenting(monkeypatch, capsys, last_result, tmp_path, change) -> None:
    """I2: HEAD が同じまま、提示の後にマージ先・設定のバージョン・本番へ反映されるかが変わると、どちらの証跡も書かない。"""
    hub = _release_hub(monkeypatch)
    got = _present(capsys, last_result, tmp_path)
    if change == "config":
        hub.files = {"main": (hub.files["main"][0], "c2")}
    elif change == "base":
        hub.pulls_of[7] = hub.pulls_of[7]._replace(base_ref="develop")
        hub.files = {**hub.files, "develop": hub.files["main"]}
    else:
        manual = merge_hub.project_text(merge_hub.strategy(deliveries="manual"))
        hub.files = {"main": (manual, "c1")}
    refused = _run(capsys, last_result, got["routes"]["approved"])
    assert refused["status"] == "stopped" and refused["cause"]["kind"] == "refused"
    assert _canonicals(hub) == [] and _copies(hub) == []


def test_i2_a_new_presentation_gets_a_new_id_and_the_old_one_cannot_be_answered(monkeypatch, capsys, last_result, tmp_path) -> None:
    """I2（提示ごとの ID）: 回答の後に設定が変わると古い資料は提示できず、作り直した資料は新しい提示の ID になり、
    古い提示への回答のコマンドは書かれない。"""
    hub = _release_hub(monkeypatch)
    first = _present(capsys, last_result, tmp_path)
    _run(capsys, last_result, first["routes"]["approved"])
    hub.files = {"main": (hub.files["main"][0], "c2")}
    assert _present(capsys, last_result, tmp_path)["status"] == "stopped"
    second = _present(capsys, last_result, tmp_path, _material(config="c2"))
    assert second["status"] == "gate" and second["routes"]["approved"]["argv"] != first["routes"]["approved"]["argv"]
    assert len(_presentations(hub)) == 2 and _ci_counts(hub) is None
    before = len(_canonicals(hub))
    assert _run(capsys, last_result, first["routes"]["rejected"])["status"] == "stopped" and len(_canonicals(hub)) == before


@pytest.mark.parametrize("change", [None, "config", "base"])
def test_i2_resume_checks_the_values_the_presentation_fixed(monkeypatch, capsys, last_result, tmp_path, change) -> None:
    """I2（打ち直しの照らし合わせ）: 写しの失敗の後にマージ先かその設定が変わると --resume は書かない。変わらなければ、元の提示が
    固定した対象と本番へ反映されるかで写しを書く。"""
    hub = _release_hub(monkeypatch, failing_posts=(merge_approval.MERGE_MARK,))
    got = _run(capsys, last_result, _present(capsys, last_result, tmp_path)["routes"]["approved"])
    hub.failing_posts = ()
    if change == "config":
        hub.files = {"main": (hub.files["main"][0], "c2")}
    elif change == "base":
        hub.pulls_of[7] = hub.pulls_of[7]._replace(base_ref="develop")
        hub.files = {**hub.files, "develop": hub.files["main"]}
    resumed = _run(capsys, last_result, got["next"])
    if change is None:
        assert resumed["outputs"]["merge_approval"] == "written"
        (copy,) = _copies(hub)
        assert copy.target.base == "main" and copy.production
    else:
        assert resumed["status"] == "stopped" and _copies(hub) == [] and len(_canonicals(hub)) == 1


def test_present_skips_only_when_the_writers_are_the_token_account(monkeypatch, capsys, last_result, tmp_path) -> None:
    """提示を省く条件（書き手）: 主体が ndf_ci_merge で、提示と回答を別のアカウントが書いていれば、同じでも提示し直す。"""
    hub = _release_hub(monkeypatch)
    _run(capsys, last_result, _present(capsys, last_result, tmp_path)["routes"]["approved"])
    assert _present(capsys, last_result, tmp_path)["status"] == "ok"
    hub.account_id = 2
    again = _present(capsys, last_result, tmp_path)
    assert again["status"] == "gate" and len(_presentations(hub)) == 2


def test_i3_answer_refuses_a_presentation_written_by_another_account(monkeypatch, capsys, last_result, tmp_path) -> None:
    """I3（提示の書き手）: 提示を token と別のアカウントが書いていれば、どちらの証跡も書かず、同じアカウントでの提示し直しを返す。"""
    hub = _release_hub(monkeypatch)
    got = _present(capsys, last_result, tmp_path)
    hub.account_id = 2
    refused = _run(capsys, last_result, got["routes"]["approved"])
    assert refused["status"] == "stopped" and "同じアカウント" in refused["cause"]["detail"]
    assert _canonicals(hub) == [] and _copies(hub) == []


def test_reask_returns_the_gate_without_a_new_comment(monkeypatch, capsys, last_result, tmp_path) -> None:
    hub = _release_hub(monkeypatch)
    _run(capsys, last_result, _present(capsys, last_result, tmp_path)["routes"]["approved"])
    count = len(hub.comments_of[7])
    reask = _present(capsys, last_result, tmp_path, MATERIAL, "--reask")
    (canonical,) = _canonical_rows(hub)
    argv = reask["routes"]["rejected"]["argv"]
    assert reask["status"] == "gate" and len(hub.comments_of[7]) == count and argv[argv.index("--after") + 1] == str(canonical.comment_id)


def test_i3_a_resent_answer_does_not_overwrite_a_later_answer(monkeypatch, capsys, last_result, tmp_path) -> None:
    """応答を失った回答の再送: 却下を挟まない再送はSSOTを増やさない。却下の後の再送は書かずに止まり、ndf ci merge が数えない。"""
    hub = _release_hub(monkeypatch)
    routes = _present(capsys, last_result, tmp_path)["routes"]
    _run(capsys, last_result, routes["approved"])
    again = _run(capsys, last_result, routes["approved"])
    assert again["status"] == "ok" and again["outputs"]["merge_approval"] == "already" and len(_canonicals(hub)) == 1
    _run(capsys, last_result, _present(capsys, last_result, tmp_path, MATERIAL, "--reask")["routes"]["rejected"])
    refused = _run(capsys, last_result, routes["approved"])
    assert refused["status"] == "stopped" and "別の回答" in refused["cause"]["detail"] and len(_canonicals(hub)) == 2
    assert _ci_counts(hub) is None


def test_i3_another_writer_or_an_mvv_answer_is_not_taken_as_the_resend(monkeypatch, capsys, last_result, tmp_path) -> None:
    """I3（打ち直しの書き手）: 問うた後に MVV 判定が同じ値を記録すると、古い --after の回答は書かない。--reask の routes なら
    新しい回答として書き、写しを作る。"""
    hub = _release_hub(monkeypatch)
    routes = _present(capsys, last_result, tmp_path)["routes"]
    _steps(capsys, last_result, "answer", "--pr", "7", "--answer", "approved", "--presented", HEAD, "--by", "mvv")
    refused = _run(capsys, last_result, routes["approved"])
    assert refused["status"] == "stopped" and "別の回答" in refused["cause"]["detail"] and _copies(hub) == []
    got = _run(capsys, last_result, _present(capsys, last_result, tmp_path, MATERIAL, "--reask")["routes"]["approved"])
    assert got["outputs"]["merge_approval"] == "written" and _ci_counts(hub) is not None


def test_i3_each_new_answer_gets_its_own_copy_and_only_the_latest_counts(monkeypatch, capsys, last_result, tmp_path) -> None:
    """I3（新しい回答）: --reask の routes で承認 → 却下 → 承認と回答すると、SSOT 3 件と別の識別子の写しが書かれ、最新の承認だけを数える。"""
    hub = _release_hub(monkeypatch)
    _run(capsys, last_result, _present(capsys, last_result, tmp_path)["routes"]["approved"])
    for value in ("rejected", "approved"):
        _run(capsys, last_result, _present(capsys, last_result, tmp_path, MATERIAL, "--reask")["routes"][value])
    copies = _copies(hub)
    assert len(_canonicals(hub)) == 3 and len({c.record_id for c in copies}) == 3
    assert _ci_counts(hub) == copies[-1]


def test_i3_a_rejection_posted_first_with_the_same_after_wins(monkeypatch, capsys, last_result, tmp_path) -> None:
    """I3（同じ --after の重なり。却下が先）: 承認の再送は書かずに止まり、ndf ci merge も present も承認と数えない。"""
    hub = _release_hub(monkeypatch)
    routes = _present(capsys, last_result, tmp_path)["routes"]
    (shown,) = _presentations(hub)
    _post_canonical(hub, "rejected", shown.comment_id, 0)
    assert _run(capsys, last_result, routes["approved"])["status"] == "stopped" and _copies(hub) == []
    assert _ci_counts(hub) is None and _present(capsys, last_result, tmp_path)["outputs"]["state"] == "rejected"


def test_i3_a_rejection_posted_between_the_approval_and_its_reread_wins(monkeypatch, capsys, last_result, tmp_path) -> None:
    """I3（承認が先で、読み直しが却下より後）: 承認の answer は投稿の後の確かめで止まり、写しを書かない。"""
    hub = _release_hub(monkeypatch)
    routes = _present(capsys, last_result, tmp_path)["routes"]
    (shown,) = _presentations(hub)
    posted = hub.rest

    def racing(method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        got = posted(method, path, payload, params)
        if method == "POST" and release_approval.TRAIL_MARK in payload["body"] and "回答: approved" in payload["body"]:
            _post_canonical(hub, "rejected", shown.comment_id, 0)
        return got

    hub.rest = racing  # type: ignore[method-assign]
    refused = _run(capsys, last_result, routes["approved"])
    assert refused["status"] == "stopped" and "別の回答" in refused["cause"]["detail"] and _copies(hub) == []
    assert _ci_counts(hub) is None


def test_i3_a_rejection_posted_after_the_approval_finished_revokes_its_copy(monkeypatch, capsys, last_result, tmp_path) -> None:
    """I3（承認が先で、読み直しも却下より先）: 承認の answer は写しを書くが、後に届いた同じ --after の却下が有効になり数えない。"""
    hub = _release_hub(monkeypatch)
    routes = _present(capsys, last_result, tmp_path)["routes"]
    (shown,) = _presentations(hub)
    assert _run(capsys, last_result, routes["approved"])["outputs"]["merge_approval"] == "written"
    rejected = _post_canonical(hub, "rejected", shown.comment_id, 0)
    assert _ci_counts(hub) is None and _present(capsys, last_result, tmp_path)["outputs"]["state"] == "rejected"
    # 質問し直しの routes は有効な却下を --after に持ち、改めた承認を数える
    reask = _present(capsys, last_result, tmp_path, MATERIAL, "--reask")["routes"]["approved"]
    assert reask["argv"][reask["argv"].index("--after") + 1] == str(rejected)
    assert _run(capsys, last_result, reask)["outputs"]["merge_approval"] == "written" and _ci_counts(hub) is not None


@pytest.mark.parametrize("value", ["approved", "rejected"])
def test_present_after_an_answer_returns_the_state_and_the_next_step(monkeypatch, capsys, last_result, tmp_path, value) -> None:
    """回答済みからの再開・条件 7（却下の後のマージ）: 承認ならマージのコマンド、却下ならマージのコマンドを返さない。"""
    _release_hub(monkeypatch)
    _run(capsys, last_result, _present(capsys, last_result, tmp_path)["routes"][value])
    again = _present(capsys, last_result, tmp_path)
    assert again["status"] == "ok" and again["outputs"]["state"] == value and again["outputs"]["repo"] == "o/r"
    assert (again.get("next") or {}).get("argv", [])[:3] == (["ndf", "ci", "merge"] if value == "approved" else [])


def test_a_rejection_with_only_manual_deliveries_is_not_an_approval(monkeypatch, capsys, last_result, tmp_path) -> None:
    """条件 7（却下の後のマージ）・写しを補うコマンドを返す条件: 手動の届け先だけの設定で、却下の結果は承認でなくマージへ進まない。
    承認なら、写しが要らないので present は写しを補うコマンドでなくマージのコマンドを返す。"""
    manual = {"main": (merge_hub.project_text(merge_hub.strategy(deliveries="manual")), "c1")}
    _release_hub(monkeypatch, files=manual)
    got = _run(capsys, last_result, _present(capsys, last_result, tmp_path)["routes"]["rejected"])
    assert got["outputs"]["state"] == "rejected" and "next" not in got
    approved = _run(capsys, last_result, _present(capsys, last_result, tmp_path, MATERIAL, "--reask")["routes"]["approved"])
    assert approved["outputs"]["merge_approval"] == "not_required"
    again = _present(capsys, last_result, tmp_path)
    assert again["next"]["argv"][:3] == ["ndf", "ci", "merge"] and "--resume" not in again["next"]["argv"]


def test_i1_a_new_presentation_on_the_same_head_drops_the_earlier_copy(monkeypatch, capsys, last_result, tmp_path) -> None:
    """I1（提示し直し）: 同じ HEAD で資料を提示し直し、新しい提示への回答がまだ無いと、前の回答の写しを数えない。"""
    hub = _release_hub(monkeypatch)
    _run(capsys, last_result, _present(capsys, last_result, tmp_path)["routes"]["approved"])
    assert _ci_counts(hub) is not None
    _present(capsys, last_result, tmp_path, _material(extra="足した判断の材料\n"))
    assert _ci_counts(hub) is None


def test_i1_a_rejection_after_an_approval_of_the_gate_route_revokes_it(monkeypatch, capsys, last_result, tmp_path) -> None:
    """I1（従来の経路の承認の後の却下）: 工程の承認ゲートの承認の後に release-steps answer で却下すると数えない。"""
    hub = _release_hub(monkeypatch)
    trail.Publisher(hub).comment(7, merge_approval.render_merge_row(_row(record="run:step:p")))
    assert _ci_counts(hub) is not None
    got = _run(capsys, last_result, _present(capsys, last_result, tmp_path)["routes"]["rejected"])
    assert got["outputs"]["merge_approval"] == "written" and _ci_counts(hub) is None


def test_i1_a_rejection_copied_later_does_not_revoke_a_later_gate_approval(monkeypatch, capsys, last_result, tmp_path) -> None:
    """I1（却下の写しを後から補う）: 却下の写しが失敗した後に工程の承認ゲートで承認し、却下の写しを補っても、その承認を数える。"""
    hub = _release_hub(monkeypatch, failing_posts=(merge_approval.MERGE_MARK,))
    got = _run(capsys, last_result, _present(capsys, last_result, tmp_path)["routes"]["rejected"])
    hub.failing_posts = ()
    gate = _row(record="run:step:p")
    trail.Publisher(hub).comment(7, merge_approval.render_merge_row(gate))
    assert _run(capsys, last_result, got["next"])["outputs"]["merge_approval"] == "written"
    counted = _ci_counts(hub)
    assert counted is not None and counted.record_id == "run:step:p"


def test_i1_a_rejection_to_another_base_does_not_revoke_the_approval_to_the_new_base(monkeypatch, capsys, last_result, tmp_path) -> None:
    """I1（マージ先を変えた後の却下）: マージ先 main への却下の後に develop へ変えて提示し直して承認すると、develop への承認を数える。"""
    hub = _release_hub(monkeypatch)
    _run(capsys, last_result, _present(capsys, last_result, tmp_path)["routes"]["rejected"])
    hub.pulls_of[7] = hub.pulls_of[7]._replace(base_ref="develop")
    hub.files = {**hub.files, "develop": (merge_hub.project_text(merge_hub.strategy(base="develop", production="develop")), "d1")}
    got = _run(capsys, last_result, _present(capsys, last_result, tmp_path, _material(base="develop", config="d1"))["routes"]["approved"])
    assert got["outputs"]["merge_approval"] == "written" and _ci_counts(hub, "develop") is not None


def test_an_mvv_answer_records_the_values_it_judged(monkeypatch, capsys, last_result) -> None:
    """MVV 判定の値の固定: --judged-base・--judged-config の値をSSOTに書く。"""
    hub = _release_hub(monkeypatch)
    got = _steps(
        capsys, last_result, "answer", "--pr", "7", "--answer", "approved", "--presented", HEAD, "--judged-base", "main",
        "--judged-config", "c1", "--by", "mvv",
    )  # fmt: skip
    (canonical,) = _canonical_rows(hub)
    assert got["status"] == "ok" and canonical.judged == release_approval.Fixed("main", False, "c1", "ndf_ci_merge")


@pytest.mark.parametrize("change", ["config", "head", "base"])
def test_an_mvv_answer_stops_as_stale_when_the_judged_values_changed(monkeypatch, capsys, last_result, change) -> None:
    """MVV 判定の値の固定: 判定の後に設定・HEAD・マージ先が変わると、SSOTを書かずに approval_stale で止まる。"""
    hub = _release_hub(monkeypatch)
    if change == "config":
        hub.files = {"main": (hub.files["main"][0], "c2")}
    elif change == "head":
        hub.pulls_of[7] = hub.pulls_of[7]._replace(head_sha=OTHER)
    else:
        hub.pulls_of[7] = hub.pulls_of[7]._replace(base_ref="develop")
        hub.files = {**hub.files, "develop": hub.files["main"]}
    got = _steps(
        capsys, last_result, "answer", "--pr", "7", "--answer", "approved", "--presented", HEAD, "--judged-base", "main",
        "--judged-config", "c1", "--by", "mvv",
    )  # fmt: skip
    assert got["status"] == "stopped" and got["cause"]["kind"] == "approval_stale" and _canonicals(hub) == []


def test_answer_by_user_needs_the_presentation_and_the_previous_answer(monkeypatch, capsys, last_result) -> None:
    _release_hub(monkeypatch)
    got = _steps(capsys, last_result, "answer", "--pr", "7", "--answer", "approved", "--presented", HEAD, "--by", "user")
    assert got["status"] == "stopped" and got["cause"]["kind"] == "invalid"


def test_fixed_mismatch_names_the_lines_that_differ() -> None:
    fixed = release_approval.Fixed("main", True, "c1", "workflow")
    assert release_approval.fixed_mismatch(fixed, fixed) == []
    now = fixed._replace(base="develop", merger="workflow_dispatch")
    assert release_approval.fixed_mismatch(fixed, now) == [release_approval.BASE_LINE, release_approval.MERGER_LINE]


def test_answer_chain_keeps_a_child_of_the_latest_after_a_late_sibling() -> None:
    """規則 2 の例: A、A の子 B、A と同じ親 C の順なら B。B の子 D があれば D。"""
    shown = release_approval.Presentation(1, HEAD, "m" * 64, True, 1, 1, False)
    a, b, c, d = _answers(("approved", 2), ("rejected", 3), ("rejected", 4), ("approved", 5))
    chain = [a._replace(after=0), b._replace(after=2), c._replace(after=0), d._replace(after=3)]
    got = release_approval.answer_chain(chain, shown)
    assert got.latest is not None and got.latest.comment_id == 5


# --- #4795 の Task 9: キューに入った後の却下（条件 7） ----------------------------------------------------------------------


def _queued(hub: merge_hub.MergeHub) -> None:
    hub.pulls_of[7] = hub.pulls_of[7]._replace(queued=True)
    hub.entries[7] = merge_hub.iso(hub.now)


def test_a_rejection_takes_a_queued_pull_out_of_the_queue(monkeypatch, capsys, last_result, tmp_path) -> None:
    """却下の `answer` は、SSOT を書いた後に PR をマージキューから外し、外す意図と結果を記録する。REST の PR の既定の
    `queued` が偽でも外す（キューにあるかは外す前の照会で読む）。"""
    hub = _release_hub(monkeypatch)
    _queued(hub)
    got = _presented_answer(capsys, last_result, tmp_path, "rejected")
    assert got["status"] == "ok" and got["outputs"]["dequeue"] == "removed" and got["outputs"]["state"] == "rejected"
    assert hub.dequeued == [7] and not hub.pulls_of[7].queued
    bodies = [c.body for c in hub.comments_of[7]]
    assert any(merge_approval.DEQUEUE_MARK in b for b in bodies) and any(merge_approval.DEQUEUE_RESULT_MARK in b for b in bodies)


def test_a_rejection_still_dequeues_when_the_copy_fails(monkeypatch, capsys, last_result, tmp_path) -> None:
    """却下の写しの投稿が失敗しても、キューからは外れ、`merge_approval: failed` と `dequeue: removed` が並ぶ。"""
    hub = _release_hub(monkeypatch, failing_posts=(merge_approval.MERGE_MARK,))
    _queued(hub)
    got = _presented_answer(capsys, last_result, tmp_path, "rejected")
    assert got["status"] == "stopped" and got["outputs"]["merge_approval"] == "failed" and got["outputs"]["dequeue"] == "removed"
    assert not hub.pulls_of[7].queued


def test_a_failed_dequeue_returns_the_resume_and_present_hands_it_over(monkeypatch, capsys, last_result, tmp_path) -> None:
    """外す要求が失敗すると `next` に却下への `answer --resume` を返す。セッションを入れ替えて `present` を打ち直しても同じ
    `--resume` が返り、それを打つと PR がキューから外れる。"""
    hub = _release_hub(monkeypatch, dequeue_fails=True)
    _queued(hub)
    got = _presented_answer(capsys, last_result, tmp_path, "rejected")
    assert got["status"] == "stopped" and got["outputs"]["dequeue"] == "failed" and "--resume" in got["next"]["argv"]
    again = _present(capsys, last_result, tmp_path)
    assert again["status"] == "ok" and again["outputs"]["state"] == "rejected" and again["next"]["argv"] == got["next"]["argv"]
    hub.dequeue_fails = False
    done = _run(capsys, last_result, again["next"])
    assert done["outputs"]["dequeue"] == "removed" and not hub.pulls_of[7].queued


def test_present_hands_over_a_queued_rejection_after_the_config_changed(monkeypatch, capsys, last_result, tmp_path) -> None:
    """資料の照らし合わせで止まる場合の却下の再開: 外す要求が失敗した後にマージ先の設定が変わっても、古い設定の資料の `present`
    は止まらずに却下への `--resume` を返す。"""
    hub = _release_hub(monkeypatch, dequeue_fails=True)
    _queued(hub)
    _presented_answer(capsys, last_result, tmp_path, "rejected")
    text, _ = hub.files["main"]
    hub.files["main"] = (text, "c2")
    again = _present(capsys, last_result, tmp_path)
    assert again["status"] == "ok" and again["outputs"]["state"] == "rejected" and "--resume" in again["next"]["argv"]


def test_a_rejection_resume_keeps_an_entry_of_a_later_approval(monkeypatch, capsys, last_result, tmp_path) -> None:
    """却下より後の承認でキューに入った PR は、先の却下の `--resume` が外さず `superseded`。"""
    hub = _release_hub(monkeypatch, dequeue_fails=True)
    _queued(hub)
    rejected = _presented_answer(capsys, last_result, tmp_path, "rejected")
    hub.dequeue_fails = False
    reasked = _present(capsys, last_result, tmp_path, MATERIAL, "--reask")
    _steps(capsys, last_result, *reasked["routes"]["approved"]["argv"][2:], "--by", "user")
    done = _run(capsys, last_result, rejected["next"])
    # 外す変更を送ったのは、失敗した最初の 1 回だけ
    assert done["outputs"]["dequeue"] == "superseded" and hub.pulls_of[7].queued and hub.dequeued == [7]


def test_a_rejection_after_the_queue_merged_says_it_cannot_be_undone(monkeypatch, capsys, last_result, tmp_path) -> None:
    """外す前にキューがマージを終えていたら、`answer` は戻せないことを理由に書いて止まる（却下は記録する）。"""
    hub = _release_hub(monkeypatch)
    shown = _present(capsys, last_result, tmp_path)
    hub.pulls_of[7] = hub.pulls_of[7]._replace(merged=True)
    got = _steps(capsys, last_result, *shown["routes"]["rejected"]["argv"][2:], "--by", "user")
    assert got["status"] == "stopped" and "キューから外す前にマージされました" in got["cause"]["detail"]


# --- #4795 の Task 14: 返すマージのコマンドの引数と、キューから外せなかった失敗の種類 ---------------------------------------


def _settings(commit: str = "squash", required: tuple[str, ...] = ("pytest", "lint"), **merge: Any) -> dict[str, Any]:
    """マージ先の `.ndf/project.json`（`merge.commit` と `ci.required_checks` を持つ）の `files`。"""
    got = section("web-trunk")
    got["merge"] = {**got["merge"], "commit": commit, **merge}
    project = {"version": 1, "branch_strategy": got, "ci": {"required_checks": list(required)}}
    return {"main": (json.dumps(project), "c1")}


def _merge_argv(*extra: str) -> list[str]:
    head = ["ndf", "ci", "merge", "--repo", "o/r", "--pr", "7", "--approved-head", HEAD, "--approved-base", "main"]
    return [*head, *extra]


def _bound_argv(hub: merge_hub.MergeHub, *extra: str) -> list[str]:
    """最新の提示と最新の回答に結び付いたマージのコマンド（`extra` は `--method` より後ろ）。"""
    shown, answered = _presentations(hub)[-1], _canonical_rows(hub)[-1]
    bound = ["--approved-config", "c1", "--presentation", str(shown.comment_id), "--approval", str(answered.comment_id)]
    return _merge_argv(*bound, *extra)


# マージ先の設定に ci.no_checks_seconds が無ければ、チェックの一覧が空のまま待つ上限は上限の設定の既定値まで解いて渡す
REQUIRED_ARGS = (
    "--method", "squash", "--require-method", "--required", "pytest", "--required", "lint", "--budget", "3600",
    "--no-checks", repr(ci.no_checks_limit_of(None)),
)  # fmt: skip


def test_the_merge_command_carries_the_presented_values_and_the_merge_target_settings(monkeypatch, capsys, last_result, tmp_path) -> None:
    """条件 5: answer と回答済みの present が返すマージのコマンドは、提示した設定のバージョン・提示・回答の ID と、マージ先の
    設定の merge.commit・ci.required_checks と、ci_budget の既定を持つ。"""
    hub = _release_hub(monkeypatch, files=_settings())
    got = _presented_answer(capsys, last_result, tmp_path)
    assert got["next"]["argv"] == _bound_argv(hub, *REQUIRED_ARGS)
    assert _present(capsys, last_result, tmp_path)["next"]["argv"] == got["next"]["argv"]


def test_the_merge_command_omits_the_checks_and_the_budget_without_required_checks(monkeypatch, capsys, last_result, tmp_path) -> None:
    hub = _release_hub(monkeypatch, files=_settings("merge", ()))
    got = _presented_answer(capsys, last_result, tmp_path)
    assert got["next"]["argv"] == _bound_argv(hub, "--method", "merge", "--require-method")


def test_the_merge_command_after_a_resumed_copy_carries_the_same_values(monkeypatch, capsys, last_result, tmp_path) -> None:
    hub = _release_hub(monkeypatch, files=_settings(), failing_posts=(merge_approval.MERGE_MARK,))
    got = _presented_answer(capsys, last_result, tmp_path)
    hub.failing_posts = ()
    assert _run(capsys, last_result, got["next"])["next"]["argv"] == _bound_argv(hub, *REQUIRED_ARGS)


def test_the_merge_command_of_an_mvv_answer_has_no_presentation_to_bind(monkeypatch, capsys, last_result) -> None:
    """MVV 判定の回答は提示を指さないので、結び付けの 3 つの引数を持たない（方式と必須のチェックは持つ）。"""
    _release_hub(monkeypatch, files=_settings())
    got = _steps(capsys, last_result, "answer", "--pr", "7", "--answer", "approved", "--presented", HEAD, "--by", "mvv")
    assert got["next"]["argv"] == _merge_argv(*REQUIRED_ARGS)


@pytest.mark.parametrize("cause", ["transient", "permission", "other"])
def test_a_failed_dequeue_returns_the_cause(monkeypatch, capsys, last_result, tmp_path, cause) -> None:
    """条件 7: 却下で PR をキューから外せないとき、answer と answer --resume が失敗の種類を outputs.dequeue_cause で返す。"""
    hub = _release_hub(monkeypatch, dequeue_fails=True, dequeue_cause=cause)
    _queued(hub)
    got = _presented_answer(capsys, last_result, tmp_path, "rejected")
    assert got["outputs"]["dequeue"] == "failed" and got["outputs"]["dequeue_cause"] == cause
    again = _run(capsys, last_result, got["next"])
    assert again["outputs"]["dequeue_cause"] == cause and "next" not in again
    hub.dequeue_fails = False
    done = _run(capsys, last_result, got["next"])
    assert done["outputs"]["dequeue"] == "removed" and "dequeue_cause" not in done["outputs"]


def test_a_dequeue_stopped_by_a_limit_returns_the_wait(monkeypatch, capsys, last_result, tmp_path) -> None:
    """上限で外せないときは、打ち直すまでの秒を cause.retry_after で返す（稼働状況に現れない失敗）。"""
    hub = _release_hub(monkeypatch, dequeue_fails=True, dequeue_cause="transient", dequeue_retry_after=60.0)
    _queued(hub)
    got = _presented_answer(capsys, last_result, tmp_path, "rejected")
    assert got["cause"]["retry_after"] == 60.0
    assert _run(capsys, last_result, got["next"])["cause"]["retry_after"] == 60.0
