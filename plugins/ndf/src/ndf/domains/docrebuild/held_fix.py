"""欠けで止まる確認の記録と詳細のファイルを、NDF の状態の保存先に置く（#5392 の決定 1 の手順 1・決定 2・決定 4）。

利用者もファイルを置ける確認の `--state-dir` には置かない。NDF だけが書く場所に置くので、その中のファイルは NDF が作ったものとして
書き直し、消してよい（承認資料のコピー（`reading-materials`）と同じ）。名前の形は表 ndf-files（`reading-hold`・`reading-outside`・
`reading-bundle`）だけが持つ。例外の文には絶対パスを載せない（停止の理由は工程の記録に残り、共有される）。
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Iterator, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.contracts import facts
from ndf.domains.docrebuild import drive
from ndf.domains.records import mvv

RECORD, OUTSIDE = "reading-hold", "reading-outside"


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


def _filled(pattern: str, repo: str, check: str) -> str:
    return pattern.replace("<repo>", repo.replace("/", "__")).replace("<id>", check)


def _held_path(file_id: str, repo: str, check: str) -> Path:
    """リポジトリ `repo`（owner/name）の確認 `check` の、種類 `file_id` のファイル。"""
    return Path(_filled(str(mvv.record_path(file_id)), repo, check))


@contextlib.contextmanager
def _pathless() -> Iterator[None]:
    """読み書きの失敗を、絶対パスを載せない `OSError` に変える（停止の理由は共有される）。"""
    try:
        yield
    except OSError as exc:
        raise OSError(f"確認の記録か詳細のファイルを読み書きできない: {exc.strerror or type(exc).__name__}") from None


def _write_held(file_id: str, repo: str, check: str, value: Mapping[str, Any]) -> None:
    with _pathless():
        mvv.write_private(_held_path(file_id, repo, check), json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def _held_bytes(file_id: str, repo: str, check: str) -> Optional[bytes]:
    with _pathless():
        try:
            return _held_path(file_id, repo, check).read_bytes()
        except FileNotFoundError:  # noqa: NDF401 ファイル: 無いことを None で呼ぶ側へ返す
            return None


def _held_checks(file_id: str, repo: str) -> list[str]:
    """種類 `file_id` のファイルがある確認の id（書いた順）。id の形でない名前は数えない（返した id は共有される）。"""
    any_check = _held_path(file_id, repo, "*")
    with _pathless():
        found = [(p.stat().st_mtime_ns, p.parent.name) for p in any_check.parent.parent.glob(f"*/{any_check.name}")]
    return [check for _, check in sorted(found) if drive.CHECK_ID.fullmatch(check)]


def write_check_record(repo: str, rec: CheckRecord) -> None:
    """確認の記録を所有者だけが読める形で書く（書き直しは置き換え）。"""
    _write_held(RECORD, repo, rec.check, {**asdict(rec), "hold": None if rec.hold is None else rec.hold._asdict()})


def read_check_record(repo: str, check: str) -> Optional[CheckRecord]:
    """確認の id の記録。無いか、形が違えば None（形の違う記録の id は `broken_records` が返す）。"""
    data = _held_bytes(RECORD, repo, check)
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


def records_for(repo: str, pr: int, gate: str) -> list[CheckRecord]:
    """リポジトリ `repo` の記録のうち、PR の番号とゲートが同じものを書いた順に返す。形の違う記録は除く。"""
    found = (read_check_record(repo, check) for check in _held_checks(RECORD, repo))
    return [r for r in found if r is not None and (r.pr, r.gate) == (pr, gate)]


def broken_records(repo: str) -> list[str]:
    """形が違って使わない記録の確認の id。"""
    return [check for check in _held_checks(RECORD, repo) if read_check_record(repo, check) is None]


def outside_name(repo: str, check: str) -> str:
    """確認 `check` の詳細のファイルの、NDF の状態の保存先からの相対名。"""
    return _filled(facts.value("ndf-files", OUTSIDE, "path"), repo, check)


def write_outside(repo: str, found: Outside) -> str:
    """範囲の外のパスを、所有者だけが読める詳細のファイルに書き、NDF の状態の保存先からの相対名を返す。"""
    _write_held(OUTSIDE, repo, found.check, found._asdict())
    return outside_name(repo, found.check)


def _read_outside(repo: str, check: str) -> Optional[Outside]:
    """詳細のファイルの中身。無いか、形が違うか、別の確認のものなら None。"""
    try:
        raw = json.loads(_held_bytes(OUTSIDE, repo, check) or b"")
        if raw["check"] != check:
            return None
        return Outside(check, _exact(raw["gate"], str), _exact(raw["pr"], int), _exact(raw["worktree"], str), _exact_texts(raw["paths"]))
    except (ValueError, KeyError, TypeError):  # noqa: NDF401 ファイル: 形の違う詳細のファイルは指さない
        return None


def outside_ref(repo: str, pr: int, gate: str, worktree: str) -> Optional[Outside]:
    """同じ PR・ゲート・作業場所の確認が書いた詳細のファイルのうち、最後に書いたものの中身。無ければ None。

    確認の id は詳細のファイル自身から読む（確認の記録を書けずに止まった回でも、書いた確認を指す）。"""
    found = (_read_outside(repo, check) for check in reversed(_held_checks(OUTSIDE, repo)))
    return next((f for f in found if f is not None and (f.pr, f.gate, f.worktree) == (pr, gate, worktree)), None)
