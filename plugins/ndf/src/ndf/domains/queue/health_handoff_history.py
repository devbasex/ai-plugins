"""健全さの見張りの見るもの `handoff-history`（#7346）: 引継ぎの履歴の大きさ。超えたら、今も効くものだけを残して掃除する。

値は、生きている引継ぎ文書 1 本あたりの履歴の合計（KB）の最大。直すときは、履歴を項目に分け、項目に書いた番号の開閉を実物で
読んで AI に渡し、消す項目と短くする項目だけを回答させる。回答に無い項目は残す。人の決定を大きさのために機械的に切り捨てない。

引継ぎは Git に入っていないので、書き直す前に全文をバックアップ（`BACKUP`）へ写し、期限が過ぎたら次の測りで消す。読んだ後に履歴が
変わっていたら、変わった後の履歴に同じ回答を当て直すので、書き足された項目は残る。
"""

from __future__ import annotations

import hashlib
import os
import shutil
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters import git, github
from ndf.contracts import limits
from ndf.core import json_files, places
from ndf.core.converge.participants import READ_TOOLS
from ndf.domains.queue.health import Asked, Fixed, Reading
from ndf.domains.records import handoff, history_decide
from ndf.domains.records.handoff import Histories
from ndf.domains.records.history_decide import Block
from ndf.domains.run import record, trackers
from ndf.domains.run.ai import Failed, Launch, call_ai
from ndf.domains.run.spend import Spend
from ndf.domains.worktree.allocations import COMPACT_STAMP

PROMPT, ANSWER = "workflow/queue/health_handoff_history.md", "workflow/queue/health_handoff_history.schema.json"
POLICY = "queue.handoff-history"
BYTES_PER_KB = 1024
# 掃除の前の全文のバックアップのディレクトリと、文書ごとの最後の掃除の記録（どちらも `ndf run` の記録の保存先の中）
BACKUP, CLEANINGS = "handoff-backup", "handoff-history.json"
_STATES = {True: "閉じている", False: "開いている", None: "確かめられない"}

Edits = Mapping[tuple[str, int], Optional[str]]


class _Cleaned(NamedTuple):
    """文書 1 本を掃除した結果の文と、AI の使用量（呼ばなければ None）。"""

    said: str
    spent: Optional[Spend]


def measure_health(asked: Asked) -> Optional[Reading]:
    """引継ぎ文書ごとの履歴の大きさを測る。期限の過ぎたバックアップもここで消す（超えていない日にも消すため）。履歴が無ければ None。"""
    _drop_old_backups(asked.main)
    found = _histories(asked.main)
    if not found:
        return None
    cleanings = _cleanings(asked.main)
    sizes = {one.body.stem: _size(one) for one in found}
    notes = [note for name, size in sizes.items() for note in _size_notes(name, size, asked, cleanings.get(name))]
    return Reading(
        max(sizes.values()),
        tuple(f"{one.body.stem} の履歴 {len(one.files)} 本" for one in found),
        parts={f"{name} の履歴（KB）": size for name, size in sizes.items()},
        note="。".join(notes) if notes else None,
    )


def fix_health(asked: Asked) -> Fixed:
    """上限を超えた文書の履歴を 1 本ずつ掃除する。1 本に失敗しても、ほかは掃除する。"""
    said, spent = list[str](), None
    for one in _histories(asked.main):
        if asked.threshold is None or _size(one) <= asked.threshold:
            continue
        try:
            got = _clean_history(asked.main, one)
        except Exception as exc:  # noqa: BLE001 外部コマンド: 掃除できなければ履歴に触れず、理由を出して次の間隔でやり直す
            got = _Cleaned(f"掃除できない: {type(exc).__name__}: {exc}", exc.spent if isinstance(exc, Failed) else None)
        said.append(f"{one.body.stem} の履歴: {got.said}")
        if got.spent is not None:
            spent = got.spent if spent is None else spent + got.spent
    return Fixed("。".join(said), spent)


def _size_notes(name: str, size: float, asked: Asked, last: Optional[Mapping[str, Any]]) -> list[str]:
    """`--status` に出す、最後の掃除の時刻と前後の大きさ・上限を超えた量。"""
    out = []
    if last is not None:
        at = datetime.fromisoformat(last["at"]).astimezone().strftime("%Y-%m-%d %H:%M")
        out.append(f"{name} の履歴は {at} に掃除した（{last['before']:,.1f} KB → {last['after']:,.1f} KB）")
    if asked.threshold is not None and size > asked.threshold:
        out.append(f"{name} の履歴は上限を {size - asked.threshold:,.1f} KB 超えている")
    return out


def _histories(main: Path) -> list[Histories]:
    return handoff.live_histories(handoff.memo_folder(main))


def _size(one: Histories) -> float:
    return sum(path.stat().st_size for path in one.files) / BYTES_PER_KB


def _cleanings(main: Path) -> dict[str, Any]:
    kept = json_files.read_json(places.resolve("ndf-run", main) / CLEANINGS)
    return {} if kept is None else kept


def _history_digest(files: Mapping[Path, bytes]) -> str:
    return hashlib.sha256(b"\0".join(files.values())).hexdigest()


def _history_bytes(one: Histories) -> dict[Path, bytes]:
    """履歴のファイル → 今の中身。読むまでの間に消えたファイルは含めない。"""
    return {path: path.read_bytes() for path in one.files if path.is_file()}


def _history_blocks(files: Mapping[Path, bytes]) -> list[Block]:
    return history_decide.split_blocks(data.decode("utf-8") for data in files.values())


def _clean_history(main: Path, one: Histories) -> _Cleaned:
    """文書 1 本の履歴を掃除する。前の掃除から変わっていなければ、同じ回答になるので AI を呼ばない。"""
    name, files = one.body.stem, _history_bytes(one)
    cleanings = _cleanings(main)
    if name in cleanings and cleanings[name]["digest"] == _history_digest(files):
        return _Cleaned("前の掃除から変わっていないので、掃除し直さない", None)
    edits, spent = _ask_edits(main, _history_blocks(files))
    try:
        before, after = _replace(main, one, edits)
    except OSError as exc:
        raise Failed(f"履歴を書き直せない: {exc}", spent=spent) from exc
    sizes = {key: sum(map(len, found.values())) / BYTES_PER_KB for key, found in (("before", before), ("after", after))}
    cleanings[name] = {"at": record.now(), **sizes, "digest": _history_digest(after)}
    json_files.write_json(places.resolve("ndf-run", main) / CLEANINGS, cleanings)
    return _Cleaned("掃除した", spent)


def _ask_edits(main: Path, blocks: Sequence[Block]) -> tuple[Edits, Spend]:
    """消す項目と短くする項目を AI に聞く。1 回に渡す大きさを超える履歴は分けて聞く。"""
    closed = _closed_numbers(main, history_decide.mentioned_issues(blocks))
    edits, spent = dict[tuple[str, int], Optional[str]](), Spend()
    for part in _portions(blocks, int(limits.value(POLICY, "max_bytes"))):
        try:
            answer, used, _account = call_ai(
                _clean_prompt(part, closed), main, limits.seconds(POLICY), ANSWER, Launch(None, READ_TOOLS, (main,))
            )
        except Failed as exc:
            exc.spent = spent + exc.spent  # 分けて聞いた前の回の分も数える
            raise
        spent += used
        edits |= history_decide.edits_of(part, answer, closed)
    return edits, spent


def _closed_numbers(main: Path, numbers: Sequence[int]) -> dict[int, Optional[bool]]:
    """番号 → 実物が閉じているか。読めない番号は None（閉じたとみなさない）。"""
    issues = trackers.open_tracker(main, lambda: github.GitHub(git.Git(main).remote_repo(), github.client()))
    out: dict[int, Optional[bool]] = {}
    for number in numbers:
        try:
            out[number] = issues.is_closed(number)
        except Exception:  # noqa: BLE001 外部コマンド: 読めない番号は AI に「確かめられない」と渡し、閉じたことを理由に消させない
            out[number] = None
    return out


def _portions(blocks: Sequence[Block], most: int) -> list[list[Block]]:
    """項目の並びを、大きさが `most` バイトまでの並びに分ける。"""
    out, size = list[list[Block]](), 0
    for block in blocks:
        length = len(block.text.encode())
        if not out or size + length > most:
            out.append([])
            size = 0
        out[-1].append(block)
        size += length
    return out


def _clean_prompt(blocks: Sequence[Block], closed: Mapping[int, Optional[bool]]) -> str:
    numbers = history_decide.mentioned_issues(blocks)
    states = "\n".join(f"- #{n}: {_STATES[closed[n]]}" for n in numbers) if numbers else "（番号は無い）"
    shown = "\n".join(f"[{'見出し' if block.level else i}] {block.key[0]}" for i, block in enumerate(blocks))
    return contracts.load_text(PROMPT).format(states=states, blocks=shown)


def _replace(main: Path, one: Histories, edits: Edits) -> tuple[dict[Path, bytes], dict[Path, bytes]]:
    """バックアップを書いてから履歴を 1 本に書き直し、書き直す前と後の中身を返す。読んでから書くまでに変わっていたら、読み直してやり直す。"""
    backup = places.resolve("ndf-run", main) / BACKUP / f"{datetime.now(timezone.utc).strftime(COMPACT_STAMP)}-{one.body.stem}"
    for _ in range(int(limits.value(POLICY, "attempts"))):
        files = _history_bytes(one)
        text = history_decide.cleaned(_history_blocks(files), edits).encode("utf-8")
        _keep_backup(backup, files)
        if _history_bytes(one) != files:
            continue
        _replace_file(one.target, text)
        others = [path for path in files if path != one.target]
        _point_body(one, others)
        for path in others:
            if path.read_bytes() == files[path]:  # まとめた後に書き足されていれば残し、次の間隔でまとめる
                path.unlink()
        return files, _history_bytes(one._replace(files=(one.target, *others)))
    raise OSError("書き直す前に履歴が変わり続けた")


def _keep_backup(folder: Path, files: Mapping[Path, bytes]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for path, data in files.items():
        (folder / path.name).write_bytes(data)


def _replace_file(path: Path, data: bytes) -> None:
    """途中の中身を見せずに書き換える。"""
    made = path.with_name(f".{path.name}.tmp")
    made.write_bytes(data)
    if path.exists():
        shutil.copymode(path, made)
    os.replace(made, path)


def _point_body(one: Histories, others: Sequence[Path]) -> None:
    """本体から、まとめて無くなる履歴 `others` を指す名前を、まとめた 1 本の名前にする。"""
    text = before = one.body.read_bytes().decode("utf-8")
    for path in others:
        text = handoff.name_pattern(path.name).sub(one.target.name, text)
    if text != before:
        _replace_file(one.body, text.encode("utf-8"))


def _drop_old_backups(main: Path) -> None:
    """期限の過ぎたバックアップを消す。時刻はバックアップの名前から読む。"""
    oldest = (datetime.now(timezone.utc) - timedelta(days=limits.value(POLICY, "count"))).strftime(COMPACT_STAMP)
    for path in (places.resolve("ndf-run", main) / BACKUP).glob("*Z-*"):
        if path.is_dir() and path.name.partition("-")[0] < oldest:
            shutil.rmtree(path)
