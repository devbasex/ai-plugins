"""Issue の番号から要求仕様書を探して返す（#4735 の決定 2。詳細設計の「要求仕様書の読み出し」）。

読み先は、作業場所の `issues/` → このブランチで消した要求仕様書の最後の内容 → 起点コミットのツリーの順で、番号ごとに最初に見つかった読み先で止める。
読むのは番号の名前（`issue_docs.requirements_path`）と一致するファイルだけで、番号を指すパスは 1 つなので同じ読み先に候補が
2 本以上になることは無い。読み先ごとの読み出しは残った番号をまとめて 1 回で行うので、git の起動は番号の数に比例しない。
読めないツリーや本文は、要求仕様書が無いとはみなさずに止まる。
"""

from __future__ import annotations

import contextlib
import functools
import os
import posixpath
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters.git import REGULAR_MODES, Git, GitError
from ndf.contracts import worker_paths
from ndf.core import issue_docs, requirements_history
from ndf.core.requirements_decide import Doc, Lookup, RequirementsError, parse_doc

# 結果 JSON の `source` の値。並びはスキーマの列挙のとおりで、最後の `release` はリリースしたバージョンの読み出しが使う
SOURCES: tuple[str, ...] = tuple(
    contracts.load_json("schemas/io/records.result.schema.json")["properties"]["items"]["items"]["properties"]["source"]["enum"]
)
_WORKTREE, _HISTORY, _TREE = SOURCES[:3]
# 要求仕様書を置くディレクトリ
_FOLDER = posixpath.dirname(issue_docs.requirements_path(1))


def base_commit(git: Git, remote: str, base: str) -> str:
    """起点（`<remote>/<base>` のリモート追跡ブランチ）を 1 回だけコミットに解決する。無ければ止まる。"""
    name = f"{remote}/{base}"
    with _fetch_stops():
        commit = git.commit_or_none(f"refs/remotes/{name}")
    if commit is None:
        raise RequirementsError("precondition", f"起点のリモート追跡ブランチ {name} が無い。`git fetch {remote}` の後で打ち直す")
    return commit


def worktree_candidates(root: Path, numbers: frozenset[int]) -> dict[str, bytes]:
    """作業場所の `issues/` から、番号の要求仕様書をパスごとのバイト列で返す（追跡していないファイルを含む）。

    ほかの利用者が用意・差し替え・書き換えできる名前は、内容を読まずに `RequirementsError("precondition")` で止まる。
    作業場所の根は祖先のリンクを検査しながら開き（`open_resolved`）、`issues/` はその記述子からリンクをたどらずに開く。
    `issues/` は所有者を問わずに開き（root の持ち物の読み取り専用のチェックアウトも読む）、`issues/` と祖先をほかの利用者が
    差し替えられないことを、候補を読む前に確かめる（候補を外されて、履歴や起点の古い要求仕様書へ進まないため）。
    `issues/` が無いときも、根を同じく確かめてから無いとみなす。根そのものを開けなければ止まる
    （移された作業場所を「要求仕様書が無い」と読まない）。
    """
    folder = Path(root) / _FOLDER
    try:
        with contextlib.ExitStack() as stack:
            try:
                top = stack.enter_context(worker_paths.open_resolved(Path(root)))
            except FileNotFoundError:
                raise RequirementsError("precondition", f"作業場所 {root} を開けない。作業場所を確かめて打ち直す") from None
            # 大文字と小文字を区別しない作業場所でも、`issues/` と要求仕様書の名前が記録された名前と同じものだけを読む
            # （Git のツリーと同じ候補にする）。一覧は、要ると分かったディレクトリごとに 1 回だけ読み、残りの候補にも使う
            # （記述子は照会の間ずっと開いているので、照会の中で番号が別のディレクトリを指すことは無い）
            names = functools.cache(_entry_names)
            try:
                wd = stack.enter_context(worker_paths.open_existing_subdir(top, _FOLDER)) if _recorded(top.fd, _FOLDER, names) else None
            except FileNotFoundError:
                wd = None
            if wd is None:
                worker_paths.check_unshared(top)
                return {}
            worker_paths.check_unshared(wd)
            paths = [
                path for path in map(issue_docs.requirements_path, sorted(numbers)) if _recorded(wd.fd, posixpath.basename(path), names)
            ]
            # 書き込み権限と ACL は、本文を読むのと同じ記述子で確かめる（種類とオーナーは開く前にも確かめる）。`check_owned` を
            # 重ねると、同じファイルの所属の判定（アカウントとグループの全件の列挙）が 2 回になる
            found = {path: worker_paths.read_bytes(wd, posixpath.basename(path), trusted=True) for path in paths}
    except worker_paths.EntryUnsafe as exc:
        raise _unsafe(str(folder), f"{exc.name}（{exc.kind}）") from None
    except (worker_paths.EntryError, OSError) as exc:
        raise _unsafe(str(folder), str(exc)) from None
    return {path: raw for path, raw in found.items() if raw is not None}


def _recorded(dir_fd: int, name: str, names: Callable[[int], set[str]]) -> bool:
    """`dir_fd` のディレクトリに、記録された名前が `name` と同じエントリがあるか。`names` は `_entry_names` を照会ごとに覚えたもの。

    名前で開くと、大文字と小文字を区別しないファイルシステムでは別の名前のエントリも開くため、確かめてから読む。
    区別するファイルシステムでは名前の `stat` だけで決め、ディレクトリの一覧は読まない（検索権限だけで読めるディレクトリも読む）。
    大文字と小文字を入れ替えた名前が同じエントリを指すときだけ、区別しないとみなして一覧と比べる。
    """
    try:
        here = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    if not _folds_case(dir_fd, name, here):
        return True
    return name in names(dir_fd)


def _folds_case(dir_fd: int, name: str, here: os.stat_result) -> bool:
    """大文字と小文字を入れ替えた `name` が、`here` と同じエントリを指すか。"""
    try:
        other = os.stat(name.swapcase(), dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return os.path.samestat(here, other)


def _entry_names(dir_fd: int) -> set[str]:
    """`dir_fd` に記録された名前の集合。大文字と小文字を区別しないファイルシステムでだけ読む（`_recorded`）。"""
    fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=dir_fd)
    try:
        return set(os.listdir(fd))
    finally:
        os.close(fd)


def _unsafe(folder: str, reason: str) -> RequirementsError:
    return RequirementsError("precondition", f"{folder} の要求仕様書を安全に読めない: {reason}。権限を直して打ち直す")


def tree_candidates(git: Git, commit: str, numbers: frozenset[int]) -> dict[str, bytes]:
    """`commit` のツリーから、番号の要求仕様書の通常ファイルをパスごとのバイト列で返す。git の起動は 2 回以下。

    ツリーと本文は、置換参照を読まず欠けたオブジェクトを取得しない環境（`Git.pinned`）で読む。返す `Doc.commit` と読んだ内容を
    一致させ、部分クローンで欠けたオブジェクトに通信を足さないためである。要求仕様書の名前のエントリが通常ファイルでなければ
    （リンク・ディレクトリ・サブモジュール）止まる。ツリーや本文を git で読めなければ、要求仕様書が無いとはみなさずに、
    git の失敗を示す 1 行で止まる。
    """
    local = git.pinned()
    listed = _listed(local, commit, numbers)
    wanted = [object_id for mode, object_id, _ in listed if mode in REGULAR_MODES]
    if not wanted:
        return _bodies(commit, listed, {})
    try:
        got = dict(zip(wanted, local.objects(*wanted)))
    except GitError as exc:
        raise _tree_unreadable(commit, _joined_lines(str(exc))) from None
    return _bodies(commit, listed, got)


def _listed(git: Git, commit: str, numbers: frozenset[int]) -> list[tuple[str, str, str]]:
    """`commit` のツリーにある、番号の要求仕様書の名前のエントリの（モード・id・パス）。`ls-tree` 1 回で、番号のパスだけを渡す。"""
    paths = [issue_docs.requirements_path(n) for n in sorted(numbers)]
    try:
        return [(mode, object_id, path) for mode, _, object_id, path in git.tree_entries(commit, *paths)]
    except GitError as exc:
        raise _tree_unreadable(commit, _joined_lines(str(exc))) from None


def _bodies(commit: str, listed: Sequence[tuple[str, str, str]], got: Mapping[str, Optional[tuple[str, Any]]]) -> dict[str, bytes]:
    """`listed`（`_listed`）の本文を、読んだオブジェクト `got`（id ごとの（種類・中身））からパスごとに返す。

    通常ファイルでないエントリと、読めなかった本文は止まる。
    """
    for mode, _, path in listed:
        if mode not in REGULAR_MODES:
            raise RequirementsError("precondition", f"通常ファイルでない要求仕様書は読まない: {path}（コミット {commit}）")
    bodies = {path: got.get(object_id) for _, object_id, path in listed}
    lacking = [path for path, entry in bodies.items() if entry is None or entry[0] != "blob"]
    if lacking:
        raise _tree_unreadable(commit, f"git cat-file が {'、'.join(lacking)} の内容を missing と返した")
    return {path: entry[1] for path, entry in bodies.items() if entry is not None}


def _read_lacking(
    git: Git, commit: str, listed: Sequence[tuple[str, str, str]], read: Mapping[str, Optional[tuple[str, Any]]]
) -> Mapping[str, Optional[tuple[str, Any]]]:
    """`listed` の通常ファイルのうち、`read` に無い id の本文を `git.pinned()` で 1 回だけ読み足して返す。足りていれば起動しない。

    消した後で戻した番号の起点の本文で、履歴の読み出しに同じ id が無いものだけが当たる。
    """
    lacking = list(dict.fromkeys(object_id for mode, object_id, _ in listed if mode in REGULAR_MODES and object_id not in read))
    if not lacking:
        return read
    try:
        return {**read, **dict(zip(lacking, git.pinned().objects(*lacking)))}
    except GitError as exc:
        raise _tree_unreadable(commit, _joined_lines(str(exc))) from None


def _tree_unreadable(commit: str, reason: str) -> RequirementsError:
    return RequirementsError("precondition", f"コミット {commit} の {_FOLDER}/ を読めない（要求仕様書が無いとはみなさない）: {reason}")


def _joined_lines(text: str) -> str:
    return " ".join(line.strip() for line in text.splitlines() if line.strip())


class Place(NamedTuple):
    """要求仕様書を読む場所。`lookup` と `find` がキーワードで受ける。"""

    root: Path
    git: Git
    repo: str
    base: str
    remote: str


def lookup(numbers: Sequence[int], *, ref: Optional[str] = None, **place: Any) -> Lookup:
    """読み先を順にたどって番号ごとの要求仕様書を返す。見つからない番号は `missing` に入れる。

    `place` は `Place` の項目（`root`・`git`・`repo`・`base`・`remote`）。`ref` を渡すと、そのコミットのツリーだけを読む
    （作業場所と履歴と起点は読まない）。読めないときは `RequirementsError`。
    """
    root, git, repo, base, remote = Place(**place)
    left = set(numbers)
    found: dict[int, Doc] = {}

    def take(candidates: Mapping[str, bytes], source: str, commit: Optional[str]) -> None:
        for number in sorted(left):
            path = issue_docs.requirements_path(number)
            if path in candidates:
                found[number] = parse_doc(path, candidates[path], source=source, commit=commit, repo=repo)
                left.remove(number)

    if ref is not None:
        with _fetch_stops():
            at = git.commit_or_none(ref)
        if at is None:
            raise RequirementsError("precondition", f"{ref} をコミットへ解決できない。`git fetch` の後で打ち直す")
        take(tree_candidates(git, at, frozenset(left)), _TREE, at)
        return Lookup(found, tuple(sorted(left)))
    take(worktree_candidates(root, frozenset(left)), _WORKTREE, None)
    if left:
        start = base_commit(git, remote, base)
        # 履歴に削除の記録が無い番号が 1 つでもあれば、作業場所で見つからなかった番号のパスで起点のツリーを履歴と同じ環境で
        # 1 回だけ一覧にし、削除の記録が無い番号の本文だけを履歴の本文と同じ 1 回の `cat-file` で読む。削除の記録があっても
        # 最終版に選ばれない番号（消した後で戻した、など）は、この一覧を使い、本文は履歴の読み出しに同じ id が無いときだけ
        # 後から読む。全部の番号に削除の記録があれば、履歴の照会では起点のツリーを読まない
        pending = frozenset(left)
        listed: list[tuple[str, str, str]] = []
        asked = False

        def base_tree(local: Git, rest: frozenset[int]) -> list[str]:
            nonlocal asked
            asked = True
            listed.extend(_listed(local, start, pending))
            unrecorded = {issue_docs.requirements_path(n) for n in rest}
            return [object_id for mode, object_id, path in listed if mode in REGULAR_MODES and path in unrecorded]

        deleted, read = requirements_history.branch_deleted_reading(git, start, pending, base_tree)
        for number, gone in deleted.items():
            found[number] = parse_doc(gone.path, gone.raw, source=_HISTORY, commit=gone.commit, repo=repo)
            left.discard(number)
        if asked:
            rest = {issue_docs.requirements_path(n) for n in left}
            entries = [entry for entry in listed if entry[2] in rest]
            take(_bodies(start, entries, _read_lacking(git, start, entries, read)), _TREE, start)
        elif left:
            # 全部の番号に削除の記録があり、選ばれなかった番号があるときだけ、起点のツリーを別に読む
            take(tree_candidates(git, start, frozenset(left)), _TREE, start)
    return Lookup(found, tuple(sorted(left)))


def find(numbers: Sequence[int], **kw: Any) -> list[Doc]:
    """`lookup` の結果を番号の指定の順に返す（同じ番号は 1 回）。見つからない番号があれば `incomplete` で止まる。"""
    got = lookup(numbers, **kw)
    if got.missing:
        reason = "要求仕様書が無い"
        gaps = [{"kind": "requirements", "name": f"#{n}", "reason": reason} for n in got.missing]
        listed = "・".join(f"#{n}" for n in got.missing)
        raise RequirementsError("incomplete", f"{reason}（{listed}）。要求仕様書を書いて打ち直す", gaps)
    return [got.docs[n] for n in dict.fromkeys(numbers)]


@contextlib.contextmanager
def _fetch_stops() -> Iterator[None]:
    """参照の解決の git の失敗を `precondition` にする（取得の前か、リポジトリでない）。"""
    try:
        yield
    except GitError as exc:
        raise RequirementsError("precondition", f"{exc}。`git fetch` で取得してから打ち直す") from None
