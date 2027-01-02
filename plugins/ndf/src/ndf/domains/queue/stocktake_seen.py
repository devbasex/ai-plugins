"""棚卸しが前回見た Issue と判断を記録し、変わっていないものを AI に渡さない（#8167）。

記録（`seen.json`）は棚卸しが比べるためだけのもので、消しても次の棚卸しが作り直す。本文の文は残さず、要約値だけを残す（`human:` の行の文を除く）。
書くのは深さがどれも止まらずに終わり、済んだ後に行うことも終えた後である。途中で止まった棚卸しの判断は、次の棚卸しがもう一度行う。

| 項目 | 中身 | 使い方 |
| --- | --- | --- |
| `issues` | 番号 → 要約値・渡した内容の要約値・操作だけかの判定 | どちらの要約値も同じで、差分にも当たらない Issue を候補から外す |
| `pending` | 番号 → レフェリーへ渡した判断待ちの種類ごとの要約値 | 要約値が同じ判断待ちを渡し直さない |
| `human_rows` | 調べた `human:` の行と、調べたときのデフォルトブランチの先頭 | どちらも同じ行を渡さない |

要約値は `model.snapshot_digest` の欄を、NDF が確かめと棚卸しの判断待ちの結果を書いた所を除いた本文で比べる。渡した内容（`ndf issues read` と
同じ検証を通した題・本文・区分）も比べるのは、本文が同じままで確かめ待ちが解けた Issue を、もう一度渡すためである。
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.core import issue_body
from ndf.domains.backlog import model, state
from ndf.domains.queue.stocktake_asks import PENDING, WONT_DO
from ndf.domains.run import start_conditions

FILE = "backlog-seen"
_HUMANS = "human_rows"
_EMPTY: dict[str, Any] = {"issues": {}, "pending": {}, _HUMANS: {"head": None, "rows": []}}
# 比べる本文に入れない行: 中身の無くなった見出し・Redmine の本文の区切り・レフェリーが棚卸しの判断待ちに決めたことの行の始まり
_MARKS = (issue_body.PROGRESS_HEADING, issue_body.SECTIONS_SEPARATOR)
_DECIDED = issue_body.progress_line(issue_body.REFEREE_DECIDED, f"{PENDING}（")


def _body_to_compare(body: str) -> str:
    """比べる本文: 確かめの結果の章と、レフェリーが棚卸しの判断待ちに決めたことの行と、空行を除いたもの。"""
    rest = issue_body.section_pattern(start_conditions.RESULTS_HEADING).sub("", body)
    lines = [line.strip() for line in rest.splitlines()]
    return "\n".join(line for line in lines if line and line not in _MARKS and not line.startswith(_DECIDED))


def issue_digest(issue: Mapping[str, Any]) -> str:
    """前回と比べる Issue の要約値。"""
    return model.snapshot_digest({**issue, "body": _body_to_compare(issue["body"])})


def _handed_digest(row: Mapping[str, Any]) -> str:
    """AI に渡す行（区分・題・本文）の要約値。確かめ待ちの行に本文は無い。"""
    body = _body_to_compare(row["body"]) if "body" in row else None
    return model.stable_digest([row["result"], row["title"], body])


class Look(NamedTuple):
    """1 つの深さで見たもの。`digests` は棚卸しが見てよい Issue すべての要約値、`handed` は AI に渡した行、`judged` は操作だけかの判定
    （番号 → 操作だけか）、`humans` は渡した `human:` の行、`head` はデフォルトブランチの先頭。"""

    digests: Mapping[int, str]
    handed: Sequence[Mapping[str, Any]] = ()
    judged: Mapping[int, bool] = {}
    humans: Sequence[Mapping[str, Any]] = ()
    head: Optional[str] = None


class Memory:
    """前回の記録と比べ、今回見たものを覚えておく。`save` を呼ぶまで記録へ書かない。"""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.kept: dict[str, Any] = state.read(folder, FILE, _EMPTY)
        self.looks: list[Look] = []

    def is_unchanged(self, issue: Mapping[str, Any], handed: Callable[[], Mapping[str, Any]]) -> bool:
        """前回 AI に渡してから変わっていないか。`handed` は今渡すとしたときの行を読む口（要約値が同じときだけ呼ぶ）。"""
        before = self._same(issue["number"], issue_digest(issue))
        return before is not None and before["handed"] == _handed_digest(handed())

    def judged(self, digests: Mapping[int, str]) -> dict[int, bool]:
        """要約値の変わっていない Issue の、前回の操作だけかの判定。"""
        rows = {n: self._same(n, digest) for n, digest in digests.items()}
        return {n: r["is_operation"] for n, r in rows.items() if r is not None and r["is_operation"] is not None}

    def new_pending(self, pending: Iterable[Mapping[str, Any]], digests: Mapping[int, str]) -> list[dict[str, Any]]:
        """AI の回答の判断待ちのうち、レフェリーへもう渡していて要約値の変わっていないものを除いたもの。
        やらない（閉じる）はレフェリーでなくオーナーへの質問になり、質問の側が重ねて出さないので、ここでは除かない。"""
        return [dict(r) for r in pending if not self._is_handed_over(r, digests)]

    def new_humans(self, humans: Sequence[Mapping[str, Any]], head: Optional[str]) -> list[dict[str, Any]]:
        """`human:` の行のうち、デフォルトブランチの先頭が `head` のときに、まだ調べていないもの。"""
        before = self.kept[_HUMANS]
        return [dict(r) for r in humans if before["head"] != head or dict(r) not in before["rows"]]

    def save(self, unsettled: Collection[int], handed_over: Sequence[Mapping[str, Any]]) -> None:
        """今回見たものを記録へ書く。`unsettled` は AI の選びを反映できなかった Issue で、次の棚卸しがもう一度見るよう、見たことにしない。
        `handed_over` は計画へ渡す判断待ち。見てよい Issue から外れた（閉じたなど）ものは記録から消す。"""
        for look in self.looks:
            now = state.read(self.folder, FILE, _EMPTY)
            humans = now[_HUMANS]
            if look.humans:
                before = humans["rows"] if humans["head"] == look.head else []
                humans = {"head": look.head, "rows": [*before, *(dict(r) for r in look.humans if dict(r) not in before)]}
            issues = {**now["issues"], **_seen_rows(look)}
            pending = {n: dict(r) for n, r in now["pending"].items()}
            for row in handed_over:
                if row["action"] != WONT_DO and row["issue"] in look.digests:
                    pending.setdefault(str(row["issue"]), {})[row["action"]] = look.digests[row["issue"]]
            visible = set(map(str, look.digests))
            settled = visible - set(map(str, unsettled))
            kept = {
                "issues": {n: r for n, r in issues.items() if n in settled},
                "pending": {n: r for n, r in pending.items() if n in visible},
                _HUMANS: humans,
            }
            state.write(self.folder, FILE, kept)

    def _same(self, number: int, digest: str) -> Optional[dict[str, Any]]:
        row = self.kept["issues"].get(str(number))
        return row if row is not None and row["digest"] == digest else None

    def _is_handed_over(self, row: Mapping[str, Any], digests: Mapping[int, str]) -> bool:
        number, action = row["issue"], row["action"]
        before = self.kept["pending"].get(str(number))
        if action == WONT_DO or before is None or action not in before:
            return False
        return bool(before[action] == digests.get(number))


def _seen_rows(look: Look) -> dict[str, dict[str, Any]]:
    """`look` で AI に渡した Issue の、記録の行。"""
    return {
        str(r["number"]): {
            "digest": look.digests[r["number"]],
            "handed": _handed_digest(r),
            "is_operation": look.judged.get(r["number"]),
        }
        for r in look.handed
    }
