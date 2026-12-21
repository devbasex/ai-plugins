"""承認済みの MVV を読む口（N8b・#2603・#2614・#2777・#2970・#2853）。

本文と共通原則のスナップショットは、状態の保存先の mvv-state（表 locations）の下に置く。
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts, identity
from ndf.adapters import git as git_mod
from ndf.adapters import markdown
from ndf.contracts import facts, worker_paths
from ndf.core import places
from ndf.domains.records import files
from ndf.domains.records import mvv_decide as md
from ndf.domains.records.mvv_decide import MvvError

# 共通原則の本文（コントラクトの保存先からの相対）
PRINCIPLES = "data/ndf-common-principles.md"
# 本文と共通原則のスナップショットのディレクトリ（`state_dir()` の下）
SNAPSHOT_DIR = "snapshots"
# ファイル名に入れる sha256 の先頭の文字数
_NAME_SHA = 12


class Snapshot(NamedTuple):
    """コミット `commit` の MVV を読んだ結果。

    承認済みのときだけ `version`・`sha256`・`path`（本文のスナップショット）・`items`・`principles_*` を持つ。`blobs` は
    読んだ設定と本文のパス → Git の blob の id（設定が無ければ空）。
    """

    state: str
    version: Optional[int]
    sha256: Optional[str]
    path: Optional[Path]
    items: tuple[str, ...]
    blobs: Mapping[str, str]
    commit: str
    principles_sha256: str
    principles_path: Optional[Path]


def state_dir() -> Path:
    """MVV のスナップショットの保存先（表 locations の mvv-state。環境変数があればその位置、無ければ状態の保存先）。"""
    var = facts.value("locations", "mvv-state", "env")
    # 環境変数があれば identity を読まない。状態の保存先を解けなければ IdentityError のまま
    return Path(os.environ[var]) if os.environ.get(var) else identity.load().state_dir / places.relpath("mvv-state")


def decl_path() -> str:
    """MVV の設定のパス（根からの相対）。"""
    return files.relpath("mvv")


def decl_from(raw: bytes, ref: str, root: Path) -> dict[str, Any]:
    """参照 `ref` から読んだ MVV の設定のバイト列を解析して確かめる。壊れていれば `MvvError`。"""
    try:
        decl = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MvvError(f"{ref} の MVV の設定を読めない: {exc}") from exc
    if not isinstance(decl, dict):
        raise MvvError(f"{ref} の MVV の設定が object でない")
    return decl


def principles() -> bytes:
    """共通原則の本文（元のバイト列）。"""
    return (contracts.contracts_dir() / PRINCIPLES).read_bytes()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def blob_id(raw: bytes, width: int = 40) -> str:
    """`raw` を Git の blob にしたときの ID（Git を起動しない。`width` 桁。64 桁なら SHA-256 のリポジトリ）。"""
    algo = hashlib.sha256 if width == 64 else hashlib.sha1
    return algo(b"blob %d\0" % len(raw) + raw, usedforsecurity=False).hexdigest()


def _commit_of(g: git_mod.Git, ref: str) -> str:
    try:
        return g.rev_parse(ref)
    except git_mod.GitError as exc:
        raise MvvError(f"MVV を読む参照 {ref} をコミットへ解決できない: {exc}") from exc


def _decl_blob(g: git_mod.Git, commit: str) -> Optional[str]:
    """コミットのツリーにある設定の blob の名前。エントリが無いと確かめられたときだけ None（読めなければ `MvvError`）。"""
    where = f"{commit} の {decl_path()}"
    try:
        listed = g.run("ls-tree", "-z", git_mod.FULL_TREE, commit, "--", decl_path())
    except git_mod.GitError as exc:
        raise MvvError(f"{where} があるかを確かめられない: {exc}") from exc
    if not listed:
        return None
    mode, kind, oid = listed.partition("\t")[0].split()
    if not stat.S_ISREG(int(mode, 8)):
        raise MvvError(f"{where} が通常のファイルでない: {mode} {kind}")
    return oid


def _blob(g: git_mod.Git, name: str, where: str) -> bytes:
    """blob `name` の元のバイト列。読めなければ `MvvError`（`where` は誤りに出すファイル）。"""
    try:
        return g.run_bytes("cat-file", "blob", name)
    except git_mod.GitError as exc:
        raise MvvError(f"{where}を読めない: {exc}") from exc


def _blobs(g: git_mod.Git, *names: str) -> list[Optional[bytes]]:
    """blob の元のバイト列（無い・blob でないものは None）。git が失敗すれば `MvvError`。"""
    try:
        return g.blobs(*names)
    except git_mod.GitError as exc:
        raise MvvError(f"MVV の設定と本文を読めない: {exc}") from exc


def _is_private(path: Path) -> bool:
    """`path` が、この利用者が所有し、ほかに権限を与えていない通常のファイルか（無ければ偽。リンクは辿らない）。"""
    if not os.path.lexists(path):
        return False
    st = path.lstat()
    return stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) & 0o077 == 0


def _snapshot_dir(outside: Optional[Path]) -> Path:
    """スナップショットのディレクトリ（リンクをたどった実体のパス。無ければ作る）。

    担当はこのパスを後で開くので、確かめた後に中身を差し替えられる場所（`outside` の中・ほかの利用者が根までのどこかの
    項目を差し替えられる場所）なら `MvvError`。
    """
    where = Path(os.path.realpath(state_dir() / SNAPSHOT_DIR))
    if outside is not None and where.is_relative_to(os.path.realpath(outside)):
        raise MvvError(f"MVV のスナップショットの保存先 {where} がレビューする worktree {outside} の中にある。worktree の外にする")
    try:
        with worker_paths.open_or_create(where) as wd:
            worker_paths.check_unshared(wd)
            return wd.path
    except worker_paths.EntryError as exc:
        raise MvvError(f"MVV のスナップショットの保存先 {where} を使えない（ほかの利用者が中身を差し替えられる）: {exc}") from exc


def _write_verified(path: Path, data: bytes, sha256: str) -> Path:
    """`path` を、所有者だけが読める（0600）中身 `data`（sha256 は `sha256`）のファイルにする。

    中身と権限が同じなら書かない。違えば一時ファイルへ書いて置き換える（本文は非公開のリポジトリのものを含む）。
    """
    if _is_private(path) and _sha256(path.read_bytes()) == sha256:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=f".{path.name}.") as tmp:
        new = Path(tmp) / path.name
        with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
            out.write(data)
        os.replace(new, path)
    return path


def write_private(path: Path, text: str) -> Path:
    """`path` を所有者だけが読める（0600）中身 `text` のファイルにする。排他的に作った一時ファイルから置き換えるので、
    `path` がシンボリックリンクでも先のファイルへは書かない。"""
    data = text.encode("utf-8")
    return _write_verified(path, data, _sha256(data))


def mismatch_detail(blobs: Mapping[str, str]) -> str:
    """本文が承認の後に変わったことを伝える文。`blobs` は `Snapshot.blobs`（最後が本文）。"""
    return f"ベースの MVV の本文が承認の記録と合わない: {list(blobs)[-1]}"


def items_in(body: str, shared: str) -> tuple[str, ...]:
    """MVV の本文と共通原則に実在する項目（`mvv_decide.items_of`）。コードブロックの中の例は数えない。"""
    return md.items_of(_without_code(body), _without_code(shared))


def _without_code(text: str) -> str:
    """Markdown の本文の、コードブロックの行を空にする。"""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    inside = markdown.code_lines(text)
    return "\n".join("" if no < len(inside) and inside[no] else line for no, line in enumerate(lines))


def current(root: Path, ref: str, allow_mismatch: bool = False, outside: Optional[Path] = None) -> Snapshot:
    """参照 `ref`（取得済みの参照かコミット）の MVV を読み、承認済みなら本文と共通原則のスナップショットを書いて返す。

    `ref` が完全な SHA なら解決し直さない。`outside` の中にはスナップショットを書かない（レビューする worktree を渡す）。
    設定がツリーに無いと確かめられたときだけ `absent`。参照・設定・本文を読めないときと、本文が承認の記録と合わない
    とき（`allow_mismatch` でない）は `MvvError`、スナップショットを書けないときは `OSError`。
    """
    snap, body, shared = _read(git_mod.Git(root), root, ref, allow_mismatch)
    if snap.state != md.State.APPROVED or snap.sha256 is None:
        return snap
    found = items_in(_text(body, list(snap.blobs)[-1]), shared.decode("utf-8"))
    where = _snapshot_dir(outside)
    body_copy = _write_verified(where / f"v{snap.version}-{snap.sha256[:_NAME_SHA]}.md", body, snap.sha256)
    shared_copy = _write_verified(where / f"principles-{snap.principles_sha256[:_NAME_SHA]}.md", shared, snap.principles_sha256)
    return snap._replace(path=body_copy, items=found, principles_path=shared_copy)


def _read(g: git_mod.Git, root: Path, ref: str, allow_mismatch: bool) -> tuple[Snapshot, bytes, bytes]:
    """参照 `ref` の MVV を `g` で読んだ結果（スナップショットのパスと項目は空）と、承認済みのときの本文と共通原則（ほかは空）。"""
    commit = ref if git_mod.FULL_SHA.match(ref) else _commit_of(g, ref)
    held = _decl_blob(g, commit)
    if held is None:
        return _without_approval(md.State.ABSENT, {}, commit), b"", b""
    usual = md.body_path({})
    # 本文は既定のパスにあると見込んで、設定と同じ 1 回の起動で読む
    raw, guess = _blobs(g, held, f"{commit}:{usual}")
    if raw is None:
        raise MvvError(f"{commit} の MVV の設定（{decl_path()}）を読めない: {held}")
    decl = decl_from(raw, commit, root)
    if md.status(decl, None) == md.State.UNAPPROVED:
        return _without_approval(md.State.UNAPPROVED, {decl_path(): blob_id(raw)}, commit), b"", b""
    path = md.body_path(decl)
    body = guess if path == usual and guess is not None else _blob(g, f"{commit}:{path}", f"{commit} の MVV の本文（{path}）")
    blobs = {decl_path(): blob_id(raw), path: blob_id(body)}
    body = md.approved_form(decl, body)
    sha = _sha256(body)
    state = md.status(decl, sha)
    if state == md.State.MISMATCH and not allow_mismatch:
        raise MvvError(mismatch_detail(blobs))
    if state != md.State.APPROVED:
        return _without_approval(state, blobs, commit), b"", b""
    version = md.current_version(decl)
    if version is None:
        raise MvvError(f"{commit} の MVV の設定の最後のバージョンに番号が無い: {decl_path()}")
    shared = principles()
    return Snapshot(state, version, sha, None, (), blobs, commit, _sha256(shared), None), body, shared


def _without_approval(state: str, blobs: Mapping[str, str], commit: str) -> Snapshot:
    """承認済みでない状態 `state` の `Snapshot`（承認済みのときだけ持つ値は空）。"""
    return Snapshot(state, None, None, None, (), blobs, commit, "", None)


def _text(body: bytes, path: str) -> str:
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise MvvError(f"MVV の本文 {path} を UTF-8 で読めない: {exc}") from exc
