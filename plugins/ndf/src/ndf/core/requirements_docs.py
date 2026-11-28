"""Issue の番号から要求仕様書を探して返す（#4735 の決定 2。詳細設計の「要求仕様書の読み出し」）。

読み先は、作業場所の `issues/` → このブランチで削除したファイルの最後の内容 → 起点コミットのツリーの順で、番号ごとに最初に見つかった
読み先で止める。読み先ごとの読み出しは残った番号をまとめて 1 回で行うので、git の起動は番号の数に比例しない。
同じ読み先に同じ番号の要求仕様書が 2 本以上あれば、どれも選ばずに止まる。
"""

from __future__ import annotations

import contextlib
import os
import posixpath
import shlex
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters.git import REGULAR_MODES, TREE_MODE, Git, GitError
from ndf.contracts import worker_paths
from ndf.core import issue_docs, requirements_history
from ndf.core.requirements_decide import Doc, Lookup, RequirementsError, parse_doc

# 結果 JSON の `source` の値。並びはスキーマの列挙のとおりで、最後の `release` はリリースしたバージョンの読み出しが使う
SOURCES: tuple[str, ...] = tuple(
    contracts.load_json("schemas/io/records.result.schema.json")["properties"]["items"]["items"]["properties"]["source"]["enum"]
)
_WORKTREE, _HISTORY, _TREE = SOURCES[:3]
# 要求仕様書を置くディレクトリ
_FOLDER = posixpath.dirname(issue_docs.requirements_path([1]))


class Place(NamedTuple):
    """要求仕様書を読む場所。`lookup` と `find` がキーワードで受ける。"""

    root: Path
    git: Git
    repo: str
    base: str
    remote: str


def base_commit(git: Git, remote: str, base: str) -> str:
    """起点（`<remote>/<base>` のリモート追跡ブランチ）を 1 回だけコミットに解決する。無ければ止まる。"""
    name = f"{remote}/{base}"
    with _git_stops():
        commit = git.commit_or_none(f"refs/remotes/{name}")
    if commit is None:
        raise RequirementsError("precondition", f"起点のリモート追跡ブランチ {name} が無い。`git fetch {remote}` の後で打ち直す")
    return commit


def worktree_candidates(root: Path, numbers: frozenset[int]) -> dict[str, bytes]:
    """作業場所の `issues/` から、番号を名前に含む要求仕様書をパスごとのバイト列で返す（追跡していないファイルを含む）。

    ほかの利用者が用意・差し替え・書き換えできる名前は、内容を読まずに `RequirementsError("precondition")` で止まる。
    作業場所の根は祖先のリンクを検査しながら開き（`open_resolved`）、`issues/` はその記述子からリンクをたどらずに開く。
    `issues/` は所有者を問わずに開き（root の持ち物の読み取り専用のチェックアウトも読む）、`issues/` と祖先をほかの利用者が
    差し替えられないことを、候補を列挙する前に確かめる（候補を外されて、履歴や起点の古い要求仕様書へ進まないため）。
    `issues/` が無いときも、根に作られ・戻されないことを確かめてから無いとみなす。根そのものを開けなければ止まる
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
            found = {posixpath.join(_FOLDER, name): worker_paths.read_bytes(wd, name, trusted=True) for name in _names(wd, numbers)}
    except worker_paths.EntryUnsafe as exc:
        raise _unsafe(str(folder), f"{exc.name}（{exc.kind}）") from None
    except (worker_paths.EntryError, OSError) as exc:
        raise _unsafe(str(folder), str(exc)) from None
    return {path: raw for path, raw in found.items() if raw is not None}


def _names(wd: worker_paths.WorkDir, numbers: frozenset[int]) -> list[str]:
    # `wd.fd` は検索権限だけの記述子なので、同じディレクトリを読み取りで開き直して一覧を取る
    fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=wd.fd)
    try:
        names = os.listdir(fd)
    finally:
        os.close(fd)
    return sorted(name for name in names if requirements_history.named_issues(posixpath.join(_FOLDER, name)) & numbers)


def _unsafe(folder: str, reason: str) -> RequirementsError:
    return RequirementsError("precondition", f"{folder} の要求仕様書を安全に読めない: {reason}。権限を直して打ち直す")


def tree_candidates(git: Git, commit: str, numbers: frozenset[int]) -> dict[str, bytes]:
    """`commit` のツリーから、番号を名前に含む要求仕様書をパスごとのバイト列で返す。通常ファイルでなければ止まる。

    `issues/` の直下をディレクトリも含めて並べるので、要求仕様書と同じ名前のディレクトリも通常ファイルでないとして止まる。
    置換参照を読まず、手元に無いオブジェクトは取得せずに `git fetch` を案内して止まる（`Git.local_objects`）。
    """
    git = git.local_objects()
    with _git_stops():
        try:
            listed = [(mode, object_id, path) for mode, _, object_id, path in git.tree_entries(commit, f"{_FOLDER}/")]
        except GitError:
            # 部分クローンでツリーが欠けていれば、`git fetch` ではなく欠けたツリーを取得する手順を案内して止まる
            _folder_entries(commit, *git.objects(f"{commit}^{{tree}}", f"{commit}:{_FOLDER}"))
            raise
    return _tree_docs(git, commit, listed, numbers)


def _folder_entries(commit: str, root: Optional[tuple[str, Any]], got: Optional[tuple[str, Any]]) -> list[tuple[str, str, str]]:
    """`Git.objects` で読んだ `<コミット>^{tree}`（`root`）と `<コミット>:issues`（`got`）を、`issues/` の直下のエントリの
    （モード・id・パス）にする。

    根のツリーの `issues` が無いか、ディレクトリでない（サブモジュール・リンク・ファイル）なら空（サブモジュールのコミットは
    親のリポジトリに無いのが正常なので、読めなくても止めない）。根のツリーか、ディレクトリの `issues` のツリーが読めなければ、
    部分クローンで手元に無いので、要求仕様書が無いとはみなさずに止まる（`cat-file` はどちらも `missing` と返す）。
    """
    if root is None or root[0] != "tree":
        raise _not_local(commit)
    entry = root[1].get(_FOLDER)
    if entry is None or entry[0] != TREE_MODE:
        return []
    if got is None or got[0] != "tree":
        raise _not_local(commit)
    return [(mode, object_id, posixpath.join(_FOLDER, name)) for name, (mode, object_id) in got[1].items()]


def _not_local(commit: str) -> RequirementsError:
    # `git fetch` は、対象のコミットが取得済みでリモートの参照が変わらなければ、欠けたツリーを補うとは限らない。
    # 取得を止めない git で同じツリーを読むと、部分クローンの取得元から欠けたオブジェクトを取得する。
    # 検索と同じく置換参照を読まずに元のオブジェクトを取り（`--no-replace-objects`）、サブディレクトリから打っても
    # リポジトリ直下の issues/ を指す（`--full-tree`）
    return RequirementsError(
        "precondition",
        f"コミット {commit} の {_FOLDER}/ が手元に無い。"
        f"`git --no-replace-objects ls-tree --full-tree {commit} -- {_FOLDER}/` で取得してから打ち直す",
    )


def _tree_docs(git: Git, commit: str, listed: Sequence[tuple[str, str, str]], numbers: frozenset[int]) -> dict[str, bytes]:
    """ツリーの `issues/` の直下のエントリ（モード・id・パス）から、番号を名前に含む要求仕様書を読む。git の起動は 1 回以下。"""
    entries = [e for e in listed if requirements_history.named_issues(e[2]) & numbers]
    for mode, _, path in entries:
        if mode not in REGULAR_MODES:
            raise RequirementsError("precondition", f"通常ファイルでない要求仕様書は読まない: {path}（コミット {commit}）")
    with _git_stops():
        blobs = git.blobs(*(object_id for _, object_id, _ in entries)) if entries else []
    lacking = [path for (_, _, path), raw in zip(entries, blobs) if raw is None]
    if lacking:
        # 欠けた本文をすべて 1 回の案内で補えるようにし、本文の数だけ打ち直させない。置換参照は検索と同じく読まない
        names = " ".join(shlex.quote(f"{commit}:{path}") for path in lacking)
        raise RequirementsError(
            "precondition",
            f"{'、'.join(lacking)}（コミット {commit}）の内容が手元に無い。"
            f"`printf '%s\\n' {names} | git --no-replace-objects cat-file --batch-check` で取得してから打ち直す",
        )
    return {path: raw for (_, _, path), raw in zip(entries, blobs) if raw is not None}


def _duplicate_fix(ref: Optional[str], commit: Optional[str]) -> str:
    """同じ読み先に同じ番号の要求仕様書が 2 本以上あるときの直し方。`commit` が None なら作業場所の重なり。"""
    # 読み出しはファイル名の番号で探すので、外すファイルの名前だけにある番号は、本文へ転記しただけでは見つからない
    goal = (
        f"候補のファイル名にある Issue の番号ごとに、その番号を名前に含む要求仕様書が {_FOLDER}/ に 1 本だけあり、"
        "そのファイルに名前の番号すべての「元の Issue:」の行と要求がある状態"
    )
    merge = f"{goal}になるように、残す内容を決めて、要るなら統合・分割・ファイル名の変更をする（番号はファイル名で探すので、本文への転記だけでは足りない）"
    if commit is None:
        return (
            f"候補の内容を確かめ、{merge}。外すファイルは、移す候補と移す先を利用者に示し、承認を得てから "
            f"{_FOLDER}/ の外へ退避して打ち直す。移す先に同じ名前のファイルがあれば上書きせず、別の移す先を選ぶ"
            "（追跡していないファイルは、消すと戻せない）"
        )
    if ref is not None:
        return f"指定したコミット {commit} の候補を確かめ、{merge}。その状態のコミットを指定して打ち直す"
    return f"起点のコミット {commit} の候補を確かめ、{merge}。直した要求仕様書を作業場所の {_FOLDER}/ に置いて打ち直す"


def lookup(numbers: Sequence[int], *, ref: Optional[str] = None, **place: Any) -> Lookup:
    """読み先を順にたどって番号ごとの要求仕様書を返す。見つからない番号は `missing` に入れる。

    `place` は `Place` の項目（`root`・`git`・`repo`・`base`・`remote`）。`ref` を渡すと、そのコミットのツリーだけを読む
    （作業場所と履歴と起点は読まない）。同じ要求仕様書を指す番号は同じ `Doc` を指す。読めないときは `RequirementsError`。
    """
    root, git, repo, base, remote = Place(**place)
    # 返すコミットの id と読んだ中身を一致させ、部分クローンでもリモートへ取りに行かない
    git = git.local_objects()
    left = set(numbers)
    found: dict[int, Doc] = {}

    def take(candidates: Mapping[str, bytes], source: str, commit: Optional[str]) -> None:
        # ファイル名の解析は候補ごとに 1 回にし、番号から候補のパスを引く
        by_number: dict[int, list[str]] = {}
        for path in sorted(candidates):
            for number in requirements_history.named_issues(path) & left:
                by_number.setdefault(number, []).append(path)
        docs: dict[str, Doc] = {}
        for number in sorted(left):
            paths = by_number[number] if number in by_number else []
            if len(paths) > 1:
                raise RequirementsError(
                    "precondition", f"#{number} の要求仕様書が {len(paths)} 本ある: {'、'.join(paths)}。{_duplicate_fix(ref, commit)}"
                )
            if not paths:
                continue
            path = paths[0]
            if path not in docs:
                docs[path] = parse_doc(path, candidates[path], source=source, commit=commit, repo=repo)
            found[number] = docs[path]
            left.remove(number)

    if ref is not None:
        with _git_stops():
            at = git.commit_or_none(ref)
        if at is None:
            raise RequirementsError("precondition", f"{ref} をコミットへ解決できない。`git fetch` の後で打ち直す")
        take(tree_candidates(git, at, frozenset(left)), _TREE, at)
    else:
        take(worktree_candidates(root, frozenset(left)), _WORKTREE, None)
        if left:
            start = base_commit(git, remote, base)
            # 起点のツリーは履歴の本文と同じ 1 回の `cat-file` で読み、ツリーの一覧を別に起動しない
            also = [f"{start}^{{tree}}", f"{start}:{_FOLDER}"]
            deleted, (root_tree, folder) = requirements_history.branch_deleted(git, start, frozenset(left), also=also)
            gone = _deleted_docs(deleted, repo)
            found.update(gone)
            left.difference_update(gone)
            if left:
                take(_tree_docs(git, start, _folder_entries(start, root_tree, folder), frozenset(left)), _TREE, start)
    return Lookup(found, tuple(sorted(left)))


def _deleted_docs(deleted: Mapping[int, requirements_history.Deleted], repo: str) -> dict[int, Doc]:
    """削除した要求仕様書は、番号ごとに選んだパスと内容のあるコミットをそのまま使う（ほかの番号の候補と混ぜない）。"""
    docs = {
        (gone.path, gone.commit): parse_doc(gone.path, gone.raw, source=_HISTORY, commit=gone.commit, repo=repo)
        for gone in set(deleted.values())
    }
    return {number: docs[gone.path, gone.commit] for number, gone in deleted.items()}


def find(numbers: Sequence[int], **kw: Any) -> list[Doc]:
    """`lookup` の結果を要求仕様書の重なりなしの並び（番号の指定の順）で返す。見つからない番号があれば止まる。"""
    got = lookup(numbers, **kw)
    if got.missing:
        reason = "要求仕様書が無い"
        gaps = [{"kind": "requirements", "name": f"#{n}", "reason": reason} for n in got.missing]
        listed = "・".join(f"#{n}" for n in got.missing)
        raise RequirementsError("incomplete", f"{reason}（{listed}）。要求仕様書を書いて打ち直す", gaps)
    # 同じパスでも読み先やコミットが違えば別のバージョンなので、パスではなく `Doc` そのもので重なりを除く
    return list({id(got.docs[n]): got.docs[n] for n in numbers}.values())


@contextlib.contextmanager
def _git_stops() -> Iterator[None]:
    try:
        yield
    except GitError as exc:
        raise RequirementsError("precondition", f"{exc}。`git fetch` で取得してから打ち直す") from None
