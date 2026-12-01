"""代表のリポジトリの設定で、`.claude-plugin` の無いリポジトリでも承認資料・リリースブランチを組む（本物の git と偽の GitHub。#3615）。

| 設定 | リリース方式 | 保存先 | 確かめる受け入れ条件 |
| --- | --- | --- | --- |
| Web サービス | `merge_base_branch` | `json`（`package.json`） | 3・4・8 |
| Flutter | `release_branch` | `pubspec` | 4・12（選んだスプリント） |
| nd-factory の設定のコピー | `release_branch`（`qa/dev`） | `tag` | 3・4・5 |
| 業務文書だけ | `trunk` の `production_pr` | `none` | 12（範囲が空にならない） |
| プラグインの trunk | `trunk` の `release_pr` | `plugin` | 12（単位ごとの前のタグ） |
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import git_sandbox
import pytest

from ndf.contracts import result
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import assemble, names_decide, notes_decide, record, record_decide, trail
from ndf.adapters import git as git_mod
from ndf.domains.release import cli as release_cli
from ndf.domains.release import units as units_mod

from ._fakes import FakeHub, commit_files, configure, pull, section, write_json


def _seed(tmp_path: Path, files: dict[str, str], config: dict | None = None) -> Path:
    """`files` を最初のコミットに入れた main の seed。`config` を渡せば `.ndf/project.json` もコミットする（資料の届き方は
    範囲の終点の設定から組むので、`collect`・`assemble` に渡す設定と同じものを入れる）。"""
    seed = tmp_path / "seed"
    seed.mkdir()
    git_sandbox.sh(seed, "init", "-q", "-b", "main")
    configure(seed)
    if config is not None:
        files = {**files, ".ndf/project.json": json.dumps({"version": 1, "branch_strategy": config}) + "\n"}
    commit_files(seed, files, "init")
    return seed


def _merge_pr(repo: Path, into: str, number: int, files: dict[str, str]) -> None:
    """`into` から切ったブランチに `files` を足し、PR #number のマージコミットで `into` へ入れる。"""
    git_sandbox.sh(repo, "switch", "-q", into)
    git_sandbox.sh(repo, "switch", "-q", "-c", f"feat/{number}")
    commit_files(repo, files, f"change {number}")
    git_sandbox.sh(repo, "switch", "-q", into)
    git_sandbox.sh(repo, "merge", "-q", "--no-ff", f"feat/{number}", "-m", f"Merge pull request #{number} from o/feat/{number}")


def _publish(tmp_path: Path, seed: Path, checkout: str, remote: str = "origin") -> Path:
    origin = tmp_path / "origin.git"
    git_sandbox.sh(tmp_path, "clone", "-q", "--bare", str(seed), str(origin))
    work = tmp_path / "work"
    git_sandbox.sh(tmp_path, "clone", "-q", "-o", remote, "-b", checkout, str(origin), str(work))
    return configure(work)


def _hub(tmp_path: Path, *numbers: int) -> FakeHub:
    """`tmp_path/origin.git` を GitHub の代わりに読む偽物（資料のマージ先の設定を照会で読む。#4795）。"""
    hub = FakeHub(
        node_data={n: {"number": n, "title": f"PR {n}", "commits": {"nodes": []}} for n in numbers}, origin=tmp_path / "origin.git"
    )
    hub.responses[("POST", "/repos/o/r/pulls")] = {"number": 90, "html_url": "https://example.invalid/pull/90"}
    hub.responses[("PATCH", "/repos/o/r/issues/90")] = {"html_url": "https://example.invalid/pull/90"}
    return hub


def _with_release(kind: str, **release: object) -> dict:
    got = section(kind)
    got["release"].update(release)
    return got


def _show(work: Path, ref: str, path: str) -> str:
    return git_sandbox.sh(work, "show", f"{ref}:{path}")


# Web サービス（develop → main、package.json、タグ v{version}）
WEB = _with_release("web-develop", tag="v{version}", github_release=True, cd={"workflow": "ndf-release.yml"})


def _web(tmp_path: Path, changed: dict[str, str], remote: str = "origin") -> Path:
    seed = _seed(tmp_path, {"package.json": json.dumps({"name": "app", "version": "1.2.2"}) + "\n", "src/a.ts": "a\n"}, WEB)
    git_sandbox.sh(seed, "branch", "develop")
    _merge_pr(seed, "develop", 5, changed)
    return _publish(tmp_path, seed, "develop", remote)


def test_web_service_materials_and_assemble_use_package_json(tmp_path: Path) -> None:
    """受け入れ条件 3・4: `.claude-plugin` の無い Web サービスで、package.json の前と次を出し、リリースブランチで書き換える。"""
    work = _web(tmp_path, {"src/b.ts": "b\n"})
    target = assemble.Target("production", "patch", "develop", "main", "origin")
    facts = assemble.collect(work, _hub(tmp_path, 5), target, Strategy(WEB))
    assert [p[:3] for p in facts.planned] == [("r", "1.2.2", "1.2.3")] and [p.number for p in facts.pulls] == [5]
    built = assemble.assemble(work, _hub(tmp_path, 5), target, Strategy(WEB))
    assert built.branch == "release/v1.2.3"
    assert json.loads(_show(work, "origin/release/v1.2.3", "package.json"))["version"] == "1.2.3"


def test_web_service_tests_only_change_is_not_released(tmp_path: Path) -> None:
    """受け入れ条件 8: TypeScript・jest・PHP のテストだけの変化ではバージョンを上げない。"""
    changed = {"src/foo.test.ts": "t\n", "src/__tests__/bar.ts": "t\n", "tests/Unit/FooTest.php": "t\n"}
    work = _web(tmp_path, changed)
    with pytest.raises(assemble.NothingToRelease):
        assemble.collect(work, _hub(tmp_path, 5), assemble.Target("production", "patch", "develop", "main", "origin"), Strategy(WEB))


def test_remote_name_comes_from_the_setting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """受け入れ条件 11・I8: リモート名は `.ndf/worktree.json` の `remote` から求め、`origin` を書かない。`materials`・`assemble` は
    HEAD のコミットの設定から読む（PR 4854 の t4731591604）ので、設定はコミットする。"""
    work = _web(tmp_path, {"src/b.ts": "b\n"}, remote="upstream")
    write_json(work / ".ndf" / "project.json", {"version": 1, "branch_strategy": WEB})
    commit_files(work, {".ndf/worktree.json": json.dumps({"version": 1, "remote": "upstream"}) + "\n"}, "remote")
    git_sandbox.sh(work, "push", "-q", "upstream", "HEAD:develop")  # 範囲の終点（ベースブランチの HEAD）を手元の HEAD にそろえる
    seen: list[str | None] = []
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: seen.append(remote) or _hub(tmp_path, 5))
    out = tmp_path / "materials.md"
    args = ["materials", "--root", str(work), "--base", "develop", "--production", "main", "--channel", "production", "--out", str(out)]
    code = release_cli.main(args)
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (code, got["status"]) == (0, "ok") and "- r: 1.2.2 → 1.2.3" in out.read_text(encoding="utf-8")
    assert seen == ["upstream"]  # 求めたリモート名を GitHub のリポジトリの特定にも渡す（設定を読み直さない）


# Flutter（release_branch、pubspec.yaml）
FLUTTER = _with_release(
    "mobile", version_store={"kind": "pubspec", "path": "pubspec.yaml"}, tag="v{version}", github_release=False, cd={"workflow": "x.yml"}
)


def _units_origin(tmp_path: Path, files: dict[str, str], config: dict, tag: str | None = None) -> Path:
    """本番（main）と、PR #6 をマージしたスプリントブランチ sprint/a を持つ origin の、main を取り出した clone（設定 `config`）。"""
    seed = _seed(tmp_path, files, config)
    if tag is not None:
        git_sandbox.sh(seed, "tag", tag)
    git_sandbox.sh(seed, "branch", "sprint/a")
    _merge_pr(seed, "sprint/a", 6, {"lib/b.dart": "b\n"})
    git_sandbox.sh(seed, "switch", "-q", "main")
    return _publish(tmp_path, seed, "main")


def test_flutter_collects_selected_sprints_and_writes_pubspec(tmp_path: Path) -> None:
    """受け入れ条件 4・12: 選んだスプリントを本番の HEAD へ集め、pubspec.yaml の前と次を出し、ビルド番号を上げて書く。"""
    work = _units_origin(tmp_path, {"pubspec.yaml": "name: app\nversion: 1.2.2+7\n", "lib/a.dart": "a\n"}, FLUTTER)
    target = assemble.Target("production", "patch", "develop", "main", "origin", units=("sprint/a",))
    facts = assemble.collect(work, _hub(tmp_path, 6), target, Strategy(FLUTTER))
    assert [p[:3] for p in facts.planned] == [("r", "1.2.2", "1.2.3")] and [p.number for p in facts.pulls] == [6]
    assert len(git_sandbox.sh(work, "worktree", "list").splitlines()) == 1
    assert git_sandbox.sh(work, "branch", "--list").strip() == "* main"
    built = assemble.assemble(work, _hub(tmp_path, 6), target, Strategy(FLUTTER))
    assert built.branch == "release/v1.2.3"
    assert _show(work, "origin/release/v1.2.3", "pubspec.yaml") == "name: app\nversion: 1.2.3+8\n"
    assert "Merge sprint/a into release/v1.2.3" in git_sandbox.sh(work, "log", "--format=%s", "origin/release/v1.2.3")


def test_release_branch_without_units_stops(tmp_path: Path) -> None:
    """材料の収集（collect）と組み立て（assemble）のどちらのエントリポイントも、--units が空なら同じ文言で止まり PR を作らない。"""
    work = _units_origin(tmp_path, {"pubspec.yaml": "version: 1.0.0\n"}, FLUTTER)
    target = assemble.Target("production", "patch", "develop", "main", "origin")
    for entry in (assemble.collect, assemble.assemble):
        hub = _hub(tmp_path)
        with pytest.raises(assemble.AssembleError, match="^release_branch の設定では --units に集めるスプリントブランチを渡す$"):
            entry(work, hub, target, Strategy(FLUTTER))
        assert not [r for r in hub.requests if r[0] == "POST"]


# nd-factory の設定のコピー（#3615 の決定 7: release_branch・qa/dev・タグだけ・CD あり）
ND_FACTORY = _with_release(
    "mobile", form="service", version_store={"kind": "tag"}, tag="v{version}", github_release=False, cd={"workflow": "ndf-release.yml"}
)
ND_FACTORY["branches"] = {"production": "main", "base": "qa/dev"}
ND_FACTORY["release"]["deliveries"] = [
    {"target": "本番", "kind": "manual", "trigger": "手で反映する", "channel": "production", "versioned": False}
]


def test_nd_factory_copy_reads_the_previous_tag_and_builds_without_a_version_file(tmp_path: Path) -> None:
    """受け入れ条件 3・4・5: タグだけの保存先で、前のバージョンを v1.2.2 から読み、次のタグの名前は v1.2.3 になる。"""
    work = _units_origin(tmp_path, {"README.md": "x\n", "lib/a.dart": "a\n"}, ND_FACTORY, tag="v1.2.2")
    target = assemble.Target("production", "patch", "qa/dev", "main", "origin", units=("sprint/a",))
    facts = assemble.collect(work, _hub(tmp_path, 6), target, Strategy(ND_FACTORY))
    tagged = git_sandbox.sh(work, "rev-parse", "v1.2.2^{commit}").strip()
    assert list(facts.planned) == [("r", "1.2.2", "1.2.3", tagged)]
    assert [d.target for d in facts.deliveries] == ["本番"]
    built = assemble.assemble(work, _hub(tmp_path, 6), target, Strategy(ND_FACTORY))
    assert built.branch == "release/v1.2.3" and built.version == "1.2.3"


def test_4795_tag_store_rebuild_reads_the_next_version_from_the_branch_name(tmp_path: Path) -> None:
    """#4795: タグだけの保存先で既にある版上げ PR の資料を作り直すと、次のバージョンは head のブランチ名から読む（タグはまだ無い）。

    書式に合わない head のブランチでは、資料を作らずに止まる。"""
    work = _units_origin(tmp_path, {"README.md": "x\n", "lib/a.dart": "a\n"}, ND_FACTORY, tag="v1.2.2")
    target = assemble.Target("production", "patch", "qa/dev", "main", "origin", units=("sprint/a",))
    built = assemble.assemble(work, _hub(tmp_path, 6), target, Strategy(ND_FACTORY))
    git_sandbox.sh(work, "push", "-q", "origin", f"{built.facts.head}:refs/pull/90/head")
    hub = _hub(tmp_path, 6)
    hub.pulls[90] = pull(90, head=built.facts.head, base="main", ref=built.branch)
    again = assemble.Target("production", "patch", "qa/dev", "main", "origin", pr=90)
    facts = assemble.collect(work, hub, again, Strategy(ND_FACTORY))
    tagged = git_sandbox.sh(work, "rev-parse", "v1.2.2^{commit}").strip()
    assert list(facts.planned) == [("r", "1.2.2", "1.2.3", tagged)] and facts.head == built.facts.head
    assert [p.number for p in facts.pulls] == [6] and facts.base == "main"
    hub.pulls[90] = pull(90, head=built.facts.head, base="main", ref="feat/x")
    with pytest.raises(assemble.AssembleError, match="リリースブランチの書式に合わず"):
        assemble.collect(work, hub, again, Strategy(ND_FACTORY))


# 業務文書だけ（trunk の production_pr、版数なし）
def test_docs_range_is_the_production_pull_and_has_no_version(tmp_path: Path) -> None:
    """受け入れ条件 12: 本番の PR を範囲にして空にならない。バージョンの行は出さず、組み立ては作らない。"""
    seed = _seed(tmp_path, {"docs/a.md": "a\n"}, section("docs"))
    git_sandbox.sh(seed, "switch", "-q", "-c", "feat/9")
    head = commit_files(seed, {"docs/b.md": "b\n"}, "書いた")
    git_sandbox.sh(seed, "switch", "-q", "main")
    work = _publish(tmp_path, seed, "main")
    git_sandbox.sh(work, "push", "-q", "origin", f"{head}:refs/pull/9/head")
    hub = _hub(tmp_path)
    hub.pulls[9] = pull(9, head=head, base="main", ref="feat/9")
    target = assemble.Target("production", "patch", "main", "main", "origin", pr=9)
    facts = assemble.collect(work, hub, target, Strategy(section("docs")))
    assert facts.planned == () and not facts.versioned and facts.head == head
    assert [c.distributed for c in facts.changes] == [("docs/b.md",)]
    with pytest.raises(assemble.NoReleasePr):
        assemble.assemble(work, hub, target, Strategy(section("docs")))
    with pytest.raises(assemble.AssembleError, match="--pr"):
        assemble.collect(work, hub, assemble.Target("production", "patch", "main", "main", "origin"), Strategy(section("docs")))


# プラグインの trunk（ai-plugins の形。base と production が同じ）
def test_trunk_collects_each_unit_from_its_previous_tag(tmp_path: Path) -> None:
    """受け入れ条件 12: 範囲は origin/main..origin/main の空でなく、単位ごとの前のタグから集める。"""
    manifest = {"plugins": [{"name": "a", "source": "./pa"}, {"name": "b", "source": "./pb"}]}
    seed = _seed(
        tmp_path,
        {
            ".claude-plugin/marketplace.json": json.dumps(manifest),
            "pa/.claude-plugin/plugin.json": json.dumps({"name": "a", "version": "1.0.0"}),
            "pb/.claude-plugin/plugin.json": json.dumps({"name": "b", "version": "2.0.0"}),
        },
        section("plugin"),
    )
    git_sandbox.sh(seed, "tag", "a--v1.0.0")
    commit_files(seed, {"pa/x.py": "x\n", "pb/y.py": "y\n"}, "両方を直した")
    git_sandbox.sh(seed, "tag", "b--v2.0.0")
    commit_files(seed, {"pa/z.py": "z\n"}, "a を直した (#11)")
    work = _publish(tmp_path, seed, "main")
    target = assemble.Target("production", "patch", "main", "main", "origin")
    facts = assemble.collect(work, _hub(tmp_path, 11), target, Strategy(section("plugin")))
    since_a = git_sandbox.sh(work, "rev-parse", "a--v1.0.0^{commit}").strip()
    assert list(facts.planned) == [("a", "1.0.0", "1.0.1", since_a)]
    assert [p.number for p in facts.pulls] == [11]
    built = assemble.assemble(work, _hub(tmp_path, 11), target, Strategy(section("plugin")))
    assert built.branch == "release/v1.0.1"
    # 結果はコントラクトの形に合う（11.0.1 の組み立ては PR を作った後に「outputs に url」で終了コード 2 になった）
    assert result.errors(release_cli.assembled(built)) == []


def test_trunk_starts_after_an_untagged_newer_version(tmp_path: Path) -> None:
    """タグのバージョンが本番の今のバージョンより古ければ、今のバージョンが入ったコミットを起点にする（11.0.1 の組み立てで、
    タグを作らずに上げた playwright-kit 4.0.4・mcp-dbhub 3.0.0 を、9 月のタグから数え直して中身の無いバージョンアップを計画した）。"""
    manifest = {"plugins": [{"name": "a", "source": "./pa"}, {"name": "b", "source": "./pb"}]}
    seed = _seed(
        tmp_path,
        {
            ".claude-plugin/marketplace.json": json.dumps(manifest),
            "pa/.claude-plugin/plugin.json": json.dumps({"name": "a", "version": "1.0.0"}),
            "pb/.claude-plugin/plugin.json": json.dumps({"name": "b", "version": "1.0.0"}),
        },
        section("plugin"),
    )
    git_sandbox.sh(seed, "tag", "a--v1.0.0")
    git_sandbox.sh(seed, "tag", "b--v1.0.0")
    commit_files(seed, {"pa/x.py": "x\n", "pb/y.py": "y\n"}, "両方を直した (#10)")
    commit_files(
        seed,
        {
            "pa/.claude-plugin/plugin.json": json.dumps({"name": "a", "version": "1.1.0"}),
            "pb/.claude-plugin/plugin.json": json.dumps({"name": "b", "version": "1.1.0"}),
        },
        "Release: タグを作らずに上げた",
    )
    bumped = git_sandbox.sh(seed, "rev-parse", "HEAD").strip()
    commit_files(seed, {"pa/z.py": "z\n"}, "a を直した (#11)")
    work = _publish(tmp_path, seed, "main")
    target = assemble.Target("production", "patch", "main", "main", "origin")
    facts = assemble.collect(work, _hub(tmp_path, 11), target, Strategy(section("plugin")))
    assert list(facts.planned) == [("a", "1.1.0", "1.1.1", bumped)]
    assert [p.number for p in facts.pulls] == [11]


def test_trunk_origin_ignores_a_tag_only_in_the_local_clone(tmp_path: Path) -> None:
    """前のリリースの起点はリモートにある正式タグから選び、手元だけのタグ（まだリリースしていない）を起点にしない。"""
    manifest = {"plugins": [{"name": "a", "source": "./pa"}]}
    seed = _seed(
        tmp_path,
        {
            ".claude-plugin/marketplace.json": json.dumps(manifest),
            "pa/.claude-plugin/plugin.json": json.dumps({"name": "a", "version": "1.0.0"}),
        },
        section("plugin"),
    )
    git_sandbox.sh(seed, "tag", "a--v1.0.0")
    commit_files(seed, {"pa/x.py": "x\n"}, "a を直した (#11)")
    work = _publish(tmp_path, seed, "main")
    git_sandbox.sh(work, "tag", "a--v1.0.1", "origin/main")
    facts = assemble.collect(
        work, _hub(tmp_path, 11), assemble.Target("production", "patch", "main", "main", "origin"), Strategy(section("plugin"))
    )
    assert [p.number for p in facts.pulls] == [11] and [p.next for p in facts.planned] == ["1.0.1"]


def test_trunk_notes_block_of_each_unit_lists_only_its_own_range(tmp_path: Path) -> None:
    """起点の違う単位を一緒に上げても、各単位の変更点のブロックにはその単位の範囲の PR だけが載る。CHANGELOG は変えない（#4882）。"""
    manifest = {"plugins": [{"name": "a", "source": "./pa"}, {"name": "b", "source": "./pb"}]}
    seed = _seed(
        tmp_path,
        {
            ".claude-plugin/marketplace.json": json.dumps(manifest),
            "pa/.claude-plugin/plugin.json": json.dumps({"name": "a", "version": "1.0.0"}),
            "pb/.claude-plugin/plugin.json": json.dumps({"name": "b", "version": "2.0.0"}),
            "CHANGELOG.md": "# 変更履歴\n",
        },
        section("plugin"),
    )
    git_sandbox.sh(seed, "tag", "a--v1.0.0")
    commit_files(seed, {"pa/x.py": "x\n", "pb/y.py": "y\n"}, "両方を直した (#10)")
    git_sandbox.sh(seed, "tag", "b--v2.0.0")
    commit_files(seed, {"pa/z.py": "z\n", "pb/w.py": "w\n"}, "両方をまた直した (#12)")
    work = _publish(tmp_path, seed, "main")
    target = assemble.Target("production", "patch", "main", "main", "origin")
    hub = _hub(tmp_path, 10, 12)
    built = assemble.assemble(work, hub, target, Strategy(section("plugin")))
    assert _show(work, f"origin/{built.branch}", "CHANGELOG.md") == "# 変更履歴\n"
    body = next(p for m, path, p in hub.requests if (m, path) == ("PATCH", "/repos/o/r/issues/90"))["body"]
    assert [(b.unit, b.pulls) for b in notes_decide.blocks(body)] == [("a", (10, 12)), ("b", (12,))]
    message = git_sandbox.sh(work, "log", "-1", "--format=%B", f"origin/{built.branch}")
    assert "Ndf-Included-Pulls: #10 #12" in message  # リリース記録が読む、承認資料の「含む PR」
    # 単位が 2 つなら、単位ごとのバージョンとその単位の範囲の PR の行も書く（記録が PR へその単位のバージョンを書く）
    assert record_decide.unit_trailer("a", "1.0.1", [10, 12]) in message and record_decide.unit_trailer("b", "2.0.1", [12]) in message


def test_trunk_other_unit_lists_only_the_pulls_that_changed_it(tmp_path: Path) -> None:
    """代表でない単位の起点が古くても（タグの無い単位）、その単位の含む PR は単位のディレクトリを変えた PR だけで、代表の単位の前の
    リリースで出した PR を含む PR・`Ndf-Unit-Pulls` に載せない（11.2.0 の組み立てで、#4882 が README だけを変えた mcp-* の範囲の
    260 件を載せた）。"""
    manifest = {"plugins": [{"name": "a", "source": "./pa"}, {"name": "b", "source": "./pb"}]}
    seed = _seed(
        tmp_path,
        {
            ".claude-plugin/marketplace.json": json.dumps(manifest),
            "pa/.claude-plugin/plugin.json": json.dumps({"name": "a", "version": "1.0.0"}),
            "pb/.claude-plugin/plugin.json": json.dumps({"name": "b", "version": "2.0.0"}),
        },
        section("plugin"),
    )
    commit_files(seed, {"pa/x.py": "x\n"}, "a だけを直した (#5)")
    commit_files(seed, {"pb/v.py": "v\n"}, "b だけを直した (#6)")
    commit_files(seed, {"pa/.claude-plugin/plugin.json": json.dumps({"name": "a", "version": "1.0.1"})}, "Release: a v1.0.1")
    git_sandbox.sh(seed, "tag", "a--v1.0.1")
    commit_files(seed, {"pa/z.py": "z\n", "pb/w.py": "w\n"}, "両方を直した (#12)")
    commit_files(seed, {"docs/d.md": "d\n"}, "文書だけを直した (#13)")
    work = _publish(tmp_path, seed, "main")
    target = assemble.Target("production", "patch", "main", "main", "origin")
    hub = _hub(tmp_path, 5, 6, 12, 13)
    built = assemble.assemble(work, hub, target, Strategy(section("plugin")))
    message = git_sandbox.sh(work, "log", "-1", "--format=%B", f"origin/{built.branch}")
    assert "Ndf-Included-Pulls: #6 #12 #13\n" in message
    assert f"{record_decide.unit_trailer('a', '1.0.2', [12, 13])}\n" in message
    assert f"{record_decide.unit_trailer('b', '2.0.1', [6, 12])}\n" in message


def test_unsupported_form_stops_every_step(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """受け入れ条件 13: 扱わない形では materials・assemble・publish が precondition で止まり、形の名前と表の在りかを出す。"""
    work = _web(tmp_path, {"src/b.ts": "b\n"})
    # materials・assemble はメインディレクトリの HEAD のコミットの設定を読むので、扱わない形の設定はコミットする（PR 4854 の r5-5）
    desktop = {"version": 1, "branch_strategy": _with_release("web-develop", form="desktop")}
    commit_files(work, {".ndf/project.json": json.dumps(desktop) + "\n"}, "扱わない形にする")
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: _hub(tmp_path))
    target = ["--base", "develop", "--production", "main", "--channel", "production"]
    for argv in (["materials", *target], ["assemble", *target], ["publish", "--revision", "HEAD"]):
        code = release_cli.main([argv[0], "--root", str(work), *argv[1:]])
        got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert code != 0 and got["cause"]["kind"] == "precondition", argv
        assert "desktop" in got["cause"]["detail"] and "release-forms.json" in got["cause"]["detail"]


def _sprints_origin(tmp_path: Path) -> Path:
    """本番（main）と、新しいファイルを足す sprint/a、main に入り済みの sprint/old、sprint/a と同じファイルを違う中身で足す
    sprint/clash を持つ origin の、main を取り出した clone。"""
    seed = _seed(tmp_path, {"a.txt": "a\n"})
    git_sandbox.sh(seed, "branch", "sprint/old")
    for name, text in (("sprint/a", "from a\n"), ("sprint/clash", "from clash\n")):
        git_sandbox.sh(seed, "switch", "-q", "-c", name, "main")
        commit_files(seed, {"shared.txt": text}, name)
    git_sandbox.sh(seed, "switch", "-q", "main")
    return _publish(tmp_path, seed, "main")


def test_units_build_merges_each_sprint_on_a_detached_head(tmp_path: Path) -> None:
    """現状固定（I-014）: 本番の HEAD から detached HEAD で単位を順に `--no-ff` でマージし、本番に入り済みの単位は飛ばして
    先頭の SHA を返す。マージの件名は `Merge <スプリント> into <リリースブランチ>`。手元のブランチは作らず動かさない。"""
    work = _sprints_origin(tmp_path)
    repo_git = git_mod.Git(work)
    head = units_mod.build(repo_git, units_mod.pin(repo_git, "origin", "main", ["sprint/old", "sprint/a"]), "release/v1.0.1")
    assert head == git_sandbox.sh(work, "rev-parse", "HEAD").strip()
    assert git_sandbox.sh(work, "log", "--format=%s", "origin/main..HEAD").splitlines() == [
        "Merge sprint/a into release/v1.0.1",
        "sprint/a",
    ]
    assert git_sandbox.sh(work, "rev-parse", "HEAD^1").strip() == git_sandbox.sh(work, "rev-parse", "origin/main").strip()
    assert repo_git.attempt("symbolic-ref", "-q", "HEAD").returncode != 0
    assert git_sandbox.sh(work, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads") == (
        "main " + git_sandbox.sh(work, "rev-parse", "origin/main")
    )


@pytest.mark.parametrize(
    ("units", "match"),
    [
        ([], "--units"),
        (["sprint/none"], "origin の sprint/none を取得できない"),
        (["sprint/a", "sprint/clash"], "sprint/clash を release/v1.0.1 へマージできない"),
    ],
)
def test_units_build_stops_without_units_unknown_sprint_or_conflict(tmp_path: Path, units: list[str], match: str) -> None:
    """現状固定（I-014）: 単位が無い・取得できない・衝突するときは `UnitsError`。衝突したマージは取り消す。"""
    work = _sprints_origin(tmp_path)
    repo_git = git_mod.Git(work)
    with pytest.raises(units_mod.UnitsError, match=match):
        units_mod.build(repo_git, units_mod.pin(repo_git, "origin", "main", units), "release/v1.0.1")
    assert git_sandbox.sh(work, "status", "--porcelain").strip() == ""
    assert not (work / ".git" / "MERGE_HEAD").exists()


def test_units_scratch_leaves_no_directory_when_the_sprint_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """スプリントを取得できず止まっても、承認資料の一時の作業場所を残さない。"""
    work = _sprints_origin(tmp_path)
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    with pytest.raises(units_mod.UnitsError, match="sprint/none"):
        with units_mod.scratch(git_mod.Git(work), "origin", "main", ["sprint/none"], "release/v0.0.0"):
            pass
    assert list(temp.iterdir()) == []


def test_units_build_uses_the_pinned_shas_after_the_sprint_moves(tmp_path: Path) -> None:
    """計画で固定した SHA から組み直す: 固定の後に origin の sprint/a が進んでも、組み直しはその変更を混ぜない。"""
    work = _sprints_origin(tmp_path)
    repo_git = git_mod.Git(work)
    pins = units_mod.pin(repo_git, "origin", "main", ["sprint/a"])
    planned = units_mod.build(repo_git, pins, "release/v0.0.0")
    git_sandbox.sh(work, "switch", "-q", "-c", "late", "origin/sprint/a")
    commit_files(work, {"late.txt": "late\n"}, "固定の後の変更")
    git_sandbox.sh(work, "push", "-q", "origin", "HEAD:refs/heads/sprint/a")
    git_sandbox.sh(work, "fetch", "-q", "origin")
    final = units_mod.build(repo_git, pins, "release/v1.0.1")
    assert git_sandbox.sh(work, "rev-parse", f"{final}^{{tree}}") == git_sandbox.sh(work, "rev-parse", f"{planned}^{{tree}}")
    assert "late.txt" not in git_sandbox.sh(work, "ls-tree", "--name-only", final)


def test_assemble_runs_steps_from_the_release_settings_and_writes_no_changelog(tmp_path: Path) -> None:
    """現状固定（I-020）: 組み立ては `.ndf/release.json` を読み、本番の段階（production）の手順だけを出すバージョンで流して、
    リリースブランチの 1 つのコミットへ入れる。CHANGELOG はどのパスのものも書かない（#4882）。"""
    settings = {
        "version": 1,
        "steps": [
            {"name": "stamp", "stage": "production", "command": ["sh", "-c", "printf %s {version} > STAMP.txt"], "writes": ["STAMP.txt"]},
            {"name": "dev-only", "stage": "dev", "command": ["sh", "-c", "printf dev > DEV.txt"]},
        ],
    }
    files = {
        "package.json": json.dumps({"name": "app", "version": "1.2.2"}) + "\n",
        "src/a.ts": "a\n",
        "docs/CHANGES.md": "# 変更履歴\n\n## v1.2.2 - 2026-01-01\n\n- 前\n",
        "CHANGELOG.md": "# 使わない\n",
        ".ndf/release.json": json.dumps(settings) + "\n",
    }
    seed = _seed(tmp_path, files, WEB)
    git_sandbox.sh(seed, "branch", "develop")
    _merge_pr(seed, "develop", 5, {"src/b.ts": "b\n"})
    work = _publish(tmp_path, seed, "develop")
    built = assemble.assemble(work, _hub(tmp_path, 5), assemble.Target("production", "patch", "develop", "main", "origin"), Strategy(WEB))
    ref = "origin/release/v1.2.3"
    assert built.branch == "release/v1.2.3"
    assert _show(work, ref, "docs/CHANGES.md") == "# 変更履歴\n\n## v1.2.2 - 2026-01-01\n\n- 前\n"
    assert _show(work, ref, "CHANGELOG.md") == "# 使わない\n"
    assert _show(work, ref, "STAMP.txt") == "1.2.3"
    assert "DEV.txt" not in git_sandbox.sh(work, "ls-tree", "--name-only", ref)
    assert git_sandbox.sh(work, "log", "--format=%s", "origin/develop.." + ref).splitlines() == ["Release: r v1.2.3"]


@pytest.mark.parametrize(
    "outputs",
    [
        {"writer": "answer"},
        {"head": "a" * 40, "state": "approved", "writer": "answer"},
        {"state": "approved", "head": "b" * 40},
        {"records": True, "production_sha": "c" * 40, "admin": False, "sync_pr": 12, "admin_record": "https://example.test/c"},
        {"product_version": "11.0.1", "included": [3798, 3800]},
        {"release": None, "verifications": []},
        {"action": "fast-forward"},
    ],
)
def test_release_steps_outputs_fit_the_result_contract(outputs: dict) -> None:
    # 11.0.0 の release-steps は、コントラクトに無い outputs のキーで結果を出せず終了コード 2 になった（approval-check の state を
    # workflow が読めず、証跡を書いてもマージへ進まない）
    assert result.errors(result.result("release-steps", result.OK, "x", outputs=outputs)) == []


def test_present_routes_fit_the_result_contract() -> None:
    # 11.0.1 の present は ask に "--by" を渡し、結果の形の誤りで終了コード 2 になった（#3804）
    got = result.result(
        "release-steps",
        result.GATE,
        "x",
        routes=release_cli.present_routes("o/r", 3803, trail.Shown("a" * 40, "b" * 64, 5, 0)),
        outputs={"head": "a" * 40},
    )
    assert result.errors(got) == []
    assert all(route["ask"] == ["by"] for route in got["routes"].values())


# 版上げの PR の探し方（`record.bump_pull`。#4882）: 公開するコミットと、出した単位とバージョン
REVISION = "c" * 40
RELEASED = [("kit", "1.2.4")]
SQUASH = {"commit": "squash", "method": "merge-queue"}
LIST_PATH = "/repos/o/r/pulls"
NOTES = f"Release: kit v1.2.4\n\n{record_decide.INCLUDED_TRAILER}: #1\nNdf-Notes: kit 1.2.4 {'0' * 64}\n"


def _row(number: int, merged: bool, merge_sha: str | None, base: str = "main") -> dict:
    """PR の一覧の 1 行（REST の形。`merged`・`mergeable_state` を持たない）。"""
    merged_at = "2026-11-30T00:00:00Z" if merged else None
    return {
        "number": number,
        "merged_at": merged_at,
        "merge_commit_sha": merge_sha,
        "base": {"ref": base},
        "head": {"ref": "release/v1.2.4"},
    }


def _bump(hub: FakeHub, number: int, merged: bool, message: str = NOTES) -> str:
    """版上げの PR `number` を足し、その PR のコミット（compare で読む）を 1 つにする。head の SHA を返す。"""
    head = str(number) * 40
    got = pull(number, head=head, ref="release/v1.2.4", merged=merged)._replace(state="closed", merge_sha=REVISION if merged else "")
    hub.pulls[number] = got
    hub.commits_of[head] = [{"sha": head, "commit": {"message": message}, "parents": [{"sha": "p" * 40}]}]
    return head


def _by_name(hub: FakeHub, *rows: dict) -> None:
    hub.lists[(LIST_PATH, "o:release/v1.2.4")] = list(rows)


def test_bump_pull_reads_the_merged_pull_of_the_commit() -> None:
    """`merge`・`squash` では、マージのコミットが公開するコミットと一致する PR を選ぶ。コミットを含むだけの PR は選ばない。"""
    hub = FakeHub()
    _bump(hub, 7, merged=True)
    hub.responses[("GET", f"/repos/o/r/commits/{REVISION}/pulls")] = [_row(5, True, "d" * 40), _row(7, True, REVISION)]
    got = record.bump_pull(hub, names_decide.NameFormats(None), REVISION, "main", RELEASED, SQUASH)
    assert got is not None and (got.pull.number, got.commits) == (7, None)
    assert not [r for r in hub.requests if r[0] == "PAGES"]


def test_bump_pull_finds_the_pull_by_branch_name_when_the_commit_has_no_pulls() -> None:
    """`commits/<SHA>/pulls` が空でも、リリースブランチの名前で閉じた PR を引ける。本文に行が無くても PR のコミットの行で選ぶ。"""
    hub = FakeHub()
    _bump(hub, 7, merged=True)
    _by_name(hub, _row(7, True, REVISION))
    got = record.bump_pull(hub, names_decide.NameFormats(None), REVISION, "main", RELEASED, SQUASH)
    assert got is not None and (got.pull.number, got.pull.body) == (7, "")
    assert ("PAGES", LIST_PATH, {"state": "closed", "base": "main", "head": "o:release/v1.2.4"}) in hub.requests
    compared = list(hub.compared)
    assert got.release_commits(hub) == hub.commits_of["7" * 40] and hub.compared == compared  # 選ぶときに読んだコミットを読み直さない


def test_bump_pull_skips_a_closed_pull_rebuilt_under_the_same_name() -> None:
    """閉じて組み立て直した前の版上げの PR は、同じ名前と同じ `Ndf-Notes` の行を持っても選ばない。"""
    hub = FakeHub()
    _bump(hub, 6, merged=False)
    _bump(hub, 7, merged=True)
    _by_name(hub, _row(6, False, None), _row(7, True, REVISION))
    got = record.bump_pull(hub, names_decide.NameFormats(None), REVISION, "main", RELEASED, SQUASH)
    assert got is not None and got.pull.number == 7


def test_bump_pull_needs_the_notes_line_of_the_released_unit() -> None:
    """名前で引いた PR のコミットに、出した単位とバージョンの `Ndf-Notes` の行が無ければ選ばない。"""
    hub = FakeHub()
    _bump(hub, 7, merged=True, message="Release: kit v1.2.4\n\nNdf-Notes: other 1.2.4 " + "0" * 64)
    _by_name(hub, _row(7, True, REVISION))
    assert record.bump_pull(hub, names_decide.NameFormats(None), REVISION, "main", RELEASED, SQUASH) is None


def test_bump_pull_reads_a_pull_closed_by_strict_squash() -> None:
    """`strict` の squash で閉じた（マージ済みでない）版上げの PR も、正規の squash（`record.landed_squash`）なら選べる。"""
    hub = FakeHub()
    head = _bump(hub, 7, merged=False)
    hub.pulls[7] = hub.pulls[7]._replace(state="open")
    message = f"Land #7\n\nNDF-Landed-PR: 7\nNDF-Approved-Head: {head}\n"
    hub.responses[("GET", f"/repos/o/r/git/commits/{REVISION}")] = {"message": message, "tree": {"sha": "w" * 40}}
    hub.responses[("GET", f"/repos/o/r/git/commits/{head}")] = {"message": NOTES, "tree": {"sha": "w" * 40}}
    hub.responses[("GET", f"/repos/o/r/compare/main...{REVISION}")] = {"status": "identical"}
    _by_name(hub, _row(7, False, None))
    strict = {"commit": "squash", "method": "strict"}
    got = record.bump_pull(hub, names_decide.NameFormats(None), REVISION, "main", RELEASED, strict)
    assert got is not None and (got.pull.number, got.pull.merge_sha) == (7, REVISION)
    landing = f"/repos/o/r/git/commits/{REVISION}"
    assert [r for r in hub.requests if r[1] == landing] == [("GET", landing, None)]  # `_strict_landed` を読み直さない


def test_bump_pull_with_rebase_does_not_need_the_merge_commit() -> None:
    """`rebase` では、版数を変えたコミットの後にコミットが並びマージのコミットが公開するコミットと違っても、マージ済みの PR を選ぶ。"""
    hub = FakeHub()
    _bump(hub, 7, merged=True)
    hub.responses[("GET", f"/repos/o/r/commits/{REVISION}/pulls")] = [_row(7, True, "f" * 40), _row(8, True, "f" * 40, base="develop")]
    rebase = {"commit": "rebase", "method": "merge-queue"}
    got = record.bump_pull(hub, names_decide.NameFormats(None), REVISION, "main", RELEASED, rebase)
    assert got is not None and got.pull.number == 7


def test_bump_pull_stops_when_two_pulls_match() -> None:
    """名前で引いて当たる版上げの PR が 2 つ以上なら、選ばずに `ManyBumpPulls` で番号を返す。"""
    hub = FakeHub()
    _bump(hub, 6, merged=True)
    _bump(hub, 7, merged=True)
    _by_name(hub, _row(6, True, REVISION), _row(7, True, REVISION))
    with pytest.raises(record.ManyBumpPulls) as raised:
        record.bump_pull(hub, names_decide.NameFormats(None), REVISION, "main", RELEASED, SQUASH)
    assert raised.value.numbers == (6, 7)
