"""欠けで止まる確認の記録と詳細のファイルを、NDF の状態の保存先に置く（#5392 の決定 1 の手順 1・決定 2・決定 4）。

利用者もファイルを置ける確認の `--state-dir` には置かない。NDF だけが書く場所に置くので、その中のファイルは NDF が作ったものとして
書き直し、消してよい（承認資料のコピー（`reading-materials`）と同じ）。PR とゲートごとのディレクトリに分け、今の確認に関係するものだけを開く。
読み書きは、ほかの利用者が差し替えられないと確かめて開いたディレクトリに対して行う。名前の形は表 ndf-files（`reading-hold`・`reading-outside`・
`reading-bundle`）だけが持つ。例外の文には絶対パスを載せない（停止の理由は工程の記録に残り、共有される）。
"""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple, Optional

from ndf.contracts import facts, worker_paths
from ndf.domains.docrebuild import drive
from ndf.progress.gate import records

RECORD, OUTSIDE = "reading-hold", "reading-outside"


class HeldScope(NamedTuple):
    """ファイルを置くディレクトリを決める組。リポジトリ（owner/name）・ゲート・PR の番号。"""

    repo: str
    gate: str
    pr: int


class Hold(NamedTuple):
    """公開前の検査で保留にした検査の種類と、当たった文書の相対パス。"""

    kind: str
    paths: tuple[str, ...]


@dataclass(frozen=True)
class CheckRecord:
    """確認の記録。`worktree` は確認を起動した作業場所の絶対パス、`index` は候補のパスのインデックスの行（`git ls-files -s`）。

    `withdrawn` は、この記録から再レビュー待ちの行を補わないマーカー（決定 3 の手順 3b）。"""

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
    """開いたディレクトリ `wd` が worktree の中なら `_InsideWorktree`。`wd.path` は開いた場所そのもので、リンクを含まない。"""
    if any((p / ".git").exists() for p in (wd.path, *wd.path.parents)):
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
        if create:
            _refuse_worktree(wd)
        worker_paths.check_unshared(wd)  # `wd.path` が今も開いたディレクトリを指すことも、ここで確かめる
        yield wd


def _write_held(file_id: str, scope: HeldScope, check: str, value: Mapping[str, Any]) -> None:
    """所有者だけが読めるファイルに書く（同じ名前があれば置き換える）。保存先が worktree の中なら、書かずに `OSError`。"""
    name = _held_name(file_id, scope, check)
    with _open_held_dir(name.parts[:-1], create=True) as wd:
        if wd is not None:
            worker_paths.write_file(wd, name.name, json.dumps(value, ensure_ascii=False, indent=2) + "\n", owner_only=True)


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
    _write_held(RECORD, HeldScope(repo, rec.gate, rec.pr), rec.check, value)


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
    _write_held(OUTSIDE, scope, found.check, found._asdict())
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
