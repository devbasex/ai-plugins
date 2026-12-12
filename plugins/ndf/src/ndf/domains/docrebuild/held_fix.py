"""欠けで止まる確認の記録と詳細のファイルを、作業場所の外（確認の `--state-dir`）に置く（#5392 の決定 1 の手順 1・決定 2・決定 4）。

ファイルの名前の形は表 ndf-files（`reading-hold`・`reading-outside`・`reading-bundle`）だけが持つ。`gate.py` の型は import せず、保存先と
値だけを受ける。例外の文には保存先の絶対パスを載せない（停止の理由は工程の記録に残り、共有される）。
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple, Optional

from ndf.contracts import facts, worker_paths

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


def _held_name(file_id: str, check: str = "") -> str:
    return PurePosixPath(facts.value("ndf-files", file_id, "path")).name.replace("<id>", check)


@contextlib.contextmanager
def _opened(state_dir: Path) -> Iterator[worker_paths.WorkDir]:
    """保存先を開く。開けない・中の名前を読み書きできなければ、絶対パスを載せない `OSError`。"""
    try:
        with worker_paths.open_or_create(state_dir) as wd:
            yield wd
    except worker_paths.EntryError as exc:
        raise OSError(f"確認の保存先のファイルを読み書きできない: {exc}") from None
    except OSError as exc:
        raise OSError(f"確認の保存先のファイルを読み書きできない: {exc.strerror or type(exc).__name__}") from None


def write_check_record(state_dir: Path, rec: CheckRecord) -> None:
    """確認の記録を所有者だけが読める形で書く（書き直しは置き換え）。"""
    hold = None if rec.hold is None else rec.hold._asdict()
    _save_json(state_dir, _held_name(RECORD, rec.check), {**asdict(rec), "hold": hold})


def _save_json(state_dir: Path, name: str, value: Mapping[str, Any]) -> None:
    with _opened(state_dir) as wd:
        worker_paths.write_file(wd, name, json.dumps(value, ensure_ascii=False, indent=2) + "\n", owner_only=True)


def read_check_record(state_dir: Path, check: str) -> Optional[CheckRecord]:
    """確認の id の記録。無いか、形が違えば None（形の違う記録の id は `broken_records` が返す）。"""
    if not state_dir.is_dir():
        return None
    with _opened(state_dir) as wd:
        try:
            text = worker_paths.read_file(wd, _held_name(RECORD, check))
            return None if text is None else _parse_check(json.loads(text), check)
        except (worker_paths.EntryError, ValueError, KeyError, TypeError):  # noqa: NDF401 ファイル: 形の違う記録は無いものとして扱う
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


def _checks(state_dir: Path) -> list[str]:
    """保存先にある確認の記録の id（書いた順）。"""
    head, tail = _held_name(RECORD, "*").split("*")
    found = sorted(state_dir.glob(_held_name(RECORD, "*")), key=lambda p: (p.lstat().st_mtime_ns, p.name))
    return [p.name.removeprefix(head).removesuffix(tail) for p in found]


def records_for(state_dir: Path, pr: int, gate: str) -> list[CheckRecord]:
    """保存先の記録のうち、PR の番号とゲートが同じものを書いた順に返す。形の違う記録は除く。"""
    found = (read_check_record(state_dir, check) for check in _checks(state_dir))
    return [r for r in found if r is not None and (r.pr, r.gate) == (pr, gate)]


def broken_records(state_dir: Path) -> list[str]:
    """形が違って使わない記録の確認の id。"""
    return [check for check in _checks(state_dir) if read_check_record(state_dir, check) is None]


def write_outside(state_dir: Path, paths: Sequence[str]) -> str:
    """範囲の外のパスを詳細のファイルに書き、保存先からの相対名を返す。前の確認のファイルは置き換える。"""
    name = _held_name(OUTSIDE)
    _save_json(state_dir, name, {"paths": list(paths)})
    return name


def outside_ref(state_dir: Path, pr: int, gate: str) -> Optional[tuple[str, str, int]]:
    """同じ PR・ゲートの最新の記録が指す詳細のファイルの（確認の id、相対名、件数）。記録か詳細のファイルが無ければ None。"""
    records = records_for(state_dir, pr, gate)
    if not records:
        return None
    name = _held_name(OUTSIDE)
    with _opened(state_dir) as wd:
        try:
            text = worker_paths.read_file(wd, name)
            return None if text is None else (records[-1].check, name, len(_exact_texts(json.loads(text)["paths"])))
        except (worker_paths.EntryError, ValueError, KeyError, TypeError):  # noqa: NDF401 ファイル: 読めない詳細のファイルは指さない
            return None


def drop_files(state_dir: Path, check: str, *, record: bool, outside: bool, bundle: bool) -> None:
    """指定した種類のファイルを消す。無ければ何もしない。"""
    if not state_dir.is_dir():
        return
    wanted = ((record, _held_name(RECORD, check)), (outside, _held_name(OUTSIDE)), (bundle, _held_name(BUNDLE, check)))
    with _opened(state_dir) as wd:
        for chosen, name in wanted:
            if chosen:
                worker_paths.remove_file(wd, name)
