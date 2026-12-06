"""書き足しの作業場所とローカルのブランチの片付け（組み立ての成功の後と失敗・組み直しの後で共有する。PR 5319 の r2-7・r2-8）。

組み立てのプランの手順 `guide-clean`（成功の後。`ndf release-steps guide-clean`）と、組み立ての片付け
（`release_ports._Real.discard_local`。失敗や組み直しの後）が、同じ確かめで消す。経路ごとに確かめが違うと、片方の経路だけが
利用者の作業場所やシンボリック参照の先のブランチを消すためである。

- 作業場所は、NDF が作った目印（テンプレートの差し込み `worktree_mark` のファイル）がブランチ名と一致し、先頭がリモートにあった
  コミットに含まれ、未コミットの変更も追跡していないファイル（無視対象を含む）も無いものだけを消す
- ブランチは、シンボリック参照でなく、先頭がリモートにあったコミットに含まれ、どの作業場所もチェックアウトしていないものだけを、
  確かめた先頭を条件に参照先を辿らずに消す（`update-ref --no-deref -d`）
"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Sequence
from pathlib import Path

from ndf.adapters import git, git_untracked
from ndf.contracts import limits
from ndf.core import places, route

# git の 1 回の起動を待つ秒の上限を持つ上限の名前
GIT_LIMITS = "parallel-run.release-local"
# 残した理由の頭
KEPT = "未 push か未コミット・追跡していないファイルがあり得るので残した: "


class LocalError(Exception):
    """手元の git を打てない・ブランチを読めない。組み立ての片付け（`release_ports`）は `PortError` にして次の観測で実行し直し、
    書き足しの後の片付け（`clean_after_guide`）は何も消さずに理由を返す。"""


def run(argv: Sequence[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """コマンドを打って結果を返す。打てなければ `LocalError`（0 以外の終了は呼び手が読む）。"""
    try:
        return subprocess.run(list(argv), cwd=str(cwd), capture_output=True, text=True, check=False, timeout=limits.seconds(GIT_LIMITS))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LocalError(f"{' '.join(argv[:3])} を打てない: {exc}") from None


# 書き足しの作業場所を NDF が作った目印のファイル名を持つ、テンプレートの差し込みの名前（値は `params.json` の既定だけが持つ）
WORKTREE_MARK = "worktree_mark"


def _symbolic(ref: str, root: Path) -> bool:
    """参照 `ref` がシンボリック参照か。読めなければ、消さない側に倒して真（`symbolic-ref -q` は直接参照で 1、ほかの失敗で 128）。"""
    return git.Git(root).attempt("symbolic-ref", "-q", "--", ref).returncode != 1


def _worktree_marked(where: Path, branch: str) -> bool:
    """作業場所 `where` の git ディレクトリに、NDF が `branch` のために作った目印（テンプレート `lanes-release` の手順 `guide-worktree` が
    書く、差し込み `worktree_mark` の既定の名前のファイル）があるか。読めなければ偽。

    覚えた git ディレクトリを使わずに求め直す。利用者が作り直した作業場所は、別の git ディレクトリを持ちうるためである。"""
    git.forget_roots()
    try:
        mark = places.git_dir(where) / str(route.params()[WORKTREE_MARK].default)
        return mark.read_text(encoding="utf-8").strip() == branch
    except (places.PlaceError, OSError, UnicodeDecodeError):  # noqa: NDF401 ファイル: 目印を読めない作業場所は NDF が作ったと確かめられないので残す
        return False


def _has_untracked(where: Path) -> bool:
    """作業場所 `where` に追跡していないファイル（無視対象を含む）があるか。読めなければ、消さない側に倒して真。

    git は `core.fsmonitor` の応答を待つことがあるので、上限（`GIT_LIMITS`）の秒で打ち切る。打ち切れば作業場所を残し、取り下げの記録と次のレーンの
    起動へ進む。
    """
    try:
        return bool(git_untracked.untracked_paths(git.Git(where, deadline=time.monotonic() + limits.seconds(GIT_LIMITS)), directories=True))
    except git.GitError:  # noqa: NDF401 外部コマンド: 読めなければ消さない側に倒す
        return True


def published(cwd: Path, ref: str, commits: Sequence[str]) -> bool:
    """`cwd` で、`ref` が `commits`（リモートにあったコミット）のどれかに含まれるか。"""
    return any(run(["git", "merge-base", "--is-ancestor", ref, c], cwd).returncode == 0 for c in commits)  # noqa: NDF201 上限: リモートにあったコミットの数（組み立ての記録の HEAD と取得したブランチの先頭）


def discard_lossless(root: Path, where: Path, branch: str, commits: Sequence[str]) -> str:
    """リポジトリ `root` の書き足しの作業場所 `where` とローカルのブランチ `branch` のうち、失うものの無いものを消す。残した理由を返す
    （すべて消したか、もともと無ければ空）。`commits` はリモートにあったコミットで、空なら何も消さない。"""
    left = []
    # 作業場所を先に消す。作業場所がチェックアウトしている間はブランチを消さないため
    if not _discard_worktree(root, where, branch, commits):
        left.append(f"作業場所 {where}")
    if not _discard_branch(root, branch, commits):
        left.append(f"ローカルのブランチ {branch}")
    return f"{KEPT}{'・'.join(left)}" if left else ""


def _discard_worktree(root: Path, where: Path, branch: str, commits: Sequence[str]) -> bool:
    """作業場所 `where` を、NDF が `branch` のために作ったもので、失うものが無ければ消す。消せたか、もともと無ければ真。残したら偽。"""
    if not (where / ".git").exists():
        return True
    # 未コミットの変更がある作業場所は、`--force` の無い削除を git が断る。無視対象のファイルは git が黙って消すので先に調べる
    return (
        _worktree_marked(where, branch)
        and published(where, "HEAD", commits)
        and not _has_untracked(where)
        and run(["git", "worktree", "remove", "--", str(where)], root).returncode == 0
    )


def _discard_branch(root: Path, branch: str, commits: Sequence[str]) -> bool:
    """ローカルのブランチ `branch` を、失うものが無ければ消す。消せたか、もともと無ければ真。残したら偽。"""
    ref = f"refs/heads/{branch}"
    try:
        held = git.Git(root).commit_or_none(ref)
    except git.GitError as exc:
        raise LocalError(f"ローカルのブランチ {branch} を読めない: {exc}") from None
    if held is None:
        return True
    # 確かめた先頭 `held` を条件に消す。確かめの後にブランチが進めば `update-ref` が断る。チェックアウト中のブランチは消さない。
    # シンボリック参照は、比較が参照先の値で通り、チェックアウトの確かめが参照元の名前で通るので消さない。削除も参照先を辿らない（r1-7）
    return (
        not _symbolic(ref, root)
        and published(root, held, commits)
        and not _checked_out(root, ref)
        and run(["git", "update-ref", "--no-deref", "-d", ref, held], root).returncode == 0
    )


def _checked_out(root: Path, ref: str) -> bool:
    """どこかの作業場所が `ref` をチェックアウトしているか。一覧を読めなければ、消さない側に倒して真。"""
    done = run(["git", "worktree", "list", "--porcelain"], root)
    return done.returncode != 0 or f"branch {ref}" in done.stdout.splitlines()


def clean_after_guide(root: Path, remote: str, branch: str, where: Path) -> str:
    """書き足しの後（組み立てのプランの手順 `guide-clean`）の片付け。リモート `remote` の `branch` を取得し、その先頭をリモートにあった
    コミットとして `discard_lossless` で消す。残した理由を返す（すべて消したか、もともと無ければ空）。

    取得できない・git を打てなければ何も消さずに理由を返す。片付けは組み立ての成否に関わらないので、残しても止めない
    （残したものは、次の組み立ての前の片付け `release_ports._Real.discard_local` が同じ確かめで消す）。"""
    kept = f"作業場所 {where} とローカルのブランチ {branch} を残した"
    try:
        if run(["git", "fetch", "--quiet", "--", remote, f"refs/heads/{branch}"], root).returncode != 0:
            return f"{kept}: {remote} から版上げのブランチを取得できない"
        fetched = run(["git", "rev-parse", "FETCH_HEAD^{commit}"], root)
        if fetched.returncode != 0:
            return f"{kept}: 取得した版上げのブランチの先頭を読めない"
        return discard_lossless(root, where, branch, [fetched.stdout.strip()])
    except LocalError as exc:
        return f"{kept}: {exc}"
