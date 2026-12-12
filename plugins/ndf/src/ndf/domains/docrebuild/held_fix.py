"""欠けで止まる確認の記録と詳細のファイルを、作業場所の外（確認の `--state-dir`）に置く（#5392 の決定 1 の手順 1・決定 2・決定 4）。

確認ごとに、保存先の下へ専用のディレクトリを 1 つ作り、その確認のファイルを全部そこに置く。保存先には利用者もファイルを置けるので、
NDF が作ったものかは、パスの位置でなく、ディレクトリの中の管理ファイル（`reading-owner`。確認の id と、作ったディレクトリの inode）で
見分ける。書くのは無い名前へだけで、あるファイルを置き換えない。

名前の形は表 ndf-files（`reading-owner`・`reading-hold`・`reading-outside`・`reading-bundle`）だけが持つ。`gate.py` の型は import せず、保存先と
値だけを受ける。例外の文には保存先の絶対パスを載せない（停止の理由は工程の記録に残り、共有される）。
"""

from __future__ import annotations

import contextlib
import json
import os
import re
from collections.abc import Iterator, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple, Optional

from ndf.contracts import facts, worker_paths
from ndf.domains.docrebuild import drive

OWNER, RECORD, OUTSIDE, BUNDLE = "reading-owner", "reading-hold", "reading-outside", "reading-bundle"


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
    """詳細のファイルの中身。書いた確認の id・ゲート・PR の番号と、範囲の外の変更のパス。"""

    check: str
    gate: str
    pr: int
    paths: tuple[str, ...]


class HeldNameTaken(OSError):
    """同じ名前の、この確認が作ったのでないファイルかディレクトリがある。文は保存先からの相対名だけを持つ。"""

    def __init__(self, name: str) -> None:
        super().__init__(f"確認の保存先に同じ名前の {name} があるので、置き換えない")


def _table_path(file_id: str) -> PurePosixPath:
    return PurePosixPath(facts.value("ndf-files", file_id, "path"))


def _check_dir_name(check: str) -> str:
    """確認 `check` の専用のディレクトリの、保存先からの相対名。"""
    return _table_path(OWNER).parent.name.replace("<id>", check)


def _check_file_name(file_id: str, number: object = 1) -> str:
    """専用のディレクトリの中の名前。確認の記録だけが番号 `number` を持つ。"""
    return _table_path(file_id).name.replace("<n>", str(number))


@contextlib.contextmanager
def _pathless() -> Iterator[None]:
    """保存先の操作の失敗を、絶対パスを載せない `OSError` に変える（停止の理由は共有される）。"""
    try:
        yield
    except HeldNameTaken:
        raise
    except worker_paths.EntryError as exc:  # 例外の文は絶対パスを持つことがあるので、種類だけを載せる
        kind = exc.kind if isinstance(exc, worker_paths.EntryUnsafe) else type(exc).__name__
        raise OSError(f"確認の保存先のファイルを安全に読み書きできない（{kind}）") from None
    except OSError as exc:
        raise OSError(f"確認の保存先のファイルを読み書きできない: {exc.strerror or type(exc).__name__}") from None


@contextlib.contextmanager
def _opened(state_dir: Path) -> Iterator[worker_paths.WorkDir]:
    """書くために保存先を開く。無ければ作る。"""
    with _pathless(), worker_paths.open_or_create(state_dir) as wd:
        yield wd


@contextlib.contextmanager
def _opened_if_any(state_dir: Path) -> Iterator[Optional[worker_paths.WorkDir]]:
    """保存先を開く。無ければ作らずに None。"""
    with _pathless():
        if not state_dir.is_dir():
            yield None
            return
        with worker_paths.open_or_create(state_dir) as wd:
            yield wd


@contextlib.contextmanager
def _open_check_dir(state_dir: Path, check: str) -> Iterator[worker_paths.WorkDir]:
    """確認 `check` の専用のディレクトリを書くために開く。無ければ作り、あって NDF が作ったものでなければ `HeldNameTaken`。"""
    name = _check_dir_name(check)
    with _opened(state_dir) as wd:
        try:
            os.mkdir(name, 0o700, dir_fd=wd.fd)
            made = True
        except FileExistsError:
            made = False
        with worker_paths.open_subdir(wd, name) as own:
            if made and not _listed_names(own):
                _create_check_file(own, _check_file_name(OWNER), {"check": check, "ino": os.fstat(own.fd).st_ino})
            elif not _owns_check_dir(own, check):
                raise HeldNameTaken(name)
            yield own


def _owns_check_dir(own: worker_paths.WorkDir, check: str) -> bool:
    """開いたディレクトリが、NDF が確認 `check` のために作ったものか。

    利用者がコピーしたディレクトリは inode が違う。デバイス番号（`st_dev`）は比べない（コンテナやマシンの再起動で変わることがある）。"""
    data = worker_paths.read_bytes(own, _check_file_name(OWNER))
    if data is None:
        return False
    try:
        return bool(json.loads(data) == {"check": check, "ino": os.fstat(own.fd).st_ino})
    except ValueError:  # noqa: NDF401 ファイル: 形の違う管理ファイルは NDF が書いたものでない
        return False


def _create_check_file(own: worker_paths.WorkDir, name: str, value: Mapping[str, Any]) -> None:
    """専用のディレクトリに、所有者だけが読めるファイルを作る。同じ名前があれば、置き換えずに `HeldNameTaken`。"""
    if not worker_paths.create_file(own, name, _json_text(value).encode("utf-8"), owner_only=True):
        raise HeldNameTaken(f"{own.path.name}/{name}")


def write_check_record(state_dir: Path, rec: CheckRecord) -> None:
    """確認の記録を、次の番号の新しいファイルに書く。書き直すときも前の番号を残し、読む側が最後の番号を使う。"""
    with _open_check_dir(state_dir, rec.check) as own:
        last = max(_record_numbers(own), default=0)
        hold = None if rec.hold is None else rec.hold._asdict()
        _create_check_file(own, _check_file_name(RECORD, last + 1), {**asdict(rec), "hold": hold})


def _json_text(value: Mapping[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def file_names(check: str) -> tuple[str, ...]:
    """確認 `check` が保存先に置くファイルの、保存先からの相対名。"""
    return tuple(f"{_check_dir_name(check)}/{_check_file_name(file_id)}" for file_id in (OWNER, RECORD, OUTSIDE, BUNDLE))


def read_check_record(state_dir: Path, check: str) -> Optional[CheckRecord]:
    """確認の id の記録。無いか、形が違えば None（形の違う記録の id は `broken_records` が返す）。"""
    with _opened_if_any(state_dir) as wd:
        return None if wd is None else _read_record(wd, check)


def _read_record(wd: worker_paths.WorkDir, check: str) -> Optional[CheckRecord]:
    data = _read_check_file(wd, check, RECORD)
    return None if data is None else _parse_record_bytes(data, check)


def _read_check_file(wd: worker_paths.WorkDir, check: str, file_id: str) -> Optional[bytes]:
    """確認 `check` の種類 `file_id` のファイルの中身。記録は最後の番号のもの。無いか、安全に読めなければ None。"""
    try:
        with worker_paths.open_existing_subdir(wd, _check_dir_name(check)) as own:
            name = _current_check_file(own, file_id)
            return None if name is None else worker_paths.read_bytes(own, name)
    except (FileNotFoundError, worker_paths.EntryError):  # noqa: NDF401 ファイル: 読めないファイルは無いものとして扱う
        return None


def _current_check_file(own: worker_paths.WorkDir, file_id: str) -> Optional[str]:
    """専用のディレクトリの中で読むファイルの名前。記録が 1 つも無ければ None。"""
    if file_id != RECORD:
        return _check_file_name(file_id)
    last = max(_record_numbers(own), default=0)
    return _check_file_name(RECORD, last) if last else None


def _record_numbers(own: worker_paths.WorkDir) -> list[int]:
    head, tail = _check_file_name(RECORD, "*").split("*")
    form = re.compile(f"{re.escape(head)}([1-9][0-9]*){re.escape(tail)}")
    return [int(m[1]) for m in map(form.fullmatch, _listed_names(own)) if m is not None]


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


def _listed_names(wd: worker_paths.WorkDir) -> list[str]:
    """保存先の中の名前。`wd.fd` は列挙に使えない記述子（`O_PATH`）のことがあるので、同じディレクトリを読み取り用に開き直す。"""
    fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=wd.fd)
    try:
        return os.listdir(fd)
    finally:
        os.close(fd)


def _checks(wd: worker_paths.WorkDir, file_id: str) -> list[str]:
    """保存先にある種類 `file_id` のファイルの、確認の id（書いた順）。id の形でない名前は、ほかの人のものかもしれないので数えない（id は共有される）。

    名前を列挙した後に消えたものと、安全に開けないものは数えない。"""
    head, tail = _check_dir_name("*").split("*")
    found: list[tuple[int, str]] = []
    for name in _listed_names(wd):
        check = name.removeprefix(head).removesuffix(tail)
        if name != _check_dir_name(check) or not drive.CHECK_ID.fullmatch(check):
            continue
        written = _check_file_mtime(wd, name, file_id)
        if written is not None:
            found.append((written, check))
    return [check for _, check in sorted(found)]


def _check_file_mtime(wd: worker_paths.WorkDir, name: str, file_id: str) -> Optional[int]:
    """専用のディレクトリ `name` の、種類 `file_id` のファイルの更新時刻。無いか、安全に開けなければ None。"""
    try:
        with worker_paths.open_existing_subdir(wd, name) as own:
            current = _current_check_file(own, file_id)
            return None if current is None else os.stat(current, dir_fd=own.fd, follow_symlinks=False).st_mtime_ns
    except (FileNotFoundError, worker_paths.EntryError):  # noqa: NDF401 ファイル: 列挙した後に消えたものは数えない
        return None


def _all_check_records(state_dir: Path) -> list[tuple[str, Optional[CheckRecord]]]:
    with _opened_if_any(state_dir) as wd:
        return [] if wd is None else [(check, _read_record(wd, check)) for check in _checks(wd, RECORD)]


def records_for(state_dir: Path, pr: int, gate: str) -> list[CheckRecord]:
    """保存先の記録のうち、PR の番号とゲートが同じものを書いた順に返す。形の違う記録は除く。"""
    return [r for _, r in _all_check_records(state_dir) if r is not None and (r.pr, r.gate) == (pr, gate)]


def broken_records(state_dir: Path) -> list[str]:
    """形が違って使わない記録の確認の id。"""
    return [check for check, r in _all_check_records(state_dir) if r is None]


def outside_name(check: str) -> str:
    """確認 `check` の詳細のファイルの、保存先からの相対名。"""
    return f"{_check_dir_name(check)}/{_check_file_name(OUTSIDE)}"


def write_outside(state_dir: Path, found: Outside) -> str:
    """範囲の外のパスを、所有者だけが読める詳細のファイルに書き、保存先からの相対名を返す。同じ名前のファイルがあれば `HeldNameTaken`。"""
    with _open_check_dir(state_dir, found.check) as own:
        _create_check_file(own, _check_file_name(OUTSIDE), found._asdict())
    return outside_name(found.check)


def _outside_of(data: bytes, check: str) -> Optional[Outside]:
    """詳細のファイルの中身。形が違うか、別の確認のものなら None。"""
    try:
        raw = json.loads(data)
        if raw["check"] != check:
            return None
        return Outside(check, _exact(raw["gate"], str), _exact(raw["pr"], int), _exact_texts(raw["paths"]))
    except (ValueError, KeyError, TypeError):  # noqa: NDF401 ファイル: 形の違う詳細のファイルは指さない
        return None


def _read_outside(wd: worker_paths.WorkDir, check: str) -> Optional[Outside]:
    data = _read_check_file(wd, check, OUTSIDE)
    return None if data is None else _outside_of(data, check)


def outside_ref(state_dir: Path, pr: int, gate: str) -> Optional[Outside]:
    """同じ PR・ゲートの確認が書いた詳細のファイルのうち、最後に書いたものの中身。無ければ None。

    確認の id は詳細のファイル自身から読む（確認の記録を書けずに止まった回でも、書いた確認を指す）。"""
    with _opened_if_any(state_dir) as wd:
        if wd is None:
            return None
        found = (_read_outside(wd, check) for check in reversed(_checks(wd, OUTSIDE)))
        return next((f for f in found if f is not None and (f.pr, f.gate) == (pr, gate)), None)
