"""`ndf supervisor` が読む、開いている Issue と PR の一覧の写し（#6155）。読むのは Issue の管理先のアダプター（`trackers.Tracker`。#6347）。

SSOT は管理先（GitHub か Redmine）に置いたまま、読みの写しだけをこのプロセスが持つ。周の始めに `stale` で古いとし、周の中では同じ写しを使い回す
（`world.World` の blocked・parents・in_scope・materials が 1 回の読みを分け合う）。

- 最初と、前に全部を読んでから `queue.open-list` の秒が過ぎたときは、開いている一覧を全部読む（`Tracker.open_rows`）
- ほかは前回の最新の `updated_at` からの差分（REST の `since`。閉じたものも返す `state=all`）だけを読み、写しへ重ねる。
  変わらなければ同じ URL なので、githubkit の ETag の読み直しが 304 で返り、上限に数えられない
- 差分に写しの中の Issue が閉じた行があれば、全部を読み直す。閉じたことで、ほかの Issue の blocked by と子の Issue の集計が
  `updated_at` を変えずに変わりうるため
- 対象のチケットの抽出条件（`Tracker.target_filter`。#7178）があれば、差分のたびに、写しの中で変わって条件から外れたものを写しから外す。
  条件そのものが変わったときと、外したら 1 件も残らないときは、全部を読み直す
- blocked by を外しても `updated_at` は変わらない。頼まれた Issue の blocked by を読み直し、残らなければ写しの集計を 0 にする（`recheck`。#6792）
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, Optional

from ndf.contracts import limits
from ndf.domains.queue import judge_materials
from ndf.domains.run.trackers import Tracker

# 全部を読み直す間隔の秒の方針。差分に現れない変化（別のリポジトリの blocked by が閉じたなど）を写しに残さない
FULL = "queue.open-list"


def _newest_stamp(rows: Iterable[Mapping[str, Any]], since: Optional[str]) -> Optional[str]:
    """`rows` の `updated_at` と `since` のうち最も新しいもの（ISO 8601 の UTC の文字列は文字の順で比べられる）。"""
    stamps = [str(r["updated_at"]) for r in rows if r.get("updated_at")]
    return max([*stamps, *([since] if since else [])], default=None)


class OpenList:
    """1 つのリポジトリの、開いている Issue と PR の一覧の写し。`clock` は単調な時計（テストが差し替える）。"""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._rows: dict[int, dict[str, Any]] = {}
        self._since: Optional[str] = None
        self._full_at: Optional[float] = None
        self._fresh = False
        self._filter: Any = None

    def stale(self) -> None:
        """次に読むときに GitHub と合わせる（周の始めに呼ぶ）。"""
        self._fresh = False

    def rows(self, issues: Tracker) -> list[dict[str, Any]]:
        """開いている Issue と PR の一覧（全部を読んだときの並びに、差分で新しく開いたものを後ろへ足す）。古ければ GitHub と合わせてから返す。"""
        if not self._fresh:
            self._sync(issues)
            self._fresh = True
        return list(self._rows.values())

    def recheck(self, issues: Tracker, numbers: Sequence[int]) -> None:
        """Issue `numbers` の blocked by を読み直し、開いた blocked by が残らない Issue の写しの集計を 0 にする（#6792）。"""
        if not numbers:
            return
        self.rows(issues)  # 古ければ先に合わせ、読み直した集計を後の差分の読みで戻さない
        for number in (n for n in judge_materials.free_of_blockers(issues.issue_facts(list(numbers))) if n in self._rows):
            self._rows[number] = judge_materials.without_blockers(self._rows[number])

    def _sync(self, issues: Tracker) -> None:
        if not self._merge_changes(issues):
            full = issues.open_rows()
            self._rows = {row["number"]: row for row in full}
            self._since, self._full_at, self._filter = _newest_stamp(full, None), self._clock(), issues.target_filter

    def _merge_changes(self, issues: Tracker) -> bool:
        """前回からの差分を写しへ重ねる。全部を読み直すとき（初め・間隔が過ぎた・抽出条件が変わった・写しの中の Issue が閉じた・条件に当たる Issue が残らない）は重ねずに偽。"""
        if self._since is None or self._full_at is None or self._clock() - self._full_at >= limits.seconds(FULL):
            return False
        if issues.target_filter != self._filter:
            return False
        changed = issues.changed_rows(self._since)
        if any(r["state"] != "open" and r["number"] in self._rows for r in changed):
            return False
        left = issues.left_target(self._rows.keys() - {r["number"] for r in changed}, self._since)
        # 写しに無い閉じた行は、写しより前に閉じていたので重ねない
        rows = {**self._rows, **{r["number"]: r for r in changed if r["state"] == "open"}}
        rows = {number: row for number, row in rows.items() if number not in left}
        if left and not rows:
            return False
        self._rows = rows
        self._since = _newest_stamp(changed, self._since)
        return True
