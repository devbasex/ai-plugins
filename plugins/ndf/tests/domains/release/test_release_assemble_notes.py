"""版上げの組み立てが、含む PR の本文から単位ごとの変更点を組んで版上げの PR の本文とコミットに載せること（#4882）。"""

from __future__ import annotations

import json
from pathlib import Path

import git_sandbox
import pytest

from ndf.adapters import git as git_mod
from ndf.adapters import publish as publish_mod
from ndf.adapters.github import GitHubError, Pull
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import assemble, forms_decide, gather, materials_decide, names_decide, notes_decide, version_decide
from ndf.domains.release import cli as release_cli
from ndf.domains.release import version_store as store_mod
from ndf.domains.release.since_decide import SpanKind

from ._fakes import FakeHub, clone, commit_files, init_repo, section
from .test_release_assemble import STRATEGY, _hub, _node, _origin_with_change, _target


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


def _bundled_history(tmp_path: Path, branch: str) -> tuple[Path, dict[str, str]]:
    """本番（main）へ、スプリントの PR #11・#12 を入れた組み立てのブランチ `branch` を #91 で入れた履歴（#5119）。"""
    repo = init_repo(tmp_path / "repo")
    shas = {"root": _commit(repo, {"README.md": "r\n"}, "init")}
    _sh(repo, "switch", "-q", "-c", "main")
    for number in (11, 12):
        _sh(repo, "switch", "-q", "-c", f"feat/{number}", "main")
        shas[str(number)] = _commit(repo, {f"tools/kit/{number}.py": "x\n"}, f"change {number}")
    _sh(repo, "switch", "-q", "-c", branch, "main")
    for number in (11, 12):
        _sh(repo, "merge", "-q", "--no-ff", f"feat/{number}", "-m", f"Merge pull request #{number} from o/feat/{number}")
    _sh(repo, "switch", "-q", "main")
    _sh(repo, "merge", "-q", "--no-ff", branch, "-m", f"Merge pull request #91 from o/{branch}")
    return repo, shas


@pytest.mark.parametrize("branch", ["release/bundle-11-12", "release/v1.2.4"])
def test_issue_5119_included_commits_count_the_pulls_inside_an_assembled_merge(tmp_path: Path, branch: str) -> None:
    """まとめの PR・版上げの PR のマージは、自身の番号（#91）を数えず、中のスプリントの PR をスプリントの側のコミットで数える。"""
    repo, shas = _bundled_history(tmp_path, branch)
    got = gather.included_commits(git_mod.Git(repo), shas["root"], "main", "main", FORMATS)
    assert got.keys() == {11, 12}
    assert gather.included(git_mod.Git(repo), shas["root"], "main", "main", FORMATS) == [11, 12]
    # 範囲にそのマージが無ければ、これまでと同じ集合（空）
    assert gather.included_commits(git_mod.Git(repo), "main", "main", "main", FORMATS) == {}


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


# 組み立て（#4882）
@pytest.mark.parametrize("changelog", [True, False])
def test_issue_4882_assemble_never_writes_the_changelog(tmp_path: Path, changelog: bool) -> None:
    """`CHANGELOG.md` があっても変えず、無くても作らない（受け入れ条件 1・I6）。"""
    work = _origin_with_change(tmp_path, test_only=False, changelog=changelog)
    built = assemble.assemble(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    ref = f"origin/{built.branch}"
    assert "CHANGELOG.md" not in _sh(work, "diff", "--name-only", "origin/develop", ref).splitlines()
    assert ("CHANGELOG.md" in _sh(work, "ls-tree", "--name-only", ref).splitlines()) is changelog


BODY_5 = """概要の文。

## 利用者向けの変化

- 直した
  - 子の箇条
- 続きの行のある項目
続きの行

```sh
ndf release-steps notes
```

## 移行の手順

- 設定の項目を消す

Closes #3
"""


def _pull_body(hub: FakeHub) -> str:
    return next(p for m, path, p in hub.requests if (m, path) == ("PATCH", "/repos/o/r/issues/9"))["body"]


def test_issue_4882_assemble_puts_the_notes_in_the_body_and_their_digest_in_the_commit(tmp_path: Path) -> None:
    """本文の単位のブロックが含む PR の箇条を `（#番号）`・入れ子・コードブロックを保って持ち、その SHA-256 が版上げのコミットの
    `Ndf-Notes` の行と一致する（受け入れ条件 2・3、I1）。"""
    work = _origin_with_change(tmp_path, test_only=False)
    hub = _hub(tmp_path, BODY_5)
    built = assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    body = _pull_body(hub)
    message = _sh(work, "log", "-1", "--format=%B", f"origin/{built.branch}")
    recorded = notes_decide.notes_of_message(message)
    assert list(recorded) == [("kit", "1.2.4")] and notes_decide.mismatched(body, recorded) == []
    (block,) = notes_decide.blocks(body)
    assert block.pulls == (5,) and block.text == built.facts.notes[0].block
    assert "- 直した（#5）\n  - 子の箇条\n- 続きの行のある項目（#5）\n  続きの行\n\n  ```sh\n  ndf release-steps notes\n  ```" in block.text
    assert "#### 移行の手順\n\n- 設定の項目を消す（#5）" in block.text and "Closes" not in block.text and "概要の文" not in block.text
    assert "Ndf-Included-Pulls: #5" in message


def test_issue_4882_assemble_pushes_nothing_when_the_bodies_cannot_be_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """含む PR の本文を読めなければ、箇条を落とした版上げの PR を作らない（ブランチも PR も無い。受け入れ条件 6・I2）。"""
    work = _origin_with_change(tmp_path, test_only=False)
    hub = _hub(tmp_path)

    def failed(*_args: object, **_kwargs: object) -> dict:
        raise GitHubError("bad gateway", 502)

    monkeypatch.setattr(hub, "nodes", failed)
    with pytest.raises(GitHubError):
        assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    assert not [r for r in hub.requests if r[0] in ("POST", "PATCH")]
    assert _sh(work, "ls-remote", "--heads", "origin", "release/v1.2.4") == ""


def test_issue_4882_assemble_stops_before_pushing_when_the_notes_are_too_long(tmp_path: Path) -> None:
    """提示のコメントの形が上限を超えれば push せずに `TooLong` で止まり、超えた文字数と PR ごとの文字数を返す（受け入れ条件 6）。"""
    work = _origin_with_change(tmp_path, test_only=False)
    hub = _hub(tmp_path, "## 利用者向けの変化\n\n- " + "長" * 70000 + "\n")
    with pytest.raises(assemble.TooLong) as caught:
        assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    assert caught.value.excess > 0
    assert caught.value.items == [{"kind": "pull", "number": 5, "chars": len("- " + "長" * 70000 + "（#5）")}]
    assert not [r for r in hub.requests if r[0] in ("POST", "PATCH")]
    assert _sh(work, "ls-remote", "--heads", "origin", "release/v1.2.4") == ""


def test_issue_4882_assemble_digests_the_block_after_the_scrub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """公開の書き先では、ブロックを伏せ字の検査に通した後の文字列を本文とコミットの値の両方に使う。"""
    work = _origin_with_change(tmp_path, test_only=False)
    hub = _hub(tmp_path, "## 利用者向けの変化\n\n- /home/someone/x を読む\n")
    monkeypatch.setattr(hub, "visibilities", lambda repos: {r: "PUBLIC" for r in repos})
    built = assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    body = _pull_body(hub)
    assert "/home/someone" not in body and "/home/someone" not in built.facts.notes[0].block
    message = _sh(work, "log", "-1", "--format=%B", f"origin/{built.branch}")
    assert notes_decide.mismatched(body, notes_decide.notes_of_message(message)) == []


def test_issue_4882_assemble_stops_on_a_secret_in_the_notes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ブロックに秘密の環境変数の値があれば、伏せずに何も書かずに止まる。"""
    secret = "s3cret-value-for-the-test-0123456789"
    monkeypatch.setenv("NDF_TEST_API_TOKEN", secret)
    work = _origin_with_change(tmp_path, test_only=False)
    hub = _hub(tmp_path, f"## 利用者向けの変化\n\n- {secret} を使う\n")
    with pytest.raises(publish_mod.SteadySecret):
        assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    assert not [r for r in hub.requests if r[0] in ("POST", "PATCH")]
    assert _sh(work, "ls-remote", "--heads", "origin", "release/v1.2.4") == ""


def _two_units_origin(tmp_path: Path) -> Path:
    """プラグイン a（pa）・b（pb）の trunk に、a を変えた #10、b を変えた #11、単位の外で移行の手順を持つ #12、単位の外で
    変更点を持たない #13 を入れた origin の clone。どちらの単位も前のタグ（最初のコミット）から上げる。"""
    manifest = {"plugins": [{"name": "a", "source": "./pa"}, {"name": "b", "source": "./pb"}]}
    seed = init_repo(tmp_path / "seed")
    commit_files(
        seed,
        {
            ".claude-plugin/marketplace.json": json.dumps(manifest),
            "pa/.claude-plugin/plugin.json": json.dumps({"name": "a", "version": "1.0.0"}),
            "pb/.claude-plugin/plugin.json": json.dumps({"name": "b", "version": "2.0.0"}),
            ".ndf/project.json": json.dumps({"version": 1, "branch_strategy": section("plugin")}) + "\n",
        },
        "init",
    )
    _sh(seed, "branch", "-M", "main")
    _sh(seed, "tag", "a--v1.0.0")
    _sh(seed, "tag", "b--v2.0.0")
    commit_files(seed, {"pa/x.py": "x\n"}, "a を直した (#10)")
    commit_files(seed, {"pb/y.py": "y\n"}, "b を直した (#11)")
    commit_files(seed, {"lib/z.py": "z\n"}, "共有を直した (#12)")
    commit_files(seed, {"docs/d.md": "d\n"}, "設計 (#13)")
    origin = tmp_path / "origin.git"
    _sh(tmp_path, "clone", "-q", "--bare", str(seed), str(origin))
    return clone(tmp_path, origin, "work", "main")


TWO_BODIES = {
    10: "## 利用者向けの変化\n\n- a を直した\n",
    11: "",
    12: "## 移行の手順\n\n- 共有の設定を消す\n",
    13: "## 利用者向けの変化\n\n無し\n",
}


def _two_units_hub(tmp_path: Path) -> FakeHub:
    nodes = {n: {"number": n, "title": f"PR {n}", "body": b, "commits": {"nodes": []}} for n, b in TWO_BODIES.items()}
    hub = FakeHub(node_data=nodes, origin=tmp_path / "origin.git")
    hub.responses[("POST", "/repos/o/r/pulls")] = {"number": 9, "html_url": "https://example.invalid/pull/9"}
    hub.responses[("PATCH", "/repos/o/r/issues/9")] = {"html_url": "https://example.invalid/pull/9"}
    return hub


@pytest.mark.parametrize("github_release", [True, False])
def test_issue_4882_assemble_places_each_pull_in_the_unit_it_changed(tmp_path: Path, github_release: bool) -> None:
    """単位ごとのブロックに、その単位のディレクトリを変えた PR だけが載る。単位の外の PR は、移行の手順か利用者向けの変化を
    持てば代表の単位（a）のブロックだけに載り、持たなければ「載らない PR」の行に出る（受け入れ条件 2）。Release を作らない
    設定でもブロックを載せる（受け入れ条件 12）。"""
    work = _two_units_origin(tmp_path)
    got = section("plugin")
    got["release"]["github_release"] = github_release
    hub = _two_units_hub(tmp_path)
    built = assemble.assemble(work, hub, assemble.Target("production", "patch", "main", "main", "origin"), Strategy(got))
    body = _pull_body(hub)
    assert [(b.unit, b.version, b.pulls) for b in notes_decide.blocks(body)] == [("a", "1.0.1", (10, 12)), ("b", "2.0.1", (11,))]
    a_block, b_block = (b.text for b in notes_decide.blocks(body))
    assert "- a を直した（#10）" in a_block and "- 共有の設定を消す（#12）" in a_block and "#11" not in a_block
    assert "- PR 11（#11）" in b_block and "#12" not in b_block
    assert (built.facts.representative, built.facts.outside, built.facts.unplaced) == ("a", (12,), (13,))
    assert "- どの単位のディレクトリも変えていないので a に載せた PR: #12" in body and "- どの単位の変更点にも載らない PR: #13" in body
    message = _sh(work, "log", "-1", "--format=%B", f"origin/{built.branch}")
    assert notes_decide.mismatched(body, notes_decide.notes_of_message(message)) == []
    assert set(notes_decide.notes_of_message(message)) == {("a", "1.0.1"), ("b", "2.0.1")}


def test_issue_4882_assemble_applies_the_replaces_within_a_block(tmp_path: Path) -> None:
    """同じブロックの前の PR の箇条を指す置き換える箇条はその箇条を変化から外し、前の PR の移行の手順は残す。ほかの単位の
    ブロックの PR を指す行は何も外さず、承認資料の「当たらなかった置き換える箇条」に出る（受け入れ条件 5）。"""
    work = _two_units_origin(tmp_path)
    hub = _two_units_hub(tmp_path)
    hub.node_data[10]["body"] = "## 利用者向けの変化\n\n- a を直した\n- a を速くした\n\n## 移行の手順\n\n- a の設定を消す\n"
    hub.node_data[12]["body"] = "## 移行の手順\n\n- 共有の設定を消す\n\n## 置き換える箇条\n\n- #10: a を直した（#10）\n- #11: PR 11\n"
    assemble.assemble(work, hub, assemble.Target("production", "patch", "main", "main", "origin"), Strategy(section("plugin")))
    body = _pull_body(hub)
    a_block, b_block = (b.text for b in notes_decide.blocks(body))
    assert "a を直した" not in a_block and "- a を速くした（#10）" in a_block and "- a の設定を消す（#10）" in a_block
    assert "- PR 11（#11）" in b_block
    assert "- 当たらなかった置き換える箇条: #12 → #11: PR 11" in body


def test_issue_4882_unit_trailers_add_the_outside_pulls_to_the_representative() -> None:
    """代表の単位の `Ndf-Unit-Pulls` に、代表へ載せた単位の外の PR を足す。単位が 1 つなら行を書かない。"""
    planned = (version_decide.Planned("a", "1.0.0", "1.0.1", "s"), version_decide.Planned("b", "2.0.0", "2.0.1", "s"))
    facts = materials_decide.Facts(
        "production", planned, (), (), (), "h", forms_decide.facts_of(STRATEGY.section, "main"), True, "main", "c1"
    )
    facts = facts._replace(representative="a", outside=(12,))
    read = assemble._Read(facts, store_mod.PluginStore(Path(".")), {"a": frozenset({10}), "b": frozenset({11})}, {})
    assert assemble._unit_trailers(read) == "Ndf-Unit-Pulls: a 1.0.1 #10 #12\nNdf-Unit-Pulls: b 2.0.1 #11\n"
    single = read._replace(facts=facts._replace(planned=planned[:1]))
    assert assemble._unit_trailers(single) == ""


def test_issue_4882_cli_reports_limit_and_github() -> None:
    """上限を超えた組み立ては `limit`（超えた文字数と PR ごとの文字数）、組み立ての GitHub の誤りは `github` で返す。"""
    items = [{"kind": "pull", "number": 5, "chars": 70000}]
    got = release_cli._stopped_of(assemble.TooLong(12, items), "assemble")
    assert (got["cause"]["kind"], got["outputs"], got["items"]) == ("limit", {"excess": 12}, items)
    assert release_cli._stopped_of(GitHubError("bad gateway", 502), "assemble")["cause"]["kind"] == "github"
