"""#5119: まとめの PR（上げる単位が無いまとめたリリースの承認の対象）を、版数を変えないことを確かめてからマージする。

本物の git（`origin` と、PR の HEAD を置く `refs/pull/<番号>/head`）と、偽の GitHub で、`Lander`・`cmd_merge`・キューの検査を通す。
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import git_sandbox
import pytest

from ndf import ci_queue
from ndf.adapters import ci
from ndf.adapters import git as git_mod
from ndf.adapters.github import Authored
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import approval_decide, land, tagging, trail
from ndf.domains.release import cli as release_cli

from ._fakes import FakeHub, commit_files, pull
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
    updated: list[tuple[str, str, str]] = field(default_factory=list)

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


def _lander(hub: FakeHub, work: Path, method: str = "strict", **kw: Any) -> land.Lander:
    sec = {**TRUNK_PLUGIN, "merge": {**TRUNK_PLUGIN["merge"], "method": method}}

    def wait(reader: Any, budget: float) -> Any:
        return ci.WatchResult(ci.Reading([], [], [], [], [], [], True), 1, 0.0, 0.0)

    return land.Lander(hub, Strategy(sec), 60.0, wait=wait, repo_git=git_mod.Git(work), **{"remote": "origin", **kw})


def _setup(tmp_path: Path, files: dict[str, str], ref: str = BUNDLE) -> tuple[_Hub, Path, str, str]:
    work, tip, head = _bundle_pull_head(tmp_path, files)
    hub = _Hub(pulls={7: pull(head=head, ref=ref)}, comments_of={7: _asked(head)}, tip=tip, origin=tmp_path / "origin.git")
    hub.responses[("GET", "/repos/o/r/rules/branches/main")] = []
    hub.responses[("GET", f"/repos/o/r/git/commits/{head}")] = {"tree": {"sha": "t" * 40}}
    hub.responses[("POST", "/repos/o/r/git/commits")] = {"sha": "d" * 40}
    return hub, work, tip, head


def _updated(hub: FakeHub) -> bool:
    return any(m == "UPDATE_REF" for m, _, _ in hub.requests)


def test_issue_5119_bundle_pull_that_keeps_the_versions_is_fast_forwarded_without_a_branch_name_check(tmp_path: Path) -> None:
    """受け入れ条件 3: 版数を変えないまとめの PR は、ブランチ名の検査（リリースブランチの書式）で拒まれずに、確かめた先頭からの早送りで入る。"""
    hub, work, tip, head = _setup(tmp_path, {"issues/a.md": "a\n"})
    done = _lander(hub, work).land(7)
    assert done.merged and done.production_sha == "d" * 40 and hub.merged == []
    made = next(p for m, path, p in hub.requests if (m, path) == ("POST", "/repos/o/r/git/commits"))
    assert made["parents"] == [tip, head]


def test_issue_5119_bundle_pull_that_changes_a_version_is_refused_before_merging(tmp_path: Path) -> None:
    """公開は版数の変化でタグを作る。まとめの PR が版数を変えるなら、リリース記録を書かないまとめの PR のまま入れない。"""
    bump = json.dumps({"name": "b", "version": "9.9.9"})
    hub, work, _, _ = _setup(tmp_path, {"pb/.claude-plugin/plugin.json": bump})
    done = _lander(hub, work).land(7)
    assert not done.merged and done.kind == "refused" and "版数を変えている" in done.detail and "b: 9.9.9" in done.detail
    assert not _updated(hub) and hub.merged == []


def test_issue_5119_bundle_pull_that_registers_a_plugin_with_its_version_is_refused(tmp_path: Path) -> None:
    """マーケットプレイスの登録へ新しいプラグインを足し、その初期の版数を持つまとめの PR は、マージ結果の登録から単位を作るので拒まれる。"""
    manifest = {"plugins": [{"name": "a", "source": "./pa"}, {"name": "b", "source": "./pb"}, {"name": "c", "source": "./pc"}]}
    files = {
        ".claude-plugin/marketplace.json": json.dumps(manifest),
        "pc/.claude-plugin/plugin.json": json.dumps({"name": "c", "version": "0.0.1"}),
    }
    hub, work, _, _ = _setup(tmp_path, files)
    done = _lander(hub, work).land(7)
    assert not done.merged and "c: 0.0.1" in done.detail and not _updated(hub)


def test_issue_5119_bundle_pull_is_not_judged_by_the_pull_head_alone(tmp_path: Path) -> None:
    """組み立ての後に本番ブランチだけが版上げされても、版数のファイルに触れないまとめの PR はマージされる（PR の HEAD と本番の先頭を
    直接比べると、本番だけの版上げを PR の変更と数えて拒む）。"""
    hub, work, _, head = _setup(tmp_path, {"issues/a.md": "a\n"})
    git_sandbox.sh(work, "switch", "-q", "-c", "ahead", "origin/main")
    commit_files(work, {"pa/.claude-plugin/plugin.json": json.dumps({"name": "a", "version": "1.0.1"})}, "本番だけの版上げ")
    git_sandbox.sh(work, "push", "-q", "origin", "ahead:main")
    ahead = git_sandbox.sh(work, "rev-parse", "HEAD").strip()
    # 確かめは、本番ブランチの先頭と PR の HEAD をマージしたツリーを、先頭と比べる（`_gate` の head を含むかの確かめは別）
    assert _lander(hub, work)._bundle_drift(hub.pulls[7], ahead) is None
    # 比べる相手を PR の HEAD にすると、本番だけの版上げが PR の変更に見えて拒まれる（この確かめはそうしない）
    assert tagging.bundle_drift(git_mod.Git(work), "o/r", head, ahead) != []


def test_issue_5119_head_or_production_moved_during_the_check_is_refused(tmp_path: Path) -> None:
    """取得した PR の HEAD が `pull.head_sha` と、本番ブランチの先頭が確かめた先頭と違えば、マージせずに打ち直す。"""
    hub, work, tip, head = _setup(tmp_path, {"issues/a.md": "a\n"})
    git_sandbox.sh(work, "switch", "-q", "-c", "later", head)
    later = commit_files(work, {"issues/b.md": "b\n"}, "積まれたコミット")
    git_sandbox.sh(work, "push", "-q", "-f", "origin", f"{later}:refs/pull/7/head")
    done = _lander(hub, work).land(7)
    assert not done.merged and "動いた" in done.detail and not _updated(hub)
    git_sandbox.sh(work, "push", "-q", "-f", "origin", f"{head}:refs/pull/7/head")
    hub.tip = "e" * 40  # `_gate` が読んだ先頭と、取得した本番ブランチの先頭が違う
    done = _lander(hub, work).land(7)
    assert not done.merged and "動いた" in done.detail and not _updated(hub)


def test_issue_5119_conflicting_bundle_pull_is_refused(tmp_path: Path) -> None:
    """本番ブランチと衝突するまとめの PR は、版数を読まずに拒む。"""
    hub, work, _, _ = _setup(tmp_path, {"issues/a.md": "pr\n"})
    git_sandbox.sh(work, "switch", "-q", "-c", "ahead", "origin/main")
    commit_files(work, {"issues/a.md": "main\n"}, "本番も同じファイルを変えた")
    git_sandbox.sh(work, "push", "-q", "origin", "ahead:main")
    hub.tip = git_sandbox.sh(work, "rev-parse", "HEAD").strip()
    done = _lander(hub, work).land(7)
    assert not done.merged and "衝突" in done.detail and "issues/a.md" in done.detail and not _updated(hub)


def test_issue_5119_the_remote_is_the_declared_one_not_origin(tmp_path: Path) -> None:
    """取得は設定のリモートから行う（`origin` を決め打ちしない）。"""
    hub, work, _, _ = _setup(tmp_path, {"issues/a.md": "a\n"})
    git_sandbox.sh(work, "remote", "rename", "origin", "upstream")
    assert _lander(hub, work, remote="upstream").land(7).merged
    done = _lander(hub, work, remote="origin").land(7)
    assert not done.merged and "取得できない" in done.detail


def test_issue_5119_direct_bundle_pull_is_fast_forwarded_or_refused(tmp_path: Path) -> None:
    """`direct`: GitHub のマージの API は PR の HEAD しか確かめず、確かめた後に本番ブランチが進んでも止められない。まとめの PR は
    早送りで入れ（`beforeOid` が先頭を確かめる）、head が先頭を含まなければ拒む。"""
    hub, work, tip, head = _setup(tmp_path, {"issues/a.md": "a\n"})
    done = _lander(hub, work, "direct").land(7)
    assert done.merged and hub.merged == [] and any(m == "UPDATE_REF" for m, _, _ in hub.requests)
    hub, work, _, _ = _setup(tmp_path / "again", {"issues/a.md": "a\n"})
    hub.behind = 1
    done = _lander(hub, work, "direct").land(7)
    assert not done.merged and "direct" in done.detail and hub.merged == [] and not _updated(hub)


def test_issue_5119_bundle_branch_name_is_refused_when_the_setting_does_not_bundle(tmp_path: Path) -> None:
    """ブランチ名がまとめの書式でも、設定が対象外（`merge.commit` が squash）なら、記録を省く例外を効かせずに拒む。"""
    hub, work, _, _ = _setup(tmp_path, {"issues/a.md": "a\n"})
    sec = {**TRUNK_PLUGIN, "merge": {**TRUNK_PLUGIN["merge"], "method": "strict", "commit": "squash"}}
    done = land.Lander(hub, Strategy(sec), 60.0, repo_git=git_mod.Git(work), remote="origin").land(7)
    assert not done.merged and done.kind == "refused" and "merge.commit" in done.detail and not _updated(hub)


def test_issue_5119_bundle_pull_writes_no_release_record_but_a_regular_pull_does(tmp_path: Path) -> None:
    """`--approval` 付きでも、まとめの PR ではリリース記録を書かない（注入された関数も呼ばない）。版上げの PR では書く。"""
    hub, work, _, _ = _setup(tmp_path, {"issues/a.md": "a\n"})
    calls: list[int] = []

    def record(p: Any, sha: Any) -> None:
        calls.append(p.number)

    lander = _lander(hub, work, approval=2, record=record)
    assert lander._record_release(hub.pulls[7], "d" * 40) is None and calls == []
    release_pull = pull(number=8, ref="release/v1.0.1")
    assert lander._record_release(release_pull, "d" * 40) is None and calls == [8]


def _merge_args() -> argparse.Namespace:
    return argparse.Namespace(repo="o/r", root=".", pr=7, approval=None, budget=60.0)


@pytest.mark.parametrize(
    ("ref", "commit", "records"),
    [("release/bundle-12", "merge", False), ("release/v1.0.1", "merge", True), ("release/bundle-12", "squash", True)],
)
def test_issue_5119_cmd_merge_records_only_for_a_release_pull(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, ref: str, commit: str, records: bool
) -> None:
    """`outputs.records`: 版上げの PR では真、対象の設定のまとめの PR では偽。対象外の設定（squash）のまとめの書式の PR は真のまま
    （ブランチ名だけでまとめの PR と決めない）。"""
    sec = {**TRUNK_PLUGIN, "merge": {**TRUNK_PLUGIN["merge"], "commit": commit}}
    hub = FakeHub(pulls={7: pull(ref=ref)})
    hub.files = {"main": (json.dumps({"version": 1, "branch_strategy": sec}), "c1")}
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: hub)
    monkeypatch.setattr(release_cli, "_committed_remote", lambda args: "origin")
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
    hub, _, group = _group(tmp_path, {"issues/a.md": "a\n"})
    asked: list[str] = []
    _source(monkeypatch, tmp_path, asked)
    assert ci_queue.bundle_refusal(hub, "main", BUNDLE, group) is None and asked == ["o/r"]


def test_issue_5119_queue_check_fails_a_bundle_group_that_changes_a_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """グループのコミットとその第 1 親で版数が変われば失敗にする（第 1 親でなく `merge_group.base_sha` と比べると、同じグループの先の
    項目の版上げを数えて、版数を変えないまとめの PR も落とす）。"""
    bump = json.dumps({"name": "b", "version": "9.9.9"})
    hub, _, group = _group(tmp_path, {"pb/.claude-plugin/plugin.json": bump})
    _source(monkeypatch, tmp_path, [])
    got = ci_queue.bundle_refusal(hub, "main", BUNDLE, group)
    assert got is not None and "b: 9.9.9" in got


def test_issue_5119_queue_check_fetches_nothing_for_a_regular_entry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """まとめの PR でない項目（版上げの PR・スプリントの PR）と、設定が対象外のまとめの書式の項目では、何も取得しない。"""
    hub, _, group = _group(tmp_path, {"issues/a.md": "a\n"})
    asked: list[str] = []
    _source(monkeypatch, tmp_path, asked)
    assert ci_queue.bundle_refusal(hub, "main", "release/v1.0.1", group) is None
    assert ci_queue.bundle_refusal(hub, "main", "feat/12", group) is None
    squash = {**TRUNK_PLUGIN, "merge": {**TRUNK_PLUGIN["merge"], "commit": "squash"}}
    monkeypatch.setattr(ci_queue, "_base_strategy", lambda hub, base: Strategy(squash))
    assert ci_queue.bundle_refusal(hub, "main", BUNDLE, group) is None
    assert asked == []


def test_issue_5119_queue_check_fails_when_the_group_cannot_be_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """確かめられないことは失敗にする（取得できないグループを通さない）。"""
    hub, _, _ = _group(tmp_path, {"issues/a.md": "a\n"})
    _source(monkeypatch, tmp_path, [])
    got = ci_queue.bundle_refusal(hub, "main", BUNDLE, "e" * 40)
    assert got is not None and "確かめられない" in got
