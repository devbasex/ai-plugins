"""MVV の記録を読み書きする口（N8b・#2603・#2614・#2777・#2970・#2853）。

記録は状態の保存先の mvv-state（表 locations）の下の JSONL で、追記だけで持つ。記録の `repo` はメインディレクトリの
パスにする（worktree から書いても同じキー）。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts, identity
from ndf.adapters import git as git_mod
from ndf.adapters import markdown, publish, run_log
from ndf.contracts import facts, internal, worker_paths
from ndf.core import places
from ndf.core.converge import oscillation
from ndf.domains.records import files, jsonl
from ndf.domains.records import mvv_decide as md
from ndf.domains.records.mvv_decide import MvvError

# 共通原則の本文（コントラクトの保存先からの相対）
PRINCIPLES = "data/ndf-common-principles.md"
# 本文と共通原則のスナップショットのディレクトリ（`state_dir()` の下）
SNAPSHOT_DIR = "snapshots"
# ファイル名に入れる sha256 の先頭の文字数
_NAME_SHA = 12
# 設計文書の決定の見出し（`### 決定 4: 題`）のレベルと題の始まり
_DECISION_LEVEL = 3
_DECISION = re.compile(r"決定 [0-9]+\b")
# 承認資料の「目指す姿の根拠」のセクションの題と、セクションにする見出しの深さの上限（決定の見出しが 3 の深さなので 2 まで）
BASIS_TITLE = "目指す姿の根拠"
_BASIS_LEVEL = 2
# 設計文書ごとのまとまりの見出し（深さ 1 の `# <設計文書の H1>（#<課題番号>）`）
_BLOCK = re.compile(r".*[（(]#[0-9]+[）)]$")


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

    @property
    def identity(self) -> str:
        """この MVV を見分ける値（`mvv_decide.identity_of`）。"""
        return md.identity_of(self.state, self.version, self.sha256, self.principles_sha256)


def state_dir() -> Path:
    """MVV の記録とスナップショットの保存先（表 locations の mvv-state。環境変数があればその位置、無ければ状態の保存先）。"""
    var = facts.value("locations", "mvv-state", "env")
    # 環境変数があれば identity を読まない。状態の保存先を解けなければ IdentityError のまま
    return Path(os.environ[var]) if os.environ.get(var) else identity.load().state_dir / places.relpath("mvv-state")


def record_path(file_id: str) -> Path:
    """記録のファイル（表 ndf-files の mvv-validation・mvv-signals）。"""
    return state_dir() / facts.value("ndf-files", file_id, "path")


@cache
def repo_key(root: Path) -> str:
    """記録の `repo`（メインディレクトリの絶対パス。worktree から呼んでも同じ）。求められなければ `MvvError`。

    git の起動はプロセスの中で覚える。
    """
    try:
        return str(places.main_dir(root))
    except places.PlaceError as exc:
        raise MvvError(f"メインディレクトリを解けない: {exc}") from exc


def decl_path() -> str:
    """MVV の設定のパス（根からの相対）。"""
    return files.relpath("mvv")


def decl_at(root: Path, ref: str) -> dict[str, Any]:
    """参照（`<リモート名>/<開発の起点>` など）にある MVV の設定を読む。読めなければ `MvvError`。"""
    return decl_from(_blob(git_mod.Git(root), f"{ref}:{decl_path()}", f"{ref} の MVV の設定"), ref, root)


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


def of_base(root: Path, branch: str, commit: str, outside: Path) -> Snapshot:
    """取得済みのベースブランチ `branch` の先頭 `commit` の MVV（`current`）。読めない・スナップショットを書けないときは、どれも
    ブランチ名を添えた `MvvError`（MVV を担当へ渡す処理が、担当を起動する前に止まるために使う）。"""
    try:
        return current(root, commit, outside=outside)
    except (MvvError, identity.IdentityError, OSError) as exc:
        raise MvvError(f"{branch} の MVV を読めない: {exc}") from exc


def identity_at(root: Path, ref: str) -> str:
    """参照 `ref`（取得済みの参照かコミット）の MVV を見分ける値（`Snapshot.identity`）。スナップショットを書かない。

    `current` と同じ読み方で求める。参照・設定・本文を読めないときと、本文が承認の記録と合わないときは `MvvError`。
    ネットワークに出ない（部分クローンで設定や本文が手元に無ければ、取得せずに `MvvError`）。
    """
    return _read(git_mod.Git.offline(root), root, ref, False)[0].identity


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


def fenced_lines(text: str) -> frozenset[int]:
    """Markdown の本文 `text` の、コードブロック（囲みの記号の行とインデントも含む）の行の番号（1 始まり）。"""
    return frozenset(no for no, inside in enumerate(markdown.code_lines(text), 1) if inside)


def decision_lines(text: str) -> frozenset[int]:
    """Markdown の本文 `text` の、決定の見出し（`### 決定 <数>`）の次の行から次の見出しの前までの行の番号（1 始まり）。"""
    heads = markdown.atx_headings(text)
    ends = [h.line for h in heads[1:]] + [len(markdown.code_lines(text))]
    got: set[int] = set()
    for head, end in zip(heads, ends, strict=False):
        if head.level == _DECISION_LEVEL and _DECISION.match(head.title):
            got.update(range(head.line + 2, end + 1))
    return frozenset(got)


# 診断の記録を開くフラグ。リンクをたどらず、読み手の無い FIFO を置かれても待たない（ENXIO で失敗する）
_PRIVATE_APPEND = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK


def _append_private(path: Path, line: bytes) -> None:
    """`path` を所有者だけが読めるファイルに限ってから 1 行足す。限れなければ書かずに `OSError`。

    権限を確かめた記述子へそのまま書く。パスで権限を変えてから開き直すと、その間にファイル名を差し替えられうるためである。
    """
    fd = os.open(path, _PRIVATE_APPEND, 0o600)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid():
            raise OSError(f"記録が自分の通常のファイルでない: {path}")
        if st.st_mode & 0o077:
            os.fchmod(fd, 0o600)
        view = memoryview(line)
        while view:
            view = view[os.write(fd, view) :]
    finally:
        os.close(fd)


def _append_record(path: Path, row: Mapping[str, Any], kind: str) -> dict[str, Any]:
    """種類 `kind` の 1 行を核で確かめてから、所有者だけが読めるファイル（0600）へ足し、書いた行を返す（錠は呼び手が持つ）。

    判定の記録（mvv-validation）は判定の理由・レッドライン・指摘の本文を伏せずに持つので、同じホストのほかの OS の利用者に
    読ませない（#3959）。"""
    out = internal.write_record(kind, row)
    _append_private(path, (json.dumps(out, ensure_ascii=False) + "\n").encode("utf-8"))
    return out


def _private_lock(path: Path) -> Any:
    """`path` の親を無ければ 0700 で作り（既にあれば権限を変えない）、記録の錠を返す。"""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    return jsonl.lock(path)


def record_key(text: str) -> str:
    """cross-review の指摘の本文 `text` を見分ける値。起動をまたいで同じ指摘に同じ値になる。

    秘密を伏せてから、空白と大文字小文字の違いを除いて切り詰めた本文の SHA-256 にする。順を逆にすると、小文字にした秘密や切り詰めで
    分かれた秘密が伏せられずに残る。
    """
    return _sha256(oscillation.finding_key(str(run_log.redact(text))).encode("utf-8"))


class ReviewTarget(NamedTuple):
    """`record_review` が書く記録の `repo`（`repo_key` の値）・`pr`・`head`（レビューした PR とその head）・`target`（その PR の
    GitHub の `<所有者>/<リポジトリ>`。分からなければ None で、記録に `github_repo` を書かない）。"""

    repo: str
    pr: int
    head: str
    target: Optional[str]


class ReviewWrite(NamedTuple):
    """`record_review` の結果。`written` は足した行の数、`missing` は記録に無いままの必須の行（`deferred`）、
    `cause` は最初の失敗の原因（`failure_cause` の形。失敗が無ければ None）。"""

    written: int
    missing: tuple[Mapping[str, Any], ...]
    cause: Optional[str]


# 記録の書き込みで止める失敗（どれも外へ出さず `ReviewWrite` にする）
_WRITE_ERRORS = (OSError, UnicodeDecodeError, internal.InternalError, identity.IdentityError, MvvError)


def failure_cause(step: str, exc: BaseException) -> str:
    """記録を書けなかった原因（`<操作>: <例外の型>: <伏せた文>`）。秘密と認証情報の付いた URL の全体を伏せ、保存先のパスは残す。"""
    return f"{step}: {type(exc).__name__}: {publish.scrub(str(exc), False).text}"


def _review_rows_of(target: ReviewTarget, snapshot: Snapshot, found: Sequence[md.Judged], clean: Any) -> list[dict[str, Any]]:
    # 同じ秒の中でも、直した時刻（`md.REVIEW_FIXED_AT`）との前後を見分けられるよう、時刻はマイクロ秒まで書く
    shared = {"at": jsonl.now_exact(), "repo": target.repo, "pr": target.pr, "mvv_version": snapshot.version, "sha256": snapshot.sha256}
    named = {} if target.target is None else {md.REVIEW_TARGET: md.review_target(target.target)}
    texts = [t for f in found for t in f.free_texts] if clean is not None else []
    shown = dict(zip(texts, clean(texts), strict=True)) if clean is not None and texts else {}
    keyed = [(record_key(str(f.row["text"])), f) for f in found]
    reviews = [{**md.review_entry(f, shown if clean is not None else None), "key": key} for key, f in keyed]
    # 必須の行を先に書く（後の通常の行の失敗で、必須の行が欠けない）
    ordered = sorted(md.one_per_key(reviews), key=lambda e: e["outcome"] not in md.REVIEW_REQUIRED)
    return [{**shared, **named, "kind": md.MVV_REVIEW, "head": target.head, **e} for e in ordered]


def unwritable(snapshot: Snapshot, rows: Sequence[Mapping[str, Any]], cause: str) -> ReviewWrite:
    """記録を書く前に止まった（呼び手が記録の `repo` を解けない）結果。今の MVV で判定した必須の行をすべて欠けとする。"""
    found = md.judged_findings(rows, snapshot.identity, holds=True)
    keyed = [{"key": record_key(str(f.row["text"])), "outcome": f.outcome} for f in found]
    return ReviewWrite(0, tuple(e for e in md.one_per_key(keyed) if e["outcome"] in md.REVIEW_REQUIRED), cause)


@dataclass
class HoldIndex:
    """同じ PR の、通常の指摘を直した記録で解ける保留のキーの候補（`md.holding_keys` を含む集合）と、それを読み終えた記録の
    バイト位置 `size`（負なら未確認）。cross-review が状態ファイルに残し、直した通常の指摘が出た起動で、記録の全体を読まずに
    `size` より後に足された行だけを読んで更新する。候補に無いキーの直しは、記録をロックせずに書かない（#3959）。"""

    pr: int
    size: int = -1
    keys: set[str] = field(default_factory=set)


def _of_pr_rows(entry: Mapping[str, Any]) -> Callable[[Mapping[str, Any]], bool]:
    """`entry` と同じ PR の指摘の記録か（`_of_pr` と同じ照らし方で、種類は指摘の記録に限る）。"""
    return _of_pr({**entry, "kind": md.MVV_REVIEW})


def _skip_unheld(index: HoldIndex, resolving: dict[str, str], entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """候補 `index` に無いキーの、直した通常の指摘の記録を `entries` と `resolving` から外す。`index` は `size` より後に足された
    行だけを読んで更新する（足された行の PR のキーはすべて候補に足す）。確かめられなければ何も外さない。"""
    if index.size < 0:
        return entries
    tail = jsonl.read_rows_after(record_path("mvv-validation"), index.size, kind="mvv-validation", wanted=_of_pr_rows(entries[0]))
    if tail is None or tail[1]:
        index.size = -1
        return entries
    rows, _, end = tail
    index.keys |= {str(r["key"]) for r in rows}
    index.size = end
    dropped = {k for k in resolving if k not in index.keys}
    for k in dropped:
        del resolving[k]
    return [e for e in entries if not (e["key"] in dropped and _plain_fix_entry(e))]


def _plain_fix_entry(entry: Mapping[str, Any]) -> bool:
    """直した通常の指摘の記録か（項目の無い `fixed`）。"""
    return entry.get("outcome") == md.REVIEW_FIXED and "item" not in entry


def record_review(
    target: ReviewTarget,
    snapshot: Snapshot,
    rows: Sequence[Mapping[str, Any]],
    clean: Optional[Callable[[Sequence[str]], Sequence[str]]],
    since: Optional[str] = None,
    index: Optional[HoldIndex] = None,
) -> ReviewWrite:
    """cross-review の指摘 `rows` のうち、MVV `snapshot` で判定したものを MVV の記録へ、見送ったものを改訂の兆候へ書く。

    `target.repo` は記録の `repo`（`repo_key` の値）。呼び手が解決済みのメインディレクトリから渡し、ここでは git を起動しない。
    自由記述（見送りの理由・必ず人の承認が要る操作の指摘の本文・根拠の記述の誤りが引いた項目）は `clean` に 1 回で通して書く。
    `clean` が None（伏せる所を確かめられなかった）なら、自由記述を書かずに `withheld` を置く。前の起動と同じ結果は書かない。
    書けなくても例外を出さず、記録に無いままの必須の行と原因を返す（#3959。打ち直すと欠けた行だけを書く）。
    直した通常の指摘は、直した時刻が `since`（前の起動が記録へ照らし終えた時刻）より後のものだけを、追記の前の読み取りで
    同じキーの保留と照らす（`md.plain_fix_clears`）。`index` があれば、候補に無いキーの直しは記録をロックせずに外し、追記の前の
    読み取りで候補を確かな値に更新する。
    """
    found = md.judged_findings(rows, snapshot.identity, holds=True, since=since)
    if not found:
        return ReviewWrite(0, (), None)
    entries = _review_rows_of(target, snapshot, found, clean)
    # 通常の指摘を直した記録は、同じキーの保留が通常の指摘の見送りで、その見送りより後に直したときだけ書く（追記の前の読み取りで照らす）
    resolving = {record_key(str(f.row["text"])): str(f.row[md.REVIEW_FIXED_AT]) for f in found if f.plain and f.outcome == md.REVIEW_FIXED}
    if resolving and index is not None:
        entries = _skip_unheld(index, resolving, entries)
        if not entries:
            return ReviewWrite(0, (), None)
    wrote, left, cause = _append_reviews(entries, resolving, index)
    missing = tuple(e for e in left if e["outcome"] in md.REVIEW_REQUIRED)
    if cause is not None:
        return ReviewWrite(wrote, missing, cause)
    shared = {k: entries[0][k] for k in ("at", "repo", "pr", "mvv_version", "sha256")}
    disputed = {record_key(str(f.row["text"])): str(f.row["id"]) for f in found if f.outcome == md.REVIEW_DEFERRED and not f.plain}
    more, _, cause = _append_disputed([{**shared, "kind": md.REVIEW_DISPUTED, "key": k, "id": fid} for k, fid in disputed.items()])
    return ReviewWrite(wrote + more, missing, cause)


def _of_pr(entry: Mapping[str, Any]) -> Callable[[Mapping[str, Any]], bool]:
    """`entry` と同じ種類・リポジトリ・PR の記録か。GitHub のリポジトリ（`github_repo`）も比べ、無いものどうしは同じとする
    （見送りの兆候は持たない）。"""
    named = entry.get(md.REVIEW_TARGET)
    return lambda row: all(row.get(k) == entry[k] for k in ("kind", "repo", "pr")) and row.get(md.REVIEW_TARGET) == named


def _append_missing(
    kind: str,
    entries: list[dict[str, Any]],
    missing: Callable[[list[dict[str, Any]]], list[dict[str, Any]]],
    done_hook: Optional[Callable[[Path], None]] = None,
) -> tuple[int, list[dict[str, Any]], Optional[str]]:
    """記録 `kind` をロックし、`entries` と同じ種類・リポジトリ・PR の記録から `missing` が選んだ記録だけを足す。

    足す行を確定してから 1 行ずつ追記する。返すのは足した件数・記録に無いままの行・失敗の原因（無ければ None）。追記の前に
    失敗したら、どの行が記録にあるか分からないので `entries` のすべてを記録に無い行とする。`done_hook` は、追記し終えた後に
    ロックの中で記録のパスを渡して呼ぶ。
    """
    step, new, done = "保存先の決定", list(entries), 0
    where = "" if kind == "mvv-validation" else f"{kind}.jsonl の"
    try:
        path = record_path(kind)
        step = "ロックの取得"
        with _private_lock(path):
            step = "既存の行の読み取り"
            held, _ = jsonl.read_rows(path, kind=kind, wanted=_of_pr(entries[0]))
            new = missing(held)
            step = "追記"
            for e in new:
                _append_record(path, e, kind)
                done += 1
            if done_hook is not None:
                done_hook(path)
    except _WRITE_ERRORS as exc:
        return done, new[done:], failure_cause(where + step, exc)
    return done, [], None


def _append_reviews(
    entries: list[dict[str, Any]], resolving: Mapping[str, str], index: Optional[HoldIndex] = None
) -> tuple[int, list[dict[str, Any]], Optional[str]]:
    """指摘の記録のうち、同じキーの最後の記録（時刻の順。同じ時刻なら追記の順）と違うものを足す。直した通常の指摘の記録で
    キーが `resolving`（キー → 直した時刻）にあるものは、同じキーの保留を解けるときだけ足す（`md.plain_fix_clears`）。
    見送りなど、ほかの終わり方の記録には照らさない。`index` は読んだ記録から確かな候補に更新する。"""
    left: set[str] = set()

    def missing(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
        ordered = sorted(held, key=lambda r: internal.epoch(r["at"]))
        # 足す行のキーは記録に無くても空の並びを持つ（空の並びは保留の候補にならない）
        seqs: dict[str, list[dict[str, Any]]] = {e["key"]: [] for e in entries}
        for r in ordered:
            seqs.setdefault(r["key"], []).append(r)

        def kept(e: Mapping[str, Any]) -> bool:
            if e["key"] not in resolving or not _plain_fix_entry(e):
                return True
            return md.plain_fix_clears(seqs[e["key"]], resolving[e["key"]])

        wanted = [e for e in entries if kept(e)]
        # 並びの末尾が同じキーの最後の記録（時刻の順。同じ時刻なら追記の順）
        new = [e for e in wanted if not md.review_recorded(seqs[e["key"]][-1] if seqs[e["key"]] else None, e)]
        cleared = {e["key"] for e in new if e["key"] in resolving and _plain_fix_entry(e)}
        left.update(md.holding_keys(seqs) - cleared)
        return new

    def done_hook(path: Path) -> None:
        if index is not None:
            index.size, index.keys = path.stat().st_size, set(left)

    return _append_missing("mvv-validation", entries, missing, done_hook)


def _append_disputed(entries: list[dict[str, Any]]) -> tuple[int, list[dict[str, Any]], Optional[str]]:
    """見送りの兆候のうち、同じ MVV で同じキーの兆候がまだ無いものを足す。"""
    if not entries:
        return 0, [], None

    def missing(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
        known = {(r.get("key"), r["mvv_version"], r.get("sha256")) for r in held}
        return [e for e in entries if (e["key"], e["mvv_version"], e["sha256"]) not in known]

    return _append_missing("mvv-signals", entries, missing)
