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
from collections.abc import Callable, Container, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters.git import REGULAR_MODES, Git, GitError
from ndf.contracts import worker_paths
from ndf.core import issue_docs, requirements_history
from ndf.core.requirements_decide import Doc, Lookup, RequirementsError, missing_gaps, parse_doc

# 結果 JSON の `source` の値（`requirements_history.SOURCES`）
SOURCES = requirements_history.SOURCES
_WORKTREE, _HISTORY, _TREE = SOURCES[:3]


def base_commit(git: Git, remote: str, base: str) -> str:
    """起点（`<remote>/<base>` のリモート追跡ブランチ）を 1 回だけコミットに解決する。無ければ止まる。"""
    name = f"{remote}/{base}"
    with _fetch_stops():
        commit = git.commit_or_none(f"refs/remotes/{name}")
    if commit is None:
        raise RequirementsError("precondition", f"起点のリモート追跡ブランチ {name} が無い。`git fetch {remote}` の後で打ち直す")
    return commit


def worktree_candidates(root: Path, numbers: frozenset[int]) -> dict[str, bytes]:
    """作業場所の `issues/<番号>/` から、番号の要求仕様書をパスごとのバイト列で返す（追跡していないファイルを含む）。

    ほかの利用者が用意・差し替え・書き換えできる名前は、内容を読まずに `RequirementsError("precondition")` で止まる。
    作業場所の根は祖先のリンクを検査しながら開き（`open_resolved`）、`issues/` はその記述子からリンクをたどらずに開く。
    `issues/` は所有者を問わずに開き（root の持ち物の読み取り専用のチェックアウトも読む）、`issues/` と祖先をほかの利用者が
    差し替えられないことを、候補を読む前に確かめる（候補を外されて、履歴や起点の古い要求仕様書へ進まないため）。
    要求仕様書は `issues/<番号>/` の中にあるので、`issues/` から番号のディレクトリへ同じくリンクをたどらずに下りる。
    `issues/` が無いときも、根を同じく確かめてから無いとみなす。根そのものを開けなければ止まる
    （移された作業場所を「要求仕様書が無い」と読まない）。
    """
    folder = Path(root) / issue_docs.folder()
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
                wd = (
                    stack.enter_context(worker_paths.open_existing_subdir(top, issue_docs.folder()))
                    if _recorded(top.fd, issue_docs.folder(), names)
                    else None
                )
            except FileNotFoundError:
                wd = None
            if wd is None:
                worker_paths.check_unshared(top)
                return {}
            worker_paths.check_unshared(wd)
            found: dict[str, Optional[bytes]] = {}
            for number in sorted(numbers):
                path = issue_docs.requirements_path(number)
                found[path] = _read_requirements(stack, wd, path, names)
    except worker_paths.EntryUnsafe as exc:
        raise _unsafe(str(folder), f"{exc.name}（{exc.kind}）") from None
    except (worker_paths.EntryError, OSError) as exc:
        raise _unsafe(str(folder), str(exc)) from None
    return {path: raw for path, raw in found.items() if raw is not None}


def _read_requirements(
    stack: contextlib.ExitStack, wd: worker_paths.WorkDir, path: str, names: Callable[[int], set[str]]
) -> Optional[bytes]:
    """`issues/` の記述子 `wd` から、番号の Issue のディレクトリへ 1 階層下りて、その中の要求仕様書を読む。無ければ None。"""
    directory, name = posixpath.split(posixpath.relpath(path, issue_docs.folder()))
    if not _recorded(wd.fd, directory, names):
        return None
    issue_wd = stack.enter_context(worker_paths.open_existing_subdir(wd, directory))
    worker_paths.check_unshared(issue_wd)
    if not _recorded(issue_wd.fd, name, names):
        return None
    # 書き込み権限と ACL は、本文を読むのと同じ記述子で確かめる（種類とオーナーは開く前にも確かめる）。`check_owned` を
    # 重ねると、同じファイルの所属の判定（アカウントとグループの全件の列挙）が 2 回になる
    return worker_paths.read_bytes(issue_wd, name, trusted=True)


def _recorded(dir_fd: int, name: str, names: Callable[[int], set[str]]) -> bool:
    """`dir_fd` のディレクトリに、記録された名前が `name` と同じエントリがあるか。`names` は `_entry_names` を照会ごとに覚えたもの。

    名前で開くと、大文字と小文字を区別しないファイルシステムでは別の名前のエントリも開くため、確かめてから読む。
    区別するファイルシステムでは名前の `stat` だけで決め、ディレクトリの一覧は読まない（検索権限だけで読めるディレクトリも読む）。
    大文字と小文字を入れ替えた名前が同じエントリを指すときだけ、区別しないとみなして一覧と比べる。
    """
    here = _entry_stat(dir_fd, name)
    if here is None:
        return False
    if not _folds_case(dir_fd, name, here):
        return True
    return name in names(dir_fd)


def _folds_case(dir_fd: int, name: str, here: os.stat_result) -> bool:
    """大文字と小文字を入れ替えた `name` が、`here` と同じエントリを指すか。

    番号のディレクトリ名（`7`）のように大文字と小文字の違いが無い名前は、別の名前の綴りで同じエントリを指すことが無いので、偽とする。
    """
    if name.swapcase() == name:
        return False
    other = _entry_stat(dir_fd, name.swapcase())
    return other is not None and os.path.samestat(here, other)


def _entry_stat(dir_fd: int, name: str) -> Optional[os.stat_result]:
    """`dir_fd` のディレクトリの `name` のエントリの `stat`（リンクは辿らない）。無ければ None。"""
    try:
        return os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無い名前は記録されていないとみなす（詳細設計の「名前の完全一致」）
        return None


def _entry_names(dir_fd: int) -> set[str]:
    """`dir_fd` に記録された名前の集合。大文字と小文字を区別しないファイルシステムでだけ読む（`_recorded`）。"""
    fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=dir_fd)
    try:
        return set(os.listdir(fd))
    finally:
        os.close(fd)


def _unsafe(folder: str, reason: str) -> RequirementsError:
    return RequirementsError("precondition", f"{folder} の要求仕様書を安全に読めない: {reason}。権限を直して打ち直す")


def tree_candidates(git: Git, commit: str, numbers: frozenset[int]) -> tuple[dict[str, bytes], list[str]]:
    """`commit` のツリーから、番号の要求仕様書の通常ファイルを、採った 1 つのパスごとのバイト列で返す。git の起動は 2 回以下。

    番号ごとに新しい形と旧い形の 2 つを候補にして `ls-tree` 1 回で調べ、どちらを採るかは `issue_docs.chosen_path` が決める
    （新しい形が先で、旧い形が並んで残っていれば 2 つ目の値の警告に載せる）。採らなかった候補は読まない。
    ツリーと本文は、置換参照を読まず欠けたオブジェクトを取得しない環境（`Git.pinned`）で読む。返す `Doc.commit` と読んだ内容を
    一致させ、部分クローンで欠けたオブジェクトに通信を足さないためである。要求仕様書の名前のエントリが通常ファイルでなければ
    （リンク・ディレクトリ・サブモジュール）止まる。ツリーや本文を git で読めなければ、要求仕様書が無いとはみなさずに、
    git の失敗を示す 1 行で止まる。
    """
    local = git.pinned()
    listed = _listed(local, commit, numbers)
    present = {path for _, _, path in listed}
    chosen, warnings = _pick_paths(numbers, present)
    picked = [entry for entry in listed if entry[2] in chosen.values()]
    wanted = [object_id for mode, object_id, _ in picked if mode in REGULAR_MODES]
    if not wanted:
        return _blob_bodies(commit, picked, {}), warnings
    try:
        got = dict(zip(wanted, local.objects(*wanted)))
    except GitError as exc:
        raise _tree_unreadable(commit, _joined_lines(str(exc))) from None
    return _blob_bodies(commit, picked, got), warnings


def _pick_paths(numbers: Iterable[int], present: Container[str]) -> tuple[dict[int, str], list[str]]:
    """番号ごとに、`present`（そのコミットにあるパス）から `chosen_path` で採るパスと、警告の文。どちらの形も無い番号は含めない。"""
    chosen: dict[int, str] = {}
    warnings: list[str] = []
    for number in sorted(numbers):
        path, warning = issue_docs.chosen_path(*issue_docs.requirements_pair(number), present)
        if path is not None:
            chosen[number] = path
        if warning is not None:
            warnings.append(warning)
    return chosen, warnings


def _listed(git: Git, commit: str, numbers: Iterable[int]) -> list[tuple[str, str, str]]:
    """`commit` のツリーにある、番号の要求仕様書の名前のエントリの（モード・id・パス）。`ls-tree` 1 回で、番号ごとの新旧の 2 つのパスだけを渡す。"""
    paths = [path for n in sorted(numbers) for path in issue_docs.requirements_pair(n)]
    try:
        return [(mode, object_id, path) for mode, _, object_id, path in git.tree_entries(commit, *paths)]
    except GitError as exc:
        raise _tree_unreadable(commit, _joined_lines(str(exc))) from None


def _blob_bodies(commit: str, listed: Sequence[tuple[str, str, str]], got: Mapping[str, Optional[tuple[str, Any]]]) -> dict[str, bytes]:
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


def _tree_unreadable(commit: str, reason: str) -> RequirementsError:
    return RequirementsError(
        "precondition", f"コミット {commit} の {issue_docs.folder()}/ を読めない（要求仕様書が無いとはみなさない）: {reason}"
    )


def _joined_lines(text: str) -> str:
    return " ".join(line.strip() for line in text.splitlines() if line.strip())


class Place(NamedTuple):
    """要求仕様書を読む場所。`lookup` と `find` がキーワードで受ける。"""

    root: Path
    git: Git
    repo: str
    base: str
    remote: str


def _regular_ids(listed: Sequence[tuple[str, str, str]], wanted: Iterable[int]) -> list[str]:
    """`wanted` の番号の、`chosen_path` で採る新旧どちらかの本文のうち通常ファイルの id（`listed` にあるものだけ）。"""
    picked = set(_pick_paths(wanted, {path for _, _, path in listed})[0].values())
    return [object_id for mode, object_id, path in listed if mode in REGULAR_MODES and path in picked]


def _read_ref(git: Git, ref: str, numbers: frozenset[int]) -> tuple[str, Mapping[str, bytes], Sequence[str]]:
    """`ref` が指すコミットと、そのツリーの `numbers` の候補（本文）と注記。解決できなければ `precondition`。"""
    with _fetch_stops():
        at = git.commit_or_none(ref)
    if at is None:
        raise RequirementsError("precondition", f"{ref} をコミットへ解決できない。`git fetch` の後で実行する")
    read, notes = tree_candidates(git, at, numbers)
    return at, read, notes


def lookup(numbers: Sequence[int], *, ref: Optional[str] = None, **place: Any) -> Lookup:
    """読み先を順にたどって番号ごとの要求仕様書を返す。見つからない番号は `missing` に入れる。

    `place` は `Place` の項目（`root`・`git`・`repo`・`base`・`remote`）。`ref` を渡すと、そのコミットのツリーだけを読む
    （作業場所と履歴と起点は読まない）。読めないときは `RequirementsError`。
    """
    root, git, repo, base, remote = Place(**place)
    left = set(numbers)
    found: dict[int, Doc] = {}
    warnings: list[str] = []

    def take(candidates: Mapping[str, bytes], source: str, commit: Optional[str], noted: Sequence[str] = ()) -> None:
        # 候補の中から番号ごとに採る 1 つを `chosen_path` で決める（読み先ごとの候補の選び方を 1 つにするため）
        chosen, notes = _pick_paths(left, candidates)
        warnings.extend(noted or notes)
        for number, path in chosen.items():
            found[number] = parse_doc(path, candidates[path], source=source, commit=commit, repo=repo)
            left.remove(number)

    if ref is not None:
        at, read, notes = _read_ref(git, ref, frozenset(left))
        take(read, _TREE, at, notes)
        return Lookup(found, tuple(sorted(left)), tuple(warnings))
    take(worktree_candidates(root, frozenset(left)), _WORKTREE, None)
    if left:
        start = base_commit(git, remote, base)
        # 起点のツリーは、作業場所で見つからなかった番号のパスで、履歴と同じ環境で照会ごとに 1 回だけ一覧にする。`git log` で
        # 削除の記録が無い番号があれば、履歴の本文を読む前に一覧にし、その番号の本文を履歴の本文と同じ読み出しに入れる。削除の
        # 記録があるのに最終版に選ばれなかった番号（消した後で戻した、など）の起点の本文は、選んだ後に同じ `cat-file` へ追加で
        # 頼む（一覧がまだならここで一覧にする）。全部の番号が履歴で見つかれば、起点のツリーを読まない
        pending = frozenset(left)
        listed: list[tuple[str, str, str]] = []
        asked = False

        def base_tree(local: Git, rest: frozenset[int]) -> list[str]:
            nonlocal asked
            asked = True
            listed.extend(_listed(local, start, pending))
            return _regular_ids(listed, rest)

        def base_bodies(local: Git, unchosen: frozenset[int]) -> list[str]:
            nonlocal asked
            if not asked:
                asked = True
                listed.extend(_listed(local, start, unchosen))
            return _regular_ids(listed, unchosen)

        deleted, read = requirements_history.branch_deleted_reading(git, start, pending, base_tree, base_bodies)
        for number, gone in deleted.items():
            found[number] = parse_doc(gone.path, gone.raw, source=_HISTORY, commit=gone.commit, repo=repo)
            left.discard(number)
        if left:
            chosen, notes = _pick_paths(left, {path for _, _, path in listed})
            picked = [entry for entry in listed if entry[2] in chosen.values()]
            take(_blob_bodies(start, picked, read), _TREE, start, notes)
    return Lookup(found, tuple(sorted(left)), tuple(warnings))


def find(numbers: Sequence[int], **kw: Any) -> list[Doc]:
    """`lookup` の結果を番号の指定の順に返す（同じ番号は 1 回）。見つからない番号があれば `incomplete` で止まる。"""
    return found_docs(numbers, lookup(numbers, **kw))


def found_docs(numbers: Sequence[int], got: Lookup) -> list[Doc]:
    """`lookup` の結果 `got` を番号の指定の順に返す（`find` と同じ）。警告（`got.warnings`）を結果へ載せる呼び出し元が使う。"""
    if got.missing:
        reason = "要求仕様書が無い"
        gaps = missing_gaps(got.missing, reason)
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
