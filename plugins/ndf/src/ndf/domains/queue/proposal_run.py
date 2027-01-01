"""提案の回（`ndf discover --aspect vision`。#7960。設計は issues/7895/design.md）: Vision の文ごとに実績との差を見て、根拠のそろった提案を残す。

人へのリクエストも起票もせず、残った提案と、調べられなかった Vision の文と、足りない材料を、リクエストの材料として結果の metrics の `KEY` に返す。
工程はここが進め、AI を呼ぶのは次の 3 か所だけにする。どの AI の前にも秒と費用の上限（`LIMIT`）を見て、当たっていればそこでやめる。

| # | すること | 担う所 |
| --- | --- | --- |
| 1 | MVV と Vision の章・提案の台帳・開いている Issue と PR を読む。無いか読めなければ AI を呼ばずに終える | スクリプト |
| 2 | 材料を集める（`proposal_materials`）。市場か環境の設定があれば、外の変化を調べさせる | スクリプト・AI（Web を読む Tool だけ） |
| 3 | Vision の文ごとの差と、提案を返させる。差の行が 1 文でも足りない回答は受けない | AI（手元を読む Tool だけ） |
| 4 | 項目の欠けた提案・差の分からない文からの提案・断った提案とキーが同じ提案を落とす | スクリプト |
| 5 | 残った提案の根拠と、断った提案・Issue・PR との重なりを、別の会話で確かめさせる | AI（手元を読む Tool だけ） |
| 6 | 効き目の無かったもの（`ineffective`）ごとに、AI の提案が残らなければ、スクリプトが提案の台帳の値から組んだ消す提案を使う（#7962） | スクリプト |
| 7 | 効き目の無かったものを直すか消す提案（`origin`）を先に、次に差の大きい順に、上限の件数まで選ぶ | スクリプト |
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import unicodedata
import uuid
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Protocol

from ndf import contracts
from ndf.adapters.git import GitError
from ndf.contracts import limits, result
from ndf.core import json_pointer, places, settings, tracker
from ndf.domains import tickets
from ndf.domains.ask import files, store
from ndf.domains.backlog import issues_gh, issues_redmine
from ndf.domains.queue import discover_run, health, health_unused_features
from ndf.domains.queue import proposal_ledger as ledgers
from ndf.domains.queue import proposal_materials as materials_of
from ndf.domains.queue.discover_run import Budget
from ndf.domains.queue.proposal_materials import Materials, Missing, Sentence, Target
from ndf.domains.run import debt, outcome, ref_notes, remeasure, report, reverts, skill_files, trackers
from ndf.domains.run.ai import Failed, Launch, call_ai
from ndf.domains.run.spend import Spend

# 結果の metrics のキーと、1 回の上限
KEY = "proposals"
LIMIT = "queue.proposal"
# 自動の提案の間隔の設定のキー（0 で止める）
INTERVAL = "queue.proposal_interval_seconds"
# 提案の回を選ぶ `--aspect` の値と、そのトグル（`features.<名前>`）
VISION, FEATURE = "vision", "vision_proposals"
# 外の変化を調べる AI に許す Tool。手元を読む Tool は渡さない（手元の内容が外へ出る道を作らない）
WEB_TOOLS = "WebSearch,WebFetch"
OUTSIDE_PROMPT, OUTSIDE_SCHEMA = "workflow/discover/outside.md", "workflow/discover/outside.schema.json"
PROPOSE_PROMPT, PROPOSE_SCHEMA = "workflow/discover/propose.md", "workflow/discover/propose.schema.json"
JUDGE_PROMPT, JUDGE_SCHEMA = "workflow/discover/judge.md", "workflow/discover/judge.schema.json"
# 提案の種類（足す・変える・減らす・消す）
KINDS = (*_, REMOVE) = tuple(contracts.load_schema(PROPOSE_SCHEMA)["properties"][KEY]["items"]["properties"]["kind"]["enum"])
# 提案の項目の名前: 効く Vision の文の番号・代わりにやめるもの
SENTENCE, REPLACES = "sentence", "replaces"
# スクリプトが組んだ提案か（偽なら AI が作った）
BY_SCRIPT = "by_script"
# 差の大きさ（大きい順）と、実績が無くて分からない差（最後の 1 つ）
(*GAPS, UNKNOWN) = contracts.load_schema(PROPOSE_SCHEMA)["properties"]["gaps"]["items"]["properties"]["gap"]["enum"]
# 確かめの AI に渡す、1 件の提案の検索で当たった閉じた Issue の数と、材料を集めるコマンドに使ってよい残りの秒の割合
CLOSED_SHOWN, GATHER_SHARE = 10, 0.25
# AI を呼ばずに終える理由
NO_MVV = f"{skill_files.mvv_file()} が無い"
NO_VISION = f"{skill_files.mvv_file()} に文のある `{materials_of.VISION_HEADING}` の章が無い"
# 提案を落とす理由の決まった語（結果の `dropped_counts` はこの語で数える）
LACKING, UNKNOWN_GAP, DECLINED, DUPLICATE = "欠けた", "差が分からない文からの提案", "断った提案と同じ", "重なる"
UNPROVEN, NOT_AGAIN, OVER_LIMIT, OVER_COUNT = (
    "確かめで成り立たない",
    "後での提案が見直しで残らなかった",
    "上限に当たって確かめていない",
    "件数の上限を超えた",
)
REASONS = (LACKING, UNKNOWN_GAP, DECLINED, DUPLICATE, UNPROVEN, NOT_AGAIN, OVER_LIMIT, OVER_COUNT)
# 重なりを照らす相手の ID の頭（番号か提案の ID が続く）
ISSUE, PULL, REFUSED = "issue:", "pull:", "declined:"
# 読めなければ AI を呼ばずに終える失敗
_UNREAD = (*trackers.FAILURES, GitError, ref_notes.NoteError)


class Outside(discover_run.HasLine, Protocol):
    """提案の回の外の口。テストは差し替える。"""

    def mvv_text(self) -> Optional[str]: ...

    def ledger(self) -> ledgers.Ledger: ...

    def open_items(self) -> list[dict[str, str]]: ...

    def gather(self, seconds: float) -> Materials: ...

    def has_place(self, place: str) -> bool: ...

    def environments(self) -> list[str]: ...

    def closed_matches(self, words: Sequence[str]) -> list[dict[str, str]]: ...

    def ask_outside(self, targets: Sequence[Target], seconds: float) -> tuple[list[dict[str, str]], Spend]: ...

    def ask_proposals(self, given: Mapping[str, str], seconds: float) -> tuple[dict[str, Any], Spend]: ...

    def ask_judge(
        self, candidates: Sequence[Mapping[str, Any]], known: Sequence[Mapping[str, str]], seconds: float
    ) -> tuple[list[dict[str, Any]], Spend]: ...


@dataclass
class Turn:
    """1 回の途中の値。`gaps` は Vision の文の番号 → 差の行。"""

    budget: Budget
    stopped: Optional[str] = None  # AI を呼ばずに終えた理由
    errors: list[str] = field(default_factory=list)
    dropped: list[dict[str, str]] = field(default_factory=list)
    missing: list[Missing] = field(default_factory=list)
    sentences: list[Sentence] = field(default_factory=list)
    gaps: dict[int, dict[str, Any]] = field(default_factory=dict)
    changes: list[dict[str, str]] = field(default_factory=list)
    kept: list[dict[str, Any]] = field(default_factory=list)

    def drop(self, title: str, reason: str) -> None:
        self.dropped.append({"title": title, "reason": reason})

    def is_over(self, what: str) -> bool:
        """上限に当たったか。当たっていれば、呼ばなかったもの `what` を残す。"""
        over = self.budget.over()
        if over is not None:
            self.errors.append(f"{what}（{over}に当たった）")
        return over is not None


def proposal_budget() -> Budget:
    """上限の設定（`queue.proposal`）の 1 回の上限。"""
    return Budget(int(limits.value(LIMIT, "count")), limits.seconds(LIMIT), limits.value(LIMIT, "usd"))


def measured_days() -> int:
    """実績を数える直近の日数。効き目を測り直すまでの日数と同じにする。"""
    return int(limits.value(discover_run.REMEASURE, "count"))


def proposal_interval(main: Path, environ: Mapping[str, str]) -> float:
    """リポジトリ `main` の、前の回から次の自動の提案までの秒（設定 `INTERVAL`。書いていなければ上限の設定の値）。0 は自動の提案を止める。"""
    found = settings.Settings(main, main, environ).resolve(INTERVAL)
    return limits.value(LIMIT, "interval") if found.scope == settings.DEFAULT else float(found.value)


def read_vision(mvv: Optional[str]) -> tuple[list[Sentence], Optional[str]]:
    """MVV の本文 `mvv`（無ければ None）の Vision の文と、提案を作れない理由（作れるなら None）。"""
    found = None if mvv is None else materials_of.vision_sentences(mvv)
    return (found, None) if found else ([], NO_MVV if mvv is None else NO_VISION)


def measure_row(proposal: Mapping[str, Any]) -> Optional[str]:
    """提案の効き目を、リリースから決めた日数の後に測る `check:` の行の文。行にできない環境の名前なら None。"""
    measure, change = proposal["measure"], proposal["expected_change"]
    metric = measure["metric"]
    environment = measure["environment"] if metric is None else remeasure.RECORDS
    how = measure["how"] if metric is None else f"{materials_of.METRICS[metric]}（{metric}）"
    return remeasure.expected_text(environment, how, (change["now"], change["to"]), measured_days())


def propose(outside: Outside, by: str, budget: Budget) -> dict[str, Any]:
    """提案の回を 1 回流し、結果 JSON を返す。`by` は呼び手（`human` か `plan`）。"""
    turn = Turn(budget)
    turn.sentences, turn.stopped = read_vision(outside.mvv_text())
    if turn.stopped:
        return _ended(turn, by)
    try:
        ledger, opened = outside.ledger(), outside.open_items()
    except _UNREAD as exc:  # 外部コマンド: 重なりを照らせない回は、AI を呼ばずに終える
        turn.stopped = f"提案の台帳か、開いている Issue と PR を読めない（{type(exc).__name__}: {exc}）"
        return _ended(turn, by)
    if waiting := ledger.in_state(ledgers.State.ASKED):
        turn.stopped = f"回答を待っている提案が {len(waiting)} 件ある"
        return _ended(turn, by)
    materials = outside.gather(budget.left() * GATHER_SHARE)
    turn.missing = list(materials.missing)
    _look_outside(outside, materials.targets, turn)
    answer = _ask_proposals(outside, materials, ledger, turn)
    candidates = _drop_lacking(outside, answer, materials, ledger, turn)
    passed = _judge(outside, [*candidates, *_removals(materials, ledger, turn)], ledger, opened, turn)
    turn.kept = _pick_best(_without_covered(passed), turn)
    return _ended(turn, by)


def _look_outside(outside: Outside, targets: Sequence[Target], turn: Turn) -> None:
    """市場か環境の設定があるときだけ、外の変化を調べさせる。出典の URL の無い変化は受けない。調べられなければ、足りない材料にして続ける。"""
    if not targets or turn.is_over("外の変化を調べていない"):
        return
    try:
        changes, spent = outside.ask_outside(targets, turn.budget.left())
    except Failed as exc:
        turn.budget.spent += exc.spent
        turn.missing.append(Missing("外の変化", None, f"調べられなかった: {exc.reason}"))
        return
    turn.budget.spent += spent
    turn.changes = [c for c in changes if c["what"].strip() and re.match(r"https?://\S+$", c["url"].strip())]


def _ask_proposals(outside: Outside, materials: Materials, ledger: ledgers.Ledger, turn: Turn) -> list[dict[str, Any]]:
    """Vision の文ごとの差と提案を返させ、差を `turn.gaps` に残して提案を返す。差の行が 1 文でも足りない回答は受けない。"""
    if turn.is_over("提案を作っていない"):
        return []
    given = {
        "vision": "\n".join(f"{s.number}. {s.text}" for s in turn.sentences),
        "gathered": materials_of.materials_text(materials, turn.changes, measured_days()),
        "testbeds": ", ".join(outside.environments()) or "設定に無い（verify.environments）",
        **{
            state: _ledger_rows(ledger.in_state(state))
            for state in (ledgers.State.LATER, ledgers.State.INEFFECTIVE, ledgers.State.DECLINED)
        },
    }
    try:
        answer, spent = outside.ask_proposals(given, turn.budget.left())
    except Failed as exc:
        turn.budget.spent += exc.spent
        turn.errors.append(f"提案を作れない: {exc.reason}")
        return []
    turn.budget.spent += spent
    numbers = sorted(row[SENTENCE] for row in answer["gaps"])
    if numbers != [s.number for s in turn.sentences]:
        turn.errors.append("Vision の文ごとの差がそろっていない回答を受けなかった")
        return []
    turn.gaps = {row[SENTENCE]: _settled_gap(row) for row in answer["gaps"]}
    return list(answer["proposals"])


def _ledger_rows(proposals: Sequence[ledgers.Proposal]) -> str:
    """AI に渡す、提案の台帳の提案の行。"""
    keys = ("id", "title", "kind", "vision", "measure", "issue")
    rows = [{**{k: v for k, v in asdict(p).items() if k in keys}, "reason": p.reason} for p in proposals]
    return json.dumps(rows, ensure_ascii=False)


def _settled_gap(row: Mapping[str, Any]) -> dict[str, Any]:
    """差の行。実績かその出所の無い文の差は「分からない」とする。"""
    known = row["actual"].strip() and row["source"].strip()
    return {**row, "gap": row["gap"] if known else UNKNOWN}


# --- 欠けた提案を落とす ---


def proposal_key(proposal: Mapping[str, Any]) -> str:
    """重なりを見分けるキー: 種類と、対象の機能の名前を正規化したもの。"""
    name = re.sub(r"[\W_]+", "-", unicodedata.normalize("NFKC", proposal["target"]).casefold()).strip("-")
    return f"{proposal['kind']}|{name}"


@dataclass(frozen=True)
class Basis:
    """提案の項目を照らす相手。"""

    outside: Outside
    materials: Materials
    urls: frozenset[str]
    sentences: frozenset[int]


def _has_vision(proposal: Mapping[str, Any], basis: Basis) -> bool:
    return proposal["vision"][SENTENCE] in basis.sentences and bool(proposal["vision"]["how"].strip())


def _has_grounds(proposal: Mapping[str, Any], basis: Basis) -> bool:
    """根拠が 1 つ以上あり、どれも確かにあるか（ファイルの行・渡した材料の値・調べた出典の URL）。"""
    holds: dict[str, Callable[[str, str], bool]] = {
        "file_line": lambda _source, text: discover_run.line_exists(text, basis.outside),
        "value": basis.materials.states,
        "url": lambda _source, text: text in basis.urls,
    }
    grounds = proposal["grounds"]
    return bool(grounds) and all(holds[g["kind"]](g["source"], g["text"].strip()) for g in grounds)


def _has_expected(proposal: Mapping[str, Any], basis: Basis) -> bool:
    """今の値といくつになるかがあるか。材料の数値で測るなら、今の値が材料の値と同じで、いくつになるかを後から数で比べられるか。"""
    now, to, metric = proposal["expected_change"]["now"], proposal["expected_change"]["to"], proposal["measure"]["metric"]
    values = basis.materials.metrics
    if not (now.strip() and to.strip()):
        return False
    return metric not in values or (materials_of.same_number(now, values[metric]) and materials_of.goal_of(now, to) is not None)


def _has_measure(proposal: Mapping[str, Any], basis: Basis) -> bool:
    """測り方が、値のある材料の数値の名前か、設定にある環境と手順か。"""
    measure = proposal["measure"]
    if measure["metric"] is not None:
        return measure["metric"] in basis.materials.metrics
    if measure["environment"] not in basis.outside.environments() or not measure["how"].strip():
        return False
    # 今の値といくつになるかが空の提案は、「期待する変化」が欠けたものとして落とす
    return not _has_expected(proposal, basis) or measure_row(proposal) is not None


def _has_size(proposal: Mapping[str, Any], _basis: Basis) -> bool:
    return all(isinstance(proposal["size"][name], int) for name in ("added", "removed", "issues"))


def _has_replaced(proposal: Mapping[str, Any], basis: Basis) -> bool:
    """代わりにやめるものがあり、どれも場所がリポジトリにあるか。"""
    rows = proposal[REPLACES]
    return bool(rows) and all(r["what"].strip() and basis.outside.has_place(r["place"].strip()) for r in rows)


# 提案に要る項目の名前 → そろっているか
ITEMS: dict[str, Callable[[Mapping[str, Any], Basis], bool]] = {
    "題と対象": lambda proposal, _basis: bool(proposal["title"].strip() and proposal_key(proposal).partition("|")[2]),
    "効く Vision の文": _has_vision,
    "根拠": _has_grounds,
    "期待する変化": _has_expected,
    "測り方": _has_measure,
    "作る量の見込み": _has_size,
    "代わりにやめるもの": _has_replaced,
}


def _drop_lacking(
    outside: Outside, proposals: Sequence[dict[str, Any]], materials: Materials, ledger: ledgers.Ledger, turn: Turn
) -> list[dict[str, Any]]:
    """項目の欠けた提案・差の分からない文からの提案・断った提案とキーが同じ提案・この回で 2 つ目の提案を落とし、残りに ID と順位の材料を付ける。"""
    basis = Basis(outside, materials, frozenset(c["url"].strip() for c in turn.changes), frozenset(turn.gaps))
    declined = {p.key for p in ledger.in_state(ledgers.State.DECLINED)}
    later = ledger.in_state(ledgers.State.LATER)
    origins = {p.id: p.origin for p in later}  # 直すか消す提案は、後でにした後も元の Issue を持ち続ける
    failed = {p.issue for p in ledger.in_state(ledgers.State.INEFFECTIVE)} | set(origins.values()) - {None}
    kept: dict[str, dict[str, Any]] = {}
    for proposal in proposals:
        key = proposal_key(proposal)
        again = _later_id(proposal, later)
        reason = _drop_reason(proposal, basis, declined, turn)
        if reason is None and (key in {k["key"] for k in kept.values()} or again in kept):
            reason = f"{DUPLICATE}（この回のほかの提案）"
        if reason is not None:
            turn.drop(proposal["title"], reason)
            continue
        ident = again or uuid.uuid4().hex[:12]
        origin = proposal["origin"] or origins.get(ident)
        named = {**proposal, "id": ident, "key": key, "later": again is not None, "origin": origin}
        kept[ident] = _with_rank_facts(named, materials, failed, turn)
    if turn.gaps:  # 提案を受けた回だけ
        _drop_not_again(proposals, kept, ledger, turn)
    return list(kept.values())


def _later_id(proposal: Mapping[str, Any], later: Iterable[ledgers.Proposal]) -> Optional[str]:
    """提案が、後でにした提案 `later` のどれかを見直したものなら、その ID。"""
    ids = {p.key: p.id for p in later}
    return proposal["later"] if proposal["later"] in ids.values() else ids.get(proposal_key(proposal))


def _drop_reason(proposal: Mapping[str, Any], basis: Basis, declined: Collection[str], turn: Turn) -> Optional[str]:
    """提案 1 件だけを見て落とす理由。残すなら None。`declined` は断った提案のキー。"""
    lacking = [name for name, holds in ITEMS.items() if not holds(proposal, basis)]
    if lacking:
        return f"{LACKING}（{'・'.join(lacking)}）"
    if turn.gaps[proposal["vision"][SENTENCE]]["gap"] == UNKNOWN:
        return UNKNOWN_GAP
    return DECLINED if proposal_key(proposal) in declined else None


def _with_rank_facts(proposal: Mapping[str, Any], materials: Materials, failed: Collection[Optional[int]], turn: Turn) -> dict[str, Any]:
    """順位の材料（差・元の Issue・費用の見込み・Vision の文）を付けた提案。`failed` は効き目の無かった Issue の番号。"""
    number = proposal["vision"][SENTENCE]
    # 効き目の無かった記録の無い番号と、足すだけの提案には、元の Issue との重なりを除かない
    origin = proposal["origin"] if proposal["origin"] in failed and proposal["kind"] != "add" else None
    return {
        **proposal,
        "gap": turn.gaps[number]["gap"],
        "origin": origin,
        BY_SCRIPT: False,
        "size": {**proposal["size"], "usd": _usd(proposal, materials)},
        "vision": {**proposal["vision"], **turn.sentences[number - 1].mark()},
    }


def _drop_not_again(proposals: Sequence[Mapping[str, Any]], kept: Collection[str], ledger: ledgers.Ledger, turn: Turn) -> None:
    """後でにした提案のうち、この回に返らなかったものを、落としたものに残す。`kept` は残した提案の ID。"""
    returned = {*kept, *(p["later"] for p in proposals)}
    keys = {proposal_key(p) for p in proposals}
    for old in ledger.in_state(ledgers.State.LATER):
        if old.id not in returned and old.key not in keys:
            turn.drop(old.title, NOT_AGAIN)


# --- 効き目の無かったものを消す提案を組む（#7962） ---


def _removals(materials: Materials, ledger: ledgers.Ledger, turn: Turn) -> list[dict[str, Any]]:
    """効き目の無かったものごとの、スクリプトが組む消す提案。断った提案とキーが同じものは組まない。"""
    declined = {p.key for p in ledger.in_state(ledgers.State.DECLINED)}
    found = [_removal(p, materials, turn) for p in ledger.in_state(ledgers.State.INEFFECTIVE) if p.issue is not None]
    return [got for got in found if got["key"] not in declined]


def _removal(failed: ledgers.Proposal, materials: Materials, turn: Turn) -> dict[str, Any]:
    """効き目の無かった提案 `failed` で入れたものを消す提案。提案の台帳の値から、同じ測り方で「今より悪くならない」ことを期待する。"""
    target, measure = failed.key.partition("|")[2], failed.measure
    sentence = next((s for s in turn.sentences if s.mark()["digest"] == failed.vision["digest"]), None)
    number = None if sentence is None else sentence.number
    proposal = {
        "id": uuid.uuid4().hex[:12],
        "title": f"効き目の無かった変更「{failed.title}」を消す",
        "kind": REMOVE,
        "target": target,
        "vision": {SENTENCE: number, "how": "効き目の無いものを残さず、量を減らす", **failed.vision},
        **_kept_measure(failed, materials),
        "measure": {k: measure[k] for k in ("metric", "environment", "how")},
        "size": {"added": 0, "removed": None, "issues": 1},
        REPLACES: [{"what": f"「{failed.title}」で入れたもの", "place": f"Issue #{failed.issue} の変更"}],
        "origin": failed.issue,
        "later": False,
        "gap": turn.gaps[number]["gap"] if number in turn.gaps else UNKNOWN,
        BY_SCRIPT: True,
    }
    return {**proposal, "key": proposal_key(proposal), "size": {**proposal["size"], "usd": _usd(proposal, materials)}}


def _kept_measure(failed: ledgers.Proposal, materials: Materials) -> dict[str, Any]:
    """消す提案の根拠（効き目を測った結果）と、期待する変化（今より悪くならない）。"""
    measure, no_worse = failed.measure, "今より悪くならない"
    metric, goal = measure["metric"], materials_of.goal_of(measure["now"], measure["to"])
    measured = failed.events[-1].get("value")
    if metric is None or goal is None or measured is None:
        ground = {"kind": "value", "source": f"Issue #{failed.issue} の確かめの結果", "text": "期待した変化が出なかった"}
        return {"grounds": [ground], "expected_change": {"now": measure["now"], "to": no_worse}}
    now = materials_of.plain_number(materials.metrics[metric] if metric in materials.metrics else measured)
    word = materials_of.AT_MOST if goal.at_most else materials_of.AT_LEAST
    ground = {"kind": "value", "source": metric, "text": materials_of.plain_number(measured)}
    return {"grounds": [ground], "expected_change": {"now": now, "to": f"{now} {word}（{no_worse}）"}}


def _without_covered(passed: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """確かめに残った提案から、同じ元の Issue への AI の提案があるときの、スクリプトが組んだ消す提案を除いたもの。"""
    covered = {p["origin"] for p in passed if not p[BY_SCRIPT]}
    return [p for p in passed if not p[BY_SCRIPT] or p["origin"] not in covered]


def _usd(proposal: Mapping[str, Any], materials: Materials) -> Optional[float]:
    """費用の見込み（Issue の数 × 直近の費用の中央値）。費用の記録が無ければ None。"""
    median = materials.metrics.get("usd_median")
    return None if median is None else round(proposal["size"]["issues"] * median, 2)


# --- 根拠と重なりを確かめる ---


def _judge(
    outside: Outside, candidates: Sequence[dict[str, Any]], ledger: ledgers.Ledger, opened: Sequence[Mapping[str, str]], turn: Turn
) -> list[dict[str, Any]]:
    """残った提案の根拠と重なりを別の会話で確かめさせ、成り立ち、重ならないものだけを返す。"""
    if not candidates:
        return []
    shown, closed = [], {}
    try:
        for i, c in enumerate(candidates):
            matches = outside.closed_matches((c["target"], c["title"]))
            closed |= {m["id"]: m for m in matches}
            shown.append({"index": i, **{k: c[k] for k in _JUDGED}})
    except trackers.FAILURES as exc:  # 外部コマンド: 閉じた Issue と照らせない提案は返さない
        turn.errors.append(f"閉じた Issue を検索できない（{type(exc).__name__}: {exc}）")
        return _drop_all(candidates, UNPROVEN, turn)
    if turn.is_over("提案を確かめていない"):
        return _drop_all(candidates, OVER_LIMIT, turn)
    declined = [
        {"id": f"{REFUSED}{p.id}", "title": p.title, "reason": p.reason or "理由の記入なし"}
        for p in ledger.in_state(ledgers.State.DECLINED)
    ]
    try:
        verdicts, spent = outside.ask_judge(shown, [*opened, *closed.values(), *declined], turn.budget.left())
    except Failed as exc:
        turn.budget.spent += exc.spent
        turn.errors.append(f"提案を確かめられない: {exc.reason}")
        return _drop_all(candidates, UNPROVEN, turn)
    turn.budget.spent += spent
    by_index = {v["index"]: v for v in verdicts}
    passed = []
    for i, candidate in enumerate(candidates):
        reason = _overlap_reason(candidate, by_index.get(i), {o["id"] for o in opened})
        if reason is None:
            passed.append({**candidate, "check": by_index[i]["reason"]})
        else:
            turn.drop(candidate["title"], reason)
    return passed


# 確かめの AI に見せる提案の項目
_JUDGED = ("title", "kind", "target", "vision", "grounds", "expected_change", "measure", "size", "replaces", "origin")


def _drop_all(candidates: Sequence[Mapping[str, Any]], reason: str, turn: Turn) -> list[dict[str, Any]]:
    for candidate in candidates:
        turn.drop(candidate["title"], reason)
    return []


def _overlap_reason(candidate: Mapping[str, Any], verdict: Optional[Mapping[str, Any]], opened: set[str]) -> Optional[str]:
    """確かめの判定で落とす理由。残すなら None。閉じている元の Issue（`origin`）との重なりだけは、落とす理由にしない。スクリプトが組んだ
    消す提案は、測った結果が根拠なので、重なりだけを見る。"""
    if verdict is None or not (verdict["holds"] or candidate[BY_SCRIPT]):
        return UNPROVEN
    own = f"{ISSUE}{candidate['origin']}"
    same = [s for s in verdict["same"] if s != own or own in opened]
    if any(s.startswith(REFUSED) for s in same):
        return DECLINED
    return f"{DUPLICATE}（{'・'.join(same)}）" if same else None


def _pick_best(passed: Sequence[dict[str, Any]], turn: Turn) -> list[dict[str, Any]]:
    """効き目の無かったものを直すか消す提案を先に、次に差の大きい順に、上限の件数まで選ぶ。"""
    ranked = sorted(passed, key=lambda p: (p["origin"] is None, (*GAPS, UNKNOWN).index(p["gap"])))
    _drop_all(ranked[turn.budget.count :], OVER_COUNT, turn)
    return ranked[: turn.budget.count]


# --- 結果 ---


def _ended(turn: Turn, by: str) -> dict[str, Any]:
    """結果 JSON。残った提案と、リクエストに添える材料（調べられなかった Vision の文・足りない材料）を返す。"""
    words = [next(w for w in REASONS if row["reason"].startswith(w)) for row in turn.dropped]
    got = {
        "by": by,
        "stopped": turn.stopped,
        "proposals": turn.kept,
        "gaps": [{**turn.gaps[s.number], "text": s.text} for s in turn.sentences if s.number in turn.gaps],
        "unexamined": [s.text for s in turn.sentences if s.number in turn.gaps and turn.gaps[s.number]["gap"] == UNKNOWN],
        "missing": [m._asdict() for m in turn.missing],
        "changes": turn.changes,
        "dropped": turn.dropped,
        "dropped_counts": dict(Counter(words)),
        "errors": turn.errors,
        "seconds": round(turn.budget.clock() - turn.budget.began, 1),
        **turn.budget.spent.fields(),
    }
    return result.result(discover_run.TOOL, result.OK, _proposals_line(got), metrics={KEY: got})


def _proposals_line(got: Mapping[str, Any]) -> str:
    """回の 1 行: 残った提案の題・落とした理由ごとの件数・調べられなかった文と足りない材料の数・秒・費用・止まった所。"""
    if got["stopped"]:
        return f"Vision への提案: 作らなかった（{got['stopped']}）"
    titles = "・".join(p["title"] for p in got["proposals"]) or "なし"
    reasons = "・".join(f"{word} {n}" for word, n in got["dropped_counts"].items())
    return (
        f"Vision への提案: {len(got['proposals'])} 件（{titles}）・落とした {len(got['dropped'])}"
        + (f"（{reasons}）" if reasons else "")
        + f"・調べられなかった Vision の文 {len(got['unexamined'])}・足りない材料 {len(got['missing'])}"
        + f"・{got['seconds']:g} 秒・{got['usd']:.2f} USD"
        + (f"。止まった所: {' / '.join(got['errors'])}" if got["errors"] else "")
    )


# --- 本物の外の口 ---


class RealOutside(discover_run.RealOutside):
    """提案の回の本物の外の口。git・GitHub・設定の読み方は課題発見と同じものを使う。"""

    def mvv_text(self) -> Optional[str]:
        path = self.main / skill_files.mvv_file()
        return path.read_text(encoding="utf-8") if path.is_file() else None

    def ledger(self) -> ledgers.Ledger:
        return ledgers.read_ledger(self.main)

    def open_items(self) -> list[dict[str, str]]:
        """開いている Issue と PR の ID と題。進行中の設計は、その PR か Issue が開いている。"""
        hub = self.hub()
        rows = [(ISSUE, debt.only_issues(self._issues().open_rows())), (PULL, hub.pages(f"/repos/{hub.repo}/pulls", {"state": "open"}))]
        return [{"id": f"{head}{r['number']}", "title": str(r["title"]), "state": "open"} for head, found in rows for r in found]

    def gather(self, seconds: float) -> Materials:
        project = self._project() or {}  # noqa: NDF501 ファイル: 読めない設定は、材料の設定が無いとして扱う
        usage, skipped = self._usage(project, seconds)
        unused = self._unused(project)
        metrics = self._metrics(self._items(), None if unused is None else unused.value)
        targets, unset = materials_of.outside_targets(project)
        missing = (*materials_of.missing_metrics(metrics), *skipped, *unset)
        return Materials(metrics, usage, tuple(self.places()), () if unused is None else unused.evidence, missing, tuple(targets))

    def measured_now(self) -> tuple[dict[str, float], int]:
        """効き目を測るための、提案の時と同じ集め方の直近の数値と、その間にマージした Issue の数（#7962）。"""
        unused = self._unused(self._project() or {})  # noqa: NDF501 ファイル: 読めない設定は、材料の設定が無いとして扱う
        items = self._items()
        metrics = self._metrics(items, None if unused is None else unused.value)
        return metrics, materials_of.merged_count(items, datetime.now(timezone.utc), measured_days())

    def _items(self) -> list[dict[str, Any]]:
        """`ndf run` の記録の行に、取り消した PR を添えたもの。"""
        return reverts.marked(outcome.recorded_rows(discover_run.discover_folder(self.main)), self.main)[0]

    def _metrics(self, items: Sequence[Mapping[str, Any]], unused: Optional[float]) -> dict[str, float]:
        folder = discover_run.discover_folder(self.main)
        approved = [a["at"] for record in report.issue_records(folder) for a in record["approvals"]]
        return materials_of.recent_metrics(items, approved, self._answered(), unused, datetime.now(timezone.utc), measured_days())

    def _answered(self) -> list[str]:
        """このリポジトリの質問に、人が回答した時刻。AI の中からの回答と、記録した所の分からない回答は数えない。"""
        folder = places.resolve("ndf-ask", self.main)
        asked = store.questions(folder, True) if folder.is_dir() else []
        answers = [q["answer"] for q in asked if q["state"] == store.ANSWERED and q["repo"] == str(self.main)]
        return [a["at"] for a in answers if a.get(files.BY_AI) is False]

    def _unused(self, project: Mapping[str, Any]) -> Optional[health.Reading]:
        """リポジトリが数えた使われない機能。見張っていなくても、ファイルの場所の設定があれば読む。"""
        chosen = json_pointer.value_of(project, f"/{materials_of.UNUSED.replace('.', '/')}", {})
        asked = health.asked_of(self.main, health.health_items()["unused-features"], {**chosen, "enabled": True})
        try:
            return None if asked is None else health_unused_features.measure_health(asked)
        except (contracts.ContractError, ValueError) as exc:  # ファイル: 読めない数は、足りない材料としてリクエストに添える
            print(f"提案: 使われない機能のファイルを読めない: {exc}", file=sys.stderr, flush=True)
            return None

    def _usage(self, project: Mapping[str, Any], seconds: float) -> tuple[dict[str, str], list[Missing]]:
        """集計だけを出す利用統計を出すコマンドの出力。見る日数は環境変数 `NDF_USAGE_DAYS` で渡す。"""
        rows, skipped = materials_of.usage_commands(project)
        commands = [
            {"name": r["name"], "command": r["command"], "env": {"NDF_USAGE_DAYS": str(r["scope"].get("days") or measured_days())}}
            for r in rows
        ]
        usage, failed = materials_of.usage_results(rows, self._measured(commands, seconds))
        return usage, [*skipped, *failed]

    def has_place(self, place: str) -> bool:
        """`place`（`パス` か `パス:行`）がリポジトリの中にあるか。根そのものは場所と数えない。"""
        root, path = self.main.resolve(), (self.main / re.sub(r":\d+$", "", place)).resolve()
        return path != root and path.is_relative_to(root) and path.exists()

    def closed_matches(self, words: Sequence[str]) -> list[dict[str, str]]:
        """`words` のどれかで当たった、閉じた Issue の ID と題（先頭の `CLOSED_SHOWN` 件）。"""
        found: dict[int, dict[str, Any]] = {}
        for word in words:
            found |= {row["number"]: row for row in self._closed(word) if row["number"] not in found}
        return [{"id": f"{ISSUE}{n}", "title": row["title"], "state": "closed"} for n, row in list(found.items())[:CLOSED_SHOWN]]

    def _closed(self, word: str) -> list[dict[str, Any]]:
        # AI の書いた語が検索の絞り（`is:open` や `repo:`）として読まれないよう、記号を除く。長い題は検索の字数の上限に当たるので切る
        plain = " ".join(re.findall(r"\w+", word))[:100]
        if not plain:
            return []
        if tracker.kind_of(self.main) == tracker.REDMINE:
            rows, _ = issues_redmine.search_tickets(tickets.context_of(self.main), plain, CLOSED_SHOWN * 5)  # 開いたものも混ざる
        else:
            rows, _ = issues_gh.search_issues(self.hub(), f"{plain} is:closed", CLOSED_SHOWN)
        return [row for row in rows if row["state"] == "closed"]

    def ask_outside(self, targets: Sequence[Target], seconds: float) -> tuple[list[dict[str, str]], Spend]:
        """Web を読む Tool だけを渡し、空の一時ディレクトリで呼ぶ。渡すのは設定にある名前・URL・観点だけで、手元の内容を渡さない。"""
        prompt = contracts.load_text(OUTSIDE_PROMPT).format(
            targets=json.dumps([t._asdict() for t in targets], ensure_ascii=False, indent=1)
        )
        with tempfile.TemporaryDirectory(prefix="ndf-outside-") as empty:
            answer, spent, _account = call_ai(prompt, Path(empty), seconds, OUTSIDE_SCHEMA, Launch(None, WEB_TOOLS, (Path(empty),)))
        return list(answer["changes"]), spent

    def ask_proposals(self, given: Mapping[str, str], seconds: float) -> tuple[dict[str, Any], Spend]:
        prompt = contracts.load_text(PROPOSE_PROMPT).format(**given)
        answer, spent, _account = call_ai(prompt, self.main, seconds, PROPOSE_SCHEMA, Launch(None, discover_run.TOOLS, (self.main,)))
        return answer, spent

    def ask_judge(
        self, candidates: Sequence[Mapping[str, Any]], known: Sequence[Mapping[str, str]], seconds: float
    ) -> tuple[list[dict[str, Any]], Spend]:
        prompt = contracts.load_text(JUDGE_PROMPT).format(
            candidates=json.dumps(list(candidates), ensure_ascii=False, indent=1), known=json.dumps(list(known), ensure_ascii=False)
        )
        answer, spent, _account = call_ai(prompt, self.main, seconds, JUDGE_SCHEMA, Launch(None, discover_run.TOOLS, (self.main,)))
        return list(answer["verdicts"]), spent
