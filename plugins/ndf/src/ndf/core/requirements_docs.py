"""Issue の番号から要求仕様書を探して返す（#4735 の決定 2。詳細設計の「要求仕様書の読み出し」）。

読み先は、作業場所の `issues/` → このブランチで消した要求仕様書の最後の内容 → 起点コミットのツリーの順で、番号ごとに最初に見つかった読み先で止める。
読むのは番号の名前（`issue_docs.requirements_path`）と一致するファイルだけで、番号を指すパスは 1 つなので同じ読み先に候補が
2 本以上になることは無い。読み先ごとの読み出しは残った番号をまとめて 1 回で行うので、git の起動は番号の数に比例しない。
読めないツリーや本文は、要求仕様書が無いとはみなさずに止まる。
"""

from __future__ import annotations

import contextlib
import posixpath
from collections.abc import Iterator, Mapping, Sequence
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
            try:
                wd = stack.enter_context(worker_paths.open_existing_subdir(top, _FOLDER))
            except FileNotFoundError:
                worker_paths.check_unshared(top)
                return {}
            worker_paths.check_unshared(wd)
            # 書き込み権限と ACL は、本文を読むのと同じ記述子で確かめる（種類とオーナーは開く前にも確かめる）。`check_owned` を
            # 重ねると、同じファイルの所属の判定（アカウントとグループの全件の列挙）が 2 回になる
            paths = [issue_docs.requirements_path(n) for n in sorted(numbers)]
            found = {path: worker_paths.read_bytes(wd, posixpath.basename(path), trusted=True) for path in paths}
    except worker_paths.EntryUnsafe as exc:
        raise _unsafe(str(folder), f"{exc.name}（{exc.kind}）") from None
    except (worker_paths.EntryError, OSError) as exc:
        raise _unsafe(str(folder), str(exc)) from None
    return {path: raw for path, raw in found.items() if raw is not None}


def _unsafe(folder: str, reason: str) -> RequirementsError:
    return RequirementsError("precondition", f"{folder} の要求仕様書を安全に読めない: {reason}。権限を直して打ち直す")


def tree_candidates(git: Git, commit: str, numbers: frozenset[int]) -> dict[str, bytes]:
    """`commit` のツリーから、番号の要求仕様書の通常ファイルをパスごとのバイト列で返す。git の起動は 2 回以下。

    要求仕様書の名前のエントリが通常ファイルでなければ（リンク・ディレクトリ・サブモジュール）止まる。ツリーや本文を git で
    読めなければ、要求仕様書が無いとはみなさずに、git の失敗を示す 1 行で止まる。
    """
    wanted = {issue_docs.requirements_path(n) for n in numbers}
    try:
        listed = [(mode, object_id, path) for mode, _, object_id, path in git.tree_entries(commit, f"{_FOLDER}/") if path in wanted]
    except GitError as exc:
        raise _tree_unreadable(commit, _joined_lines(str(exc))) from None
    for mode, _, path in listed:
        if mode not in REGULAR_MODES:
            raise RequirementsError("precondition", f"通常ファイルでない要求仕様書は読まない: {path}（コミット {commit}）")
    if not listed:
        return {}
    try:
        blobs = git.blobs(*(object_id for _, object_id, _ in listed))
    except GitError as exc:
        raise _tree_unreadable(commit, _joined_lines(str(exc))) from None
    lacking = [path for (_, _, path), raw in zip(listed, blobs) if raw is None]
    if lacking:
        raise _tree_unreadable(commit, f"git cat-file が {'、'.join(lacking)} の内容を missing と返した")
    return {path: raw for (_, _, path), raw in zip(listed, blobs) if raw is not None}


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
        for number, gone in requirements_history.branch_deleted(git, start, frozenset(left)).items():
            found[number] = parse_doc(gone.path, gone.raw, source=_HISTORY, commit=gone.commit, repo=repo)
            left.discard(number)
        if left:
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
