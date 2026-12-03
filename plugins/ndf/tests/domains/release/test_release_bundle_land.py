"""#5119: まとめの PR（上げる単位が無いまとめたリリースの承認の対象）を、版数を変えないことを確かめてからマージする。

まとめの PR は `merge-queue` の設定だけで入れ、版数はキューの検査（`ndf ci queue-check`）がグループのコミットで確かめる（PR 5197）。
偽の GitHub で `Lander`・`cmd_merge` を、本物の git（`origin` と、PR の HEAD を置く `refs/pull/<番号>/head`）でキューの検査を通す。
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import git_sandbox
import pytest

from ndf import ci_queue
from ndf.adapters.github import Authored
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import approval_decide, land, trail
from ndf.domains.release import cli as release_cli

from ._fakes import FakeHub, pull
from .test_release_assemble_pulls import TRUNK_PLUGIN, _trunk_origin

MAT = trail.material_digest("資料")
BUNDLE = "release/bundle-12"


def _bundle_pull_head(tmp_path: Path, files: dict[str, str]) -> tuple[Path, str, str]:
    """スプリントの PR #12（`files` を変える）を main へマージしたまとめのブランチを `refs/pull/7/head` に置く。
    返すのは clone・main の先頭・まとめのブランチの先頭。"""
    work, heads = _trunk_origin(tmp_path, {12: files})
    tip = git_sandbox.sh(work, "rev-parse", "origin/main").strip()
    git_sandbox.sh(work, "switch", "-q", "-c", BUNDLE, "origin/main")
    git_sandbox.sh(work, "merge", "-q", "--no-ff", heads[12], "-m", "Merge pull request #12 from o/feat/12")
    head = git_sandbox.sh(work, "rev-parse", "HEAD").strip()
    git_sandbox.sh(work, "push", "-q", "origin", f"{head}:refs/pull/7/head", f"{head}:refs/heads/{BUNDLE}")
    git_sandbox.sh(work, "switch", "-q", "--detach", tip)
    return work, tip, head


@dataclass
class _Hub(FakeHub):
    """本番ブランチ（main）の先頭と、head が先頭を含むかを返す偽物。"""

    tip: str = ""
    behind: int = 0

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        if method == "GET" and path == "/repos/o/r/branches/main":
            return {"commit": {"sha": self.tip}}
        if method == "GET" and path.startswith("/repos/o/r/compare/"):
            return {"merge_base_commit": {"sha": self.tip}, "behind_by": self.behind}
        if method == "GET" and "/contents/" in path:
            return None
        return super().rest(method, path, payload, params)


def _asked(sha: str) -> list[Authored]:
    shown = Authored("octocat", "OWNER", approval_decide.render_request("資料", sha, MAT))
    return [shown, Authored("octocat", "OWNER", approval_decide.render_trail("approved", sha, trail.USER_BY, MAT))]


def _strategy(method: str = "merge-queue", commit: str = "merge") -> Strategy:
    return Strategy({**TRUNK_PLUGIN, "merge": {**TRUNK_PLUGIN["merge"], "method": method, "commit": commit}})


def _setup(tmp_path: Path, files: dict[str, str], ref: str = BUNDLE) -> tuple[_Hub, Path, str, str]:
    work, tip, head = _bundle_pull_head(tmp_path, files)
    hub = _Hub(pulls={7: pull(head=head, ref=ref)}, comments_of={7: _asked(head)}, tip=tip, origin=tmp_path / "origin.git")
    hub.responses[("GET", "/repos/o/r/rules/branches/main")] = []
    return hub, work, tip, head


def _updated(hub: FakeHub) -> bool:
    return any(m == "UPDATE_REF" for m, _, _ in hub.requests)


def test_issue_5119_bundle_pull_in_a_queue_setting_skips_the_branch_name_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """受け入れ条件 3: `merge-queue` の設定のまとめの PR は、ブランチ名の検査（リリースブランチの書式）で拒まれずに入れる手順へ進む
    （版数はキューの検査がグループのコミットで確かめる）。"""
    hub = _Hub(pulls={7: pull(ref=BUNDLE)})
    entered: list[int] = []
    monkeypatch.setattr(
        land.Lander, "_land_production", lambda self, p, deadline: entered.append(p.number) or land.Landed(True, None, "ok")
    )
    assert land.Lander(hub, _strategy(), 60.0).land(7).merged and entered == [7]


@pytest.mark.parametrize(
    ("method", "commit", "why"),
    [("strict", "merge", "merge-queue"), ("direct", "merge", "merge-queue"), ("merge-queue", "squash", "merge.commit")],
)
def test_pr_5197_bundle_branch_name_is_refused_when_the_setting_does_not_bundle(method: str, commit: str, why: str) -> None:
    """ブランチ名がまとめの書式でも、設定が対象外なら、記録を省く例外を効かせずに拒む。PR 5197 の r1-6・r1-7・r1-21: `strict`・`direct` は
    本番ブランチの先頭と PR の HEAD を入るときに両方固定できないので、まとめの PR を入れない。"""
    hub = _Hub(pulls={7: pull(ref=BUNDLE)})
    done = land.Lander(hub, _strategy(method, commit), 60.0).land(7)
    assert not done.merged and done.kind == "refused" and why in done.detail
    assert not _updated(hub) and hub.merged == []


def test_issue_5119_bundle_pull_writes_no_release_record_but_a_regular_pull_does() -> None:
    """`--approval` 付きでも、まとめの PR ではリリース記録を書かない（注入された関数も呼ばない）。版上げの PR では書く。PR 5197 の
    r1-20: 入れた後に設定を変えて打ち直しても（対象外の設定でも）、まとめの書式の PR では書かない（名前から版数を読めない）。"""
    calls: list[int] = []

    def record(p: Any, sha: Any) -> None:
        calls.append(p.number)

    for strategy in (_strategy(), _strategy("merge-queue", "squash")):
        lander = land.Lander(_Hub(), strategy, 60.0, approval=2, record=record)
        assert lander._record_release(pull(ref=BUNDLE), "d" * 40) is None and calls == []
    release_pull = pull(number=8, ref="release/v1.0.1")
    assert land.Lander(_Hub(), _strategy(), 60.0, approval=2, record=record)._record_release(release_pull, "d" * 40) is None
    assert calls == [8]


def _merge_args() -> argparse.Namespace:
    return argparse.Namespace(repo="o/r", root=".", pr=7, approval=None, budget=60.0)


@pytest.mark.parametrize(
    ("ref", "commit", "records"),
    [("release/bundle-12", "merge", False), ("release/v1.0.1", "merge", True), ("release/bundle-12", "squash", False)],
)
def test_issue_5119_cmd_merge_records_only_for_a_release_pull(
    monkeypatch: pytest.MonkeyPatch, ref: str, commit: str, records: bool
) -> None:
    """`outputs.records`: 版上げの PR では真、まとめの書式の PR では偽。入れた後に設定を変えて打ち直しても偽のまま（PR 5197 の r1-20。
    まとめの書式の名前からは版数を読めず、記録はどの設定でも書けない。対象外の設定のまとめの書式の PR は `Lander` が入れずに拒む）。"""
    sec = {**TRUNK_PLUGIN, "merge": {**TRUNK_PLUGIN["merge"], "commit": commit}}
    hub = FakeHub(pulls={7: pull(ref=ref)})
    hub.files = {"main": (json.dumps({"version": 1, "branch_strategy": sec}), "c1")}
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: hub)
    monkeypatch.setattr(land.Lander, "land", lambda self, number: land.Landed(True, None, "ok", production_sha="d" * 40))
    got = release_cli.cmd_merge(_merge_args())
    assert got["outputs"]["records"] is records


# --- キューの検査（merge-queue はグループのコミットで確かめる） ---------------------------------------------------


def _group(tmp_path: Path, files: dict[str, str]) -> tuple[_Hub, Path, str]:
    """main へまとめの PR を入れたグループのコミット（第 1 親が main の先頭）を `gh-readonly-queue/...` に置く。"""
    hub, work, tip, head = _setup(tmp_path, files)
    git_sandbox.sh(work, "switch", "-q", "--detach", tip)
    git_sandbox.sh(work, "merge", "-q", "--no-ff", head, "-m", "Merge pull request #7 from o/release/bundle-12")
    group = git_sandbox.sh(work, "rev-parse", "HEAD").strip()
    git_sandbox.sh(work, "push", "-q", "origin", f"{group}:refs/heads/gh-readonly-queue/main/pr-7-{head}")
    hub.responses[("GET", "/repos/o/r/rules/branches/main")] = []
    return hub, work, group


def _source(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, asked: list[str]) -> None:
    def source(repo: str) -> str:
        asked.append(repo)
        return str(tmp_path / "origin.git")

    monkeypatch.setattr(ci_queue, "_group_source", source)
    monkeypatch.setattr(ci_queue, "_group_env", lambda: {})


def test_issue_5119_queue_check_passes_a_bundle_group_that_keeps_the_versions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """版数を変えないまとめの PR のグループは通る。設定はグループの第 1 親から読み、GitHub へ照会しない（PR 5197 の r1-10・r1-11）。
    呼び手の `GIT_DIR` を引き継がず、一時のリポジトリだけを書く（PR 5197 の r1-13）。"""
    hub, work, group = _group(tmp_path, {"issues/a.md": "a\n"})
    asked: list[str] = []
    _source(monkeypatch, tmp_path, asked)
    monkeypatch.setenv("GIT_DIR", str(work / ".git"))
    before = len(hub.requests)
    assert ci_queue.bundle_refusal(hub, BUNDLE, group) is None and asked == ["o/r"]
    assert len(hub.requests) == before and not (work / ".git" / "shallow").exists()


def test_issue_5119_queue_check_fails_a_bundle_group_that_changes_a_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """グループのコミットとその第 1 親で版数が変われば失敗にする（第 1 親でなく `merge_group.base_sha` と比べると、同じグループの先の
    項目の版上げを数えて、版数を変えないまとめの PR も落とす）。"""
    bump = json.dumps({"name": "b", "version": "9.9.9"})
    hub, _, group = _group(tmp_path, {"pb/.claude-plugin/plugin.json": bump})
    _source(monkeypatch, tmp_path, [])
    got = ci_queue.bundle_refusal(hub, BUNDLE, group)
    assert got is not None and "b: 9.9.9" in got


def test_issue_5119_queue_check_fetches_nothing_for_a_regular_entry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """まとめの PR でない項目（版上げの PR・スプリントの PR）では、何も取得しない。"""
    hub, _, group = _group(tmp_path, {"issues/a.md": "a\n"})
    asked: list[str] = []
    _source(monkeypatch, tmp_path, asked)
    assert ci_queue.bundle_refusal(hub, "release/v1.0.1", group) is None
    assert ci_queue.bundle_refusal(hub, "feat/12", group) is None
    assert asked == []


def test_issue_5119_queue_check_fails_when_the_group_cannot_be_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """確かめられないことは失敗にする（取得できないグループを通さない）。"""
    hub, _, _ = _group(tmp_path, {"issues/a.md": "a\n"})
    _source(monkeypatch, tmp_path, [])
    got = ci_queue.bundle_refusal(hub, BUNDLE, "e" * 40)
    assert got is not None and "確かめられない" in got
