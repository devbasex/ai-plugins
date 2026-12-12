"""欠けで止まる確認の記録と詳細のファイルを、作業場所の外（確認の `--state-dir`）に置く（#5392 の決定 1 の手順 1・決定 2・決定 4）。

ファイルの名前の形は表 ndf-files（`reading-hold`・`reading-outside`・`reading-bundle`）だけが持つ。`gate.py` の型は import せず、保存先と
値だけを受ける。例外の文には保存先の絶対パスを載せない（停止の理由は工程の記録に残り、共有される）。
"""

from __future__ import annotations

import contextlib
import json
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


def _held_name(file_id: str, check: str = "") -> str:
    return PurePosixPath(facts.value("ndf-files", file_id, "path")).name.replace("<id>", check)


@contextlib.contextmanager
def _opened(state_dir: Path) -> Iterator[worker_paths.WorkDir]:
    """保存先を開く。開けない・中の名前を読み書きできなければ、絶対パスを載せない `OSError`。"""
    try:
        with worker_paths.open_or_create(state_dir) as wd:
            yield wd
    except worker_paths.EntryError as exc:  # 例外の文は絶対パスを持つことがあるので、種類だけを載せる
        kind = exc.kind if isinstance(exc, worker_paths.EntryUnsafe) else type(exc).__name__
        raise OSError(f"確認の保存先のファイルを安全に読み書きできない（{kind}）") from None
    except OSError as exc:
        raise OSError(f"確認の保存先のファイルを読み書きできない: {exc.strerror or type(exc).__name__}") from None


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
    """保存先にある確認の記録の id（書いた順）。id の形でない名前は、ほかの人のファイルかもしれないので数えない（id は共有される）。"""
    head, tail = _held_name(RECORD, "*").split("*")
    found = sorted(state_dir.glob(_held_name(RECORD, "*")), key=lambda p: (p.lstat().st_mtime_ns, p.name))
    checks = (p.name.removeprefix(head).removesuffix(tail) for p in found)
    return [check for check in checks if drive.CHECK_ID.fullmatch(check)]


def records_for(state_dir: Path, pr: int, gate: str) -> list[CheckRecord]:
    """保存先の記録のうち、PR の番号とゲートが同じものを書いた順に返す。形の違う記録は除く。"""
    found = (read_check_record(state_dir, check) for check in _checks(state_dir))
    return [r for r in found if r is not None and (r.pr, r.gate) == (pr, gate)]


def broken_records(state_dir: Path) -> list[str]:
    """形が違って使わない記録の確認の id。"""
    return [check for check in _checks(state_dir) if read_check_record(state_dir, check) is None]


def outside_name() -> str:
    """詳細のファイルの、保存先からの相対名。"""
    return _held_name(OUTSIDE)


def write_outside(state_dir: Path, found: Outside) -> str:
    """範囲の外のパスを、書いた確認の出所と一緒に詳細のファイルへ書き、保存先からの相対名を返す。

    前の確認が書いたファイルは置き換える。出所を読めないファイルは利用者のものかもしれないので、置き換えずに `OSError` を上げる。"""
    name = outside_name()
    with _opened(state_dir) as wd:
        text = worker_paths.read_file(wd, name)
        replaceable = text is None or _outside_of(text) is not None
        if replaceable:
            worker_paths.write_file(wd, name, _json_text(found._asdict()), owner_only=True)
    if not replaceable:
        raise OSError(f"確認の保存先にある {name} は確認が書いたファイルでないので、置き換えない。別の保存先を指定して実行し直す")
    return name


def _outside_of(text: str) -> Optional[Outside]:
    """詳細のファイルの中身。確認が書いた形でなければ None。"""
    try:
        raw = json.loads(text)
        if set(raw) != set(Outside._fields) or not drive.CHECK_ID.fullmatch(raw["check"]):
            return None
        return Outside(raw["check"], _exact(raw["gate"], str), _exact(raw["pr"], int), _exact_texts(raw["paths"]))
    except (ValueError, TypeError):  # noqa: NDF401 ファイル: 形の違うファイルは、確認が書いたものとして扱わない
        return None


def _read_outside(wd: worker_paths.WorkDir) -> Optional[Outside]:
    try:
        text = worker_paths.read_file(wd, outside_name())
    except worker_paths.EntryError:  # noqa: NDF401 ファイル: 読めない詳細のファイルは指さず、消さない
        return None
    return None if text is None else _outside_of(text)


def outside_ref(state_dir: Path, pr: int, gate: str) -> Optional[Outside]:
    """同じ PR・ゲートの確認が書いた詳細のファイルの中身。無いか、別の PR・ゲートのものなら None。

    確認の id は詳細のファイル自身から読む（確認の記録を書けずに止まった回でも、書いた確認を指す）。"""
    if not state_dir.is_dir():
        return None
    with _opened(state_dir) as wd:
        found = _read_outside(wd)
    return found if found is not None and (found.pr, found.gate) == (pr, gate) else None


def drop_files(state_dir: Path, check: str, *, record: bool, outside: bool, bundle: bool) -> None:
    """指定した種類のファイルのうち、確認 `check` が書いたものを消す。無ければ何もしない。"""
    if not state_dir.is_dir():
        return
    with _opened(state_dir) as wd:
        held = _read_outside(wd) if outside else None
        own = held is not None and held.check == check
        for chosen, name in ((record, _held_name(RECORD, check)), (own, outside_name()), (bundle, _held_name(BUNDLE, check))):
            if chosen:
                worker_paths.remove_file(wd, name)
