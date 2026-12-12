"""欠けで止まる確認の記録と詳細のファイルを、作業場所の外（確認の `--state-dir`）に置く（#5392 の決定 1 の手順 1・決定 2・決定 4）。

ファイルの名前の形は表 ndf-files（`reading-hold`・`reading-outside`・`reading-bundle`）だけが持つ。`gate.py` の型は import せず、保存先と
値だけを受ける。例外の文には保存先の絶対パスを載せない（停止の理由は工程の記録に残り、共有される）。
"""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Iterator, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple, Optional

from ndf.contracts import facts, worker_paths
from ndf.domains.docrebuild import drive

RECORD, OUTSIDE, BUNDLE = "reading-hold", "reading-outside", "reading-bundle"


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


def _held_name(file_id: str, check: str) -> str:
    return PurePosixPath(facts.value("ndf-files", file_id, "path")).name.replace("<id>", check)


@contextlib.contextmanager
def _pathless() -> Iterator[None]:
    """保存先の操作の失敗を、絶対パスを載せない `OSError` に変える（停止の理由は共有される）。"""
    try:
        yield
    except worker_paths.RetiredKept as exc:  # 移したファイルを取り出せるよう、回収先を保存先からの相対名で載せる
        raise OSError(f"確認の保存先のファイルを元の名前へ戻せなかったので、消さずに残した（{_kept_places(exc)}）") from None
    except worker_paths.EntryError as exc:  # 例外の文は絶対パスを持つことがあるので、種類だけを載せる
        kind = exc.kind if isinstance(exc, worker_paths.EntryUnsafe) else type(exc).__name__
        raise OSError(f"確認の保存先のファイルを安全に読み書きできない（{kind}）") from None
    except OSError as exc:
        raise OSError(f"確認の保存先のファイルを読み書きできない: {exc.strerror or type(exc).__name__}") from None


def _kept_places(exc: worker_paths.RetiredKept) -> str:
    """戻せなかったファイルの元の名前と、保存先からの相対の回収先。"""
    return "・".join(
        f"{name} は確認の保存先の {path.parent.name}/{path.name} にある" if path is not None else f"{name} は回収先を確かめられない"
        for name, path in exc.left
    )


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


def write_check_record(state_dir: Path, rec: CheckRecord) -> None:
    """確認の記録を所有者だけが読める形で書く（書き直しは置き換え）。"""
    hold = None if rec.hold is None else rec.hold._asdict()
    with _opened(state_dir) as wd:
        worker_paths.write_file(wd, _held_name(RECORD, rec.check), _json_text({**asdict(rec), "hold": hold}), owner_only=True)


def _json_text(value: Mapping[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def file_names(check: str) -> tuple[str, ...]:
    """確認 `check` が保存先に置くファイルの名前。"""
    return tuple(_held_name(file_id, check) for file_id in (RECORD, OUTSIDE, BUNDLE))


def read_check_record(state_dir: Path, check: str) -> Optional[CheckRecord]:
    """確認の id の記録。無いか、形が違えば None（形の違う記録の id は `broken_records` が返す）。"""
    with _opened_if_any(state_dir) as wd:
        return None if wd is None else _read_record(wd, check)


def _read_record(wd: worker_paths.WorkDir, check: str) -> Optional[CheckRecord]:
    try:
        data = worker_paths.read_bytes(wd, _held_name(RECORD, check))
    except worker_paths.EntryError:  # noqa: NDF401 ファイル: 読めない記録は無いものとして扱う
        return None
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


def _names(wd: worker_paths.WorkDir) -> list[str]:
    """保存先の中の名前。`wd.fd` は列挙に使えない記述子（`O_PATH`）のことがあるので、同じディレクトリを読み取り用に開き直す。"""
    fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=wd.fd)
    try:
        return os.listdir(fd)
    finally:
        os.close(fd)


def _checks(wd: worker_paths.WorkDir, file_id: str) -> list[str]:
    """保存先にある種類 `file_id` のファイルの、確認の id（書いた順）。id の形でない名前は、ほかの人のファイルかもしれないので数えない（id は共有される）。

    名前を列挙した後に消えたファイルは数えない。"""
    head, tail = _held_name(file_id, "*").split("*")
    found: list[tuple[int, str]] = []
    for name in _names(wd):
        check = name.removeprefix(head).removesuffix(tail)
        if name != _held_name(file_id, check) or not drive.CHECK_ID.fullmatch(check):
            continue
        with contextlib.suppress(FileNotFoundError):  # noqa: NDF402 ファイル: 列挙した後に別の処理が消した
            found.append((os.stat(name, dir_fd=wd.fd, follow_symlinks=False).st_mtime_ns, check))
    return [check for _, check in sorted(found)]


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
    return _held_name(OUTSIDE, check)


def write_outside(state_dir: Path, found: Outside) -> str:
    """範囲の外のパスを、所有者だけが読める詳細のファイルに書き、保存先からの相対名を返す。同じ名前のファイルがあれば、置き換えずに `OSError`。"""
    name = outside_name(found.check)
    with _opened(state_dir) as wd:
        created = worker_paths.create_file(wd, name, _json_text(found._asdict()).encode("utf-8"), owner_only=True)
    if not created:
        raise OSError(f"確認の保存先に同じ名前のファイル {name} があるので、置き換えない")
    return name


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
    try:
        data = worker_paths.read_bytes(wd, outside_name(check))
    except worker_paths.EntryError:  # noqa: NDF401 ファイル: 読めない詳細のファイルは指さない
        return None
    return None if data is None else _outside_of(data, check)


def outside_ref(state_dir: Path, pr: int, gate: str) -> Optional[Outside]:
    """同じ PR・ゲートの確認が書いた詳細のファイルのうち、最後に書いたものの中身。無ければ None。

    確認の id は詳細のファイル自身から読む（確認の記録を書けずに止まった回でも、書いた確認を指す）。"""
    with _opened_if_any(state_dir) as wd:
        if wd is None:
            return None
        found = (_read_outside(wd, check) for check in reversed(_checks(wd, OUTSIDE)))
        return next((f for f in found if f is not None and (f.pr, f.gate) == (pr, gate)), None)


def drop_files(state_dir: Path, check: str, *, record: bool, outside: bool) -> None:
    """確認 `check` の記録と詳細のファイルのうち、指定した種類を消す。無ければ何もしない。

    確認の id は共有されるので、名前だけでは NDF が書いたファイルだと分からない。中身が確認 `check` の形でないファイルは残す。"""
    with _opened_if_any(state_dir) as wd:
        if wd is None:
            return
        if record:
            worker_paths.remove_if(wd, _held_name(RECORD, check), lambda data: _parse_record_bytes(data, check) is not None)
        if outside:
            worker_paths.remove_if(wd, outside_name(check), lambda data: _outside_of(data, check) is not None)
