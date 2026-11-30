"""受け入れ条件の確かめ（`ndf loop acceptance check`）の引数の並びの補いと検査（#3879・#3908・#4735 の決定 10）。

`ndf.core.route` の `launch_values`・`check_acceptance`・`needed` が使う。`core/route/__init__.py` が行数の上限に近いので、引数の扱いと
補いの元（`LAUNCH_SOURCES`・`with_sources`）をここに分けた。
"""

from __future__ import annotations

import secrets
from collections.abc import Collection, Mapping, Sequence
from typing import Any, Optional

from ndf.core.requirements_decide import DIGEST_CHARS

ISSUE = "--issue"
CRITERIA = "--criteria"
RUN = "--run"
MODE = "--mode"
DIGEST = "--criteria-digest"
# 後に値を 1 つ持つ旗
FLAGS = (ISSUE, CRITERIA, RUN, MODE, DIGEST)
# 受け入れ条件の確かめの引数の並びの差し込みの名前
PARAM = "acceptance"
# 補い（`route.launch_values`）が値を作る差し込み → 作るのに読む差し込み。ステップで使わなくても、補いの元としてテンプレートが受ける
LAUNCH_SOURCES = {PARAM: ("issue", "run", "mode")}


def with_sources(used: set[str], given: Collection[str] = ()) -> set[str]:
    """使う差し込みに、補い（`LAUNCH_SOURCES`）の元の差し込みを足す。値を与えた差し込みは補わないので、その元は足さない。"""
    return used.union(*(LAUNCH_SOURCES[n] for n in used if n in LAUNCH_SOURCES and n not in given))


def default_args(issue: str, issues: Sequence[str], values: Mapping[str, Any]) -> list[str]:
    """`acceptance` を渡さなかったときの並び。課題ごとの `--issue`（課題をまとめた単位は番号の順。#3908 の決定 7）と、
    値 `run`・`mode` から作る `--run`・`--mode`。

    `run` が空なら、プランを組むたびに無作為な値を発行する（ステートマシンを使わずに組むプラン。組んだプランが値を持ち、
    worker の指示と `check` に同じ値が渡る）。`mode` が空なら `--mode` を付けない。
    """
    named = sorted({issue, *issues}, key=int) if len(issues) > 1 else [issue]
    run = values.get("run")
    mode = values.get("mode")
    held = run if isinstance(run, str) and run else secrets.token_hex(DIGEST_CHARS // 2)
    return [*[arg for n in named for arg in (ISSUE, n)], RUN, held, *(["--mode", mode] if isinstance(mode, str) and mode else [])]


def lack(found: Any) -> Optional[str]:
    """渡した `acceptance` の並びの誤り（`--issue`・`--run` が無い、旗の後に値が無い）。並びでなければ見ない。誤りが無ければ None。"""
    if not isinstance(found, list):
        return None
    for need in (ISSUE, RUN):
        if need not in found:
            return f"acceptance に {need} が無い: {' '.join(found)}"
    for i, arg in enumerate(found):
        if arg in FLAGS and (i + 1 == len(found) or found[i + 1].startswith("--")):
            return f"acceptance の {arg} の後に値が無い: {' '.join(found)}"
    return None
