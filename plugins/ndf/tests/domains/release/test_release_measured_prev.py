"""負債を比べる前のバージョン（#6682）: タグを打たない日付のバージョンは版上げの PR のマージから測り、分からなければ最初のコミットへ落ちない。"""

from __future__ import annotations

from pathlib import Path

import git_sandbox

from ndf.adapters import git as git_mod
from ndf.domains.release import gather, names_decide
from ndf.domains.release import version_store as store_mod

from ._fakes import commit_files, init_repo

FORMATS = names_decide.NameFormats(tag=None)
STORE = store_mod.NoneStore("app")
UNIT = store_mod.Unit("app", "")


class NoTags:
    """リモートにタグが 1 つも無い（タグを打たないリポジトリ）。"""

    def names(self) -> frozenset[str]:
        return frozenset()


def _merge(repo: Path, branch: str, number: int) -> str:
    """`branch` に 1 コミットを足し、GitHub の件名で develop へマージしたコミット。"""
    git_sandbox.sh(repo, "checkout", "-q", "-b", branch)
    commit_files(repo, {f"{branch}.txt": branch}, branch)
    git_sandbox.sh(repo, "checkout", "-q", "develop")
    git_sandbox.sh(repo, "merge", "-q", "--no-ff", "-m", f"Merge pull request #{number} from o/{branch}", branch)
    return git_sandbox.sh(repo, "rev-parse", "HEAD").strip()


def _prev(repo: Path, until: str) -> str | None:
    return gather.measured_prev(git_mod.Git(repo), STORE, FORMATS, UNIT, f"{until}^1", NoTags())  # type: ignore[arg-type]


def test_tagless_date_versions_are_measured_from_the_previous_release_merge(tmp_path: Path) -> None:
    """タグの無い日付のバージョンは、版上げの PR の 1 つ前のマージ（first-parent）から測る。最初のコミットからは測らない。"""
    repo = init_repo(tmp_path / "repo")
    root = commit_files(repo, {"a.txt": "最初"}, "最初")
    previous = _merge(repo, "release/v2026.12.20-2339", 1606)
    _merge(repo, "feature", 1610)
    until = _merge(repo, "release/v2026.12.21-0504", 1620)
    assert _prev(repo, until) == previous != root


def test_unknown_previous_release_is_none_not_the_first_commit(tmp_path: Path) -> None:
    """タグも版上げの PR のマージも無ければ None（測らない）。承認資料の起点は今までどおり最初のコミット。"""
    repo = init_repo(tmp_path / "repo")
    root = commit_files(repo, {"a.txt": "最初"}, "最初")
    until = _merge(repo, "feature", 3)
    assert _prev(repo, until) is None
    since = gather.prev_releases(git_mod.Git(repo), STORE, FORMATS, [UNIT], f"{until}^1", NoTags())  # type: ignore[arg-type]
    assert since == {"app": root}
