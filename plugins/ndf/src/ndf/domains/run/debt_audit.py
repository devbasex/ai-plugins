"""負債の全体の測り（#6153）: 前に測ってから変わっていない所も含めてリポジトリの全体を測り、今の値が上限を超えた所を 1 回に直す量ずつ起票する。

増えの測り（`debt`）は増えだけを上限と比べるので、前からある負債は、だれかがその所を触って増やすまで起票されない。AI は呼ばない。

1. 開いている負債の Issue（増えの測りのものも）が 1 件でもあれば、測らずにそれが閉じるのを待つ。同じ所を 2 件の Issue にしないためである
2. 無ければ全体を測り、上限を超えた所（`debt_places.exceeding`）の効果の大きい順に、1 回に直す量（`debt_places.pick`）だけを起票する
3. 受け持つ Issue が完了したら、`ndf supervisor` がすぐに次を測らせる（`queue.debt_patrol`）。上限を下回るまで続く
4. 同じ所を受け持つ Issue が `max_attempts` 回完了しても上限を超えたままなら、その所の起票をやめ、理由を全体の測りの記録と最後の Issue の
   コメントに残す。ほかの所の起票は続ける

全体の測りの記録（`RECORD`）は、測りの記録と同じ `ndf run` の記録の保存先に、リポジトリごとに 1 つ置く。
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters import git
from ndf.core import places
from ndf.domains.backlog import issues_gh
from ndf.domains.run import codemetrics, debt, debt_places
from ndf.domains.run.flow import definition_file

if TYPE_CHECKING:
    from ndf.domains.run.trackers import Tracker

RECORD = "debt-audit.json"
# 本文の末尾の、受け持つ所のマーカー（ほかの PC が起票した Issue の所も数えられるようにする）
_MARKER = re.compile(r"<!-- ndf-debt-places: (\[.*\]) -->")


@dataclass(frozen=True)
class Ledger:
    """全体の測りの記録。"""

    at: str = ""  # 最後に測ったか、開いている Issue を見て待つと決めた時刻
    commit: str = ""
    issue: Optional[int] = None  # 閉じるのを待つ負債の Issue
    places: tuple[str, ...] = ()  # その Issue が受け持つ所（増えの測りの Issue なら空）
    attempts: Mapping[str, Sequence[int]] = field(default_factory=dict)  # 上限を超えた所ごとの、受け持って完了した Issue
    stopped: Mapping[str, str] = field(default_factory=dict)  # 起票をやめた所と理由


class Scope(NamedTuple):
    """測る相手。"""

    git: git.Git
    head: str
    branch: str
    debt: Mapping[str, Any]
    folder: Path  # 記録の保存先


class Outcome(NamedTuple):
    """1 回の測りの結果。"""

    said: str
    exceeded: Sequence[str] = ()  # 起票した所
    filed: str = ""
    stopped: Sequence[str] = ()  # 起票をやめている所の理由


def read(folder: Path) -> Optional[Ledger]:
    """全体の測りの記録。まだ測っていなければ None。"""
    path = folder / RECORD
    return Ledger(**json.loads(path.read_text(encoding="utf-8"))) if path.is_file() else None


def _save_ledger(scope: Scope, ledger: Ledger) -> None:
    scope.folder.mkdir(parents=True, exist_ok=True)
    row = asdict(replace(ledger, at=datetime.now(timezone.utc).isoformat(timespec="seconds"), commit=scope.head))
    (scope.folder / RECORD).write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")


def stopped_places(folder: Path) -> frozenset[str]:
    """起票をやめた所。増えの測りの本文も、直すものとして名指ししない。"""
    return frozenset((read(folder) or Ledger()).stopped)


def audit(filed: Tracker, scope: Scope) -> Outcome:
    """全体を 1 回測り、上限を超えた所があれば 1 件起票する。"""
    known = read(scope.folder) or Ledger()
    if known.issue is not None:
        rows = filed.rows_of([known.issue])
        state = issues_gh.closed_state(rows[known.issue]) if known.issue in rows else issues_gh.NOT_PLANNED  # 読めない番号は完了と数えない
        if state == issues_gh.OPEN:
            _save_ledger(scope, known)
            return Outcome("開いている負債の Issue が終わるのを待つ")
        if state == issues_gh.COMPLETED:
            known = replace(
                known, attempts={**known.attempts, **{k: _counted_once(_done(known.attempts, k), known.issue) for k in known.places}}
            )
        elif known.places:  # 人が見送った所をすぐに起票し直さない
            _save_ledger(scope, replace(known, issue=None, places=()))
            return Outcome("受け持つ Issue が完了でなく閉じたので、次の間隔まで起票しない")
    waiting = debt.latest_open(row for row in filed.open_rows() if filed.is_mine(row))
    if waiting is not None:
        _save_ledger(scope, replace(known, issue=int(waiting["number"]), places=places_in(str(waiting["body"]))))
        return Outcome("開いている負債の Issue が終わるのを待つ")
    return _measure_whole(filed, scope, known)


def _done(attempts: Mapping[str, Sequence[int]], key: str) -> Sequence[int]:
    """所 `key` を受け持って完了した Issue。"""
    return attempts[key] if key in attempts else ()


def _counted_once(numbers: Sequence[int], number: int) -> list[int]:
    """開き直して完了し直した Issue は 1 回と数える。"""
    return sorted({*numbers, number})


def _measure_whole(filed: Tracker, scope: Scope, known: Ledger) -> Outcome:
    found = debt.snapshot(scope.git, scope.head, scope.debt)
    exceeding = debt_places.exceeding(found, scope.debt)
    known = _rekeyed(known, exceeding)
    kept = _forget_settled(known, exceeding, found)
    stopped = {**kept.stopped, **_given_up(exceeding, kept.attempts, int(scope.debt["max_attempts"]), filed.ref)}
    open_places = [p for p in exceeding if p.key not in stopped]
    chosen = debt_places.pick(open_places, scope.debt)
    left = len(open_places) - len(chosen)
    number, url = None, ""
    if chosen:
        title = debt.AUDIT_TITLE.format(branch=scope.branch, head=scope.head[:12])
        made = filed.create(title, audit_body(chosen, left, list(stopped.values()), found, scope))
        number, url = int(made["number"]), str(made["html_url"])
    _save_ledger(scope, replace(kept, issue=number, places=tuple(p.key for p in chosen), stopped=stopped))
    _tell_stopped(filed, kept.attempts, {k: why for k, why in stopped.items() if k not in known.stopped})
    said = f"上限を超えた所は {len(exceeding)} か所（起票 {len(chosen)}・起票をやめた {len(stopped)}）"
    return Outcome(said, [p.text for p in chosen], url, list(stopped.values()))


def _rekeyed(known: Ledger, exceeding: Iterable[debt_places.Place]) -> Ledger:
    """前の形の `key` で残る重複の回数と打ち切りを、今の `key` へ移した記録。前の形の 1 か所が今の何か所かに分かれたら、どれにも引き継ぐ。"""
    attempts, stopped, moved = dict(known.attempts), dict(known.stopped), set[str]()
    for place in exceeding:
        for old in place.former - {place.key}:
            if old in known.attempts:
                attempts[place.key] = sorted({*_done(attempts, place.key), *known.attempts[old]})
            if old in known.stopped:
                stopped.setdefault(place.key, known.stopped[old])
            moved.add(old)
    return replace(
        known,
        attempts={k: v for k, v in attempts.items() if k not in moved},
        stopped={k: v for k, v in stopped.items() if k not in moved},
    )


def _forget_settled(known: Ledger, exceeding: Iterable[debt_places.Place], found: codemetrics.Snapshot) -> Ledger:
    """上限を下回った所の回数と打ち切りを忘れる。測れなかった指標があれば、下回ったかが分からないので残す。"""
    over = {p.key for p in exceeding}
    if any(g.reason != codemetrics.UNSUPPORTED_LANGUAGE for g in found.gaps):
        return known
    return replace(
        known,
        attempts={k: v for k, v in known.attempts.items() if k in over},
        stopped={},  # 今の上限と回数で決め直す（`max_attempts` を増やせば再び起票する）
    )


def _given_up(
    exceeding: Iterable[debt_places.Place], attempts: Mapping[str, Sequence[int]], most: int, ref: Callable[[int], str]
) -> dict[str, str]:
    """受け持つ Issue が `most` 回完了しても上限を超えたままで、起票をやめる所と理由。`ref` は Issue の番号の書き方。"""
    return {
        p.key: f"受け持つ Issue が {len(done)} 回完了しても（{'・'.join(map(ref, done))}）上限を超えたまま: {p.text}"
        for p in exceeding
        if len(done := _done(attempts, p.key)) >= most
    }


def _tell_stopped(filed: Tracker, attempts: Mapping[str, Sequence[int]], fresh: Mapping[str, str]) -> None:
    """新しく起票をやめた所の理由を、最後に受け持った Issue のコメントに残す。"""
    told: dict[int, list[str]] = defaultdict(list)
    for key, why in fresh.items():
        told[attempts[key][-1]].append(why)
    for number, reasons in told.items():
        filed.comment(number, "\n".join(["次の所は、全体の測りでは起票しない。", "", *(f"- {r}" for r in reasons)]))


def places_in(text: str) -> tuple[str, ...]:
    """Issue の本文 `text` のマーカーにある、受け持つ所。無ければ空。"""
    found = _MARKER.search(text)
    return () if found is None else tuple(json.loads(found[1]))


def audit_body(chosen: Sequence[debt_places.Place], left: int, stopped: Sequence[str], found: codemetrics.Snapshot, scope: Scope) -> str:
    """Issue の本文。受け持つ所を効果の大きい順に載せる。"""
    keys = json.dumps([p.key for p in chosen], ensure_ascii=False).replace(">", "\\u003e")
    gaps = sorted({f"{g.metric}（{g.language}）: {g.reason}" for g in found.gaps})
    return contracts.load_text(definition_file("refactoring_audit_issue.md")).format(
        branch=scope.branch,
        head=scope.head[:12],
        places="\n".join(f"{i}. {p.text}（上限の {p.effect:.1f} 倍）" for i, p in enumerate(chosen, 1)),
        left=left,
        stopped=debt.bullets(stopped),
        gaps=debt.bullets(gaps),
        settings=places.file_relpath("release"),
        marker=f"<!-- ndf-debt-places: {keys} -->",
    )
