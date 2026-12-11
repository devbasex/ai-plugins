"""まとめたリリースの結果の確かめ（`release-steps records --landed`。#4304）。"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path

import git_sandbox
import pytest

from ndf.adapters import git as git_mod
from ndf.domains.release import bundle_landed, names_decide, record, record_decide
from ndf.domains.release import cli as release_cli
from ndf.domains.release import version_store as store_mod
from ndf.domains.release.acceptance_record import github_issues

from ._fakes import clone, commit_files, init_repo, strategy
from .test_release_record import COMMITS, MERGE, RELEASE, VERSION, _closed_by_squash, _commit, _hub, _included_hub


# --- #4304: まとめたリリースの結果の確かめ（records --landed） -----------------------------------------------


def _landed_cli(tmp_path, monkeypatch, capsys, hub, number, *extra):
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: hub)
    monkeypatch.setattr(release_cli, "_strategy", lambda args: strategy("plugin"))
    code = release_cli.main(["records", "--root", str(tmp_path), "--pr", str(number), "--landed", *extra])
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


@pytest.mark.parametrize("holders", [[], [11], [3, 11, 12]])
def test_4304_records_landed_returns_the_version_the_included_pulls_and_the_holders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], holders: list[int]
) -> None:
    code, out = _landed_cli(tmp_path, monkeypatch, capsys, _included_hub([12, 3, 11], holders), RELEASE)
    assert code == 0 and out["status"] == "ok"
    assert out["outputs"] == {"version": VERSION, "included": [3, 11, 12], "holders": holders}


def test_4304_records_landed_follows_each_units_own_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    hub = _hub()
    lines = "\n".join(
        [
            record_decide.included_trailer([11, 12]),
            record_decide.unit_trailer("a", VERSION, [11]),
            record_decide.unit_trailer("b", "2.0.1", [12]),
        ]
    )
    hub.commits_of["r" * 40] = [_commit("r" * 40, f"Release: a v1.2.4\n\n{lines}\n", "d2" * 20), *COMMITS[1:]]
    record.write(hub, RELEASE, "main", github_issues(hub))
    _code, out = _landed_cli(tmp_path, monkeypatch, capsys, hub, RELEASE)
    assert out["outputs"] == {"version": VERSION, "included": [11, 12], "holders": [11, 12]}


def test_4304_records_landed_stops_on_a_pull_not_merged_to_production(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    hub = _hub()
    hub.pulls[RELEASE] = hub.pulls[RELEASE]._replace(merged=False, state="open")
    code, out = _landed_cli(tmp_path, monkeypatch, capsys, hub, RELEASE)
    assert code != 0 and out["status"] == "stopped" and out["cause"]["detail"]


def test_4304_records_landed_reads_a_release_pull_closed_by_a_fast_forward_squash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    message = f"Land #{RELEASE}\n\nNDF-Landed-PR: {RELEASE}\nNDF-Approved-Head: {'r' * 40}\n"
    hub = _closed_by_squash(message)
    hub.responses[("GET", "/repos/o/r/commits")] = [_commit("f" * 40, "後のコミット"), _commit(MERGE, message)]
    record.write(hub, RELEASE, "main", github_issues(hub), production_sha=MERGE)
    code, out = _landed_cli(tmp_path, monkeypatch, capsys, hub, RELEASE)
    assert code == 0 and out["outputs"] == {"version": VERSION, "included": [11, 12], "holders": [11, 12]}


def test_4304_records_landed_does_not_take_the_selection_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _landed_cli(tmp_path, monkeypatch, capsys, _hub(), RELEASE, "--version", VERSION)
    assert code != 0 and out["status"] == "stopped"


# --- #5119: まとめの PR（上げるユニットが無いまとめ）は、入ったコミットの代表のユニットのバージョンだけを返す ---------------------------


class _BundleGit:
    """取得したコミットと、保存先の読みを差し替えた git（外へつながない）。"""

    def __init__(self, fetched: list[tuple[str, ...]], code: int = 0) -> None:
        self.fetched, self.code = fetched, code

    def remote(self) -> str:
        return "origin"

    cwd = None

    def fetch_commits(self, remote: str, shas: list[str]):
        self.fetched.append((remote, *shas))
        return type("Done", (), {"returncode": self.code})()

    @contextlib.contextmanager
    def object_reader(self):
        """設定・登録・保存先のファイルを 1 つの `cat-file --batch` で読む口（中身は差し替えた設定と保存先が持つので、どれも無い）。"""
        self.batches = getattr(self, "batches", 0) + 1
        yield lambda *names: [None for _ in names]


class _BundleStore:
    def units_at(self, repo_git, ref):
        return [type("U", (), {"name": "other"})(), type("U", (), {"name": "example"})()]

    def read(self, repo_git, ref, unit):
        return {"example": "11.2.1"}.get(unit.name)

    def file_for(self, unit):
        return None  # ファイルから読まない種類として `read` で読む


def _bundle_cli(tmp_path, monkeypatch, capsys, pull, code=0, landed_section=None):
    """`landed_section` は入ったコミットの設定（None なら読めない設定）。"""
    fetched: list[tuple[str, ...]] = []
    hub = _hub()
    hub.pulls[901] = pull
    monkeypatch.setattr(release_cli.bundle_landed.git_mod, "Git", lambda root: _BundleGit(fetched, code))
    monkeypatch.setattr(release_cli.bundle_landed.store_mod, "load", lambda root, strategy, repo: _BundleStore())

    def load_from_blobs(blobs, commit, cwd):
        if landed_section is None:
            raise release_cli.bundle_landed.branch_strategy.StrategyError("読めない")
        return type("Landed", (), {"section": landed_section, "release_plugin": "example"})()

    monkeypatch.setattr(release_cli.bundle_landed.branch_strategy, "load_from_blobs", load_from_blobs)
    out = _landed_cli(tmp_path, monkeypatch, capsys, hub, 901)
    return out, fetched


def test_5119_records_landed_reads_the_version_of_a_merged_bundle_pr_at_the_commit_it_got_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pull = _hub().pulls[RELEASE]._replace(number=901, head_ref="release/bundle-10-11", merged=True, merge_sha="m" * 40)
    (code, out), fetched = _bundle_cli(tmp_path, monkeypatch, capsys, pull)
    # 版上げの PR と違い、リリース記録を持たない。代表のユニットは設定の `release.plugin`（`example`）で、並びの先頭（`other`）ではない
    assert (code, out.get("outputs")) == (0, {"version": "11.2.1", "included": [], "holders": [], "bundle": True}), out
    assert fetched == [("origin", "m" * 40)]


_AUTO = {"target": "本番", "kind": "auto", "trigger": "マージ", "channel": "production", "versioned": True}


@pytest.mark.parametrize(
    ("rows", "want"),
    [
        ([_AUTO, {**_AUTO, "channel": "base"}], _AUTO),
        # 手動の行はマージで届いていないので届け先にしない（r4-4）。本番の行が 2 つでも決まらない
        ([{**_AUTO, "kind": "manual"}], None),
        ([_AUTO, {**_AUTO, "target": "別"}], None),
        # channel を省いた行でも、本番でないブランチを明示した行は本番へのマージで動かない（r5-4）
        ([_AUTO, {**_AUTO, "target": "プレビュー", "channel": None, "branch": "preview"}], _AUTO),
        ([{**_AUTO, "channel": None, "branch": "preview"}], None),
    ],
)
def test_5119_records_landed_returns_the_automatic_delivery_of_the_settings_at_the_commit_a_bundle_got_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], rows, want
) -> None:
    """届け先はメインディレクトリの設定でなく、まとめの PR が入ったコミットの設定から決める（r4-3）。"""
    pull = _hub().pulls[RELEASE]._replace(number=901, head_ref="release/bundle-10-11", merged=True, merge_sha="m" * 40)
    (code, out), _ = _bundle_cli(tmp_path, monkeypatch, capsys, pull, landed_section={"release": {"deliveries": rows}})
    assert code == 0 and out["outputs"].get("delivery") == want, out


def test_5119_records_landed_does_not_read_a_bundle_pr_that_is_not_merged_to_production(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pull = _hub().pulls[RELEASE]._replace(number=901, head_ref="release/bundle-10-11", merged=False, state="open")
    (code, out), fetched = _bundle_cli(tmp_path, monkeypatch, capsys, pull)
    assert code != 0 and out["cause"]["kind"] == "not_applicable" and fetched == []


def test_5119_records_landed_reads_a_bundle_pr_closed_by_a_strict_squash_at_the_squash_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`strict` の squash はまとめの PR をマージ済みにせず閉じる。正規の squash のコミットがあれば、そのコミットのバージョンを読む（r1-15）。"""
    pull = _hub().pulls[RELEASE]._replace(number=901, head_ref="release/bundle-10-11", merged=False, state="closed", merge_sha="")
    monkeypatch.setattr(release_cli.bundle_landed.record, "closed_squash", lambda hub, production, got: got._replace(merge_sha="s" * 40))
    (code, out), fetched = _bundle_cli(tmp_path, monkeypatch, capsys, pull)
    assert (code, out.get("outputs")) == (0, {"version": "11.2.1", "included": [], "holders": [], "bundle": True}), out
    assert fetched == [("origin", "s" * 40)]
    # 正規の squash が無い（人が閉じた）なら入っていない
    monkeypatch.setattr(release_cli.bundle_landed.record, "closed_squash", lambda hub, production, got: None)
    (code, out), fetched = _bundle_cli(tmp_path, monkeypatch, capsys, pull)
    assert code != 0 and out["cause"]["kind"] == "not_applicable" and fetched == []


def test_pr_5319_a_tag_store_reads_the_version_from_the_tags_published_on_the_remote(tmp_path: Path) -> None:
    """r1-6: タグでバージョンを持つ設定では、反映のコミットから辿れる、設定のリモートで公開済みのタグだけから版数を読む。手元に無い公開済みの
    タグは取得し、手元だけにある未公開のタグ（v1.3.0）はデプロイ済みとして読まない。"""
    seed = init_repo(tmp_path / "seed")
    sha = commit_files(seed, {"a.txt": "a\n"}, "init")
    origin = tmp_path / "origin.git"
    git_sandbox.sh(tmp_path, "clone", "-q", "--bare", str(seed), str(origin))
    work = clone(tmp_path, origin, "work")
    git_sandbox.sh(origin, "tag", "v1.2.0", sha)
    git_sandbox.sh(work, "tag", "v1.3.0", sha)
    repo_git = git_mod.Git(work)
    store = bundle_landed._published_only(repo_git, store_mod.TagStore("app", names_decide.NameFormats("v{version}")))
    assert store.read(repo_git, sha, store.units()[0]) == "1.2.0"
