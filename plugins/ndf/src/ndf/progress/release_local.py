"""書き足しの作業場所とローカルのブランチの片付け（組み立ての成功の後と失敗・組み直しの後で共有する。PR 5319 の r2-7・r2-8）。

組み立てのプランの手順 `guide-clean`（成功の後。`ndf release-steps guide-clean`）と、組み立ての片付け
（`release_ports._Real.discard_local`。失敗や組み直しの後）が、同じ確かめで消す。経路ごとに確かめが違うと、片方の経路だけが
利用者の作業場所やシンボリック参照の先のブランチを消すためである。

- 作業場所は、NDF が作った目印（テンプレートの差し込み `worktree_mark` のファイル）がブランチ名と一致し、先頭がリモートにあった
  コミットに含まれ、未コミットの変更も追跡していないファイル（無視対象を含む）も無いものだけを消す
- ブランチは、`guide-worktree` が作ったと目印に記録されたもの（作業場所と一緒に作り、それまで手元に無かったブランチ）で、
  シンボリック参照でなく、先頭がリモートにあったコミットに含まれ、どの作業場所もチェックアウトしていないものだけを、確かめた先頭を
  条件に参照先を辿らずに消す（`update-ref --no-deref -d`）。作業場所が無い・目印が合わない・既にあったブランチを使い直したときは、
  利用者のブランチかもしれず、reflog だけに残る未公開のコミットを失いうるので残す（C4。PR 5319 の r3-4）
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
# 目印の 2 行目。`guide-worktree` が作業場所と一緒にブランチを作った（それまで手元に無かった）ことを示す
BRANCH_CREATED = "created"


def _symbolic(ref: str, root: Path) -> bool:
    """参照 `ref` がシンボリック参照か。読めなければ、消さない側に倒して真（`symbolic-ref -q` は直接参照で 1、ほかの失敗で 128）。"""
    return git.Git(root).attempt("symbolic-ref", "-q", "--", ref).returncode != 1


def _mark(where: Path) -> list[str]:
    """作業場所 `where` の git ディレクトリにある、NDF の目印（テンプレート `lanes-release` の手順 `guide-worktree` が書く、差し込み
    `worktree_mark` の既定の名前のファイル）の行。1 行目はブランチ名、2 行目は作業場所と一緒にブランチを作ったときだけ `BRANCH_CREATED`。
    作業場所が無い・読めなければ空。

    覚えた git ディレクトリを使わずに求め直す。利用者が作り直した作業場所は、別の git ディレクトリを持ちうるためである。"""
    git.forget_roots()
    try:
        mark = places.git_dir(where) / str(route.params()[WORKTREE_MARK].default)
        return [line.strip() for line in mark.read_text(encoding="utf-8").splitlines()]
    except (places.PlaceError, OSError, UnicodeDecodeError):  # noqa: NDF401 ファイル: 目印を読めない作業場所は NDF が作ったと確かめられないので残す
        return []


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
    # 目印は作業場所の git ディレクトリにあり、作業場所と一緒に消えるので先に読む
    mark = _mark(where) if (where / ".git").exists() else []
    marked = mark[:1] == [branch]
    # 作業場所を先に消す。作業場所がチェックアウトしている間はブランチを消さないため
    if not _discard_worktree(root, where, marked, commits):
        left.append(f"作業場所 {where}")
    if not _discard_branch(root, branch, commits, marked and mark[1:2] == [BRANCH_CREATED]):
        left.append(f"ローカルのブランチ {branch}")
    return f"{KEPT}{'・'.join(left)}" if left else ""


def _discard_worktree(root: Path, where: Path, marked: bool, commits: Sequence[str]) -> bool:
    """作業場所 `where` を、NDF が作ったもの（`marked`。目印がブランチ名と一致した）で、失うものが無ければ消す。消せたか、もともと
    無ければ真。残したら偽。"""
    if not (where / ".git").exists():
        return True
    # 未コミットの変更がある作業場所は、`--force` の無い削除を git が断る。無視対象のファイルは git が黙って消すので先に調べる
    return (
        marked
        and published(where, "HEAD", commits)
        and not _has_untracked(where)
        and run(["git", "worktree", "remove", "--", str(where)], root).returncode == 0
    )


def _discard_branch(root: Path, branch: str, commits: Sequence[str], created: bool) -> bool:
    """ローカルのブランチ `branch` を、NDF が作ったもの（`created`。目印に記録された）で、失うものが無ければ消す。消せたか、もともと
    無ければ真。残したら偽。先端が公開済みでも、NDF が作ったと確かめられないブランチは、reflog だけに残る未公開のコミットへの
    復旧の手段を失わせうるので残す（C4。PR 5319 の r3-4）。"""
    ref = f"refs/heads/{branch}"
    try:
        held = git.Git(root).commit_or_none(ref)
    except git.GitError as exc:
        raise LocalError(f"ローカルのブランチ {branch} を読めない: {exc}") from None
    if held is None:
        return True
    if not created:
        return False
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

    取得した先頭は `fetch --porcelain` の出力から読む（`FETCH_HEAD` のファイルを読まない）。取得の後に同じリポジトリでほかの取得が
    `FETCH_HEAD` を書き換えると、別の取得先のコミットを版上げのブランチの先頭と取り違えて消しうるためである（PR 5319 の r3-5）。
    `--porcelain` を知らない Git（2.41 未満）では何も消さずに理由を返す。

    取得できない・git を打てなければ何も消さずに理由を返す。片付けは組み立ての成否に関わらないので、残しても止めない
    （残したものは、次の組み立ての前の片付け `release_ports._Real.discard_local` が同じ確かめで消す）。"""
    kept = f"作業場所 {where} とローカルのブランチ {branch} を残した"
    try:
        done = git.Git(root, deadline=time.monotonic() + limits.seconds(GIT_LIMITS)).fetch_reported(remote, f"refs/heads/{branch}")
        if done.returncode != 0:
            return f"{kept}: {remote} から版上げのブランチを取得できない"
        fetched = git.fetched_shas(done.stdout)
        if len(fetched) != 1:
            return f"{kept}: 取得した版上げのブランチの先頭を読めない"
        return discard_lossless(root, where, branch, fetched)
    except (LocalError, git.GitError) as exc:
        return f"{kept}: {exc}"
