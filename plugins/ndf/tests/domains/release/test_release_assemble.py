"""リリースのブランチの組み立て（本物の git と、偽の GitHub）。"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import git_sandbox
import pytest

from ndf.adapters import git as git_mod
from ndf.adapters.github import GitHubError, Pull
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import (
    assemble,
    changes_decide,
    checks_decide,
    forms_decide,
    gather,
    materials_decide,
    names_decide,
    version_decide,
)
from ndf.domains.release import cli as release_cli
from ndf.domains.release import ndf_settings as decl_mod
from ndf.domains.release import version_store as store_mod
from ndf.domains.release.since_decide import SpanKind

from ._fakes import FakeHub, clone, init_repo, section, write_json


def _plugin_on_develop() -> dict:
    """ベースブランチ（develop）を本番（main）へ出すリリース方式で、プラグインの形・保存先 plugin の設定（今の組み立ての形）。"""
    got = section("web-develop")
    got["release"] = section("plugin")["release"]
    return got


STRATEGY = Strategy(_plugin_on_develop())


def _target(channel: str = "production", level: str = "patch") -> assemble.Target:
    return assemble.Target(channel, level, "develop", "main", "origin")


def _node(number: int, title: str, conclusion: str) -> dict:
    run = {"__typename": "CheckRun", "name": "pytest", "status": "COMPLETED", "conclusion": conclusion}
    skipped = {"__typename": "CheckRun", "name": "smoke", "status": "COMPLETED", "conclusion": "SKIPPED"}
    status = {"__typename": "StatusContext", "context": "lint", "state": "SUCCESS"}
    rollup = {"contexts": {"nodes": [run, skipped, status]}}
    return {"number": number, "title": title, "commits": {"nodes": [{"commit": {"statusCheckRollup": rollup}}]}}


def _origin_with_change(tmp_path: Path, test_only: bool, extra: tuple[str, ...] = ()) -> Path:
    """本番（main）の後に、ベースブランチ（develop）へ PR #5 をマージした origin と、その clone。`extra` は同じ PR で足すファイル。"""
    seed = init_repo(tmp_path / "seed")
    write_json(
        seed / ".claude-plugin" / "marketplace.json", {"plugins": [{"name": "kit", "source": "./tools/kit", "description": "Kit (v1.2.3)"}]}
    )
    write_json(seed / "tools" / "kit" / ".claude-plugin" / "plugin.json", {"name": "kit", "version": "1.2.3"})
    write_json(seed / ".ndf" / "project.json", {"version": 1, "branch_strategy": _plugin_on_develop()})
    (seed / "CHANGELOG.md").write_text("# 変更履歴\n\n## [kit 1.2.3] - 2026-01-01\n\n- 前\n", encoding="utf-8")
    git_sandbox.sh(seed, "add", "-A")
    git_sandbox.sh(seed, "commit", "-q", "-m", "init")
    git_sandbox.sh(seed, "branch", "main")
    git_sandbox.sh(seed, "switch", "-q", "-c", "feat/x")
    changed = seed / "tools" / "kit" / ("tests/test_a.py" if test_only else "a.py")
    changed.parent.mkdir(parents=True, exist_ok=True)
    changed.write_text("x = 1\n", encoding="utf-8")
    for rel in extra:
        (seed / rel).parent.mkdir(parents=True, exist_ok=True)
        (seed / rel).write_text("{}\n", encoding="utf-8")
    git_sandbox.sh(seed, "add", "-A")
    git_sandbox.sh(seed, "commit", "-q", "-m", "change")
    git_sandbox.sh(seed, "switch", "-q", "develop")
    git_sandbox.sh(seed, "merge", "-q", "--no-ff", "feat/x", "-m", "Merge pull request #5 from o/feat/x")
    origin = tmp_path / "origin.git"
    git_sandbox.sh(tmp_path, "clone", "-q", "--bare", str(seed), str(origin))
    return clone(tmp_path, origin, "work")


def _hub() -> FakeHub:
    hub = FakeHub(node_data={5: _node(5, "直した", "SUCCESS")})
    hub.responses[("POST", "/repos/o/r/pulls")] = {"number": 9, "html_url": "https://example.invalid/pull/9"}
    hub.responses[("PATCH", "/repos/o/r/issues/9")] = {"html_url": "https://example.invalid/pull/9"}
    return hub


def test_assemble_builds_branch_and_pull_with_materials(tmp_path: Path) -> None:
    work = _origin_with_change(tmp_path, test_only=False)
    hub = _hub()
    built = assemble.assemble(work, hub, _target("production", "patch"), STRATEGY, today=lambda: date(2026, 11, 17))
    assert (built.branch, built.version, built.pr) == ("release/v1.2.4", "1.2.4", 9)
    shown = git_sandbox.sh(work, "show", "origin/release/v1.2.4:tools/kit/.claude-plugin/plugin.json")
    assert json.loads(shown)["version"] == "1.2.4"
    log = git_sandbox.sh(work, "show", "origin/release/v1.2.4:CHANGELOG.md")
    assert log.index("## [kit 1.2.4]") < log.index("## [kit 1.2.3]") and "- 直した（#5）" in log
    assert "## [kit 1.2.4] - 2026-11-17\n" in log
    create = next(p for m, path, p in hub.requests if (m, path) == ("POST", "/repos/o/r/pulls"))
    assert (create["head"], create["base"]) == ("release/v1.2.4", "main")
    body = next(p for m, path, p in hub.requests if m == "PATCH")["body"]
    assert "- #5 直した（CI 2/2（スキップ 1））" in body and f"`{built.facts.head}`" in body
    assert built.facts.head == git_sandbox.sh(work, "rev-parse", "HEAD").strip()


def test_issue_3615_materials_show_instructions_written_by_the_release_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """手順の writes で組み立てのコミットが変えた指示書も、承認資料の「指示書と設定の変化」に載る（最終差分に合わせる）。"""
    work = _origin_with_change(tmp_path, test_only=False)
    step = decl_mod.Step("agents", "production", ("sh", "-c", "echo x >> AGENTS.md"), ("AGENTS.md",))
    monkeypatch.setattr(assemble.decl_mod, "load", lambda _root: decl_mod.NdfSettings(steps=(step,)))
    built = assemble.assemble(work, _hub(), _target("production", "patch"), STRATEGY)
    assert built.facts.instructions == ("AGENTS.md",)


def test_assemble_refuses_files_outside_the_declared_paths(tmp_path: Path) -> None:
    """保存先のパス・CHANGELOG・手順の writes の外が変わっていれば、コミットも送信も PR もせずに止まる。"""
    work = _origin_with_change(tmp_path, test_only=False)
    (work / "stray.txt").write_text("申告していない\n", encoding="utf-8")
    hub = _hub()
    with pytest.raises(assemble.AssembleError, match="stray.txt"):
        assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    assert not [r for r in hub.requests if r[0] == "POST"]
    assert git_sandbox.sh(work, "ls-remote", "--heads", "origin", "release/v1.2.4").strip() == ""


@pytest.mark.parametrize("changelog", ["../CHANGELOG.md", "/etc/passwd"])
def test_changelog_outside_the_repository_stops(tmp_path: Path, changelog: str) -> None:
    """設定の CHANGELOG がリポジトリの外を指せば、読み書きの前に止まる。"""
    with pytest.raises(decl_mod.NdfSettingsError, match="changelog"):
        decl_mod.NdfSettings(changelog=changelog).changelog_path(tmp_path)


def test_issue_2217_tests_only_change_is_not_released(tmp_path: Path) -> None:
    """#2217: テストだけの変化は、設定が無ければバージョンを上げず、ブランチも PR も作らない。"""
    work = _origin_with_change(tmp_path, test_only=True)
    hub = _hub()
    with pytest.raises(assemble.NothingToRelease):
        assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    assert hub.requests == []


def test_collect_current_behavior(tmp_path: Path) -> None:
    """現状固定（collect）: 範囲の変化から版上げの計画と承認資料の材料を返し、ブランチも PR も作らない。"""
    work = _origin_with_change(tmp_path, test_only=False)
    hub = _hub()
    facts = assemble.collect(work, hub, _target("production", "patch"), STRATEGY)
    since = git_sandbox.sh(work, "rev-parse", "origin/main").strip()
    expected = [version_decide.Planned("kit", "1.2.3", "1.2.4", since)]
    assert list(facts.planned) == expected
    assert facts == materials_decide.Facts(
        "production",
        tuple(expected),
        (materials_decide.PullFact(5, "直した", checks_decide.Tally(2, 1, (), ())),),
        (changes_decide.Change("kit", ("tools/kit/a.py",), ()),),
        (),
        git_sandbox.sh(work, "rev-parse", "origin/develop").strip(),
        forms_decide.form_of("package-plugin"),
        True,
    )
    assert hub.requests == []
    assert git_sandbox.sh(work, "branch", "--list").strip() == "* develop"
    assert git_sandbox.sh(work, "status", "--porcelain") == ""


def test_collect_dev_channel_plans_dev_version(tmp_path: Path) -> None:
    """現状固定（collect）: 開発版のチャネルは接尾辞の付いた次のバージョンを計画する。"""
    work = _origin_with_change(tmp_path, test_only=False)
    facts = assemble.collect(work, _hub(), _target("dev", "minor"), STRATEGY)
    assert [p[:3] for p in facts.planned] == [("kit", "1.2.3", "1.3.0-dev.1")]
    assert facts.channel == "dev" and facts.changes == (changes_decide.Change("kit", ("tools/kit/a.py",), ()),)


def test_issue_3615_dev_channel_needs_the_dev_row_of_the_setting(tmp_path: Path) -> None:
    """設定の channels に dev の行が無ければ、開発版のチャネルの材料も PR も組まずに止まる（本番ブランチ宛てに開発版を作らない）。"""
    got = _plugin_on_develop()
    got["channels"] = [row for row in got["channels"] if row["name"] != "dev"]
    hub = _hub()
    for run in (assemble.collect, assemble.assemble):
        with pytest.raises(assemble.AssembleError, match="dev"):
            run(tmp_path, hub, _target("dev", "patch"), Strategy(got))
    assert hub.requests == []


def test_collect_without_bump_raises_with_span(tmp_path: Path) -> None:
    """現状固定（collect）: 上げるものが無ければ範囲を書いた `NothingToRelease`。"""
    work = _origin_with_change(tmp_path, test_only=True)
    with pytest.raises(assemble.NothingToRelease, match="^origin/main..origin/develop にバージョンを上げる変化が無い$"):
        assemble.collect(work, _hub(), _target("production", "patch"), STRATEGY)


def test_collect_mixed_range_splits_changes_and_instructions(tmp_path: Path) -> None:
    """現状固定（collect）: 同じ範囲のリリース対象・テスト・指示書と `.ndf/` の変化を、Facts.changes と Facts.instructions に分ける。"""
    extra = ("tools/kit/tests/test_b.py", "AGENTS.md", ".ndf/worktree.json")
    work = _origin_with_change(tmp_path, test_only=False, extra=extra)
    facts = assemble.collect(work, _hub(), _target("production", "patch"), STRATEGY)
    assert facts.changes == (changes_decide.Change("kit", ("tools/kit/a.py",), ("tools/kit/tests/test_b.py",)),)
    assert facts.instructions == (".ndf/worktree.json", "AGENTS.md")


@pytest.mark.parametrize(
    ("test_only", "expected"),
    [
        (False, [changes_decide.Change("kit", ("tools/kit/a.py",), ())]),
        (True, [changes_decide.Change("kit", (), ("tools/kit/tests/test_a.py",))]),
    ],
)
def test_gather_changes_current_behavior(tmp_path: Path, test_only: bool, expected: list[changes_decide.Change]) -> None:
    """現状固定（gather.changes）: 範囲の変わったファイルをプラグインごとに配る・配らないへ分ける。空の範囲は空。"""
    work = _origin_with_change(tmp_path, test_only=test_only)
    repo_git = git_mod.Git(work)
    found, decl = store_mod.PluginStore(work).units(), decl_mod.load(work)
    for since, want in (("origin/main", expected), ("origin/develop", [])):
        read = {since: repo_git.changed_files(since, "origin/develop")}
        assert gather.changes(read, {"kit": since}, found, decl) == want


def _develop_ahead(tmp_path: Path) -> Path:
    """develop のバージョンを 1.3.0 へ上げた origin の、main を取り出した clone。"""
    work = _origin_with_change(tmp_path, test_only=False)
    write_json(work / "tools" / "kit" / ".claude-plugin" / "plugin.json", {"name": "kit", "version": "1.3.0"})
    git_sandbox.sh(work, "commit", "-q", "-am", "bump")
    git_sandbox.sh(work, "push", "-q", "origin", "develop")
    return clone(tmp_path, tmp_path / "origin.git", "on-main", branch="main")


def test_assemble_plans_from_base_tip_even_when_started_on_production(tmp_path: Path) -> None:
    """既定ブランチ（main）で起動しても、バージョンは範囲の HEAD（develop）から読んで計画する（バージョンが逆行しない）。"""
    work = _develop_ahead(tmp_path)
    built = assemble.assemble(work, _hub(), _target("production", "patch"), STRATEGY)
    assert built.version == "1.3.1"


def test_collect_refuses_when_head_is_not_base_tip(tmp_path: Path) -> None:
    """collect はworktreeが範囲の HEAD でなければ止まる（ほかのブランチのバージョンから計画しない）。"""
    work = _develop_ahead(tmp_path)
    with pytest.raises(assemble.AssembleError, match="origin/develop の HEAD でない"):
        assemble.collect(work, _hub(), _target("production", "patch"), STRATEGY)


def _develop_at(tmp_path: Path, develop: str, main: str | None = None, tags: tuple[str, ...] = ()) -> Path:
    """develop のバージョンを `develop` にした origin の clone。`main` を渡せば本番ブランチのバージョンもそれにし、`tags` のタグを origin に置く。"""
    work = _origin_with_change(tmp_path, test_only=False)
    manifest = work / "tools" / "kit" / ".claude-plugin" / "plugin.json"
    write_json(manifest, {"name": "kit", "version": develop})
    git_sandbox.sh(work, "commit", "-q", "-am", "dev bump")
    git_sandbox.sh(work, "push", "-q", "origin", "develop")
    if main is not None:
        git_sandbox.sh(work, "switch", "-q", "main")
        write_json(manifest, {"name": "kit", "version": main})
        git_sandbox.sh(work, "commit", "-q", "-am", "released")
        git_sandbox.sh(work, "push", "-q", "origin", "main")
        git_sandbox.sh(work, "switch", "-q", "develop")
    for tag in tags:
        git_sandbox.sh(work, "tag", tag, "origin/main")
        git_sandbox.sh(work, "push", "-q", "origin", tag)
    return work


def test_issue_2554_production_skips_tagged_version(tmp_path: Path) -> None:
    """#2554: develop のバージョンの基底（1.2.4）が既にタグにあれば、その版数で組まず次に空いているバージョンへ繰り上げる。"""
    work = _develop_at(tmp_path, "1.2.4-dev.2", tags=("kit--v1.2.4",))
    facts = assemble.collect(work, _hub(), _target("production", "patch"), STRATEGY)
    assert [p[:3] for p in facts.planned] == [("kit", "1.2.4-dev.2", "1.2.5")]


def test_issue_2554_reversed_reservation_stays_above_production(tmp_path: Path) -> None:
    """#2554: 低いバージョンを予約したレーンが後に出しても（本番 1.2.5、develop 1.2.4-dev.1）、本番のバージョンより大きいバージョンで組む。"""
    work = _develop_at(tmp_path, "1.2.4-dev.1", main="1.2.5")
    facts = assemble.collect(work, _hub(), _target("production", "patch"), STRATEGY)
    assert [p.next for p in facts.planned] == ["1.2.6"]


def test_issue_2554_dev_channel_skips_shipped_base(tmp_path: Path) -> None:
    """#2554: 開発版のチャネルも、出し済みの基底の接尾辞のバージョンを組まない。"""
    work = _develop_at(tmp_path, "1.2.4-dev.2", tags=("kit--v1.2.4",))
    facts = assemble.collect(work, _hub(), _target("dev", "patch"), STRATEGY)
    assert [p.next for p in facts.planned] == ["1.2.5-dev.1"]


def _open_pulls(hub: FakeHub, *heads: tuple[int, str]) -> FakeHub:
    hub.responses[("GET", "/repos/o/r/pulls")] = [{"number": n, "head": {"ref": ref}} for n, ref in heads]
    return hub


@pytest.mark.parametrize("head", ["release/v9.9.9", "develop"])
def test_issue_2441_production_waits_while_another_release_is_open(tmp_path: Path, head: str) -> None:
    """#2441: 本番ブランチ宛ての別のリリースの PR が開いている間は、ブランチも PR も作らずに止まる。"""
    work = _origin_with_change(tmp_path, test_only=False)
    hub = _open_pulls(_hub(), (41, head))
    with pytest.raises(assemble.ReleaseOpen, match="#41"):
        assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    assert not [r for r in hub.requests if r[0] == "POST"]
    assert git_sandbox.sh(work, "ls-remote", "--heads", "origin", "release/v1.2.4") == ""


def test_issue_2441_builds_once_the_other_release_is_closed(tmp_path: Path) -> None:
    """#2441: 本番ブランチ宛ての PR がリリースでなければ（閉じた後の観測）組む。開発版のチャネルは待たない。"""
    work = _origin_with_change(tmp_path, test_only=False)
    built = assemble.assemble(work, _open_pulls(_hub(), (42, "feat/y")), _target("production", "patch"), STRATEGY)
    assert built.branch == "release/v1.2.4"
    other = _origin_with_change(tmp_path / "dev", test_only=False)
    dev = assemble.assemble(other, _open_pulls(_hub(), (41, "release/v9.9.9")), _target("dev", "patch"), STRATEGY)
    assert dev.version == "1.2.4-dev.1"


def test_issue_2441_cli_reports_refused() -> None:
    """#2441: 待ちは停止理由の種類 refused で返す（呼び手は閉じた後に打ち直す）。"""
    exc = assemble.ReleaseOpen("main 宛てのリリースの PR #41 が開いている")
    assert release_cli._stopped_of(exc)["cause"]["kind"] == "refused"


@pytest.mark.parametrize("synced", [False, True])
def test_issue_3172_no_empty_release_after_release_when_only_a_closed_pull_remains(tmp_path: Path, synced: bool) -> None:
    """#3172: 出した後にマージされずに閉じた PR しか無ければ（ベースブランチに新しい変化が無い）、何度打っても空のリリースを組まない。

    組み立てはリクエストの PR ではなく範囲（本番ブランチ...ベースブランチ）から読むため、閉じた PR は入らない。戻す PR を
    マージする前（`synced` が偽）と後のどちらでも同じ。
    """
    work = _origin_with_change(tmp_path, test_only=False)
    git_sandbox.sh(work, "switch", "-q", "-c", "release/v1.2.4")
    write_json(work / "tools" / "kit" / ".claude-plugin" / "plugin.json", {"name": "kit", "version": "1.2.4"})
    git_sandbox.sh(work, "commit", "-q", "-am", "Release: kit v1.2.4")
    git_sandbox.sh(work, "switch", "-q", "main")
    git_sandbox.sh(work, "merge", "-q", "--no-ff", "release/v1.2.4", "-m", "Merge pull request #9 from o/release/v1.2.4")
    git_sandbox.sh(work, "push", "-q", "origin", "main")
    git_sandbox.sh(work, "tag", "kit--v1.2.4")
    git_sandbox.sh(work, "push", "-q", "origin", "kit--v1.2.4")
    git_sandbox.sh(work, "switch", "-q", "develop")
    if synced:
        git_sandbox.sh(work, "merge", "-q", "--no-ff", "main", "-m", "Merge pull request #10 from o/main")
        git_sandbox.sh(work, "push", "-q", "origin", "develop")
    for _ in range(2):
        hub = _hub()
        with pytest.raises(assemble.NothingToRelease):
            assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
        assert hub.requests == []


# 含む PR の取得（#4882）
def _sh(repo: Path, *args: str) -> str:
    return git_sandbox.sh(repo, *args).strip()


def _commit(repo: Path, files: dict[str, str], message: str) -> str:
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    _sh(repo, "add", "-A")
    _sh(repo, "commit", "-q", "-m", message)
    return _sh(repo, "rev-parse", "HEAD")


def test_pull_facts_read_the_body_and_drop_numbers_that_are_not_pulls() -> None:
    """本文が `PullFact.body` に入り、空の本文は空文字列になる。PR でない番号（課題を指す `(#N)` など）は落とし、失敗にしない。"""
    hub = FakeHub(
        node_data={5: {**_node(5, "直した", "SUCCESS"), "body": "## 利用者向けの変化\n\n- 直した\n"}, 6: _node(6, "空", "SUCCESS")}
    )
    got = gather.pull_facts(hub, [5, 6, 77])
    assert [(p.number, p.body) for p in got] == [(5, "## 利用者向けの変化\n\n- 直した\n"), (6, "")]


def test_pull_facts_raise_when_the_bodies_cannot_be_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """本文を読めない（API の誤り・レート制限）ときは送出し、箇条を落とした材料を返さない（受け入れ条件 6）。"""
    hub = FakeHub()

    def failed(*_args: object, **_kwargs: object) -> dict:
        raise GitHubError("rate limited", 403)

    monkeypatch.setattr(hub, "nodes", failed)
    with pytest.raises(GitHubError):
        gather.pull_facts(hub, [5])


def _sprint_history(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """本番（main）へ直に入れた PR #10 と、スプリントブランチに入れた PR #11・#12 を単位のマージで集めたリリースブランチ。"""
    repo = init_repo(tmp_path / "repo")
    shas = {"root": _commit(repo, {"README.md": "r\n"}, "init")}
    _sh(repo, "switch", "-q", "-c", "main")
    shas["10"] = _commit(repo, {"tools/kit/a.py": "a\n"}, "直した (#10)")
    _sh(repo, "switch", "-q", "-c", "sprint/x")
    _sh(repo, "switch", "-q", "-c", "feat/11")
    _commit(repo, {"tools/kit/b.py": "b\n"}, "change 11")
    _sh(repo, "switch", "-q", "sprint/x")
    _sh(repo, "merge", "-q", "--no-ff", "feat/11", "-m", "Merge pull request #11 from o/feat/11")
    shas["11"] = _sh(repo, "rev-parse", "HEAD")
    shas["12"] = _commit(repo, {"docs/c.md": "c\n"}, "文書 (#12)")
    _sh(repo, "switch", "-q", "-c", "release/v1.2.4", "main")
    _sh(repo, "merge", "-q", "--no-ff", "sprint/x", "-m", "Merge sprint/x into release/v1.2.4")
    return repo, shas


FORMATS = names_decide.NameFormats("{plugin}--v{version}")


def test_included_commits_point_at_the_sprint_side_commit(tmp_path: Path) -> None:
    """スプリント経由の PR は、単位のマージでなくスプリントブランチの側の自分のコミットを指す。`included` はその番号の小さい順。"""
    repo, shas = _sprint_history(tmp_path)
    repo_git = git_mod.Git(repo)
    got = gather.included_commits(repo_git, shas["root"], "release/v1.2.4", "main", FORMATS)
    assert got == {10: shas["10"], 11: shas["11"], 12: shas["12"]}
    assert gather.included(repo_git, shas["root"], "release/v1.2.4", "main", FORMATS) == [10, 11, 12]


def test_included_commits_without_unit_merges_read_the_first_parent_only(tmp_path: Path) -> None:
    repo, shas = _sprint_history(tmp_path)
    assert gather.included_commits(git_mod.Git(repo), shas["root"], "main", "main", FORMATS) == {10: shas["10"]}


def test_changed_by_pull_reads_the_diff_of_the_pull_commit(tmp_path: Path) -> None:
    """PR ごとに、単位のマージ全体ではなくその PR のコミットと第 1 親の差分のファイルを返す。第 1 親が無いコミットはその全体。"""
    repo, shas = _sprint_history(tmp_path)
    got = gather.changed_by_pull(git_mod.Git(repo), {11: shas["11"], 12: shas["12"], 1: shas["root"]})
    assert got == {11: frozenset({"tools/kit/b.py"}), 12: frozenset({"docs/c.md"}), 1: frozenset({"README.md"})}


ASSEMBLED = f"Release: kit v1.2.4\n\nNdf-Included-Pulls: #1\nNdf-Notes: kit 1.2.4 {'0' * 64}"


def _rest_commit(sha: str, message: str, parent: str) -> dict:
    return {"sha": sha, "commit": {"message": message}, "parents": [{"sha": parent}]}


def _released_origin(tmp_path: Path, merge: str) -> tuple[Path, dict[str, str]]:
    """直前のリリースを版上げの PR #9 で本番（main）へ入れた origin と、その clone。

    PR #9 は単位のマージ U（PR #1）と組み立てのコミット A を持ち、A は origin の `refs/pull/9/head` にだけある。PR #9 が開いている
    間に単位の外の PR #2 が本番へ入り、後に #3 が入る。`squash` では PR を 1 つのコミットにし、`rebase` では U と A を積み直す。"""
    seed = init_repo(tmp_path / "seed")
    shas = {"c0": _commit(seed, {"tools/kit/a.py": "0\n"}, "init")}
    _sh(seed, "switch", "-q", "-c", "main")
    _sh(seed, "switch", "-q", "-c", "release/v1.2.4")
    shas["U"] = _commit(seed, {"tools/kit/a.py": "1\n"}, "直した (#1)")
    shas["A"] = _commit(seed, {"tools/kit/v.txt": "1.2.4\n"}, ASSEMBLED)
    _sh(seed, "switch", "-q", "main")
    shas["c2"] = _commit(seed, {"README.md": "b\n"}, "文書 (#2)")
    if merge == "squash":
        _sh(seed, "merge", "-q", "--squash", "release/v1.2.4")
        _sh(seed, "commit", "-q", "-m", "Release: kit v1.2.4 (#9)")
    else:
        _sh(seed, "cherry-pick", shas["U"], shas["A"])
    shas["tag"] = _sh(seed, "rev-parse", "HEAD")
    _sh(seed, "tag", "kit--v1.2.4")
    shas["c4"] = _commit(seed, {"README.md": "c\n"}, "文書 (#3)")
    _sh(seed, "update-ref", "refs/pull/9/head", shas["A"])
    _sh(seed, "branch", "-q", "-D", "release/v1.2.4")
    origin = tmp_path / "origin.git"
    _sh(tmp_path, "clone", "-q", "--mirror", str(seed), str(origin))
    return clone(tmp_path, origin, "work", "main"), shas


def _bump_hub(shas: dict[str, str], merge_sha: str) -> FakeHub:
    """タグのコミットで PR #9 が本番へ入ったと返す偽物（PR のコミットは U と A）。"""
    hub = FakeHub()
    row = {"number": 9, "merged_at": "2026-11-30T00:00:00Z", "merge_commit_sha": merge_sha, "base": {"ref": "main"}}
    hub.responses[("GET", f"/repos/o/r/commits/{shas['tag']}/pulls")] = [row]
    hub.pulls[9] = _bump_pull(shas["A"], merge_sha)
    hub.commits_of[shas["A"]] = [_rest_commit(shas["U"], "直した (#1)", shas["c0"]), _rest_commit(shas["A"], ASSEMBLED, shas["U"])]
    return hub


def _bump_pull(head: str, merge_sha: str) -> Pull:
    return Pull(9, "closed", True, head, "release/v1.2.4", "main", "", "clean", "octocat", "OWNER", merge_sha=merge_sha)


KIT = (store_mod.Unit("kit", "tools/kit"),)


def _lookup(work: Path, merge: str = "squash") -> gather.BumpLookup:
    published = gather.RemoteTags(git_mod.Git(work), "origin")
    return gather.BumpLookup(FORMATS, "origin", "main", {"commit": merge, "method": "merge-queue"}, published)


def _scope(work: Path, units: tuple[store_mod.Unit, ...] = KIT) -> gather.Scope:
    """範囲の終点を本番ブランチの先頭にした範囲（`outside_span` は保存先と単位ごとの起点を読まない）。"""
    return gather.Scope(git_mod.Git(work), store_mod.load(work, STRATEGY, "o/r"), units, {}, "origin/main")


@pytest.mark.parametrize("merge", ["squash", "rebase"])
def test_outside_span_starts_at_the_previous_end_even_when_it_is_not_an_ancestor(tmp_path: Path, merge: str) -> None:
    """直前の終点（組み立てのコミットの第 1 親 U）が祖先でなくても、merge-base から集める。版上げの PR が開いている間に入った
    #2 は落ちず、積み直された直前の含む PR #1 は除く。直前の終点が手元に無ければ PR の head を取得する。"""
    work, shas = _released_origin(tmp_path, merge)
    hub = _bump_hub(shas, shas["tag"] if merge == "squash" else "f" * 40)
    got = gather.outside_span(_scope(work), hub, SpanKind.TRUNK, _lookup(work, merge), "SINCE")
    assert got == gather.OutsideSpan(shas["c0"], frozenset({1}))
    assert set(gather.included(git_mod.Git(work), got.start, "origin/main", "main", FORMATS)) - got.excluded == {2, 3}
    assert git_mod.Git(work).commit_or_none(shas["A"]) == shas["A"]


def test_outside_span_starts_at_the_tag_without_a_bump_pull_or_an_assembled_commit(tmp_path: Path) -> None:
    """タグのコミットに版上げの PR が無いか、その PR に含む PR の行を持つコミットが無ければ（手で上げたタグ）、タグのコミットから。"""
    work, shas = _released_origin(tmp_path, "squash")
    got = gather.outside_span(_scope(work), FakeHub(), SpanKind.UNITS, _lookup(work), "SINCE")
    assert got == gather.OutsideSpan(shas["tag"], frozenset())
    hub = _bump_hub(shas, shas["tag"])
    hub.commits_of[shas["A"]] = [_rest_commit(shas["A"], "Release: kit v1.2.4", shas["c0"])]
    assert gather.outside_span(_scope(work), hub, SpanKind.TRUNK, _lookup(work), "SINCE") == gather.OutsideSpan(shas["tag"], frozenset())


def test_outside_span_reads_the_newest_tag_of_a_removed_plugin(tmp_path: Path) -> None:
    """消したプラグインのタグも数え、本番の first-parent で最も新しい正式タグのコミットを調べる。"""
    work, shas = _released_origin(tmp_path, "squash")
    _sh(work, "tag", "gone--v0.2.0", shas["c4"])
    _sh(work, "push", "-q", "origin", "gone--v0.2.0")
    hub = FakeHub()
    assert gather.outside_span(_scope(work), hub, SpanKind.TRUNK, _lookup(work), "SINCE") == gather.OutsideSpan(shas["c4"], frozenset())
    assert ("GET", f"/repos/o/r/commits/{shas['c4']}/pulls", None) in hub.requests


def test_outside_span_keeps_the_unit_since_without_a_remote_formal_tag(tmp_path: Path) -> None:
    """リモートの正式タグが本番の first-parent に無ければ（開発版のタグ・手元だけのタグ）、代表の単位の範囲の起点のまま。"""
    work, shas = _released_origin(tmp_path, "squash")
    _sh(work, "push", "-q", "origin", ":refs/tags/kit--v1.2.4")
    _sh(work, "tag", "kit--v1.2.5-dev.1", shas["c4"])
    _sh(work, "push", "-q", "origin", "kit--v1.2.5-dev.1")
    hub = FakeHub()
    assert gather.outside_span(_scope(work), hub, SpanKind.TRUNK, _lookup(work), "SINCE") == gather.OutsideSpan("SINCE", frozenset())
    assert hub.requests == []


@pytest.mark.parametrize(("kind", "units"), [(SpanKind.BASE, KIT), (SpanKind.TRUNK, (store_mod.Unit("app", ""),))])
def test_outside_span_calls_no_api_when_it_does_not_apply(tmp_path: Path, kind: SpanKind, units: tuple[store_mod.Unit, ...]) -> None:
    """版数を持つ `merge_base_branch` と、ディレクトリが根の単位だけの構成では、直前の終点を調べず API を呼ばない。"""
    work, shas = _released_origin(tmp_path, "squash")
    hub = _bump_hub(shas, shas["tag"])
    assert gather.outside_span(_scope(work, units), hub, kind, _lookup(work), "SINCE") == gather.OutsideSpan("SINCE", frozenset())
    assert hub.requests == [] and hub.compared == []


def test_outside_span_raises_when_the_api_fails(tmp_path: Path) -> None:
    """版上げの PR を引く API の誤りは送出する（版上げの PR を作らない。I2）。"""
    work, shas = _released_origin(tmp_path, "squash")
    hub = FakeHub()
    hub.responses[("GET", f"/repos/o/r/commits/{shas['tag']}/pulls")] = GitHubError("bad gateway", 502)
    with pytest.raises(GitHubError):
        gather.outside_span(_scope(work), hub, SpanKind.TRUNK, _lookup(work), "SINCE")
