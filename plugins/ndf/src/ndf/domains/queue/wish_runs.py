"""`ndf supervisor --ask` の要望のうち、Issue を `#番号` で挙げて流すと頼んだもの（#6486）。

- 送る前: 流すと頼んだ Issue が閉じている・無い番号なら、送らずに理由を返す（`send_refusal`）
- 判断の後: 流すと頼んだ開いた Issue は、判断の AI がキューへ入れなくてもキューへ足す（人の明示の指示。#6134 の名指しと同じ扱い）
- 判断の後: 要望ごとに、反映した（`reflected`）か断った（`refused`）かと理由を組む（`outcomes`）。判断の記録と `--wait` の事象に載る

流すと頼んだかは、要望の文を句ごとに分け、流す語（`_RUN`）があり打ち消しの語（`_NOT`）が無い句が挙げた番号で決める。
「#45 はやらない」「#3 を流さない」の番号は流すと頼んだことにしない。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Optional

# 要望の文の句の区切り
_CLAUSE = re.compile(r"[。、,，;；\n]")
_ISSUE = re.compile(r"#(\d+)")
# 流すと頼む語・流さないと頼む語
_RUN = re.compile(r"流す|流して|流そう|流したい|流し直")
_NOT = re.compile(r"流さない|やらない|止め|やめ|後回し")
# 要望ごとの結果と、それを並べる判断の記録の項目
REFLECTED, REFUSED = "reflected", "refused"
WISHES = "wishes"
# 判断の回答のとおりに、blocked by を待つ Issue（計画の `unblock`）から外した記録に入る文。要望の断りではない（#6639）
_REMOVED = "を blocked by 待ち（unblock）から外した"


def run_numbers(text: str) -> list[int]:
    """要望の文 `text` が流すと頼んだ Issue の番号（挙げた順。重なりは 1 つ）。"""
    found = [int(n) for clause in _CLAUSE.split(text) if _RUN.search(clause) and not _NOT.search(clause) for n in _ISSUE.findall(clause)]
    return list(dict.fromkeys(found))


def run_requested(wishes: Sequence[Mapping[str, Any]]) -> list[int]:
    """届いた要望が流すと頼んだ Issue の番号（要望の順）。"""
    return list(dict.fromkeys(n for w in wishes for n in run_numbers(str(w["text"]))))


def send_refusal(numbers: Sequence[int], facts: Sequence[Mapping[str, Any]]) -> Optional[str]:
    """流すと頼んだ Issue `numbers` のうち、閉じている・無いものがあれば断る理由。`facts` は管理先から読んだ Issue（`issue`・`closed`）。"""
    known = {int(f["issue"]): bool(f["closed"]) for f in facts}
    closed = [f"#{n}" for n in numbers if known.get(n)]
    missing = [f"#{n}" for n in numbers if n not in known]
    parts = [f"{' '.join(closed)} は閉じている"] if closed else []
    parts += [f"{' '.join(missing)} は Issue に無い番号"] if missing else []
    if not parts:
        return None
    return f"{'・'.join(parts)}ので流せない。開いた Issue の番号を挙げて送り直す"


def with_requested(answer: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """判断の回答の `queue` の先頭へ、要望が流すと頼んだのに判断が入れなかった Issue を足した回答。"""
    missed = [n for n in run_requested(wishes) if n not in answer["queue"]]
    return {**answer, "queue": [*missed, *answer["queue"]]}


def removed_note(number: int, why: str) -> str:
    """計画の `unblock` から外した Issue の番号と理由の 1 文。判断の記録の `errors` に残す。"""
    return f"#{number} {_REMOVED}（{why}）"


def _reasons_for(number: int, errors: Sequence[str]) -> list[str]:
    """判断の実行の失敗の理由のうち、Issue `number` を挙げたもの。"""
    mark = re.compile(rf"#{number}(?!\d)")
    return [e for e in errors if mark.search(e)]


def _run_reasons(entry: Mapping[str, Any], number: int, errors: Sequence[str]) -> list[str]:
    """流すと頼んだ Issue がキューにも流している中にも無ければ、その理由。あれば空。"""
    if number in {*entry["queue"], *entry["running"]}:
        return []
    found = _reasons_for(number, errors)
    if found:
        return found
    if number in entry["blocked"]:
        return [f"#{number} は開いた blocked by が残るので、閉じるまでキューに入れない"]
    return [f"#{number} はキューに入らなかった（判断が問うか閉じると回答したか、流せない状態にある）"]


def outcomes(entry: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], errors: Sequence[str]) -> list[dict[str, Any]]:
    """要望ごとの結果（`text`・`at`・`result`・`reasons`）。流すと頼んだ Issue がキューか流している中に無いか、
    挙げた Issue を判断の実行が断ったら `refused`、ほかは `reflected`。計画の `unblock` から外した記録は、「#45 はやらない」を
    反映した結果でもあるので断りに数えない。`entry` は判断を写した後の計画。"""
    rows = []
    for wish in wishes:
        text = str(wish["text"])
        runs = run_numbers(text)
        reasons = [r for n in runs for r in _run_reasons(entry, n, errors)]
        others = [int(n) for n in dict.fromkeys(_ISSUE.findall(text)) if int(n) not in runs]
        reasons += [r for n in others for r in _reasons_for(n, errors) if _REMOVED not in r]
        reasons = list(dict.fromkeys(reasons))
        result = REFUSED if reasons else REFLECTED
        rows.append({"text": text, "at": wish.get("at"), "result": result, "reasons": reasons})
    return rows
