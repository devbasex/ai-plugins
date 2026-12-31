"""マーケットプレイスとバージョンの書き換え・設定・タグと GitHub Release・worktree のクリーンアップ・サブコマンド。"""

from __future__ import annotations

import argparse
import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import git_sandbox
import pytest

from ndf import contracts
from ndf.adapters.github import GitHubError
from ndf.contracts import result as contracts_result
from ndf.adapters import git as git_mod
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import cleanup, names_decide, notes_decide, tagging
from ndf.domains.release import cli as release_cli
from ndf.domains.release import ndf_settings as decl_mod
from ndf.domains.release import plugins as plugins_mod
from ndf.domains.release import version_store as store_mod

from ._fakes import FakeHub, init_repo, not_found, pull, section, strategy, write_json


def _repo(root: Path) -> Path:
    write_json(
        root / ".claude-plugin" / "marketplace.json",
        {
            "plugins": [
                {"name": "kit", "source": "./tools/kit", "description": "Kit (v1.2.3)"},
                {"name": "mcp-x", "source": "./plugins/mcp/x"},
            ]
        },
    )
    write_json(root / "tools" / "kit" / ".claude-plugin" / "plugin.json", {"name": "kit", "version": "1.2.3"})
    write_json(root / "tools" / "kit" / ".codex-plugin" / "plugin.json", {"name": "kit", "version": "1.2.3"})
    write_json(root / "plugins" / "mcp" / "x" / ".claude-plugin" / "plugin.json", {"name": "mcp-x", "version": "0.1.0"})
    (root / "README.md").write_text("| kit | 1.2.3 |\n| other | 1.2.3 |\n", encoding="utf-8")
    return root


def test_issue_1756_plugins_come_from_the_marketplace(tmp_path: Path) -> None:
    """#1756: 名前と保存先はマーケットプレイスの登録から読む（`plugins/<名前>` の形を仮定しない）。"""
    root = _repo(tmp_path)
    found = plugins_mod.load(root)
    assert [(p.name, p.dir) for p in found] == [("kit", "tools/kit"), ("mcp-x", "plugins/mcp/x")]
    assert plugins_mod.version(root, found[1]) == "0.1.0"


def test_bump_writes_manifests_marketplace_and_declared_files(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    kit = plugins_mod.by_name(plugins_mod.load(root))["kit"]
    write_json(root / "package.json", {"name": "kit", "meta": {"version": "1.2.3"}})
    # 設定の release.version_store.files の行。pointer の無い行は名前を含む行、ある行は JSON のその位置を書き換える
    files = [{"path": "README.md"}, {"path": "package.json", "pointer": "/meta/version"}, {"path": "missing.md"}]
    written = plugins_mod.bump(root, kit, "1.2.4", files)
    assert written == [
        "tools/kit/.claude-plugin/plugin.json",
        "tools/kit/.codex-plugin/plugin.json",
        ".claude-plugin/marketplace.json",
        "README.md",
        "package.json",
    ]
    assert plugins_mod.version(root, kit) == "1.2.4"
    assert "Kit (v1.2.4)" in (root / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8")
    assert (root / "README.md").read_text(encoding="utf-8") == "| kit | 1.2.4 |\n| other | 1.2.3 |\n"
    assert json.loads((root / "package.json").read_text(encoding="utf-8"))["meta"]["version"] == "1.2.4"


def test_versions_must_agree_between_manifests(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    write_json(root / "tools" / "kit" / ".codex-plugin" / "plugin.json", {"name": "kit", "version": "9.9.9"})
    with pytest.raises(plugins_mod.PluginsError, match="そろわない"):
        plugins_mod.version(root, plugins_mod.load(root)[0])


def test_ndf_settings_defaults_and_steps(tmp_path: Path) -> None:
    init_repo(tmp_path)
    assert decl_mod.load(tmp_path) == decl_mod.NdfSettings()
    write_json(
        decl_mod.path_of(tmp_path),
        {"version": 1, "bump_undistributed": True, "steps": [{"name": "記録", "stage": "production", "command": ["true", "{version}"]}]},
    )
    got = decl_mod.load(tmp_path)
    assert got.bump_undistributed and [s.name for s in got.for_stage("production")] == ["記録"] and got.for_stage("dev") == []
    write_json(decl_mod.path_of(tmp_path), {"version": 1, "steps": [{"name": "x", "stage": "nowhere", "command": ["true"]}]})
    with pytest.raises(decl_mod.NdfSettingsError):
        decl_mod.load(tmp_path)


def test_release_settings_are_read_from_the_working_directory_not_the_main_one(tmp_path: Path) -> None:
    """`release.json` はコマンドを打った作業場所の値を使う（メインディレクトリの値と違っても）。"""
    main, linked = tmp_path / "main", tmp_path / "linked"
    main.mkdir()
    for args in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "init"], ["worktree", "add", "-q", "--detach", str(linked)]):
        subprocess.run(["git", "-c", "user.email=t@e", "-c", "user.name=t", *args], cwd=main, check=True, capture_output=True)
    write_json(main / ".ndf" / "release.json", {"version": 1, "bump_undistributed": False})
    write_json(linked / ".ndf" / "release.json", {"version": 1, "bump_undistributed": True})
    assert decl_mod.path_of(linked) == linked / ".ndf" / "release.json"
    assert decl_mod.load(linked).bump_undistributed is True
    assert decl_mod.load(main).bump_undistributed is False


# 公開の設定から外す前の既定（#7759）。内部の表の値を変えたら、ここも直す
INTERNAL_DEBT = {
    "block_lines": 6,
    "max_attempts": 2,
    "max_duplicate_lines": 10,
    "max_net_lines": 300,
    "max_new_complex": 0,
    "max_new_duplicates": 1,
    "max_place_lines": 600,
    "max_places": 10,
    "max_touches": 3,
    "max_unused": 2,
}
INTERNAL_QUEUE = {"changed_lines": 1000, "elapsed_hours": 24, "merged_pulls": 10, "same_failures": 3}


@pytest.mark.parametrize("written", [None, {"debt": {"max_complexity": 20}, "queue": {"open_pulls": 9}}])
def test_内部の値は_設定を書いても書かなくても外す前の既定のまま返る(tmp_path: Path, written: dict[str, Any] | None) -> None:
    root = init_repo(tmp_path / "repo")
    if written is not None:
        write_json(root / ".ndf" / "release.json", {"version": 1, **written})
    got = decl_mod.load(root)
    public_debt = {"max_complexity": 15 if written is None else 20, "max_file_lines": 800, "max_function_lines": 100}
    assert {k: v for k, v in got.debt.items() if k not in ("paths", "exclude")} == {**INTERNAL_DEBT, **public_debt}
    assert got.queue == {**INTERNAL_QUEUE, "patch_interval_hours": 2, "open_pulls": 6 if written is None else 9}


@pytest.mark.parametrize(("section_name", "key"), [*(("debt", k) for k in INTERNAL_DEBT), *(("queue", k) for k in INTERNAL_QUEUE)])
def test_内部の値を設定に書くと_使わずに外した項目として止まる(tmp_path: Path, section_name: str, key: str) -> None:
    root = init_repo(tmp_path / "repo")
    write_json(root / ".ndf" / "release.json", {"version": 1, section_name: {key: 77}})
    with pytest.raises(decl_mod.NdfSettingsError, match=f"/{section_name}/{key} は消す"):
        decl_mod.load(root)


@pytest.mark.parametrize(
    ("key", "value", "allowed"),
    [
        ("open_pulls", 0, "1 以上"),
        ("open_pulls", -1, "1 以上"),
        ("patch_interval_hours", -1, "0 以上"),
        ("open_pulls", "1", "integer"),
        ("patch_interval_hours", True, "number"),
    ],
)
def test_queue_の使えない値は_キーの名前と許す範囲か型を示して断る(tmp_path: Path, key: str, value: Any, allowed: str) -> None:
    root = init_repo(tmp_path / "repo")
    write_json(root / ".ndf" / "release.json", {"version": 1, "queue": {key: value}})
    with pytest.raises(decl_mod.NdfSettingsError, match=rf"queue\.{key} .*{allowed}"):
        decl_mod.load(root)


QUEUE_SCHEMA = contracts.load_json("schemas/ndf-settings/release.schema.json")["properties"]["queue"]["properties"]


@pytest.mark.parametrize("key", QUEUE_SCHEMA)
def test_queue_の読み手の下限は_スキーマの_minimum_と同じ(tmp_path: Path, key: str) -> None:
    """#7830: スキーマが許す下限の値を読め、それより小さい値は断る。"""
    root, low = init_repo(tmp_path / "repo"), QUEUE_SCHEMA[key]["minimum"]
    write_json(root / ".ndf" / "release.json", {"version": 1, "queue": {key: low}})
    assert decl_mod.load(root).queue[key] == low
    write_json(root / ".ndf" / "release.json", {"version": 1, "queue": {key: low - 1}})
    with pytest.raises(decl_mod.NdfSettingsError):
        decl_mod.load(root)


def test_組み立ては_まだ外したキーの残る本番ブランチの設定からも手順を読む(tmp_path: Path) -> None:
    """キーを消す変更そのものを `--prs` で出せる。負債と計画の読み手は、外したキーで止まる。"""
    root = init_repo(tmp_path / "repo")
    step = {"name": "記録", "stage": "production", "command": ["true"]}
    write_json(root / ".ndf" / "release.json", {"version": 1, "steps": [step], "debt": {"max_touches": 9}})
    git_sandbox.sh(root, "add", "-A")
    git_sandbox.sh(root, "commit", "-q", "-m", "設定")
    repo_git = git_mod.Git(root)
    got = decl_mod.load_at(repo_git, "HEAD", skip_dropped=True)
    assert [s.name for s in got.steps] == ["記録"] and got.debt["max_touches"] == INTERNAL_DEBT["max_touches"]
    with pytest.raises(decl_mod.NdfSettingsError, match="/debt/max_touches は消す"):
        decl_mod.load_at(repo_git, "HEAD")


def test_release_settings_outside_git_stop_instead_of_defaulting(tmp_path: Path) -> None:
    with pytest.raises(decl_mod.NdfSettingsError):
        decl_mod.load(tmp_path)


def test_declared_step_failure_is_reported(tmp_path: Path) -> None:
    with pytest.raises(decl_mod.StepFailed, match="終了コード 1"):
        decl_mod.run_step(tmp_path, decl_mod.Step("落ちる", "production", ("false",)), "1.0.0")


def test_declared_step_runs_without_the_release_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """設定の手順へは、GitHub の認証の値と環境変数で渡す git の設定（送り先の認証のヘッダー）を渡さない。"""
    for name, value in (("GH_TOKEN", "t1"), ("GITHUB_TOKEN", "t2"), ("GIT_CONFIG_COUNT", "1"), ("GIT_CONFIG_VALUE_0", "h")):
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("NDF_KEEP", "kept")
    script = "env | grep -E '^(GH_TOKEN|GITHUB_TOKEN|GIT_CONFIG_|NDF_KEEP)' | cut -d= -f1 | sort > ENV.txt"
    decl_mod.run_step(tmp_path, decl_mod.Step("環境", "production", ("sh", "-c", script)), "1.0.0")
    assert (tmp_path / "ENV.txt").read_text(encoding="utf-8").split() == ["NDF_KEEP"]


def test_only_an_opted_in_report_step_receives_the_github_auth(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`github_auth` が真の報告の手順へは GitHub の認証の値を渡し、書いていない報告の手順へは渡さない（#6125）。"""
    root = init_repo(tmp_path / "repo")
    monkeypatch.setenv("GH_TOKEN", "t1")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "h")
    command = ["sh", "-c", "echo ${GH_TOKEN:+token} ${GIT_CONFIG_VALUE_0:+config}"]
    plain = {"name": "報告", "stage": "report", "command": command}
    write_json(root / ".ndf" / "release.json", {"version": 1, "steps": [plain, {**plain, "github_auth": True}]})
    assert [decl_mod.report_text(root, s, "1.0.0") for s in decl_mod.load(root).reports()] == ["", "token"]


def _bumped_repo(tmp_path: Path) -> tuple[Path, str]:
    """kit を 1.2.2 から 1.2.3 へ上げたコミットを HEAD に持つリポジトリと、その SHA。"""
    root = _repo(init_repo(tmp_path / "repo"))
    for rel in ("tools/kit/.claude-plugin/plugin.json", "tools/kit/.codex-plugin/plugin.json"):
        write_json(root / rel, {"name": "kit", "version": "1.2.2"})
    git_sandbox.sh(root, "add", "-A")
    git_sandbox.sh(root, "commit", "-q", "-m", "init")
    for rel in ("tools/kit/.claude-plugin/plugin.json", "tools/kit/.codex-plugin/plugin.json"):
        write_json(root / rel, {"name": "kit", "version": "1.2.3"})
    git_sandbox.sh(root, "add", "-A")
    git_sandbox.sh(root, "commit", "-q", "-m", "Release: kit v1.2.3")
    return root, git_sandbox.sh(root, "rev-parse", "HEAD").strip()


def _block(unit: str = "kit", version: str = "1.2.3", text: str = "- 直した（#5）") -> str:
    return notes_decide.render_block(unit, version, [5], [text], [])


def _bump_pull(hub: FakeHub, revision: str, blocks: tuple[str, ...], *, body: str | None = None, number: int = 9) -> None:
    """コミット `revision` で本番へ入った版上げの PR。本文はブロックの並び（`body` で差し替える）、PR のコミットは各ブロックの
    `Ndf-Notes` の行を持つ。"""
    head = str(number) * 40
    got = pull(number, head=head, ref="release/v1.2.3", merged=True, body="\n\n".join(blocks) if body is None else body)
    hub.pulls[number] = got._replace(state="closed", merge_sha=revision)
    lines = [notes_decide.notes_trailer(b.unit, b.version, notes_decide.digest(b.text)) for x in blocks for b in notes_decide.blocks(x)]
    message = "Release: kit v1.2.3\n\n" + "\n".join(lines)
    hub.commits_of[head] = [{"sha": head, "commit": {"message": message}, "parents": [{"sha": "p" * 40}]}]
    row = {"number": number, "merged_at": _MERGED, "merge_commit_sha": revision, "base": {"ref": "main"}, "head": {"ref": got.head_ref}}
    hub.responses[("GET", f"/repos/o/r/commits/{revision}/pulls")] = [row]


def _absent(hub: FakeHub, *tags: str) -> None:
    for tag in tags:
        hub.responses[("GET", f"/repos/o/r/git/ref/tags/{tag}")] = not_found()
        hub.responses[("GET", f"/repos/o/r/releases/tags/{tag}")] = not_found()


def _released_bodies(hub: FakeHub) -> dict[str, str]:
    return {p["tag_name"]: p["body"] for m, path, p in hub.requests if m == "POST" and path.endswith("/releases")}


def _posted(hub: FakeHub) -> list[str]:
    return [path for m, path, _ in hub.requests if m in ("POST", "PATCH")]


def test_publish_creates_missing_tag_and_release_for_bumped_plugins(tmp_path: Path) -> None:
    root, head = _bumped_repo(tmp_path)
    hub = FakeHub()
    _bump_pull(hub, head, (_block(),))
    _absent(hub, "kit--v1.2.3")
    made = tagging.publish(root, hub, head, strategy("plugin"))
    assert [m.item() for m in made] == [
        {"kind": "tag", "name": "kit--v1.2.3", "result": "created"},
        {"kind": "release", "name": "kit--v1.2.3", "result": "created"},
    ]
    release = next(p for m, path, p in hub.requests if m == "POST" and path.endswith("/releases"))
    assert release["body"] == "## 利用者向けの変化\n\n- 直した（#5）" and release["name"] == "kit v1.2.3"


@pytest.mark.parametrize(
    ("ref", "objects", "want"),
    [
        ({"object": {"type": "commit", "sha": "HEAD"}}, {}, "exists"),
        ({"object": {"type": "tag", "sha": "t" * 40}}, {"t" * 40: "HEAD"}, "exists"),
        ({"object": {"type": "commit", "sha": "e" * 40}}, {}, "moved"),
        ({"object": {"type": "tag", "sha": "t" * 40}}, {"t" * 40: "e" * 40}, "moved"),
    ],
)
def test_issue_3615_publish_compares_where_an_existing_tag_points(tmp_path: Path, ref: dict, objects: dict, want: str) -> None:
    """I7: 同じ名前のタグがあれば、コミットまでたどった指す先（注釈付きタグはタグオブジェクトの先）を比べ、違えば止まる。"""
    root, head = _bumped_repo(tmp_path)
    hub = FakeHub()
    _bump_pull(hub, head, (_block(),))
    fill = {"HEAD": head}
    ref = {"object": {**ref["object"], "sha": fill.get(ref["object"]["sha"], ref["object"]["sha"])}}
    hub.responses[("GET", "/repos/o/r/git/ref/tags/kit--v1.2.3")] = ref
    for sha, target in objects.items():
        hub.responses[("GET", f"/repos/o/r/git/tags/{sha}")] = {"object": {"type": "commit", "sha": fill.get(target, target)}}
    if want == "moved":
        with pytest.raises(tagging.TagMoved, match="kit--v1.2.3"):
            tagging.publish(root, hub, head, strategy("plugin"))
        assert not [r for r in hub.requests if r[0] == "POST"]
        assert release_cli._stopped_of(tagging.TagMoved("x"))["cause"]["kind"] == "refused"
        return
    made = tagging.publish(root, hub, head, strategy("plugin"))
    assert made[0] == tagging.Made("tag", "kit--v1.2.3", "exists")


def _tag_only() -> Strategy:
    """タグだけの保存先（バージョンのファイルを持たない）で、タグ `v{version}` と GitHub Release を作る設定。"""
    got = section("mobile")
    got["release"].update(version_store={"kind": "tag"}, tag="v{version}", github_release=True)
    return Strategy(got)


_REV = "c" * 40
_MERGED = "2026-11-17T00:00:00Z"


def _tag_only_repo(tmp_path: Path, hub: FakeHub, rows: list) -> tuple[Path, str]:
    """タグだけの保存先のリポジトリ（コミット 1 つ）とその SHA。`rows` の `merge_commit_sha` の `_REV` をその SHA にして返す。"""
    root = init_repo(tmp_path / "repo")
    git_sandbox.sh(root, "commit", "-q", "--allow-empty", "-m", "init")
    sha = git_sandbox.sh(root, "rev-parse", "HEAD").strip()
    hub.responses[("GET", f"/repos/o/r/commits/{sha}/pulls")] = [
        {**r, "merge_commit_sha": sha} if r["merge_commit_sha"] == _REV else r for r in rows
    ]
    hub.pulls[7] = pull(7, ref="release/v1.2.3", merged=True)._replace(state="closed", merge_sha=sha)  # 行を持たない版上げの PR
    return root, sha


def _pr_row(head: str, merged: bool = True, base: str = "main", merge_sha: str = _REV) -> dict:
    """`commits/<SHA>/pulls` の行（マージ済みなら `merged_at` と `merge_commit_sha` を持つ）。"""
    row = {"number": 7, "merged_at": _MERGED if merged else None, "merge_commit_sha": merge_sha}
    return {**row, "base": {"ref": base}, "head": {"ref": head}}


@pytest.mark.parametrize(
    ("rows", "want"),
    [
        # マージしていない PR・書式に合わない PR を飛ばし、最初に合うマージ済みの PR の head を読む
        (
            [
                _pr_row("release/v9.9.9", merged=False),
                _pr_row("feat/x"),
                _pr_row("release/v1.2.3"),
                _pr_row("release/v1.2.4"),
            ],
            ["v1.2.3"],
        ),
        ([_pr_row("feat/x")], []),
        ([], []),
        # 接尾辞の付いたバージョン（開発版）は出さない
        ([_pr_row("release/v1.2.3-dev.1")], []),
        # 別のブランチへマージした PR・このコミットをマージのコミットにしない PR（コミットを含むだけ）のバージョンでは作らない
        ([_pr_row("release/v1.2.5", base="develop"), _pr_row("release/v1.2.6", merge_sha="d" * 40)], []),
        ([_pr_row("release/v1.2.5", base="develop"), _pr_row("release/v1.2.3")], ["v1.2.3"]),
    ],
)
def test_publish_with_tag_only_store_reads_the_merged_release_branch(tmp_path: Path, rows: list, want: list) -> None:
    """ファイルを持たない保存先は、そのコミットで本番ブランチへ入ったマージ済みの PR の head の名前からバージョンを読む。"""
    hub = FakeHub()
    root, sha = _tag_only_repo(tmp_path, hub, rows)
    for tag in want:
        hub.responses[("GET", f"/repos/o/r/git/ref/tags/{tag}")] = not_found()
        hub.responses[("GET", f"/repos/o/r/releases/tags/{tag}")] = not_found()
    made = tagging.publish(root, hub, sha, _tag_only())
    assert [m.name for m in made if m.kind == "tag"] == want
    posted = [path for m, path, _ in hub.requests if m == "POST"]
    assert posted == (["/repos/o/r/git/refs", "/repos/o/r/releases"] if want else [])


def test_issue_3615_publish_after_a_merged_sprint_pull_reads_no_commit(tmp_path: Path) -> None:
    """そのコミットで本番へマージした PR があれば squash の早送りでないため、コミットを読み足さない（API の呼び出しを増やさない）。"""
    hub = FakeHub()
    root, sha = _tag_only_repo(tmp_path, hub, [_pr_row("feat/x")])
    assert tagging.publish(root, hub, sha, _tag_only()) == []
    assert [path for m, path, _ in hub.requests if m == "GET" and "/git/commits/" in path] == []


@pytest.mark.parametrize(("latest", "want"), [("v1.3.0", "false"), ("v1.2.0", "true"), ("other-tag", "true"), (None, "true")])
def test_publish_keeps_a_newer_latest_release(tmp_path: Path, latest: str | None, want: str) -> None:
    """古いバージョンを後から公開・打ち直しても、今の Latest が同じ単位のより新しいバージョンなら Latest にしない。"""
    hub = FakeHub()
    root, sha = _tag_only_repo(tmp_path, hub, [_pr_row("release/v1.2.3")])
    hub.responses[("GET", "/repos/o/r/git/ref/tags/v1.2.3")] = not_found()
    hub.responses[("GET", "/repos/o/r/releases/tags/v1.2.3")] = not_found()
    hub.responses[("GET", "/repos/o/r/releases/latest")] = {"tag_name": latest} if latest else not_found()
    tagging.publish(root, hub, sha, _tag_only())
    release = next(p for m, path, p in hub.requests if m == "POST" and path.endswith("/releases"))
    assert release["make_latest"] == want


def test_publish_with_tag_only_store_reads_a_release_closed_by_strict_squash(tmp_path: Path) -> None:
    """`strict` の squash で閉じて本番へ入れたリリースの PR も、正規の squash（`record.landed_squash`）ならタグを作る。"""
    hub = FakeHub()
    root, sha = _tag_only_repo(tmp_path, hub, [])
    approved = "h" * 40
    hub.pulls[7] = pull(7, head=approved, ref="release/v1.2.3")._replace(state="closed")
    message = f"Land #7\n\nNDF-Landed-PR: 7\nNDF-Approved-Head: {approved}\nNDF-Tip: {'t' * 40}\n"
    hub.responses[("GET", f"/repos/o/r/git/commits/{sha}")] = {"message": message, "tree": {"sha": "w" * 40}}
    hub.responses[("GET", f"/repos/o/r/git/commits/{approved}")] = {"message": "Release", "tree": {"sha": "w" * 40}}
    hub.responses[("GET", f"/repos/o/r/compare/main...{sha}")] = {"status": "identical"}
    hub.responses[("GET", "/repos/o/r/git/ref/tags/v1.2.3")] = not_found()
    hub.responses[("GET", "/repos/o/r/releases/tags/v1.2.3")] = not_found()
    made = tagging.publish(root, hub, sha, _tag_only())
    assert [m.name for m in made if m.kind == "tag"] == ["v1.2.3"]


def test_publish_walks_the_pushed_range_and_reads_each_commit(tmp_path: Path) -> None:
    """`since` を渡せば、その push で入った first-parent のコミットを古い順に公開する。版上げのコミットの版上げの PR の変更点を
    本文にする。一時の作業場所は残さない。"""
    root, bumped = _bumped_repo(tmp_path)
    before = git_sandbox.sh(root, "rev-parse", f"{bumped}^").strip()
    git_sandbox.sh(root, "commit", "-q", "--allow-empty", "-m", "後の直し")
    after = git_sandbox.sh(root, "rev-parse", "HEAD").strip()
    hub = FakeHub()
    _bump_pull(hub, bumped, (_block(),))
    _absent(hub, "kit--v1.2.3")
    made = tagging.publish(root, hub, after, strategy("plugin"), since=before)
    assert [m.name for m in made] == ["kit--v1.2.3", "kit--v1.2.3"]
    tag = next(p for m, path, p in hub.requests if m == "POST" and path.endswith("/git/refs"))
    assert tag["sha"] == bumped and _released_bodies(hub) == {"kit--v1.2.3": "## 利用者向けの変化\n\n- 直した（#5）"}
    assert len(git_mod.Git(root).worktrees()) == 1


def test_publish_refuses_when_the_plugin_definitions_disagree(tmp_path: Path) -> None:
    """Claude Code の定義だけを上げたコミットでは、Codex の定義が旧いままなので正式タグを作らずに止まる。"""
    root = _repo(init_repo(tmp_path / "repo"))
    for rel in ("tools/kit/.claude-plugin/plugin.json", "tools/kit/.codex-plugin/plugin.json"):
        write_json(root / rel, {"name": "kit", "version": "1.2.2"})
    git_sandbox.sh(root, "add", "-A")
    git_sandbox.sh(root, "commit", "-q", "-m", "init")
    write_json(root / "tools/kit/.claude-plugin/plugin.json", {"name": "kit", "version": "1.2.3"})
    git_sandbox.sh(root, "commit", "-q", "-am", "片方だけ")
    hub = FakeHub()
    with pytest.raises(store_mod.StoreError, match="そろわない"):
        tagging.publish(root, hub, git_sandbox.sh(root, "rev-parse", "HEAD").strip(), strategy("plugin"))
    assert not [r for r in hub.requests if r[0] == "POST"]


@pytest.mark.parametrize("version", ["1.2.2", "1.2.3-dev.1"])
def test_publish_with_version_files_skips_unchanged_and_dev_versions(tmp_path: Path, version: str) -> None:
    """現状固定（I-003）: ファイルを持つ保存先は、第 1 親とバージョンが同じ単位と開発版を出さない（何も書かない）。"""
    root = _repo(init_repo(tmp_path / "repo"))
    for rel in ("tools/kit/.claude-plugin/plugin.json", "tools/kit/.codex-plugin/plugin.json"):
        write_json(root / rel, {"name": "kit", "version": "1.2.2"})
    git_sandbox.sh(root, "add", "-A")
    git_sandbox.sh(root, "commit", "-q", "-m", "init")
    for rel in ("tools/kit/.claude-plugin/plugin.json", "tools/kit/.codex-plugin/plugin.json"):
        write_json(root / rel, {"name": "kit", "version": version})
    (root / "tools/kit/main.py").write_text("changed = True\n", encoding="utf-8")
    git_sandbox.sh(root, "add", "-A")
    git_sandbox.sh(root, "commit", "-q", "-m", "next")
    hub = FakeHub()
    assert tagging.publish(root, hub, git_sandbox.sh(root, "rev-parse", "HEAD").strip(), strategy("plugin")) == []
    assert hub.requests == []


class _LateHub(FakeHub):
    """`commits/<SHA>/pulls` が、はじめの `empty` 回は空を返す GitHub の偽物（マージの直後の一覧）。"""

    empty: int = 0

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        got = super().rest(method, path, payload, params)
        if path.endswith("/pulls") and "/commits/" in path and self.empty:
            self.empty -= 1
            return []
        return got


def _waits() -> tuple[list[float], Callable[[float], None]]:
    """読み直しの待ち（秒）を残し、実時間を待たない `sleep` の代わり。"""
    waited: list[float] = []
    return waited, waited.append


def test_publish_takes_each_units_own_block_as_its_release_body(tmp_path: Path) -> None:
    """受け入れ条件 8: 単位が 2 つの版上げの PR では、各 Release の本文がその単位のブロックの中身で、ほかの単位の箇条を含まない。"""
    root, _ = _bumped_repo(tmp_path)
    write_json(root / "plugins" / "mcp" / "x" / ".claude-plugin" / "plugin.json", {"name": "mcp-x", "version": "0.2.0"})
    git_sandbox.sh(root, "commit", "-q", "-am", "mcp-x のバージョン")
    git_sandbox.sh(root, "reset", "-q", "--soft", "HEAD~2")
    git_sandbox.sh(root, "commit", "-q", "-m", "Release: kit v1.2.3")
    head = git_sandbox.sh(root, "rev-parse", "HEAD").strip()
    kit = notes_decide.render_block("kit", "1.2.3", [5], ["- kit の変化（#5）"], ["- kit の移行（#5）"])
    mcp = _block("mcp-x", "0.2.0", "- mcp の変化（#6）")
    hub = FakeHub()
    _bump_pull(hub, head, (kit, mcp))
    _absent(hub, "kit--v1.2.3", "mcp-x--v0.2.0")
    tagging.publish(root, hub, head, strategy("plugin"))
    assert _released_bodies(hub) == {
        "kit--v1.2.3": "## 利用者向けの変化\n\n- kit の変化（#5）\n\n## 移行の手順\n\n- kit の移行（#5）",
        "mcp-x--v0.2.0": "## 利用者向けの変化\n\n- mcp の変化（#6）",
    }


def test_publish_rereads_until_the_bump_pull_appears(tmp_path: Path) -> None:
    """版上げに見えるコミットで一覧が空なら読み直し、途中で返れば本文のそろった Release を作る。"""
    root, head = _bumped_repo(tmp_path)
    hub = _LateHub()
    hub.empty = 2
    _bump_pull(hub, head, (_block(),))
    _absent(hub, "kit--v1.2.3")
    waited, sleep = _waits()
    tagging.publish(root, hub, head, strategy("plugin"), sleep=sleep)
    assert waited == [10, 10] and _released_bodies(hub) == {"kit--v1.2.3": "## 利用者向けの変化\n\n- 直した（#5）"}


def test_publish_stops_without_a_release_and_a_rerun_completes_it(tmp_path: Path) -> None:
    """受け入れ条件 9: 上限まで版上げの PR が見つからなければ 1 行の Release もタグも作らず、打ち直すと本文のそろった Release ができる。"""
    root, bumped = _bumped_repo(tmp_path)
    before = git_sandbox.sh(root, "rev-parse", f"{bumped}^").strip()
    hub = FakeHub()
    _absent(hub, "kit--v1.2.3")
    waited, sleep = _waits()
    with pytest.raises(tagging.PublishStopped) as raised:
        tagging.publish(root, hub, bumped, strategy("plugin"), since=before, sleep=sleep)
    got = raised.value
    assert (got.kind, got.revision, got.made, waited) == ("github", bumped, [], [10] * 5) and _posted(hub) == []
    assert [r for r in hub.requests if r[0] == "PAGES"]  # 名前でも引いている
    _bump_pull(hub, bumped, (_block(),))
    made = tagging.publish(root, hub, bumped, strategy("plugin"), since=before, sleep=sleep)
    assert [m.result for m in made] == ["created", "created"]
    assert _released_bodies(hub) == {"kit--v1.2.3": "## 利用者向けの変化\n\n- 直した（#5）"}


def test_publish_stops_after_keeping_what_the_earlier_commits_made(tmp_path: Path) -> None:
    root, first = _bumped_repo(tmp_path)
    before = git_sandbox.sh(root, "rev-parse", f"{first}^").strip()
    for rel in ("tools/kit/.claude-plugin/plugin.json", "tools/kit/.codex-plugin/plugin.json"):
        write_json(root / rel, {"name": "kit", "version": "1.2.4"})
    git_sandbox.sh(root, "commit", "-q", "-am", "Release: kit v1.2.4")
    second = git_sandbox.sh(root, "rev-parse", "HEAD").strip()
    hub = FakeHub()
    _bump_pull(hub, first, (_block(),))
    hub.responses[("GET", f"/repos/o/r/commits/{second}/pulls")] = GitHubError("無い", 404)
    _absent(hub, "kit--v1.2.3")
    with pytest.raises(tagging.PublishStopped) as raised:
        tagging.publish(root, hub, second, strategy("plugin"), since=before)
    assert (raised.value.revision, [m.result for m in raised.value.made]) == (second, ["created", "created"])


@pytest.mark.parametrize("failing", ["list", "pull", "commits"])
def test_publish_stops_when_github_cannot_be_read(tmp_path: Path, failing: str) -> None:
    """一覧・本文・コミットの取得が 404 を含む誤りで失敗したら、タグも Release も作らない。"""
    root, head = _bumped_repo(tmp_path)

    class Broken(FakeHub):
        def pull(self, number: int):
            if failing == "pull":
                raise GitHubError("無い", 404)
            return super().pull(number)

        def compare_commits(self, base: str, head: str) -> list[dict]:
            if failing == "commits":
                raise GitHubError("無い", 404)
            return super().compare_commits(base, head)

    hub = Broken()
    _bump_pull(hub, head, (_block(),))
    if failing == "list":
        hub.responses[("GET", f"/repos/o/r/commits/{head}/pulls")] = GitHubError("無い", 404)
    _absent(hub, "kit--v1.2.3")
    with pytest.raises(tagging.PublishStopped) as raised:
        tagging.publish(root, hub, head, strategy("plugin"))
    assert raised.value.kind == "github" and _posted(hub) == []


@pytest.mark.parametrize("body", [_block(text="- 直した後に書き換えた（#5）"), "ブロックを消した本文"])
def test_publish_stops_when_the_block_does_not_match_the_commit(tmp_path: Path, body: str) -> None:
    root, head = _bumped_repo(tmp_path)
    hub = FakeHub()
    _bump_pull(hub, head, (_block(),), body=body)
    _absent(hub, "kit--v1.2.3")
    with pytest.raises(tagging.PublishStopped, match="kit 1.2.3") as raised:
        tagging.publish(root, hub, head, strategy("plugin"))
    assert raised.value.kind == "precondition" and _posted(hub) == []


def test_publish_stops_when_two_bump_pulls_match(tmp_path: Path) -> None:
    root, head = _bumped_repo(tmp_path)
    hub = FakeHub()
    _bump_pull(hub, head, (_block(),), number=8)
    _bump_pull(hub, head, (_block(),), number=9)
    rows = [{"number": n, "merged_at": _MERGED, "merge_commit_sha": head, "base": {"ref": "main"}} for n in (8, 9)]
    hub.responses[("GET", f"/repos/o/r/commits/{head}/pulls")] = []
    hub.lists[("/repos/o/r/pulls", "o:release/v1.2.3")] = rows
    with pytest.raises(tagging.PublishStopped, match="#8") as raised:
        tagging.publish(root, hub, head, strategy("plugin"))
    assert raised.value.kind == "precondition" and _posted(hub) == []


def test_publish_uses_one_line_for_a_pull_without_notes(tmp_path: Path) -> None:
    """受け入れ条件 10: NDF が組んだ変更点を持たない PR（手でバージョンを上げた PR）は `<名前> v<バージョン>` の 1 行。"""
    root, head = _bumped_repo(tmp_path)
    hub = FakeHub()
    _bump_pull(hub, head, (), body="手でバージョンを上げた")
    _absent(hub, "kit--v1.2.3")
    tagging.publish(root, hub, head, strategy("plugin"))
    assert _released_bodies(hub) == {"kit--v1.2.3": "kit v1.2.3"}


def test_publish_does_not_reread_for_a_direct_commit(tmp_path: Path) -> None:
    """版上げに見えない直接のコミットは、名前で引かず読み直さずに 1 行の Release を作る。"""
    root, _ = _bumped_repo(tmp_path)
    git_sandbox.sh(root, "commit", "-q", "--amend", "-m", "バージョンを手で上げる")
    head = git_sandbox.sh(root, "rev-parse", "HEAD").strip()
    hub = FakeHub()
    _absent(hub, "kit--v1.2.3")
    waited, sleep = _waits()
    tagging.publish(root, hub, head, strategy("plugin"), sleep=sleep)
    assert waited == [] and not [r for r in hub.requests if r[0] == "PAGES"]
    assert _released_bodies(hub) == {"kit--v1.2.3": "kit v1.2.3"}


def test_publish_leaves_an_existing_release_untouched(tmp_path: Path) -> None:
    """受け入れ条件 11・不変条件 I5: 同じタグの Release があれば、作成も更新も要求しない。"""
    root, head = _bumped_repo(tmp_path)
    hub = FakeHub()
    _bump_pull(hub, head, (_block(),))
    hub.responses[("GET", "/repos/o/r/git/ref/tags/kit--v1.2.3")] = {"object": {"type": "commit", "sha": head}}
    hub.responses[("GET", "/repos/o/r/releases/tags/kit--v1.2.3")] = {"tag_name": "kit--v1.2.3"}
    made = tagging.publish(root, hub, head, strategy("plugin"))
    assert [m.result for m in made] == ["exists", "exists"] and _posted(hub) == []


def test_publish_without_github_release_reads_no_pull(tmp_path: Path) -> None:
    """受け入れ条件 12: `release.github_release` が偽なら Release を作らず、版上げの PR も読まない。"""
    root, head = _bumped_repo(tmp_path)
    got = section("plugin")
    got["release"]["github_release"] = False
    hub = FakeHub()
    _absent(hub, "kit--v1.2.3")
    made = tagging.publish(root, hub, head, Strategy(got))
    assert [m.kind for m in made] == ["tag"] and not [r for r in hub.requests if r[1].endswith("/pulls")]


def test_publish_creates_nothing_when_a_block_would_be_redacted(tmp_path: Path) -> None:
    """不変条件 I4: 伏せる値がある本文では、タグも Release も作らず、単位・行番号・種類だけを返す。"""
    root, head = _bumped_repo(tmp_path)
    secret = "ghp_" + "a1" * 18
    hub = FakeHub()
    _bump_pull(hub, head, (_block(text=f"- キー {secret}（#5）"),))
    _absent(hub, "kit--v1.2.3")
    with pytest.raises(tagging.PublishStopped) as raised:
        tagging.publish(root, hub, head, strategy("plugin"))
    got = raised.value
    assert (got.kind, got.hits) == ("precondition", (("kit", 3, "secret_shape"),)) and _posted(hub) == []
    assert secret not in str(got)


def test_publish_with_tag_only_store_rereads_a_release_commit(tmp_path: Path) -> None:
    """保存先が `tag` でも、版上げに見えるコミットの PR が無ければ読み直し、上限まで無ければ黙らずに止まる。"""
    hub = _LateHub()
    root, sha = _tag_only_repo(tmp_path, hub, [_pr_row("release/v1.2.3")])
    git_sandbox.sh(root, "commit", "-q", "--amend", "--allow-empty", "-m", "Release: app v1.2.3")
    head = git_sandbox.sh(root, "rev-parse", "HEAD").strip()
    hub.responses[("GET", f"/repos/o/r/commits/{head}/pulls")] = [{**_pr_row("release/v1.2.3"), "merge_commit_sha": head}]
    _absent(hub, "v1.2.3")
    hub.empty = 100
    waited, sleep = _waits()
    with pytest.raises(tagging.PublishStopped) as raised:
        tagging.publish(root, hub, head, _tag_only(), sleep=sleep)
    assert (raised.value.kind, waited) == ("github", [10] * 5) and _posted(hub) == []
    hub.empty = 1
    waited.clear()
    made = tagging.publish(root, hub, head, _tag_only(), sleep=sleep)
    assert [m.name for m in made if m.kind == "tag"] == ["v1.2.3"] and waited == [10]


def test_publish_with_tag_only_store_and_rebase_publishes_at_the_last_commit(tmp_path: Path) -> None:
    """`rebase` で版上げの PR のコミットが 2 つ以上なら、積み直した途中のコミットでは止まらずに何も作らず、最後のコミットで作る。"""
    hub = FakeHub()
    root, before = _tag_only_repo(tmp_path, hub, [])
    shas = []
    for message in ("Release: app v1.2.3", "直し"):
        git_sandbox.sh(root, "commit", "-q", "--allow-empty", "-m", message)
        shas.append(git_sandbox.sh(root, "rev-parse", "HEAD").strip())
    middle, last = shas
    _bump_pull(hub, last, (_block(),))
    hub.responses[("GET", f"/repos/o/r/commits/{middle}/pulls")] = hub.responses[("GET", f"/repos/o/r/commits/{last}/pulls")]
    _absent(hub, "v1.2.3")
    got = _tag_only()
    rebase = Strategy({**got.section, "merge": {**got.section["merge"], "commit": "rebase"}})
    waited, sleep = _waits()
    made = tagging.publish(root, hub, last, rebase, since=before, sleep=sleep)
    assert [m.name for m in made if m.kind == "tag"] == ["v1.2.3"] and waited == []
    assert [p["sha"] for m, path, p in hub.requests if m == "POST" and path.endswith("/git/refs")] == [last]
    assert not [path for m, path, _ in hub.requests if path.endswith(f"/git/commits/{middle}")]


@pytest.mark.parametrize(
    ("message", "want"),
    [
        ("Release: kit v1.2.3 (#9)", True),
        ("Release: kit v1.2.3", True),
        ("Merge pull request #9 from o/release/v1.2.3", True),
        ("Land #9 from release/v1.2.3", True),
        ("直す\n\nNdf-Notes: kit 1.2.3 " + "0" * 64, True),
        ("Merge pull request #9 from o/feat/x", False),
        ("バージョンを手で上げる", False),
    ],
)
def test_looks_like_bump(tmp_path: Path, message: str, want: bool) -> None:
    root = init_repo(tmp_path / "repo")
    git_sandbox.sh(root, "commit", "-q", "--allow-empty", "-m", "init")
    git_sandbox.sh(root, "commit", "-q", "--allow-empty", "-m", message)
    assert tagging.looks_like_bump(git_mod.Git(root), "HEAD", names_decide.NameFormats(None)) is want


def test_looks_like_bump_reads_the_commits_a_merge_brought_in(tmp_path: Path) -> None:
    root = init_repo(tmp_path / "repo")
    git_sandbox.sh(root, "commit", "-q", "--allow-empty", "-m", "init")
    git_sandbox.sh(root, "checkout", "-q", "-b", "side")
    git_sandbox.sh(root, "commit", "-q", "--allow-empty", "-m", "バージョン\n\nNdf-Notes: kit 1.2.3 " + "0" * 64)
    git_sandbox.sh(root, "checkout", "-q", "develop")
    git_sandbox.sh(root, "merge", "-q", "--no-ff", "-m", "まとめる", "side")
    assert tagging.looks_like_bump(git_mod.Git(root), "HEAD", names_decide.NameFormats(None))


@pytest.mark.parametrize(
    ("stopped", "wants"),
    [
        (tagging.PublishStopped("github", _REV, "読めない"), ["gh run rerun", "--failed"]),
        (
            tagging.PublishStopped("precondition", _REV, "伏せる値がある", (("kit", 3, "secret_shape"),)),
            ["notes-check", "止まったバージョンの変更点の届け方"],
        ),
    ],
)
def test_cmd_publish_reports_where_it_stopped(monkeypatch: pytest.MonkeyPatch, stopped, wants: list[str]) -> None:
    stopped.made = [tagging.Made("tag", "kit--v1.2.2", "created")]

    def raise_stopped(*_args: object, **_kw: object) -> None:
        raise stopped

    monkeypatch.setattr(release_cli, "_strategy", lambda args: strategy("plugin"))
    monkeypatch.setattr(release_cli, "_hub", lambda args: FakeHub())
    monkeypatch.setattr(tagging, "publish", raise_stopped)
    got = release_cli.cmd_publish(argparse.Namespace(root=".", revision=_REV, since=None))
    assert contracts_result.errors(got) == [] and got["status"] == "stopped" and got["cause"]["kind"] == stopped.kind
    assert _REV in got["summary"] and "1 件作った" in got["summary"] and all(w in got["summary"] for w in wants)
    assert [i for i in got["items"] if i["kind"] == "redacted"] == [
        {"kind": "redacted", "unit": u, "line": n, "rule": r} for u, n, r in stopped.hits
    ]


@pytest.mark.parametrize("secret", [True, False])
def test_cmd_notes_check_reports_lines_without_the_values(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, secret: bool) -> None:
    value = "ghp_" + "a1" * 18
    path = tmp_path / "body.md"
    path.write_text(f"- 直した\n- {value if secret else '直した'}\n", encoding="utf-8")
    hub = FakeHub()
    monkeypatch.setattr(release_cli, "_hub", lambda args: hub)
    got = release_cli.cmd_notes_check(argparse.Namespace(root=".", file=str(path)))
    assert contracts_result.errors(got) == [] and value not in json.dumps(got, ensure_ascii=False) and _posted(hub) == []
    if secret:
        assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")
        assert got["items"] == [{"kind": "redacted", "line": 2, "rule": "secret_shape"}]
    else:
        assert (got["status"], got["items"]) == ("ok", [])


def _entry(path: str, branch: str | None) -> git_mod.WorktreeEntry:
    return git_mod.WorktreeEntry(Path(path), "e" * 40, branch)


def test_issue_3106_cleanup_uses_the_given_remover() -> None:
    """#3106 の残り: worktree を外す関数は呼び手が渡し（lock を外してから外す関数を渡せる）、外せないものは残して報告する。"""
    entries = [_entry("/m", "develop"), _entry("/w1", "release/v1.2.4"), _entry("/w2", "feat/x"), _entry("/w3", "release/v1.2.4")]
    seen: list[Path] = []

    def remove(path: Path) -> None:
        seen.append(path)
        if path == Path("/w3"):
            raise git_mod.GitError("locked")

    swept = cleanup.sweep(entries, ["release/v1.2.4"], remove)
    assert seen == [Path("/w1"), Path("/w3")]
    assert swept.removed == (Path("/w1"),) and swept.kept == ((Path("/w3"), "locked"),)


def _config_commit(root: Path, release: dict[str, Any], message: str) -> str:
    """`.ndf/project.json` の `release` を差し替えた plugin の設定を書いてコミットし、SHA を返す。"""
    sec = section("plugin")
    sec["release"].update(release)
    write_json(root / ".ndf" / "project.json", {"version": 1, "branch_strategy": sec})
    git_sandbox.sh(root, "add", "-A")
    git_sandbox.sh(root, "commit", "-q", "--allow-empty", "-m", message)
    return git_sandbox.sh(root, "rev-parse", "HEAD").strip()


@pytest.mark.parametrize(("then", "made_tag"), [({"tag": None}, None), ({"tag": "{plugin}-v{version}"}, "kit-v1.2.3")])
def test_pr_5197_publish_decides_each_commit_with_its_own_release_setting(
    tmp_path: Path, then: dict[str, Any], made_tag: str | None
) -> None:
    """PR 5197 の r2-6: 1 回の push の前のコミットは、公開するか・タグの書式を、そのコミットの設定で決める。後のコミットで
    `release.tag` を `null` から有効にしても、前のコミットのタグは作らない。前のコミットと後のコミットで書式が違えば、前のコミットの
    書式の名前で作る。"""
    root, _ = _bumped_repo(tmp_path)
    before = git_sandbox.sh(root, "rev-parse", "HEAD^").strip()
    git_sandbox.sh(root, "reset", "-q", "--soft", "HEAD^")
    bumped = _config_commit(root, then, "Release: kit v1.2.3")
    head = _config_commit(root, {}, "公開の設定を既定へ戻した")
    hub = FakeHub()
    _bump_pull(hub, bumped, (_block(),))
    _absent(hub, "kit--v1.2.3", "kit-v1.2.3")
    made = tagging.publish(root, hub, head, strategy("plugin"), since=before)
    assert {m.name for m in made} == ({made_tag} if made_tag else set())
    if made_tag:
        tag = next(p for m, path, p in hub.requests if m == "POST" and path.endswith("/git/refs"))
        assert tag == {"ref": f"refs/tags/{made_tag}", "sha": bumped}


def test_pr_5197_publish_reads_the_settings_of_the_pushed_commits_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PR 5197 の r2-10: HEAD より前のコミットの設定と登録は、コミットの数によらず git の 1 回の起動でまとめて読み、同じ中身の設定は
    作り直さない。"""
    root, _ = _bumped_repo(tmp_path)
    _config_commit(root, {}, "設定を置いた")
    before = git_sandbox.sh(root, "rev-parse", "HEAD").strip()
    for n in range(3):
        git_sandbox.sh(root, "commit", "-q", "--allow-empty", "-m", f"直し {n}")
    head = git_sandbox.sh(root, "rev-parse", "HEAD").strip()
    git_sandbox.sh(root, "checkout", "-q", "--detach", before)  # 作業場所の HEAD より後のコミットも読む
    batches: list[int] = []
    loads: list[str] = []
    real_blobs, real_load = git_mod.Git.blobs, tagging.branch_strategy.load_from_blobs
    monkeypatch.setattr(git_mod.Git, "blobs", lambda self, *names: batches.append(len(names)) or real_blobs(self, *names))
    monkeypatch.setattr(tagging.branch_strategy, "load_from_blobs", lambda b, c, cwd: loads.append(c) or real_load(b, c, cwd))
    assert tagging.publish(root, FakeHub(), head, strategy("plugin"), since=before) == []
    assert len(batches) == 1 and len(loads) == 1


def test_pr_5197_publish_reads_no_registration_of_a_commit_that_makes_no_tag(tmp_path: Path) -> None:
    """PR 5197 の r3-5: 公開するかを設定で決めてから登録を読む。タグを作らない設定の作業場所の HEAD でマーケットプレイスの登録を
    外しても、同じ push の前のコミット（タグを作る設定の版上げ）のタグを作る。"""
    root, _ = _bumped_repo(tmp_path)
    before = git_sandbox.sh(root, "rev-parse", "HEAD^").strip()
    git_sandbox.sh(root, "reset", "-q", "--soft", "HEAD^")
    bumped = _config_commit(root, {}, "Release: kit v1.2.3")
    (root / ".claude-plugin" / "marketplace.json").unlink()
    head = _config_commit(root, {"tag": None}, "タグを止めて登録を外した")
    hub = FakeHub()
    _bump_pull(hub, bumped, (_block(),))
    _absent(hub, "kit--v1.2.3")
    off = section("plugin")
    off["release"]["tag"] = None
    made = tagging.publish(root, hub, head, Strategy(off), since=before)
    assert [m.name for m in made if m.kind == "tag"] == ["kit--v1.2.3"]


def test_pr_5197_publish_keeps_a_newer_latest_across_a_tag_format_change(tmp_path: Path) -> None:
    """PR 5197 の r3-6: タグの書式を変えた後に、古い書式のコミットのバージョンを公開し直しても、今の書式で読んだ Latest が同じユニットのより
    新しいバージョンなら Latest にしない。"""
    root, _ = _bumped_repo(tmp_path)
    before = git_sandbox.sh(root, "rev-parse", "HEAD^").strip()
    git_sandbox.sh(root, "reset", "-q", "--soft", "HEAD^")
    bumped = _config_commit(root, {"tag": "{plugin}-v{version}"}, "Release: kit v1.2.3")
    head = _config_commit(root, {}, "タグの書式を変えた")
    hub = FakeHub()
    _bump_pull(hub, bumped, (_block(),))
    _absent(hub, "kit-v1.2.3")
    hub.responses[("GET", "/repos/o/r/releases/latest")] = {"tag_name": "kit--v1.3.0"}
    tagging.publish(root, hub, head, strategy("plugin"), since=before)
    release = next(p for m, path, p in hub.requests if m == "POST" and path.endswith("/releases"))
    assert (release["tag_name"], release["make_latest"]) == ("kit-v1.2.3", "false")


def _tag_setting(hub: FakeHub, tag: str, form: str | None) -> None:
    """Latest のタグ `tag` が指すコミットの `.ndf/project.json`（`release.tag` が `form`。None ならファイルが無い）の内容の API の応答。"""
    import base64

    path = "/repos/o/r/contents/.ndf/project.json"
    if form is None:
        hub.responses[("GET", path)] = not_found()
        return
    sec = section("plugin")
    sec["release"]["tag"] = form
    text = json.dumps({"version": 1, "branch_strategy": sec})
    hub.responses[("GET", path)] = {"content": base64.b64encode(text.encode()).decode(), "encoding": "base64"}


def test_pr_5197_publish_reads_the_latest_version_with_the_tag_format_at_its_commit(tmp_path: Path) -> None:
    """PR 5197 の r4-3・r5-6: 失敗した古い実行を再実行すると、公開するコミットも作業場所の HEAD も古いタグの書式で、新しい書式の
    Latest のタグを読めない。そのときはタグが指すコミットの設定の書式でタグを読む。人が編集できる Release の名前（ここでは古い
    バージョンに書き換えた）は根拠にせず、同じユニットのより新しいバージョンなら Latest にしない。"""
    root, _ = _bumped_repo(tmp_path)
    before = git_sandbox.sh(root, "rev-parse", "HEAD^").strip()
    git_sandbox.sh(root, "reset", "-q", "--soft", "HEAD^")
    old = {"tag": "{plugin}-v{version}"}
    bumped = _config_commit(root, old, "Release: kit v1.2.3")
    hub = FakeHub()
    _bump_pull(hub, bumped, (_block(),))
    _absent(hub, "kit-v1.2.3")
    hub.responses[("GET", "/repos/o/r/releases/latest")] = {"tag_name": "release-kit-1.3.0", "name": "kit v1.2.0"}
    _tag_setting(hub, "release-kit-1.3.0", "release-{plugin}-{version}")
    sec = section("plugin")
    sec["release"].update(old)
    tagging.publish(root, hub, bumped, Strategy(sec), since=before)
    release = next(p for m, path, p in hub.requests if m == "POST" and path.endswith("/releases"))
    assert (release["tag_name"], release["make_latest"]) == ("kit-v1.2.3", "false")


@pytest.mark.parametrize(
    ("tag", "form", "want"),
    [
        ("release-kit-1.3.0", "release-{plugin}-{version}", "false"),
        ("release-kit-1.2.0", "release-{plugin}-{version}", "true"),
        ("release-kit-extra-9.0.0", "release-{plugin}-{version}", "true"),
        ("release-kit-1.3.0", None, "true"),
    ],
)
def test_pr_5197_latest_is_judged_by_the_tag_format_at_its_commit(tag: str, form: str | None, want: str) -> None:
    """PR 5197 の r5-6・r5-10: 既知の書式で読めない Latest のタグは、タグが指すコミットの設定の書式で読む。同じユニットのより新しい
    バージョンだけ Latest にせず、別のユニット・より古いバージョン・設定が無いタグなら Latest にする（Release の名前は読まない）。"""
    hub = FakeHub()
    hub.responses[("GET", "/repos/o/r/releases/latest")] = {"tag_name": tag, "name": "kit v9.9.9"}
    _tag_setting(hub, tag, form)
    formats = names_decide.formats_of({"tag": "{plugin}-v{version}"})
    assert tagging._makes_latest(hub, (formats,), "kit", "1.2.3") == want
