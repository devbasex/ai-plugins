"""Vision への提案の材料（#7960）: Vision を文に分け、実績の数値・利用の記録・今の機能の一覧を、AI に渡す文と根拠を照らす表にする。

集めるのは `proposal_run.RealOutside` で、ここは git・GitHub・ファイルを読まない。数値の名前の表（`METRICS`）は、提案の根拠と測り方に使う。
材料が足りなくても提案は作り、足りないものは `missing` に残してリクエストに添える。
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, NamedTuple, Optional

from ndf.adapters import run_log
from ndf.core import issue_body, json_pointer
from ndf.domains.queue import discover_materials
from ndf.domains.run import report

VISION_HEADING = "## Vision"
# 材料の設定の場所（足りない材料の知らせにも、この名前で書く）
USAGE, MARKET, ENVIRONMENT = "materials.needs.usage", "materials.needs.market", "materials.seeds.environment"
UNUSED = "workflow.health.items.unused-features"
APPROVALS, ANSWERS, UNUSED_COUNT = "approval_answers", "ask_answers", "unused_features"
# 数値の名前 → 人が読む名前。`ndf run --report` の週ごとの数値に、人が回答した回数と使われない機能の数を足したもの
METRICS = {
    **report.WEEKLY_NAMES,
    APPROVALS: "ndf run の承認に回答した回数",
    ANSWERS: "ndf ask の質問に人が回答した回数",
    UNUSED_COUNT: "使われない機能の数",
}
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
# 材料の数値の期待する値の形。数の後ろに、向きと、かっこの中の添え書きを書ける
AT_MOST, AT_LEAST = "以下", "以上"
_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
_GOAL = re.compile(rf"({_NUMBER.pattern})\s*({AT_MOST}|{AT_LEAST})?\s*(?:（[^）]*）)?")
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_SENTENCE_END = re.compile(r"(?<=[。！？])(?![」』）])\s*|(?<=[.!?])\s+")


class Sentence(NamedTuple):
    """Vision の文 1 つ。`number` は 1 からの番号。"""

    number: int
    text: str

    def mark(self) -> dict[str, str]:
        """文が後で変わっても、どれだったか分かる目印（要約値と先頭の 40 文字）。"""
        return {"digest": hashlib.sha256(self.text.encode()).hexdigest()[:12], "head": self.text[:40]}


class Missing(NamedTuple):
    """足りない材料。`setting` は設定すれば足りるときのキー（設定では足りなければ None）。"""

    name: str
    setting: Optional[str]
    why: str


class Target(NamedTuple):
    """外の変化を調べる相手（市場の製品か、法令や OS などの環境）。"""

    name: str
    url: Optional[str]
    viewpoints: tuple[str, ...]


@dataclass(frozen=True)
class Materials:
    """1 回の材料。`metrics` は数値の名前 → 値、`usage` は利用の記録の名前 → 出力、`features` は今の機能の一覧、`unused` は使われない機能の行。"""

    metrics: dict[str, float] = field(default_factory=dict)
    usage: dict[str, str] = field(default_factory=dict)
    features: tuple[str, ...] = ()
    unused: tuple[str, ...] = ()
    missing: tuple[Missing, ...] = ()
    targets: tuple[Target, ...] = ()

    def states(self, source: str, said: str) -> bool:
        """材料 `source` に値 `said` があるか（提案の根拠が、渡した材料のとおりか）。"""
        if source in self.metrics:
            return same_number(said, self.metrics[source])
        said = said.strip()
        # 「3」が「1234」の中の字に当たらないように、数字の続きでない所だけを見る
        found = rf"(?<![\d.,]){re.escape(said)}(?!\d|[.,]\d)"
        return bool(said) and source in self.usage and re.search(found, self.usage[source]) is not None


def vision_sentences(mvv: str) -> Optional[list[Sentence]]:
    """MVV の本文 `mvv` の Vision の章を文に分けたもの（箇条書きの項目と段落を、句点で分ける）。章が無ければ None。"""
    section = issue_body.section_text(_COMMENT.sub("", mvv), VISION_HEADING)
    if section is None:
        return None
    blocks = [""]
    for line in section.splitlines():
        if not line.strip() or line.startswith("#"):
            blocks.append("")
        elif _BULLET.match(line):
            blocks.append(_BULLET.sub("", line).strip())
        else:
            blocks[-1] = f"{blocks[-1]} {line.strip()}".strip()
    texts = [text.strip() for block in blocks for text in _SENTENCE_END.split(block) if text.strip()]
    return [Sentence(number, text) for number, text in enumerate(texts, 1)]


def plain_number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def same_number(said: str, value: float) -> bool:
    """`said`（桁の区切りの `,` があってもよい）が数 `value` と同じか。"""
    try:
        return math.isclose(float(said.strip().replace(",", "")), value, rel_tol=1e-6)
    except ValueError:  # noqa: NDF401 利用者の入力: AI の書いた値が数でなければ、同じ数ではない
        return False


class Goal(NamedTuple):
    """材料の数値の期待する値。`at_most` なら `value` 以下、そうでなければ以上になれば、期待した変化が出たとする。"""

    value: float
    at_most: bool

    def met_by(self, measured: float) -> bool:
        return measured <= self.value if self.at_most else measured >= self.value


def goal_of(now: str, to: str) -> Optional[Goal]:
    """提案の時の値 `now` と期待する値 `to`（数だけか、`以下`・`以上` を添えた数）から読む、期待する値。数でないか、今と同じ値で
    向きが分からなければ None。"""
    found, before = _GOAL.fullmatch(to.strip()), _NUMBER.fullmatch(now.strip())
    if found is None or before is None:
        return None
    value, was = (float(text.replace(",", "")) for text in (found[1], before[0]))
    if found[2] is None and value == was:
        return None
    return Goal(value, value < was if found[2] is None else found[2] == AT_MOST)


def recent_metrics(
    items: Sequence[Mapping[str, Any]], approved: Sequence[str], answered: Sequence[str], unused: Optional[float], now: datetime, days: int
) -> dict[str, float]:
    """直近 `days` 日の数値（値の無いものは入れない）。`items` は `ndf run` の記録の行（週しか持たないので、`days` 日前の入る週から数える）、
    `approved` と `answered` は承認と質問に回答した時刻。"""
    since = now - timedelta(days=days)
    recent = _recent_medians(items, since)
    found = {
        **{name: recent[name] for name in report.WEEKLY_NAMES},
        APPROVALS: _since(approved, since),
        ANSWERS: _since(answered, since),
        UNUSED_COUNT: unused,
    }
    return {name: value for name, value in found.items() if value is not None}


def _recent_medians(items: Sequence[Mapping[str, Any]], since: datetime) -> dict[str, Any]:
    first = report.week_of(since.isoformat())
    return report.medians([i for i in items if i["week"] and i["week"] >= first])


def merged_count(items: Sequence[Mapping[str, Any]], now: datetime, days: int) -> int:
    """`recent_metrics` が数値を出すのに使った、マージまで終わった Issue の数。"""
    return int(_recent_medians(items, now - timedelta(days=days))["merged"])


def _since(times: Sequence[str], since: datetime) -> int:
    return sum(datetime.fromisoformat(at) >= since for at in times)


def missing_metrics(metrics: Mapping[str, float]) -> list[Missing]:
    """値の無い数値。使われない機能の数は、設定で足せる。"""
    lacking = [name for name in METRICS if name not in metrics]
    return [
        Missing(METRICS[name], f"{UNUSED}.file", "数えたファイルの場所が設定に無いか、ファイルが無いか読めない")
        if name == UNUSED_COUNT
        else Missing(METRICS[name], None, "直近の開発の記録に値が無い")
        for name in lacking
    ]


def usage_commands(project: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[Missing]]:
    """設定の利用統計を出すコマンドのうち、集計だけを出すもの（`scope.aggregate_only` が真）と、読まないものの理由。"""
    rows = json_pointer.value_of(project, "/materials/needs/usage", [])
    if not rows:
        return [], [Missing("使われ方", USAGE, "設定が無い")]
    read = [row for row in rows if row["scope"]["aggregate_only"]]
    skipped = [
        Missing(f"使われ方（{r['name']}）", USAGE, "集計だけを出すと決めていない（scope.aggregate_only）") for r in rows if r not in read
    ]
    return read, skipped


def usage_results(rows: Sequence[Mapping[str, Any]], results: Sequence[Mapping[str, Any]]) -> tuple[dict[str, str], list[Missing]]:
    """コマンド `rows` の結果 `results`（同じ順）から、伏せ字を通した出力と、読めなかったものの理由。"""
    usage, missing = {}, []
    for row, got in zip(rows, results):
        if got["code"] != 0:
            missing.append(Missing(f"使われ方（{row['name']}）", USAGE, f"コマンドが終了コード {got['code']} で終わった"))
            continue
        text = str(got["output"])
        for mask in row["scope"]["mask"] if "mask" in row["scope"] else ():
            text = re.sub(mask, "***", text)
        usage[str(row["name"])] = run_log.redact_output(text)[-discover_materials.MEASURE_CHARS :]
    return usage, missing


def outside_targets(project: Mapping[str, Any]) -> tuple[list[Target], list[Missing]]:
    """設定の市場と環境の相手と、設定の無いもの。"""
    found, missing = [], []
    for name, key in (("市場の変化", MARKET), ("法令や OS などの環境の変化", ENVIRONMENT)):
        rows = json_pointer.value_of(project, f"/{key.replace('.', '/')}", [])
        found += [Target(str(r["name"]), r.get("url"), tuple(r["viewpoints"] if "viewpoints" in r else ())) for r in rows]
        missing += [] if rows else [Missing(name, key, "設定が無い")]
    return found, missing


def materials_text(got: Materials, changes: Sequence[Mapping[str, str]], days: int) -> str:
    """提案を作る AI に渡す材料の文。`changes` は外の変化（`what`・`url`）。"""
    parts = [f"- 数値（直近 {days} 日。根拠の source にはこの名前を書く）:"]
    parts += [f"  - {name} = {plain_number(value)}（{METRICS[name]}）" for name, value in got.metrics.items()]
    parts += ["- 今の機能の一覧:", *(f"  - {name}" for name in got.features)]
    parts += ["- 使われない機能の記録:", *(f"  - {line}" for line in got.unused)] if got.unused else []
    parts += [f"- 利用の記録 {name}:\n```\n{text}\n```" for name, text in got.usage.items()]
    parts += ["- 外の変化:", *(f"  - {c['what']}（{c['url']}）" for c in changes)] if changes else []
    parts += ["- 足りない材料:", *(f"  - {m.name}: {m.why}" for m in got.missing)] if got.missing else []
    return "\n".join(parts)
