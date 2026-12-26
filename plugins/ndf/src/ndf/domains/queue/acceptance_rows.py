"""受け入れテストの行（着手の条件の `human:` の行）を見分けるキーと、「期待と違う」で起票した不具合を行につなぐマーカー（#7246）。

キーは、手順と行える場所を除いた文と、末尾が指す元の Issue から決める。手順を直しても変わらず、文を変えると変わる。
マーカーは Issue の本文の検証リクエストの結果の行に置く。どのマシンの計画も本文を読むので、不具合が閉じるまで同じ行を外せる。
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any, Optional

from ndf import identity
from ndf.domains.run import human_guide, release_checks, start_conditions
from ndf.domains.run.start_conditions import HUMAN

_BUG = f"<!-- {identity.FIXED_WORDS['workflow_namespace']}: acceptance-bug={{bug}} row={{key}} -->"
_LAST_NUMBER = re.compile(r"[0-9]+")
_BUG_READ = re.compile(_BUG.format(bug="([0-9]+)", key="([0-9a-f]+)"))


def row_digest(*parts: object) -> str:
    return hashlib.sha256("\n".join(map(str, parts)).encode()).hexdigest()[:16]


def row_keys(conditions: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """Issue 1 件の着手の条件 `conditions` のうち、`human:` の行の文 → キー。手順だけが違う行には、行の順の番号も混ぜて別のキーにする。"""
    seen: Counter[tuple[str, Optional[int]]] = Counter()
    keys = {}
    for text in (str(c["text"]) for c in conditions if c["kind"] == HUMAN):
        what, origin = release_checks.split_origin(text)
        said = " ".join(human_guide.without_guide(what).removeprefix(f"{HUMAN}:").split())
        seen[said, origin] += 1
        nth = seen[said, origin]
        keys[text] = row_digest(said, origin, *([nth] if nth > 1 else []))
    return keys


def bug_mark(body: str, condition: str, filed: str) -> str:
    """本文 `body` の `human:` の行 `condition` に、起票した不具合（URL か、番号で終わる参照 `filed`）をつなぐマーカー。行が書き換わっていれば、渡された文のキーを使う。"""
    keys = row_keys(start_conditions.read_conditions(body))
    wanted = start_conditions.condition_texts(condition)
    given = row_keys([{"kind": HUMAN, "text": condition}])[condition]
    return _BUG.format(bug=_LAST_NUMBER.findall(filed)[-1], key=next((key for text, key in keys.items() if text.startswith(wanted)), given))


def bugs_in(body: Optional[str]) -> list[dict[str, Any]]:
    """本文のマーカーが指す不具合: 行のキー `row`・同じ管理先の番号 `number`・閉じたと読んだか `closed`（まだ読んでいないので偽）。"""
    found = [] if body is None else _BUG_READ.finditer(body)
    return [{"repo": None, "number": int(m[1]), "row": m[2], "closed": False} for m in found]
