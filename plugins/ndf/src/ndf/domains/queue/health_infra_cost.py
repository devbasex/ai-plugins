"""健全さの見張りの見るもの `infra-cost`（#7288）: インフラの費用を減らせる所を、リポジトリが設定した測り方の結果から見つける。

測り方は設定の `command`（読むだけのコマンド）と `expected`（見込みの値）にあり、出力の形は `infra-cost.schema.json` が決める。
NDF はどのクラウドかを知らない。資源を消したり設定を変えたりせず、変える語を含むコマンドは打たない。コマンドの中身までは見られないので、
読むだけの権限で動かすのは設定する側が受け持つ。

同じ種類と呼び名（`label`）の資源を 1 行にまとめ、次の 3 つに分けて見る。

| 種類 | 値 | しきい値 |
| --- | --- | --- |
| `growth` 増えた費用か使用量 | 見込み（無ければ前の期間）からの増え方（%） | `ratio` |
| `idle` 使われていない資源 | 使われていない日数 | `threshold` |
| `unbounded` 期限が無く増え続ける保存 | 前の期間からの増え方（%） | 0（増えていれば超える） |

増え方は、起票した Issue の続きを見ている間、起票したときに比べた量（`Asked.tracked`）と比べ続ける。増えたまま高止まりしたものや、
毎回同じ量だけ増える保存は、前の期間との割合だけなら自然に下がり、直していないのに良くなったと読めるためである。

根拠には割合・日数・件数だけを書き、額と資源の名前を書かない。
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional, Union

from ndf import contracts
from ndf.contracts import limits
from ndf.domains.queue import cost_text
from ndf.domains.queue.health import Asked, Part, Reading, Split, on_one_line

SCHEMA = contracts.schema_path("infra-cost")
PROMPT, ANSWER = "workflow/queue/health_infra_cost.md", "workflow/queue/health_infra_cost.schema.json"
POLICY = "queue.infra-cost"
GROWTH, IDLE, UNBOUNDED = "growth", "idle", "unbounded"
# 測れなかった理由に載せる、コマンドの出力の末尾の文字数
TAIL = 300
# 資源を消すか設定を変える語。測り方のコマンドにあれば打たない
_CHANGING = re.compile(
    r"(?<![A-Za-z0-9_])(?:delete|destroy|remove|rm|terminate|drop|truncate|purge|create|update|modify|put|insert|apply|deploy|stop)(?![A-Za-z0-9_])",
    re.IGNORECASE,
)


class Kind(NamedTuple):
    """見つける種類。`name` は人が読む名前、`unit` は値に添える表記。"""

    name: str
    unit: str


KINDS = {
    GROWTH: Kind("増えた費用か使用量", "%"),
    IDLE: Kind("使われていない資源", "日"),
    UNBOUNDED: Kind("期限が無く増え続ける保存", "%"),
}


class NotMeasured(Exception):
    """設定・認証・コマンドの失敗で、測れなかった理由。"""


def measure_health(asked: Asked) -> Union[Reading, Split]:
    """設定のコマンドを 1 回打ち、種類と呼び名ごとに測る。測れなければ、理由だけの `Reading`（値は None）。"""
    try:
        found = _measured_output(asked.command, asked.main)
    except NotMeasured as exc:
        return Reading(None, (str(exc),))
    groups: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for one in found["resources"]:
        for kind in _kinds_of(one):
            groups.setdefault((kind, one["label"]), []).append(one)
    parts = [_measured_part(kind, label, rows, asked, found["days"]) for (kind, label), rows in groups.items()]
    seen = {part.id for part in parts}
    return Split((*parts, *(_gone_part(name, asked) for name in asked.tracked if name not in seen)))


def _measured_output(command: Optional[Sequence[str]], main: Path) -> dict[str, Any]:
    """測り方のコマンドの出力。打てないか、失敗したか、形が違えば `NotMeasured`。"""
    if command is None:
        raise NotMeasured("測り方の設定（workflow.health.items.infra-cost.command）が無いので、インフラの費用を測らない")
    changing = _CHANGING.search(" ".join(command))
    if changing is not None:
        raise NotMeasured(f"測り方のコマンドに、資源を消すか設定を変える語「{changing[0]}」があるので打たない")
    try:
        done = subprocess.run(
            list(command),  # 外部コマンド: `.ndf/project.json` に人が書いた測り方のコマンドだけを、シェルを通さずに打つ（実行の境界）
            cwd=main, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
            timeout=limits.seconds(POLICY), check=False,
        )  # fmt: skip
        if done.returncode != 0:
            said = on_one_line((done.stderr.strip() or done.stdout.strip())[-TAIL:]) or "出力は空"
            raise NotMeasured(f"測り方のコマンドが失敗した（終了コード {done.returncode}。認証と権限を確かめる）: {_hidden(said)}")
        found = json.loads(done.stdout)
        contracts.require_schema(found, SCHEMA, contracts.ContractError, "測り方のコマンドの出力")
    except (OSError, subprocess.SubprocessError, ValueError, contracts.ContractError) as exc:
        raise NotMeasured(f"測り方のコマンドの結果を読めない: {type(exc).__name__}: {_hidden(on_one_line(str(exc))[:TAIL])}") from exc
    return dict(found)


def _hidden(text: str) -> str:
    return cost_text.without_identifiers(text)


def _kinds_of(one: Mapping[str, Any]) -> list[str]:
    """資源 1 つを見る種類。期限の無い保存の増え方は `unbounded` だけで見て、同じ原因を 2 つに分けない。"""
    kinds = [IDLE] if "unused_days" in one else []
    if "expires" in one and not one["expires"]:
        return [*kinds, UNBOUNDED]
    return [*kinds, GROWTH] if "now" in one else kinds


def _measured_part(kind: str, label: str, rows: Sequence[Mapping[str, Any]], asked: Asked, days: int) -> Part:
    own = f"{kind}/{label}"
    names = tuple(dict.fromkeys(one["name"] for one in rows if "name" in one))
    count = f"当てはまる資源の数: {len(rows)} 件"
    if kind == IDLE:
        longest = max(one["unused_days"] for one in rows)
        reading = Reading(longest, (f"いちばん長いもので {longest:g} 日使われていない", count))
        return _named_part(kind, label, reading, asked, names)
    filed = asked.tracked[own] if own in asked.tracked else None
    if kind == UNBOUNDED:
        reading, base = _piled(rows, filed, days, count)
    else:
        reading, base = _grown(rows, asked.expected[label] if label in asked.expected else None, filed, days, count)
    return _named_part(kind, label, reading, asked, names)._replace(base=base)


def _named_part(kind: str, label: str, reading: Reading, asked: Asked, names: tuple[str, ...] = ()) -> Part:
    if asked.ratio is None or asked.threshold is None:
        raise contracts.ContractError("infra-cost の定義に ratio か target が無い")
    limit = {GROWTH: asked.ratio * 100, IDLE: asked.threshold, UNBOUNDED: 0}[kind]
    return Part(
        id=f"{kind}/{label}",
        label=f"{KINDS[kind].name}: {label}",
        reading=reading,
        bounds=(limit, limit),
        unit=KINDS[kind].unit,
        names=names,
        ages=kind == IDLE,
        until_within=kind == UNBOUNDED,
    )


def _grown(
    rows: Sequence[Mapping[str, Any]], expected: Optional[float], filed: Optional[float], days: int, count: str
) -> tuple[Reading, Optional[float]]:
    """増え方（%）と、比べた元の量。見込み・起票したときに比べた量 `filed`・前の期間の順に、あるものと比べる。"""
    fixed = filed if expected is None else expected
    paired = [one for one in rows if "now" in one and (fixed is not None or "last" in one)]
    before = sum(one["last"] for one in paired) if fixed is None else fixed
    if not paired or before <= 0:
        return Reading(None, ("比べる前の期間の値も見込みも無い",)), None
    grown = round((sum(one["now"] for one in paired) / before - 1) * 100, 1)
    base = "見込み" if expected is not None else f"前の {days} 日" if filed is None else "起票したときに比べた量"
    return Reading(grown, (f"直近 {days} 日は、{base}から {grown:+g}%", count)), before


def _piled(rows: Sequence[Mapping[str, Any]], filed: Optional[float], days: int, count: str) -> tuple[Reading, Optional[float]]:
    """期限の無い保存が直近の期間に増えた量の割合（%）と、割った元の量（起票したときの量 `filed`。無ければ期間の初めの量）。"""
    paired = [one for one in rows if "now" in one and "last" in one]
    start = sum(one["last"] for one in paired)
    before = start if filed is None else filed
    if not paired or before <= 0:
        return Reading(None, ("比べる期間の初めの量が無い",)), None
    grown = round((sum(one["now"] for one in paired) - start) / before * 100, 1)
    base = "期間の初めの量" if filed is None else "起票したときの期間の初めの量"
    return Reading(grown, (f"直近 {days} 日に増えた量は、{base}の {grown:+g}%", count)), before


def _gone_part(name: str, asked: Asked) -> Part:
    """続きを見ている行のうち、測りの結果から無くなったもの。消したか直したとみなし、値を 0 にする。"""
    kind, _, label = name.partition("/")
    return _named_part(kind, label, Reading(0, ("当てはまる資源が、測りの結果から無くなった",)), asked)


# --- AI に聞く -------------------------------------------------------------------


def advice_prompt(_main: Path, row: Mapping[str, Any]) -> str:
    """超えた行 `row` について、AI に見立てさせる指示。資源の名前は、リポジトリの中の定義を探すためにだけ渡す。"""
    return contracts.load_text(PROMPT).format(
        name=row["label"],
        evidence="\n".join(f"  - {line}" for line in row["evidence"]),
        resources="\n".join(f"  - {name}" for name in row["names"]) or "  - （測りの結果に名前が無い）",
    )


def advice_lines(answer: Mapping[str, Any]) -> list[str]:
    """AI の回答を、Issue の本文の行にする。"""
    plans = [f"- {on_one_line(one['what'])}: {on_one_line(one['how'])}" for one in answer["plans"]]
    lost = [f"- {on_one_line(one)}" for one in answer["irreversible"]]
    return [
        *("## 原因の見立て", "", on_one_line(answer["cause"]), ""),
        *("## 減らす案", "", *plans, ""),
        *("## 消すと戻せないもの", "", *(lost or ["- （見つからなかった。消す前に、中身とバックアップを確かめる）"]), ""),
    ]
