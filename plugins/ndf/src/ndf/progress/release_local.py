"""書き足しの作業場所とローカルのブランチの片付け（組み立ての成功の後と失敗・組み直しの後で共有する。PR 5319 の r2-7・r2-8）。

組み立てのプランの手順 `guide-head`（成功の後。`ndf release-steps guide-head`）と、組み立ての片付け
（`release_ports._Real.discard_local`。失敗や組み直しの後）が、同じ確かめで消す。経路ごとに確かめが違うと、片方の経路だけが
利用者の作業場所やシンボリック参照の先のブランチを消すためである。

- 作業場所は、NDF が作った目印（テンプレートの差し込み `worktree_mark` のファイル）がブランチ名と一致し、HEAD がリモートにあった
  コミットに含まれ、未コミットの変更も追跡していないファイル（無視対象を含む）も無いものだけを消す
- ブランチは、`guide-worktree` が作ったと目印に記録されたもの（作業場所と一緒に作り、それまで手元に無かったブランチ）で、
  シンボリック参照でなく、HEAD がリモートにあったコミットに含まれ、どの作業場所もチェックアウトしていないものだけを、確かめた HEAD を
  条件に参照先を辿らずに消す（`update-ref --no-deref -d`）。作業場所が無い・目印が合わない・既にあったブランチを使い直したときは、
  利用者のブランチかもしれず、reflog だけに残る未公開のコミットを失いうるので残す（C4。PR 5319 の r3-4）
- 作ったと記録されたブランチも、reflog の最初の記録（作成の記録。`CREATION`）が目印の 3 行目と同じときだけ消す。名前が同じでも、
  利用者が消して作り直したブランチは reflog も作り直されて記録が変わるので、NDF が作った参照と確かめられず残す（PR 5319 の r4-1・r4-2）
"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Sequence
from pathlib import Path

from ndf.adapters import git, git_remote, git_untracked
from ndf.contracts import limits
from ndf.core import places, route

# git の 1 回の起動を待つ秒の上限を持つ上限の名前
GIT_LIMITS = "parallel-run.release-local"
# 残した理由の頭
KEPT = "未 push か未コミット・追跡していないファイルがあり得るので残した: "


class LocalError(Exception):
    """手元の git を打てない・ブランチを読めない・書き足しの後の HEAD を push 済みと確かめられない。組み立ての片付け（`release_ports`）は
    `PortError` にして次の観測で実行し直し、書き足しの後の確かめ（`check_after_guide`）は止まる（片付けだけの失敗なら何も消さずに理由を返す）。"""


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
# ブランチの reflog を新しい順に 1 行ずつ出す git の引数。最後の行が作成の記録（SHA と秒までの時刻）で、目印の 3 行目に書く。
# テンプレート `lanes-release` の手順 `guide-worktree` のシェルも同じ引数で書く
CREATION = ("reflog", "show", "--date=raw", "--format=%H %gd")


def _symbolic(ref: str, root: Path) -> bool:
    """参照 `ref` がシンボリック参照か。読めなければ、消さない側に倒して真（`symbolic-ref -q` は直接参照で 1、ほかの失敗で 128）。"""
    return git.Git(root).attempt("symbolic-ref", "-q", "--", ref).returncode != 1


def _mark(where: Path) -> list[str]:
    """作業場所 `where` の git ディレクトリにある、NDF の目印（テンプレート `lanes-release` の手順 `guide-worktree` が書く、差し込み
    `worktree_mark` の既定の名前のファイル）の行。1 行目はブランチ名、2 行目は作業場所と一緒にブランチを作ったときだけ `BRANCH_CREATED`、
    3 行目はそのときのブランチの作成の記録（`creation`）。作業場所が無い・読めなければ空。

    覚えた git ディレクトリを使わずに求め直す。利用者が作り直した作業場所は、別の git ディレクトリを持ちうるためである。"""
    git.forget_roots()
    try:
        mark = places.git_dir(where) / str(route.params()[WORKTREE_MARK].default)
        text = mark.read_text(encoding="utf-8")
    except (places.PlaceError, OSError, UnicodeDecodeError):
        # 目印を読めない作業場所は NDF が作ったと確かめられないので残す
        return []
    return [line.strip() for line in text.splitlines()]


def creation(root: Path, branch: str) -> str:
    """リポジトリ `root` のローカルのブランチ `branch` の reflog の最初の記録（作成の記録）。reflog が無い・読めなければ空。

    ブランチを消すと reflog も消え、同じ名前で作り直すと作り直した時点の記録から始まるので、作った参照と今の参照が同じかを見分けられる。"""
    done = run(["git", *CREATION, f"refs/heads/{branch}", "--"], root)
    lines = [line.strip() for line in done.stdout.splitlines() if line.strip()] if done.returncode == 0 else []
    return lines[-1] if lines else ""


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
    # NDF が作ったブランチの作成の記録。作業場所と一緒に作ったと目印に無ければ空
    made = mark[2] if marked and mark[1:2] == [BRANCH_CREATED] and len(mark) > 2 else ""
    # 作業場所を先に消す。作業場所がチェックアウトしている間はブランチを消さないため
    if not _discard_worktree(root, where, marked, commits):
        left.append(f"作業場所 {where}")
    if not _discard_branch(root, branch, commits, made):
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


def _discard_branch(root: Path, branch: str, commits: Sequence[str], made: str) -> bool:
    """ローカルのブランチ `branch` を、NDF が作ったもの（目印に記録した作成の記録 `made` が今の作成の記録と同じ）で、失うものが無ければ
    消す。消せたか、もともと無ければ真。残したら偽。HEAD が公開済みでも、NDF が作ったと確かめられないブランチ（`made` が空・
    利用者が同じ名前で作り直した）は、reflog だけに残る未公開のコミットへの復旧の手段を失わせうるので残す（C4。PR 5319 の r3-4・r4-1）。"""
    ref = f"refs/heads/{branch}"
    try:
        held = git.Git(root).commit_or_none(ref)
    except git.GitError as exc:
        raise LocalError(f"ローカルのブランチ {branch} を読めない: {exc}") from None
    if held is None:
        return True
    if not made or creation(root, branch) != made:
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


def check_after_guide(root: Path, remote: str, branch: str, where: Path) -> tuple[str, str]:
    """書き足しの後（組み立てのプランの手順 `guide-head`）の確かめと片付け。作業場所 `where` の HEAD を読み、リモート `remote` の
    `branch` を 1 回取得して、HEAD が取得した HEAD に含まれる（push 済み）と確かめてから、取得した HEAD をリモートにあったコミットとして
    `discard_lossless` で消す。（作業場所の HEAD、残した理由）を返す（すべて消したか、もともと無ければ理由は空）。

    取得した HEAD は取得の出力から読む（`git_remote.fetch_ref`。`FETCH_HEAD` のファイルを読まない）。取得の後に同じリポジトリでほかの
    取得が `FETCH_HEAD` を書き換えると、push していない HEAD を公開済みと記録し、組み直しの片付けが利用者の作業場所とブランチを
    消しうるためである（PR 5319 の r3-5・r4-3）。確かめと片付けが同じ取得の結果を使うので、取得は 1 回で済む。
    `--porcelain` を知らない Git（2.41 未満）の代わりの経路も `git_remote.fetch_ref` が持つ（PR 5319 の r4-5）。

    HEAD を読めない・取得できない・push されていない・確かめの git を打てなければ `LocalError`（組み立てのプランは precondition で
    止まる）。片付けで git を打てなければ何も消さずに理由を返す。片付けは組み立ての成否に関わらないので、残しても止めない（残したものは、
    次の組み立ての前の片付け `release_ports._Real.discard_local` が同じ確かめで消す）。"""
    unread = f"書き足しの作業場所 {where} の HEAD を読めない"
    try:
        head = git.Git(where).commit_or_none("HEAD") if (where / ".git").exists() else None
    except git.GitError as exc:
        raise LocalError(f"{unread}: {exc}") from None
    if head is None:
        raise LocalError(unread)
    try:
        fetched = git_remote.fetch_ref(
            git.Git(root, deadline=time.monotonic() + limits.seconds(GIT_LIMITS)), remote, f"refs/heads/{branch}"
        )
    except git.GitError as exc:
        raise LocalError(f"{remote} から版上げのブランチ {branch} の取得に失敗した: {exc}") from None
    if not published(root, head, [fetched]):
        raise LocalError("書き足しの作業場所の HEAD が版上げのブランチに push されていない")
    try:
        return head, discard_lossless(root, where, branch, [fetched])
    except (LocalError, git.GitError) as exc:
        return head, f"作業場所 {where} とローカルのブランチ {branch} を残した: {exc}"
