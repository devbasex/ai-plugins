"""`ndf supervisor` が読む、開いている Issue と PR の一覧の写し（#6155）。

SSOT は GitHub に置いたまま、読みの写しだけをこのプロセスが持つ。周の始めに `stale` で古いとし、周の中では同じ写しを使い回す
（`world.World` の blocked・parents・in_scope・materials が 1 回の読みを分け合う）。

- 最初と、前に全部を読んでから `queue.open-list` の秒が過ぎたときは、開いている一覧を全部読む（`judge_materials.open_rows`）
- ほかは前回の最新の `updated_at` からの差分（REST の `since`。閉じたものも返す `state=all`）だけを読み、写しへ重ねる。
  変わらなければ同じ URL なので、githubkit の ETag の読み直しが 304 で返り、上限に数えられない
- 差分に写しの中の Issue が閉じた行があれば、全部を読み直す。閉じたことで、ほかの Issue の blocked by と子の Issue の集計が
  `updated_at` を変えずに変わりうるため
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Optional

from ndf.adapters import github
from ndf.contracts import limits
from ndf.domains.queue import judge_materials

# 全部を読み直す間隔の秒の方針。差分に現れない変化（別のリポジトリの blocked by が閉じたなど）を写しに残さない
FULL = "queue.open-list"


def _newest_stamp(rows: Iterable[Mapping[str, Any]], since: Optional[str]) -> Optional[str]:
    """`rows` の `updated_at` と `since` のうち最も新しいもの（ISO 8601 の UTC の文字列は文字の順で比べられる）。"""
    stamps = [str(r["updated_at"]) for r in rows if r.get("updated_at")]
    return max([*stamps, *([since] if since else [])], default=None)


def changed_rows(hub: github.GitHub, since: str) -> list[dict[str, Any]]:
    """`since` の後に変わった Issue と PR（閉じたものも含む）。"""
    return hub.pages(f"/repos/{hub.repo}/issues", {"state": "all", "since": since, "per_page": 100})


class OpenList:
    """1 つのリポジトリの、開いている Issue と PR の一覧の写し。`clock` は単調な時計（テストが差し替える）。"""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._rows: dict[int, dict[str, Any]] = {}
        self._since: Optional[str] = None
        self._full_at: Optional[float] = None
        self._fresh = False

    def stale(self) -> None:
        """次に読むときに GitHub と合わせる（周の始めに呼ぶ）。"""
        self._fresh = False

    def rows(self, hub: github.GitHub) -> list[dict[str, Any]]:
        """開いている Issue と PR の一覧（全部を読んだときの並びに、差分で新しく開いたものを後ろへ足す）。古ければ GitHub と合わせてから返す。"""
        if not self._fresh:
            self._sync(hub)
            self._fresh = True
        return list(self._rows.values())

    def _sync(self, hub: github.GitHub) -> None:
        if not self._merge_changes(hub):
            full = judge_materials.open_rows(hub)
            self._rows = {row["number"]: row for row in full}
            self._since, self._full_at = _newest_stamp(full, None), self._clock()

    def _merge_changes(self, hub: github.GitHub) -> bool:
        """前回からの差分を写しへ重ねる。全部を読み直すとき（初め・間隔が過ぎた・写しの中の Issue が閉じた）は重ねずに偽。"""
        if self._since is None or self._full_at is None or self._clock() - self._full_at >= limits.seconds(FULL):
            return False
        changed = changed_rows(hub, self._since)
        if any(r["state"] != "open" and r["number"] in self._rows for r in changed):
            return False
        # 写しに無い閉じた行は、写しより前に閉じていたので重ねない
        self._rows.update({r["number"]: r for r in changed if r["state"] == "open"})
        self._since = _newest_stamp(changed, self._since)
        return True
