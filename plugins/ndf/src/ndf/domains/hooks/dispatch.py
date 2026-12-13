"""guard の表を順に呼び、判定を 1 つにまとめ、注入を切り、出力をコントラクト表の形にする
（docs/specifications/ndf-rebuild.md の決定 88・90・91・92）。

- 表（`contracts/hooks/guards.json`）のうち、事象と Tool が当たり、`NDF_HOOK_OFF` で止めておらず、ランタイムの
  コントラクト表で外していない行を `order` の昇順に呼ぶ。`strict` の行はエントリポイントが先に呼ぶので、ここでは呼ばない
- 締め切りの残りが余白を下回ったら、残りの guard を呼ばずに通す
- guard の例外はその guard を `pass` にして、計測に例外の種類を書く
- 同じ拒否は数え手で数え、上限を超えたら案内へ下げる。表の列 `deny_key` が `none` の guard の拒否は数えず下げない
  （#3995 の決定 6）。変更要求は利用者の入力ごとの合計で数え、上限を超えたら通す
- 表の列 `fail_closed` が真の guard は、上の 3 つから外す。締め切りを過ぎても呼び、例外は拒否にし、拒否を数えず下げない
  （#3814 の I7）
- 複数の判定は `deny` > `pushback` > `halt` > `advise` > `pass` の順で 1 つにまとめる。`halt`（会話を止める）は変更要求に数えず、
  上限で通すときも残す。最終の判定がターンを終え、notes に `lane_wait` があればレーンの待ちのマーカーを置く（#5350 の決定 7）
"""

from __future__ import annotations

import hashlib
import importlib
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from ndf.domains.hooks import tables
from ndf.domains.hooks.budget import Budget
from ndf.domains.hooks.context import HookContext
from ndf.domains.hooks.counter import Counter
from ndf.domains.hooks.verdict import CHANGE_KINDS, PASS, REASON_KINDS, Verdict, advise, deny, strength

_DOWNGRADED = "（同じ拒否が続いたため、止めずに案内した）"
GUARD_FAILED = "guard {name} が失敗したので止める（{error}）"


@dataclass(frozen=True)
class GuardSpec:
    """guard の表の 1 行。"""

    name: str
    module: str
    events: tuple[str, ...]
    tools: tuple[str, ...]
    order: int
    strict: bool
    suggests: tuple[dict, ...]
    deny_key: str
    limits: tuple[str, ...] = ()
    params: dict = field(default_factory=dict)
    fail_closed: bool = False

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "GuardSpec":
        return cls(
            name=row["name"],
            module=row["module"],
            events=tuple(row["events"]),
            tools=tuple(row["tools"]),
            order=int(row["order"]),
            strict=bool(row["strict"]),
            suggests=tuple(row["suggests"]),
            deny_key=row["deny_key"],
            limits=tuple(row["limits"]),
            params=dict(row["params"]),
            fail_closed=bool(row["fail_closed"]),
        )

    def applies(self, event: str, tool: str) -> bool:
        return event in self.events and (not self.tools or tool in self.tools)


@dataclass(frozen=True)
class GuardServices:
    """guard へ渡す部品。呼び手が `params` の無い形で作り、`run` が guard ごとに表の行の値を入れる。"""

    state_dir: Path
    counter: Counter
    # 締め切りの絶対時刻（`time.monotonic()` の基準。余白を引いていない。SIGALRM と同じ起点）
    deadline: float
    params: dict = field(default_factory=dict)
    # 表の前の guard が変更要求か拒否を既に返したか（`run` が guard ごとに入れる）。ask-forward は止めた質問を書かない
    decided: bool = False
    # 表の前の guard が返した案内の文をつないだ字数（`run` が guard ごとに入れる）。案内を注入の上限に収める guard が使う
    advised: int = 0


@dataclass(frozen=True)
class GuardRun:
    """1 つの guard の所要と判定（計測の 1 行の `guards` の要素）。"""

    name: str
    ms: float
    kind: str
    error: str = ""


@dataclass
class Outcome:
    verdict: Verdict
    runs: list[GuardRun] = field(default_factory=list)
    stopped: str = ""
    limited: bool = False
    notes: dict = field(default_factory=dict)


def load_specs() -> list[GuardSpec]:
    return sorted((GuardSpec.from_row(r) for r in tables.guards()), key=lambda s: s.order)


def select(specs: list[GuardSpec], ctx: HookContext, off: frozenset[str]) -> list[GuardSpec]:
    """この事象で呼ぶ guard（`strict` を除く）。"""
    rt = tables.runtimes().get(ctx.runtime)
    skipped = rt["skipped"] if rt else {}
    return [
        s for s in specs if not s.strict and s.applies(ctx.event, ctx.tool) and not tables.is_off(s.name, off) and s.name not in skipped
    ]


def deny_key(spec: GuardSpec, verdict: Verdict, ctx: HookContext) -> str:
    """同じ拒否を数えるキー（guard・理由・対象の hash）。"""
    targets = {"command": ctx.command, "range": verdict.key, "reason": ""}
    target = targets[spec.deny_key] if spec.deny_key in targets else verdict.key
    digest = hashlib.sha256(f"{verdict.reason}\0{target}".encode("utf-8")).hexdigest()[:16]
    return f"{spec.name}:{digest}"


def run(
    ctx: HookContext,
    specs: list[GuardSpec],
    budget: Budget,
    svc: GuardServices,
    clock: Callable[[], float] = time.monotonic,
) -> Outcome:
    """表の順に guard を呼び、判定を 1 つにまとめる。`svc` は呼び手が作った部品（`params` は guard ごとに入れる）。"""
    start = clock()
    counter = svc.counter
    outcome = Outcome(PASS)
    verdicts: list[Verdict] = []
    advised = 0  # それまでの案内の文をつないだ字数（案内を足したときだけ増やす）
    for spec in specs:
        if clock() - start > budget.usable:
            outcome.stopped = "deadline"
            if not spec.fail_closed:
                continue
        began = clock()
        decided = any(v.kind in CHANGE_KINDS for v in verdicts)
        got, error = _call(spec, ctx, replace(svc, params=spec.params, decided=decided, advised=advised))
        if got.kind == "deny" and _counted(spec) and not counter.allow_deny(deny_key(spec, got, ctx)):
            got = advise(f"{got.reason}{_DOWNGRADED}")
        outcome.runs.append(GuardRun(spec.name, round((clock() - began) * 1000, 3), got.kind, error))
        outcome.notes.update(got.notes)
        verdicts.append(got)
        if got.kind == "advise" and got.text:
            advised += (2 if advised else 0) + len(got.text)
    outcome.verdict = combine(verdicts)
    _settle(outcome, verdicts, counter)
    return outcome


def _settle(outcome: Outcome, verdicts: list[Verdict], counter: Counter) -> None:
    """まとめた判定へ変更要求の上限を当て、ターンが終わるときはレーンの待ちのマーカーを置く。"""
    if outcome.verdict.kind == "pushback" and not counter.allow_pushback():
        outcome.limited = True
        outcome.notes["limited_reason"] = outcome.verdict.recorded[:200]
        # 上限の後も、同じ待ちの読み落としは続けさせない（#5350 の決定 7）
        outcome.verdict = combine([v for v in verdicts if v.kind == "halt"])
    lane_wait = outcome.notes.get("lane_wait")
    if outcome.verdict.kind in ("pass", "advise") and isinstance(lane_wait, str):
        # ターンが終わるときだけ待ちのマーカーを置く（別の guard が変更を求めた回は 2 回目に数えない。#5350 の決定 7）
        counter.mark_lane_wait(lane_wait)


def _counted(spec: GuardSpec) -> bool:
    """拒否を数えて案内へ下げる guard か（`fail_closed` と `deny_key` が `none` の行は下げない）。"""
    return not spec.fail_closed and spec.deny_key != "none"


def _call(spec: GuardSpec, ctx: HookContext, svc: GuardServices) -> tuple[Verdict, str]:
    try:
        got = importlib.import_module(spec.module).check(ctx, svc)
    except Exception as exc:  # noqa: BLE001 利用者の入力: guard の失敗は通す側へ倒す（docs/specifications/ndf-rebuild.md の決定 91）
        # fail_closed の guard は止める側へ倒す。どちらも例外の種類を計測に残す
        error = type(exc).__name__
        if spec.fail_closed:
            return deny(GUARD_FAILED.format(name=spec.name, error=error)), error
        return PASS, error
    return (got if isinstance(got, Verdict) else PASS), ""


def combine(verdicts: list[Verdict]) -> Verdict:
    """最も強い判定の種類で 1 つにまとめる。同じ種類の文は順につなぐ（`sole` の判定があればその文だけ）。"""
    if not verdicts:
        return PASS
    kind = min((v.kind for v in verdicts), key=strength)
    if kind == "pass":
        return PASS
    same = [v for v in verdicts if v.kind == kind]
    chosen = [v for v in same if v.sole] or same
    joined = "\n\n".join(v.text for v in chosen if v.text)
    if kind not in REASON_KINDS:
        return advise(joined)
    # 計測と待ちの知らせへ渡す文は、応答の本文を含まない `recorded` でつなぐ（会話へ入る文と同じなら持たない）
    logged = "\n\n".join(v.recorded for v in chosen if v.recorded)
    return Verdict(kind, reason=joined, logged=logged if logged != joined else "")


def clip(text: str, limit: int, notes_dir: Path, saved: str = "") -> str:
    """注入の文を `limit` 字以下にする。超える分は全文をファイルへ書き、文には先頭とパスを入れる（IH8）。

    `saved` があればファイルへはそれを書く（会話へ返す文が応答の本文の抜粋を含むとき、平文のファイルへ残さない）。
    """
    if len(text) <= limit:
        return text
    if limit <= 0:
        return ""
    kept = saved or text
    notes_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(kept.encode("utf-8")).hexdigest()[:12]
    path = notes_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{digest}.md"
    path.write_text(kept, encoding="utf-8")
    suffix = f"…（全文: {path}）"
    if len(suffix) >= limit:
        return suffix[-limit:]
    return text[: limit - len(suffix)] + suffix


def render(outcome: Outcome, runtime: str, event: str, budget: Budget, notes_dir: Path) -> tuple[int, str]:
    """終了コード（いつも 0）と標準出力。コントラクト表に形の無い判定は何も出さない。入れた字数を `outcome.notes` に書く。"""
    kind = outcome.verdict.kind
    spec = tables.event_spec(runtime, event)
    if not spec or kind not in spec["outputs"]:
        outcome.notes["inject_chars"] = 0
        return 0, ""
    # バックアップのファイルへは応答の本文を含まない `recorded` を書き、抜粋は会話へ返す文にだけ入れる
    text = clip(outcome.verdict.text, budget.inject_chars, notes_dir, saved=outcome.verdict.recorded)
    outcome.notes["inject_chars"] = len(text)
    return 0, tables.output_for(runtime, event, kind, text)
