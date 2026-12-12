"""欠けで止まる確認の記録と詳細のファイルを NDF の状態の保存先に置き、直しを公開前に検査して作業場所の外に残す（#5392 の決定 1・2・4）。

利用者もファイルを置ける確認の `--state-dir` には置かない。NDF だけが書く場所に置くので、その中のファイルは NDF が作ったものとして
書き直し、消してよい（承認資料のコピー（`reading-materials`）と同じ）。確認の結果は PR とゲートごとのディレクトリに分け、今の確認に関係するものだけを開く。
読み書きは、ほかの利用者が差し替えられないと確かめて開いたディレクトリに対して行う。名前の形は表 ndf-files（`reading-hold`・`reading-outside`・
`reading-bundle`・`reading-index-lock`）だけが持つ。例外の文には絶対パスを載せない（停止の理由は工程の記録に残り、共有される）。

直しは、作業場所を動かさずにコミットにし（`commit_blobs`）、bundle を状態の保存先へ書いてから（`write_bundle`）、インデックスのロックの下で
作業場所を進める（`advance`）。この順なら、どこで止まっても直しは作業ファイルか bundle に残る。
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import logging
import os
import shutil
import socket
import stat
import tempfile
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple, Optional, Union

import psutil

from ndf.adapters import git
from ndf.adapters.git_isolated import index_env, move_head, object_store_env
from ndf.contracts import facts, worker_paths
from ndf.core import durable_locks, issue_docs
from ndf.domains.docrebuild import commit_hooks, drive
from ndf.domains.docrebuild.identifiers import new_identifiers
from ndf.domains.records import mvv
from ndf.progress.gate import records

log = logging.getLogger(__name__)

RECORD, OUTSIDE, BUNDLE = "reading-hold", "reading-outside", "reading-bundle"
# インデックスのロックの所有の記録の表の行と、直しのコミットが確認の id を持つ行の名前
LOCK_OWNER, CHECK_TRAILER = "reading-index-lock", "NDF-Reading-Check"
# インデックスのロックを取る間（失効したロックの回収を含む）の排他の表の行
LOCK_GUARD = "reading-index-lock-guard"
# プロセスの開始時刻を同じとみなす差の秒。起点の時刻の補正で、読むたびにわずかに変わりうる
_SAME_START = 1.0
# 公開前の検査で保留にした種類（`Hold.kind`）
MASKED, NEW_IDENTIFIER = "masked", "new_identifier"
# 読めなかった文書の状態（`DocsRead.state`）。どの状態とも同じとみなさない
_UNREADABLE = "-"
# CRLF の無い文書の中身も変えうる Git 属性。ほかの属性と設定（`text`・`eol`・`core.autocrlf`）は CRLF を LF にするだけである
_REWRITING = frozenset(("filter", "ident", "working-tree-encoding"))


class HeldScope(NamedTuple):
    """ファイルを置くディレクトリを決める組。リポジトリ（owner/name）・ゲート・PR の番号。"""

    repo: str
    gate: str
    pr: int


class IndexMoved(drive.Precondition):
    """候補のパスのインデックスが、確認の記録と違う（利用者がステージした内容がある）。`paths` は違ったパス。"""

    def __init__(self, paths: Sequence[str]) -> None:
        super().__init__(
            f"確認の後に候補の文書がステージされているので、インデックスを上書きしない: {'、'.join(paths)}。"
            "ステージした内容を確かめるか退避してから `ndf progress retry` を実行する"
        )
        self.paths = tuple(paths)


class Hold(NamedTuple):
    """公開前の検査で保留にした検査の種類と、当たった文書の相対パス。"""

    kind: str
    paths: tuple[str, ...]


@dataclass(frozen=True)
class CheckRecord:
    """確認の記録。`worktree` は確認を起動した作業場所の絶対パス、`index` は候補のパスのインデックスの行（`git ls-files -s`）。

    `originals` は、候補の worker の前の状態（`DocsRead.state`）とパスをタブでつないだ行。次の確認が、文書を git に読ませずに変更の有無を
    見るのに使う。`withdrawn` は、この記録から再レビュー待ちの行を補わないマーカー（決定 3 の手順 3b）。worker を起動する前に書く記録は、
    直しうる文書をすべて候補とし、このマーカーを付ける。`fixed` は、変換すると中身が変わる直しの、worker の後の状態とコミットしたインデックスの
    行をタブでつないだ行。"""

    check: str
    gate: str
    pr: int
    head: str
    worktree: str
    fixable: tuple[str, ...]
    candidates: tuple[str, ...]
    index: tuple[str, ...] = ()
    hold: Optional[Hold] = None
    withdrawn: bool = False
    originals: tuple[str, ...] = ()
    fixed: tuple[str, ...] = ()


class Outside(NamedTuple):
    """詳細のファイルの中身。書いた確認の id・ゲート・PR の番号・作業場所の絶対パスと、範囲の外の変更のパス。"""

    check: str
    gate: str
    pr: int
    worktree: str
    paths: tuple[str, ...]


def _held_name(file_id: str, scope: HeldScope, check: str) -> PurePosixPath:
    """種類 `file_id` のファイルの、NDF の状態の保存先からの相対名。"""
    name = facts.value("ndf-files", file_id, "path").replace("<repo>", scope.repo.replace("/", "__"))
    return PurePosixPath(name.replace("<gate>", scope.gate).replace("<n>", str(scope.pr)).replace("<id>", check))


def _state_root() -> Path:
    """NDF の状態の保存先（リンクをたどった実体のパス）。"""
    return Path(os.path.realpath(records.mvv_state_dir()))


class _InsideWorktree(OSError):
    """書き込み先が Git の worktree の中にある。文は絶対パスを持たないので、そのまま停止の理由に載せてよい。"""


def _refuse_worktree(wd: worker_paths.WorkDir) -> None:
    """開いたディレクトリ `wd` が worktree の中なら `_InsideWorktree`。パスでなく、開いた記述子の今の祖先を調べる。"""
    if worker_paths.found_above(wd, ".git"):
        raise _InsideWorktree("NDF の状態の保存先が Git の worktree の中にある。環境変数 NDF_MVV_STATE_DIR で worktree の外を指定する")


@contextlib.contextmanager
def _pathless() -> Iterator[None]:
    """読み書きの失敗を、絶対パスを載せない `OSError` に変える（停止の理由は共有される）。"""
    try:
        yield
    except worker_paths.EntryError as exc:  # 例外の文は絶対パスを持つことがあるので、種類だけを載せる
        kind = exc.kind if isinstance(exc, worker_paths.EntryUnsafe) else type(exc).__name__
        raise OSError(f"NDF の状態の保存先にある確認の記録か詳細のファイルを、安全に読み書きできない（{kind}）") from None
    except _InsideWorktree:
        raise
    except OSError as exc:
        raise OSError(f"確認の記録か詳細のファイルを読み書きできない: {exc.strerror or type(exc).__name__}") from None


@contextlib.contextmanager
def _open_held_dir(parts: Sequence[str], *, create: bool) -> Iterator[Optional[worker_paths.WorkDir]]:
    """NDF の状態の保存先の下の `parts` を、ほかの利用者が差し替えられないと確かめて開く。`create` でなく、無ければ None。

    `create`（書くとき）は、開いたディレクトリごとに、その下へ何かを作る前に worktree の外かを確かめる。非公開のパスを持つファイルを、
    `git add -A` でコミットされうる場所へ書かないため。どのリポジトリの worktree でも断る。"""
    root = _state_root()
    with _pathless(), contextlib.ExitStack() as stack:
        if not create and not root.joinpath(*parts).is_dir():
            yield None
            return
        wd = stack.enter_context(worker_paths.open_or_create(root))
        for part in parts:
            if create:
                _refuse_worktree(wd)
            wd = stack.enter_context(worker_paths.open_subdir(wd, part, create=create))
        worker_paths.check_unshared(wd)  # `wd.path` が今も開いたディレクトリを指すことも、ここで確かめる
        if create:  # 祖先をほかの利用者が差し替えられないと確かめた後に調べる
            _refuse_worktree(wd)
        yield wd


def _write_held(file_id: str, scope: HeldScope, check: str, data: str | bytes) -> None:
    """所有者だけが読めるファイルに書く（同じ名前があれば置き換える）。保存先が worktree の中なら、書かずに `OSError`。"""
    name = _held_name(file_id, scope, check)
    with _open_held_dir(name.parts[:-1], create=True) as wd:
        if wd is not None:
            worker_paths.write_file(wd, name.name, data, owner_only=True)


def _json_text(value: Mapping[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def _held_bytes(file_id: str, scope: HeldScope, check: str) -> Optional[bytes]:
    """ファイルの中身。無ければ None。リンクと、ほかの利用者が書けるファイルは読まずに `OSError`。"""
    name = _held_name(file_id, scope, check)
    with _open_held_dir(name.parts[:-1], create=False) as wd:
        return None if wd is None else worker_paths.read_bytes(wd, name.name, trusted=True)


def _held_checks(file_id: str, scope: HeldScope) -> list[str]:
    """PR とゲートが `scope` のディレクトリで、種類 `file_id` のファイルがある確認の id（書いた順）。

    id の形でない名前は数えない（返した id は共有される）。"""
    name = _held_name(file_id, scope, "")
    found: list[tuple[int, str]] = []
    with _open_held_dir(name.parts[:-1], create=False) as wd:
        if wd is None:
            return []
        fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=wd.fd)  # `wd.fd` は列挙に使えないことがある
        try:
            checks = [check for check in os.listdir(fd) if drive.CHECK_ID.fullmatch(check)]
        finally:
            os.close(fd)
        for check in checks:
            with contextlib.suppress(FileNotFoundError):  # noqa: NDF402 ファイル: この種類のファイルの無い確認
                found.append((os.stat(f"{check}/{name.name}", dir_fd=wd.fd, follow_symlinks=False).st_mtime_ns, check))
    return [check for _, check in sorted(found)]


def write_check_record(repo: str, rec: CheckRecord) -> None:
    """確認の記録を書く（書き直しは置き換え）。"""
    value = {**asdict(rec), "hold": None if rec.hold is None else rec.hold._asdict()}
    _write_held(RECORD, HeldScope(repo, rec.gate, rec.pr), rec.check, _json_text(value))


def drop_check_record(repo: str, rec: CheckRecord) -> None:
    """確認の記録を、空になった確認のディレクトリとともに消す。消せなくても害は無いので、止めずにログだけを残す。"""
    scope = HeldScope(repo, rec.gate, rec.pr)
    _drop_held(RECORD, scope, rec.check)
    with contextlib.suppress(OSError), _open_held_dir(_held_name(RECORD, scope, rec.check).parts[:-2], create=False) as wd:  # noqa: NDF402 ファイル: 詳細のファイルが残るディレクトリは消さない
        if wd is not None:
            os.rmdir(rec.check, dir_fd=wd.fd)


def _drop_held(file_id: str, scope: HeldScope, check: str) -> None:
    """確認 `check` のファイルを消す。消せなければ、止めずにログだけを残す。"""
    name = _held_name(file_id, scope, check)
    try:
        with _open_held_dir(name.parts[:-1], create=False) as wd:
            if wd is not None:
                worker_paths.remove_file(wd, name.name)
    except OSError as exc:
        log.warning("確認のファイルを消せなかった", extra={"check": check, "file": file_id, "error": type(exc).__name__})


def read_check_record(scope: HeldScope, check: str) -> Optional[CheckRecord]:
    """確認の id の記録。無いか、形が違えば None（形の違う記録の id は `broken_records` が返す）。"""
    data = _held_bytes(RECORD, scope, check)
    return None if data is None else _parse_record_bytes(data, check)


def _parse_record_bytes(data: bytes, check: str) -> Optional[CheckRecord]:
    """記録の中身。形が違うか、別の確認のものなら None。"""
    try:
        return _parse_check(json.loads(data), check)
    except (ValueError, KeyError, TypeError):  # noqa: NDF401 ファイル: 形の違う記録は無いものとして扱う
        return None


def _parse_check(raw: Any, check: str) -> CheckRecord:
    """読んだ JSON から記録を組む。欄が無い・型が違う・別の確認の記録なら `KeyError`・`TypeError`・`ValueError`。"""
    if raw["check"] != check:
        raise ValueError("別の確認の記録")
    hold = raw["hold"]
    return CheckRecord(
        check,
        _exact(raw["gate"], str),
        _exact(raw["pr"], int),
        _exact(raw["head"], str),
        _exact(raw["worktree"], str),
        _exact_texts(raw["fixable"]),
        _exact_texts(raw["candidates"]),
        _exact_texts(raw["index"]),
        None if hold is None else Hold(_exact(hold["kind"], str), _exact_texts(hold["paths"])),
        _exact(raw["withdrawn"], bool),
        _exact_texts(raw["originals"] if "originals" in raw else []),
        _exact_texts(raw["fixed"] if "fixed" in raw else []),
    )


def _exact(value: Any, kind: type) -> Any:
    if type(value) is not kind:
        raise TypeError(f"{kind.__name__} でない")
    return value


def _exact_texts(value: Any) -> tuple[str, ...]:
    return tuple(_exact(v, str) for v in _exact(value, list))


def records_for(scope: HeldScope) -> list[CheckRecord]:
    """PR とゲートが `scope` の記録を、書いた順に返す。形の違う記録は除く。"""
    found = (read_check_record(scope, check) for check in _held_checks(RECORD, scope))
    return [r for r in found if r is not None]


def broken_records(scope: HeldScope) -> list[str]:
    """PR とゲートが `scope` の記録のうち、形が違って使わないものの確認の id。"""
    return [check for check in _held_checks(RECORD, scope) if read_check_record(scope, check) is None]


def outside_name(scope: HeldScope, check: str) -> str:
    """確認 `check` の詳細のファイルの、NDF の状態の保存先からの相対名。"""
    return str(_held_name(OUTSIDE, scope, check))


def write_outside(repo: str, found: Outside) -> str:
    """範囲の外のパスを詳細のファイルに書き、NDF の状態の保存先からの相対名を返す。"""
    scope = HeldScope(repo, found.gate, found.pr)
    _write_held(OUTSIDE, scope, found.check, _json_text(found._asdict()))
    return outside_name(scope, found.check)


def _read_outside(scope: HeldScope, check: str) -> Optional[Outside]:
    """詳細のファイルの中身。無いか、形が違うか、別の確認のものなら None。"""
    try:
        raw = json.loads(_held_bytes(OUTSIDE, scope, check) or b"")
        if raw["check"] != check:
            return None
        return Outside(check, _exact(raw["gate"], str), _exact(raw["pr"], int), _exact(raw["worktree"], str), _exact_texts(raw["paths"]))
    except (ValueError, KeyError, TypeError):  # noqa: NDF401 ファイル: 形の違う詳細のファイルは指さない
        return None


def outside_ref(scope: HeldScope, worktree: str) -> Optional[Outside]:
    """PR とゲートが `scope` で、作業場所が `worktree` の確認が最後に書いた詳細のファイルの中身。無ければ None。

    確認の id は詳細のファイル自身から読む（確認の記録を書けずに止まった回でも、書いた確認を指す）。"""
    found = (_read_outside(scope, check) for check in reversed(_held_checks(OUTSIDE, scope)))
    return next((f for f in found if f is not None and f.worktree == worktree), None)


# 文書の中身か、通常ファイルとして読めなかった理由
DocContent = Union[bytes, drive.Precondition]


class DocsRead(NamedTuple):
    """`read_docs` が読んだもの。`root` は開いた作業場所の根の `(st_dev, st_ino)`、`executable` は所有者の実行ビットが立つ文書。"""

    root: Optional[tuple[int, int]]
    contents: Mapping[str, DocContent]
    executable: frozenset[str]

    def state(self, path: str, id_length: int) -> str:
        """文書 `path` の、変換しない中身の id（長さ `id_length`）と実行ビット。読めなければ `_UNREADABLE`。"""
        data = self.contents[path]
        if isinstance(data, drive.Precondition):
            return _UNREADABLE
        return mvv.blob_id(data, id_length) + ("+x" if path in self.executable else "")


NO_DOCS = DocsRead(None, {}, frozenset())


@contextlib.contextmanager
def _opened_root(root: Path) -> Iterator[worker_paths.WorkDir]:
    """作業場所の根 `root` を、ほかの利用者が差し替えられるリンクをたどらずに開く。開けなければ、絶対パスを持たない `Precondition`。

    `root` は解かずに渡す。先に `Path.resolve()` で解くと、信頼できないリンクもたどってしまい、ここで拒めない。"""
    with contextlib.ExitStack() as stack:
        try:
            wd = stack.enter_context(worker_paths.open_resolved(root))
        except (worker_paths.EntryError, OSError) as exc:
            kind = exc.kind if isinstance(exc, worker_paths.EntryUnsafe) else type(exc).__name__
            raise drive.Precondition(f"作業場所の根を安全に開けない（{kind}）") from None
        yield wd


def read_docs(root: Path, paths: Iterable[str], expected: Optional[tuple[int, int]] = None) -> DocsRead:
    """作業場所の根 `root` の文書 `paths` の、Git の変換（clean フィルタ・改行）を当てない中身と、実行ビット。git は起動しない。

    `expected`（前に読んだときの `DocsRead.root`）があり、開いた根がそのディレクトリでなければ `Precondition`。"""
    contents: dict[str, DocContent] = {}
    executable = set()
    with _opened_root(root) as wd:
        opened = worker_paths.dir_id(wd)
        if expected is not None and opened != expected:
            raise drive.Precondition(
                "確認の途中で、作業場所が別のディレクトリに差し替わった。作業場所を確かめてから `ndf progress retry` を実行する"
            )
        for path in paths:
            try:
                contents[path], runs = _regular_bytes(wd, path)
            except drive.Precondition as exc:
                contents[path] = exc
                continue
            if runs:
                executable.add(path)
    return DocsRead(opened, contents, frozenset(executable))


def _regular_bytes(root: worker_paths.WorkDir, path: str) -> tuple[bytes, bool]:
    """作業場所の根 `root` からの相対パス `path` の中身と、所有者の実行ビットが立つか。途中のディレクトリも末尾もリンクをたどらず、通常のファイルだけを読む。

    確認の途中で候補か親のディレクトリがリンクに差し替わっても、作業場所の外のファイルを読まない。例外の文は絶対パスを持たない。"""
    *parents, name = PurePosixPath(path).parts
    try:
        with contextlib.ExitStack() as stack:
            wd = root
            for parent in parents:
                wd = stack.enter_context(worker_paths.open_existing_subdir(wd, parent))
            data, st = worker_paths.read_bytes(wd, name), worker_paths.entry_state(wd, name)
    except (worker_paths.EntryError, OSError) as exc:
        kind = exc.kind if isinstance(exc, worker_paths.EntryUnsafe) else type(exc).__name__
        raise drive.Precondition(f"文書を、作業場所の中の通常ファイルとして読めない: {path}（{kind}）") from None
    if data is None or st is None:
        raise drive.Precondition(f"文書が作業場所に通常ファイルとして無い: {path}")
    return data, bool(st.st_mode & stat.S_IXUSR)


def left_fixes(g: git.Git, root: Path, head: str, recs: Sequence[CheckRecord]) -> tuple[list[str], list[str]]:
    """前の確認 `recs` が直した（直しうる）文書のすべてと、その中で、コミット `head` と比べて変更が残るもの。

    公開前の検査を通っていない中身が残っていることがあり、`git status` に含めると clean フィルタが別のストアへ写しうる。利用者が文書を
    コミットした後も、作業ファイルに別の中身が残っていることがあるので、どの文書も `git status` へ戻さず、`_changed` で比べる。"""
    known: dict[str, dict[str, str]] = {}
    for rec in recs:
        lines = {line.partition("\t")[2]: line for line in rec.index}
        for path in rec.candidates:
            known.setdefault(path, {})
        for state, _, path in (row.partition("\t") for row in rec.originals):
            if path in known and path in lines:
                known[path][lines[path]] = state
        for state, _, line in (row.partition("\t") for row in rec.fixed):
            known.setdefault(line.partition("\t")[2], {})[line] = state
    if not known:
        return [], []
    now = {line.partition("\t")[2]: line for line in committed_lines(g, head, sorted(known))}
    read, staged = read_docs(root, known), staged_docs(g, head, known)
    left = [p for p in known if p in staged or (_changed(g, head, now[p], read, known[p]) if p in now else os.path.lexists(root / p))]
    return list(known), left


def _changed(g: git.Git, head: str, line: str, read: DocsRead, states: Mapping[str, str]) -> bool:
    """コミット `head` の行が `line` の文書の作業ファイルに、変更が残るか。安全に比べられなければ真。

    `states` は、記録にある行から、変更が無いときの状態への対応。記録に無い行（利用者がコミットした文書）は、作業ファイルの中身を、
    コミットの blob か、それを git が作業ファイルへ書き出すときの中身（`--filters`）と比べる。git が読むのはコミットの中身だけである。"""
    path, (mode, blob, _) = line.partition("\t")[2], line.partition("\t")[0].split(" ")
    here, data = read.state(path, len(blob)), read.contents[path]
    if isinstance(data, drive.Precondition):
        return True
    if line in states:
        return here != states[line]
    # 実行ビットを扱わないファイルシステムがあるので、モードが記録と同じなら、記録したときの実行ビットと比べる
    runs = next((state.endswith("+x") for row, state in states.items() if row.startswith(f"{mode} ")), mode == "100755")
    if (path in read.executable) != runs:
        return True
    return mvv.blob_id(data, len(blob)) != blob and g.run_bytes("cat-file", "--filters", f"{head}:{path}", codes=(0, 1, 128)) != data


class Places(NamedTuple):
    """作業場所の git `g`、作業場所の根、git ディレクトリと、その中の場所（絶対パス）。git の起動を減らすため、1 回で引いて使い回す。"""

    g: git.Git
    top: Path
    git_dir: Path
    objects: Path
    index: Path
    hooks: Path
    shallow: Path


def find_places(g: git.Git) -> Places:
    """作業場所の `Places`。git の起動は 1 回。フックの場所は `core.hooksPath` に従う。"""
    names = [arg for name in Places._fields[3:] for arg in ("--git-path", name)]
    found = g.run("rev-parse", "--path-format=absolute", "--show-toplevel", "--git-dir", *names).removesuffix("\n").split("\n")
    if len(found) != len(Places._fields) - 1:
        raise drive.Precondition("作業場所のパスに改行があるので、直しをコミットできない")
    return Places(g, *map(Path, found))


def _lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def _held_by_checks(
    contents: Mapping[str, bytes], before: Mapping[str, Optional[bytes]], known: Sequence[str], guard: Callable[[Sequence[str]], list[str]]
) -> Optional[Hold]:
    """候補の中身 `contents` を 2 つの検査に通す。`before` はパスごとの head の中身（無ければ None）。当たれば保留。

    伏せる値は中身の全体を、新しい識別子は head に無い行を調べる。"""
    texts = [data.decode("utf-8", "replace") for data in contents.values()]
    masked = tuple(path for path, text, safe in zip(contents, texts, guard(texts), strict=True) if safe != text)
    if masked:
        return Hold(MASKED, masked)
    hits = []
    for path, text in zip(contents, texts, strict=True):
        had = set((before[path] or b"").decode("utf-8", "replace").splitlines())
        if new_identifiers([line for line in text.splitlines() if line not in had], known):
            hits.append(path)
    return Hold(NEW_IDENTIFIER, tuple(hits)) if hits else None


def _written_files(directory: Path, contents: Iterable[bytes]) -> list[str]:
    """`contents` を `directory`（作る）の下のファイルへ順に書き、その絶対パスを返す。"""
    directory.mkdir()
    paths = []
    for i, data in enumerate(contents):
        (directory / str(i)).write_bytes(data)
        paths.append(str(directory / str(i)))
    return paths


def _converted(top: git.Git, shared: Path, tmp: Path, raw: Mapping[str, bytes]) -> dict[str, tuple[str, bytes]]:
    """`git add` の変換で中身が変わる文書の、変換後の（blob の id、中身）。blob は `tmp` の下の一時のオブジェクトストアに作る。

    変換は、属性を引くパスを添えて 1 件ずつ当てる（別のパスへ写してまとめると、写し先のパスに当たる属性が効く）。git の起動を減らす
    ため、CRLF の無い文書が 2 件以上あれば属性を 1 回で読み、変換しても変わらない文書を省く。1 件なら、読む代わりに変換する。"""
    plain = [path for path, data in raw.items() if b"\r\n" not in data]
    if len(plain) > 1:
        same = {path for path, names in drive.attributes(top, plain).items() if not names & _REWRITING}
        raw = {path: data for path, data in raw.items() if path not in same}
    if not raw:
        return {}
    objects = tmp / "objects"
    objects.mkdir()
    env = object_store_env(objects, shared.resolve())
    isolated = replace(top, env=env if top.env is None else {**top.env, **env})
    ids = {path: drive.converted_blob(isolated, path, data) for path, data in raw.items()}
    ids = {path: blob for path, blob in ids.items() if blob != mvv.blob_id(raw[path], len(blob))}
    if not ids:
        return {}
    made = {path: (blob, data) for (path, blob), data in zip(ids.items(), isolated.blobs(*ids.values()), strict=True) if data is not None}
    if len(made) != len(ids):
        raise drive.Precondition("検査する中身を一時のオブジェクトストアから読めない")
    return made


def public_check(
    places: Places,
    scratch: Path,
    raw: Mapping[str, bytes],
    before: Mapping[str, Optional[bytes]],
    known: Sequence[str],
    guard: Callable[[Sequence[str]], list[str]],
) -> tuple[dict[str, str], Optional[Hold]]:
    """候補の中身 `raw`（`read_docs` で読んだもの）を、公開してよいか検査する。`before` は head の中身（`head_texts`）。通れば（パスごとの blob、None）、保留なら（空、保留）。

    作業ファイルは読み直さず、渡されたバイト列を先に検査する。clean フィルタには、Git LFS のように中身を別の
    ストアへ写してポインタを返すものがあり、フィルタを起動した後では、写った中身を検査も隔離もできないためである。通ったら、同じ
    バイト列に通常の `git add` と同じ変換（clean フィルタ・改行・属性）を当て（`_converted`）、中身が変わった文書は変換後も検査する。共有のストアへ書くのは通った後だけである（保留した値を、作業場所の外に残さない）。
    """
    if not raw:
        return {}, None
    if any("\n" in path for path in raw):
        raise drive.Precondition("改行を含む名前の文書は、公開前の検査にかけられない")
    top = replace(places.g, cwd=places.top)
    hold = _held_by_checks({path: _lf(data) for path, data in raw.items()}, before, known, guard)
    if hold is not None:
        return {}, hold
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="public-check-", dir=scratch.resolve()) as tmp:
        made = _converted(top, places.objects, Path(tmp), raw)
        changed = {path: data for path, (_, data) in made.items() if _lf(data) != _lf(raw[path])}
        hold = _held_by_checks(changed, before, known, guard) if changed else None
        if hold is not None:
            return {}, hold
        contents = [made[path][1] if path in made else data for path, data in raw.items()]
        ids = dict(zip(raw, drive.written_blobs(top, _written_files(Path(tmp, "files"), contents), "--no-filters"), strict=True))
        if any(ids[path] != blob for path, (blob, _) in made.items()):
            raise drive.Precondition("検査した中身と同じ blob を書けなかった。もう一度打つ")
        return ids, None


def head_texts(g: git.Git, head: str, docs: Mapping[str, str]) -> tuple[dict[str, Optional[bytes]], list[str]]:
    """PR の head の文書（`docs` はパス → blob）の中身と、新しい識別子の検査が既知とする本文（その文書と、Issue の要求仕様書）。git の起動は 1 回。"""
    numbers = sorted({n for path in docs for n in issue_docs.design_issues(path)})
    found = g.blobs(*docs.values(), *(f"{head}:{issue_docs.requirements_path(n)}" for n in numbers))
    return dict(zip(docs, found, strict=False)), [data.decode("utf-8", "replace") for data in found if data is not None]


# --- 作業場所を動かさないコミットと bundle、作業場所を進める処理（決定 1 の手順 3・4） ---------------------------


def _with_index(g: git.Git, index: Path) -> git.Git:
    """インデックスに `index` を使う git（`run_bytes` の起動に効く）。"""
    env = index_env(index)
    return replace(g, env=env if g.env is None else {**g.env, **env})


def _set_entries(g: git.Git, lines: Iterable[str], blobs: Mapping[str, str]) -> None:
    """`g`（`_with_index`）のインデックスの `blobs` のパスの行を、その blob にする。モードは `lines`（`committed_lines` の形）のもの。"""
    modes = {line.partition("\t")[2]: line.partition(" ")[0] for line in lines}
    rows = "".join(f"{modes[path]} {blob}\t{path}\0" for path, blob in blobs.items())
    g.run_bytes("update-index", "-z", "--index-info", stdin=rows.encode("utf-8", git.SURROGATE))


def committed_lines(g: git.Git, commit: str, paths: Sequence[str]) -> tuple[str, ...]:
    """`paths` に何もステージしていないときの、インデックスの行（`git ls-files -s` の形）。コミット `commit` の tree から組む。"""
    if not paths:
        return ()
    return tuple(f"{mode} {blob} 0\t{path}" for mode, _, blob, path in g.tree_entries(commit, *paths))


def staged_docs(g: git.Git, head: str, paths: Iterable[str]) -> frozenset[str]:
    """`paths` のうち、インデックスの行（中身の id かモード）がコミット `head` と違うもの。作業ファイルは開かない。"""
    specs = [f":(top,literal){path}" for path in paths]
    if not specs:
        return frozenset()
    out = g.run("diff", "--staged", "--name-only", "--no-renames", "-z", head, "--", *specs)
    return frozenset(path for path in out.split("\0") if path)


def _staged_lines(g: git.Git, paths: Sequence[str]) -> set[str]:
    """`_with_index` の git で読む、`paths` のインデックスの行（`git ls-files -s`）。"""
    out = g.run_bytes("ls-files", "-s", "-z", "--", *paths).decode("utf-8", git.SURROGATE)
    return {line for line in out.split("\0") if line}


class PublicRules(NamedTuple):
    """`public_check` と同じ 2 つの検査に使う値。新しい識別子の検査が既知とする本文と、伏せる値を伏せた本文を返す関数。"""

    known: Sequence[str]
    guard: Callable[[Sequence[str]], list[str]]


def commit_blobs(
    places: Places,
    scratch: Path,
    rec: CheckRecord,
    blobs: Mapping[str, str],
    message: str,
    rules: PublicRules,
) -> str:
    """`rec.head` の tree のうち `blobs` のパスだけを差し替えたコミットを作る。一時のインデックスを使い、作業場所は動かさない。

    プロジェクトの `pre-commit` と `commit-msg` のフックを、`git commit` と同じく通す（`run_commit_hooks`）。拒まれたらコミットを作らずに
    `Precondition`。フックが書き換えたメッセージは、`rules` の公開前の検査に通してから使う。"""
    scratch, top = scratch.resolve(), replace(places.g, cwd=places.top)
    isolated = _with_index(top, scratch / "commit-index")
    isolated.run_bytes("read-tree", rec.head)
    _set_entries(isolated, rec.index, blobs)
    tree = isolated.run_bytes("write-tree").decode("ascii").strip()
    passed = commit_hooks.run_commit_hooks(top, places.git_dir, places.hooks, scratch, tree, message)
    if passed != message:
        _check_message(top, rec.check, message, passed, rules)
    return isolated.run_bytes("commit-tree", tree, "-p", rec.head, stdin=passed.encode("utf-8")).decode("ascii").strip()


def _check_message(g: git.Git, check: str, before: str, after: str, rules: PublicRules) -> None:
    """フックが `before` から書き換えたメッセージ `after` を使ってよいか。公開できない値があるか、確認 `check` の行が変わっていれば `Precondition`。

    コミットの作者とコミッターの名前とメールアドレスは、コミットの欄として公開されるので、新しい識別子に数えない（`Signed-off-by` の行）。"""
    left = f"{commit_hooks.LEFT}。フックを直してから `ndf progress retry` を実行する"
    rows = [line for line in after.splitlines() if line.startswith(f"{CHECK_TRAILER}:")]
    if rows != [f"{CHECK_TRAILER}: {check}"]:
        raise drive.Precondition(
            f"プロジェクトの commit-msg フックが、中断した確認の続きに使うメッセージの行 {CHECK_TRAILER} を変えた。{left}"
        )
    idents = [g.run("var", name) for name in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT")]
    hold = _held_by_checks({"message": after.encode("utf-8")}, {"message": before.encode("utf-8")}, [*rules.known, *idents], rules.guard)
    if hold is not None:
        raise drive.Precondition(
            f"プロジェクトの commit-msg フックがコミットメッセージに足した文に、公開前の検査（{hold.kind}）で止める値がある。{left}"
        )


def write_bundle(places: Places, scratch: Path, scope: HeldScope, check: str, commit: str, base_tip: str) -> None:
    """`commit` の bundle（前提は `base_tip` だけ）を、NDF の状態の保存先へ書く。

    `git bundle create` は参照を 1 つ以上求めるので、作業場所のオブジェクトを読むだけの一時の bare リポジトリを作り、その HEAD を
    `commit` にする。作業場所の参照は増やさない。"""
    g, scratch = places.g, scratch.resolve()
    bare, made = scratch / "bundle.git", scratch / "fixes.bundle"
    object_format = ["--object-format=sha256"] if len(commit) == 64 else []
    g.run("-c", "init.defaultRefFormat=files", "init", "-q", "--bare", "--template=", *object_format, str(bare))
    (bare / "objects" / "info").mkdir(parents=True, exist_ok=True)
    (bare / "objects" / "info" / "alternates").write_text(f"{places.objects}\n", encoding="utf-8")
    if places.shallow.is_file():
        shutil.copyfile(places.shallow, bare / "shallow")
    if move_head(g, commit, None, "--no-deref", git_dir=bare).returncode != 0:
        raise drive.Precondition("直しのコミットの bundle を作る一時のリポジトリを用意できない。`ndf progress retry` を実行する")
    g.run("--git-dir", str(bare), "bundle", "create", "--quiet", str(made), "HEAD", "--not", base_tip)
    _write_held(BUNDLE, scope, check, made.read_bytes())


def _owner_alive(pid: int, start: float) -> bool:
    """開始時刻が `start` のプロセス `pid` が動いているか。確かめられなければ動いているとみなす。"""
    try:
        return abs(psutil.Process(pid).create_time() - start) < _SAME_START
    except psutil.NoSuchProcess:  # noqa: NDF401 外部コマンド: 無いプロセス（ゾンビを含む）はロックを持たない
        return False
    except psutil.Error:  # noqa: NDF401 外部コマンド: 確かめられないプロセスのロックは回収しない
        return True


def _own_lock_record(scope: HeldScope, check: str) -> Optional[dict[str, Any]]:
    """確認 `check` のロックの所有の記録。無い・安全に読めない・形が違うなら None。"""
    try:
        data = _held_bytes(LOCK_OWNER, scope, check)
        rec = None if data is None else json.loads(data)
    except (OSError, ValueError):  # noqa: NDF401 ファイル: NDF が書いたと確かめられない記録は使わない
        return None
    return rec if isinstance(rec, dict) and rec.keys() == {"host", "pid", "start", "dev", "ino"} else None


def _drop_owner(scope: HeldScope, check: str) -> None:
    """所有の記録を消す。ロックファイルがあるうちに呼ぶ。

    記録を書くのはロックを取った実行だけなので、ロックファイルがある間は、同じ確認のほかの実行が書いた記録を消すことは無い。
    消せなくても、記録はロックファイルの inode と合わなければ使われない。"""
    _drop_held(LOCK_OWNER, scope, check)


def _reclaim(lock: Path, scope: HeldScope, check: str) -> bool:
    """`lock` が自分の失効したロックなら消して真。所有の記録・ホスト・プロセス・inode のどれかが外れれば触らない（決定 1）。"""
    rec = _own_lock_record(scope, check)
    if rec is None:
        return False
    try:
        st = os.stat(lock, follow_symlinks=False)
        same = rec["host"] == socket.gethostname() and (rec["dev"], rec["ino"]) == (st.st_dev, st.st_ino)
        if not same or _owner_alive(rec["pid"], rec["start"]):
            return False
    except (OSError, ValueError, TypeError):  # noqa: NDF401 ファイル: 所有を確かめられないロックは回収しない
        return False
    _drop_owner(scope, check)
    lock.unlink(missing_ok=True)
    return True


@contextlib.contextmanager
def _one_taker(index: Path, scope: HeldScope) -> Iterator[None]:
    """インデックス `index` のロックを取る処理を、1 つずつにする。別の作業場所のインデックスのロックを取る処理は待たせない。

    失効したロックの確かめから、削除、新しいロックと記録の作成までを 1 つの実行に限る。分けて行うと、同じ失効したロックを確かめた別の
    実行が、先に取り直した有効なロックと記録を消しうる。待つ上限は `durable_locks.LOCK_WAIT` で、当たれば何も変えずに `Precondition`。"""
    key = hashlib.sha256(os.fsencode(os.path.realpath(index))).hexdigest()
    name = _held_name(LOCK_GUARD, scope, key)
    with contextlib.ExitStack() as stack:
        with _open_held_dir(name.parts[:-1], create=True) as wd:
            if wd is not None:
                handle = stack.enter_context(os.fdopen(worker_paths.open_lock(wd, name.name), "r+"))
        try:
            durable_locks.wait_lock(lambda: durable_locks.try_flock(handle, fcntl.LOCK_EX), Path(name), str)
        except durable_locks.StoreInUse:
            raise drive.Precondition(
                "ほかの確認が作業場所のインデックスのロックを取る処理を終えない。終わってから `ndf progress retry` を実行する"
            ) from None
        yield


def _take_index_lock(lock: Path, scope: HeldScope, check: str) -> int:
    """`lock` を排他で作り、確認 `check` の所有の記録を書いて、ロックの記述子を返す。取れなければ `Precondition`。

    `_one_taker` の中で呼ぶ。"""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    try:
        try:
            fd = os.open(lock, flags, 0o666)
        except FileExistsError:
            if not _reclaim(lock, scope, check):
                raise
            fd = os.open(lock, flags, 0o666)
    except FileExistsError:
        raise drive.Precondition(
            "作業場所のインデックスがロックされている（git の操作の途中か、所有を確かめられないロック）。"
            "git の操作を終えてから `ndf progress retry` を実行する"
        ) from None
    try:
        st, me = os.fstat(fd), psutil.Process()
        rec = {"host": socket.gethostname(), "pid": me.pid, "start": me.create_time(), "dev": st.st_dev, "ino": st.st_ino}
        _write_held(LOCK_OWNER, scope, check, _json_text(rec))
    except BaseException:
        os.close(fd)
        lock.unlink()
        raise
    return fd


@contextlib.contextmanager
def index_locked(index: Path, scratch: Path, scope: HeldScope, check: str) -> Iterator[Path]:
    """作業場所のインデックス `index` のロックを確認 `check` のものとして取り、インデックスの写しのパスを渡す。

    正常に抜けたら写しをインデックスへ置き換え（git がインデックスを書くときと同じ手順）、例外で抜けたらインデックスを変えない。
    ロックを持つ間は `git add` が断られる。写しは `scratch` に置き、git が racy な変更を見分ける時刻を引き継ぐ。
    所有の記録は、ロックを放す前に消す（`_drop_owner`）。"""
    lock = index.with_name(index.name + ".lock")
    with _one_taker(index, scope):
        fd, held = _take_index_lock(lock, scope, check), True
    try:
        with os.fdopen(fd, "wb") as out:
            copy = scratch.resolve() / "index"
            shutil.copy2(index, copy)
            yield copy
            out.write(copy.read_bytes())
        _drop_owner(scope, check)
        os.replace(lock, index)
        held = False
    finally:
        if held:
            _drop_owner(scope, check)
            lock.unlink(missing_ok=True)


def advance(places: Places, scratch: Path, commit: str, rec: CheckRecord, blobs: Mapping[str, str], repo: str) -> None:
    """リポジトリ `repo`（owner/name）の作業場所の HEAD を `rec.head` から `commit` へ進め、候補のインデックスの行だけを `blobs` にそろえる。

    作業ファイルは書き換えない。候補のインデックスが `rec.index` と違えば、何も変えずに `IndexMoved`。HEAD が動いていれば git が断る。"""
    with index_locked(places.index, scratch, HeldScope(repo, rec.gate, rec.pr), rec.check) as index:
        staged = _with_index(places.g, index)
        moved = _staged_lines(staged, rec.candidates) ^ set(rec.index)
        if moved:
            raise IndexMoved(sorted({line.partition("\t")[2] for line in moved}))
        if move_head(places.g, commit, rec.head).returncode != 0:
            raise drive.Precondition("HEAD が確認の後に動いたので、直しのコミットへ進めない。`ndf progress retry` を実行する")
        _set_entries(staged, rec.index, blobs)
