"""リリースの承認の証跡を組み、読み、判定する（純粋な関数）。

承認の SSOT は、リリースの PR へのコメント（証跡）だけである。手元の記録を持たないので、回答が記録へ届く前に
止まって同じ承認ゲートで止まり続けること（リリース 8 の 2026-11-14 の事例）が起きない。

証跡の 1 件は、マーカー `TRAIL_MARK` と、回答の行・承認したコミットの行（40 桁の SHA）を持つコメントである。
承認資料の提示（マーカー `REQUEST_MARK`）は証跡に数えず、提示した HEAD と資料の SHA-256 として読む（`parse_request`）。
判定は write 以上の権限を持つ書き手の証跡だけを読み、PR の今の HEAD に当てた最も新しい回答で決める。

数える回答は担い手で分ける（#4446）。利用者の回答は、今の HEAD への最新の提示より後に、その提示と同じ資料の SHA-256
（行 `回答した資料:`）を持つものだけを数える。資料を差し替えて提示し直すと、前の資料への回答では進まない。MVV 判定の回答は
人に資料を示さずに通す経路なので head だけで数えるが、同じ HEAD にその回答より後の提示があれば数えない（人に問うと決め直した）。
資料の SHA-256 を持たない旧いバージョンの利用者の回答は、同じ HEAD に行 `提示した資料:` を持つ提示が 1 件も無い間だけ数える
（旧いバージョンで済んだ承認を取り直させない）。行の値の形が違う提示も、行を持つ提示に数える。

| 数える証跡 | 判定 |
| --- | --- |
| 今の HEAD への最新の回答が承認 | `approved` |
| 今の HEAD への最新の回答が変更要求 | `rejected` |
| 今の HEAD への回答が無く、ほかの証跡がある（回答の後に HEAD か資料が変わった） | `stale` |
| 1 件も無い | `missing` |

CD の判定（`approval-check`・`release-steps merge`）は、判定の時点の 4 行（`Now.fixed`）を渡し、提示か SSOT が固定した値と照らす
（#4795 の「CD の workflow が SSOT を数える条件」）。利用者の回答は回答した提示の 4 行が、MVV 判定の回答は SSOT 自身の 3 行（マージ先・
設定のバージョン・主体）が今と同じで、主体が `workflow` か `workflow_dispatch` のときだけ数える。回答した提示の行を持たない古い形の
回答は、呼び手が引き継げると確かめた回答（`Now.legacy`）だけを数える。今の HEAD への最新の回答が照らし合わせを通らなければ、
`stale`（`Judgment.stale` は `user` か `mvv`）を返す。`Now.fixed` が None の判定（会話のセッションの `present`・`answer`）は上の表のまま。

後処理の完了の記録（マーカー `release_approval.DONE_MARK`）は、`--approval` を受けた `release-steps merge` が、本番の PR・戻す PR・
リリース記録をすべて終えた後に 1 件書く。`merge_done_candidates` は PR・マージした HEAD・承認の ID が同じ、編集されていない記録を返す。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf import identity
from ndf.core import release_approval

# 回答の語・担い手の語・提示したコミットの行（`core.approval_words`）。REJECTED は読む側（`trail`・`domains.loop.cli`）へ見せるために読む
from ndf.domains.release.route_decide import Merger

from ndf.core.approval_words import ANSWERS, APPROVED, BY_LINE, HEAD_LINE, MVV_BY, REJECTED, USER_BY  # noqa: F401

# 証跡と提示の形と読み書き（`core.release_approval` へ移した。`ndf ci merge` も写しの元の回答を読むため）
from ndf.core.release_approval import (  # noqa: F401
    ANSWER_LINE,
    ANSWERED_LINE,
    COMMIT_LINE,
    DONE_ARTIFACT,
    DONE_MARK,
    MATERIAL_LINE,
    REQUEST_MARK,
    TRAIL_MARK,
    Authored,
    DispatchIntent,
    DispatchReopen,
    DispatchResult,
    DoneRecord,
    Fixed,
    Presentation,
    Trail,
    latest_presentation,
    merge_done_candidates,
    parse,
    parse_request,
    render_merge_done,
    render_request,
    render_trail,
)

_NS = identity.FIXED_WORDS["workflow_namespace"]
# 承認の判定を PR の HEAD へ付ける commit status の名前
STATUS_CONTEXT = f"{_NS}/release-approval"
# 判定
STALE, MISSING = "stale", "missing"
# 古い判定の種類（`release-steps merge`・`approval-check` の `outputs.stale`）
STALE_USER, STALE_MVV = USER_BY, MVV_BY
# CD の workflow の `release-steps merge` がマージする主体
CD_MERGERS = frozenset({Merger.WORKFLOW.value, Merger.WORKFLOW_DISPATCH.value})


class Judgment(NamedTuple):
    """判定と、人へ見せる 1 行。`trail` は判定に使った証跡（無ければ None）。`stale` は CD の判定で古いと決めた回答の担い手
    （`STALE_USER`・`STALE_MVV`。ほかは None）。"""

    state: str
    detail: str
    trail: Trail | None = None
    stale: Optional[str] = None

    @property
    def approved(self) -> bool:
        return self.state == APPROVED


def material_head(material: str) -> str | None:
    """承認資料が対象にしたコミット（行 `HEAD_LINE` の値の先頭の 40 桁の SHA）。無い・形が違えば None。

    SHA の後ろの注記（`（版上げの PR の HEAD）` など）は読まない（`release_approval.material_fixed` と同じ読み方）。
    """
    fixed = release_approval.material_fixed(material)
    return fixed.head if fixed is not None else None


def trails(comments: Iterable[tuple[str, str, bool]]) -> list[Trail]:
    """(書き手, 本文, 信用するか) の並び（古い順）から、信用する書き手の証跡だけを読む。"""
    out = []
    for i, (author, body, trusted) in enumerate(comments):
        got = parse(i, author, body) if trusted else None
        if got is not None:
            out.append(got)
    return out


def presentations(comments: Iterable[tuple[str, str, bool]]) -> list[Presentation]:
    """(書き手, 本文, 信用するか) の並び（古い順）から、信用する書き手の提示だけを読む。"""
    out = []
    for i, (author, body, trusted) in enumerate(comments):
        got = parse_request(i, author, body) if trusted else None
        if got is not None:
            out.append(got)
    return out


def _counted(t: Trail, latest: Presentation | None, legacy: bool) -> bool:
    """今の HEAD への回答 `t` を判定に数えるか（モジュールの説明の「数える回答」）。変更要求は担い手と資料を問わず数える
    （承認の後の変更要求を捨てて進めない）。"""
    if t.answer == REJECTED:
        return True
    if t.by == MVV_BY:
        return latest is None or latest.order < t.order
    if legacy:
        return t.material is None  # 旧いバージョンの提示と回答だけの HEAD。人の回答はバージョンアップをまたいで数える
    return latest is not None and latest.material is not None and t.material == latest.material and t.order > latest.order


class Now(NamedTuple):
    """判定の時点の HEAD と 4 行。`fixed` が None なら固定した値を照らさない（会話のセッションの判定）。`legacy` は、呼び手が
    古い形の承認を引き継ぐ条件で確かめた、回答した提示の行を持たない回答のコメントの ID（無ければ None）。"""

    head: str
    fixed: Optional[Fixed] = None
    legacy: Optional[int] = None


def _fixed_ok(t: Trail, presented: Sequence[Presentation], now: Now) -> bool:
    """CD の判定で、回答 `t` が固定した値が今と同じか（モジュールの説明の「CD の判定」）。変更要求は値を問わず数える。"""
    fixed = now.fixed
    if fixed is None or t.answer == REJECTED:
        return True
    if fixed.merger not in CD_MERGERS:
        return False
    if t.by == MVV_BY:
        judged = t.judged
        return judged is not None and (judged.base, judged.config, judged.merger) == (fixed.base, fixed.config, fixed.merger)
    if t.presentation is None:
        return now.legacy is not None and t.comment_id == now.legacy
    latest = latest_presentation(presented, now.head)
    return latest is not None and latest.comment_id == t.presentation and latest.fixed == fixed


def judge(found: Sequence[Trail], presented: Sequence[Presentation], now: Now) -> Judgment:
    """今の HEAD（`now.head`。40 桁）への最新の、数える回答で判定する（担い手で分ける。#4446）。`now.fixed` があれば、最新の回答が
    固定した値を照らし合わせで通らないとき `stale`（#4795）。"""
    head = now.head
    latest = latest_presentation(presented, head)
    legacy = not any(p.hashed for p in presented if p.head == head)
    on_head = [t for t in found if t.sha == head and _counted(t, latest, legacy)]
    if on_head:
        last = max(on_head, key=lambda t: t.order)
        if not _fixed_ok(last, presented, now):
            kind = STALE_MVV if last.by == MVV_BY else STALE_USER
            what = "MVV 判定" if kind == STALE_MVV else "利用者の回答が指す提示"
            detail = f"{what}が固定したマージ先・設定のバージョン・マージする主体が今と違う（{head[:12]}。資料を作り直して承認し直す）"
            return Judgment(STALE, detail, last, kind)
        verb = "承認した" if last.answer == APPROVED else "変更を要求した"
        return Judgment(last.answer, f"{last.author} が {head[:12]} を{verb}", last)
    if found:
        last = max(found, key=lambda t: t.order)
        return Judgment(
            STALE,
            f"回答は {last.sha[:12]} か前の資料へのもので、今の HEAD {head[:12]} と最新の資料への回答が無い（承認し直しが要る）",
            last,
        )
    return Judgment(MISSING, f"{head[:12]} への承認の証跡が無い")


def notes_stale(units: Sequence[str], head: str) -> Judgment:
    """本文の変更点のブロックが版上げのコミットの値と違うときの判定（証跡によらず `stale`。承認していない変更点を数えない。#4882）。"""
    return Judgment(
        STALE,
        f"本文の変更点のブロック {'、'.join(units)} が {head[:12]} のコミットの値と違う（ブロックを組み直すか戻してから承認し直す）",
    )


def pin_approval(judgment: Judgment, approval: Optional[int]) -> Judgment:
    """`--approval` を受けた判定。数えた SSOT が `approval` のコメントでなければ、承認と数えない（指定のほうを優先する）。"""
    if approval is None or not judgment.approved or (judgment.trail is not None and judgment.trail.comment_id == approval):
        return judgment
    return Judgment(STALE, f"指定された承認（コメント {approval}）は、この PR の今有効な承認ではない: {judgment.detail}", judgment.trail)


# `release-steps dispatch-merge` が起動した実行の名前（テンプレートの `run-name`）と、起動に使う workflow のイベント
WORKFLOW_DISPATCH = Merger.WORKFLOW_DISPATCH.value  # CD の workflow を起動する事象の名前（マージする主体の値と同じ語）


def dispatch_of(title: str, number: int, approval: int) -> Optional[int]:
    """実行の名前 `title` が PR `number`・承認 `approval` の `ndf merge pr=<番号> approval=<ID> dispatch=<数字>` に 1 字も違わず合えば、
    `dispatch=` の値（起動の意図の記録のコメントの ID）。合わなければ None。"""
    got = re.fullmatch(rf"ndf merge pr={int(number)} approval={int(approval)} dispatch=([0-9]+)", title)
    return int(got.group(1)) if got else None


class RunFacts(NamedTuple):
    """読んだ workflow の実行の値（一覧と詳細の応答の同じ項目）。`artifacts` は読んだ成果物の名前（読んでいなければ None）。"""

    run_id: int
    url: str
    status: str
    conclusion: Optional[str]
    created_at: str
    display_title: str
    path: str
    event: str
    head_branch: str
    artifacts: Optional[tuple[str, ...]] = None

    @classmethod
    def of(cls, raw: Mapping[str, Any]) -> RunFacts:
        def text(key: str) -> str:
            got = raw.get(key)
            return got if isinstance(got, str) else ""

        conclusion = raw.get("conclusion")
        return cls(
            int(raw["id"]), text("html_url"), text("status"), conclusion if isinstance(conclusion, str) else None, text("created_at"),
            text("display_title"), text("path"), text("event"), text("head_branch"),
        )  # fmt: skip


def _dispatched_on(run: RunFacts, workflow_path: str, default_branch: str) -> bool:
    """実行が、設定した workflow を既定のブランチで `workflow_dispatch` で起動したものか（設計の「起動した ref の確かめ」）。
    `path` は最初の `@` で分け、前の部分を workflow と、後の部分（あれば）を既定のブランチと比べる。"""
    file, at, ref = run.path.partition("@")
    if file != workflow_path or run.event != WORKFLOW_DISPATCH or run.head_branch != default_branch:
        return False
    return not at or ref in (default_branch, f"refs/heads/{default_branch}")


def merge_done(
    candidates: Sequence[DoneRecord],
    runs: Mapping[int, Optional[RunFacts]],
    workflow_path: str,
    default_branch: str,
    intents: frozenset[int],
) -> Optional[DoneRecord]:
    """(a)〜(c) を満たす記録 `candidates` のうち、(d) を満たす最初の記録（設計の「数える条件」）。`runs` は記録の実行の ID ごとの読んだ
    値（読めなければ None で、その記録は数えない）、`intents` は同じ承認の有効な起動の意図の記録のコメントの ID。"""
    for c in candidates:
        run = runs.get(c.run_id)
        if run is None or run.artifacts is None or not _dispatched_on(run, workflow_path, default_branch):
            continue
        if dispatch_of(run.display_title, c.number, c.approval) not in intents:
            continue
        if run.status == "completed" and run.conclusion == "success" and DONE_ARTIFACT.format(comment=c.comment_id) in run.artifacts:
            return c
    return None


class DispatchSlots(NamedTuple):
    """同じ承認の有効な `dispatch-merge` の記録（`dispatch_slots`）。`reopens`・`intents` はコメントの ID の順、`results` は意図の
    記録の ID ごとの最初の応答の記録。"""

    reopens: tuple[DispatchReopen, ...] = ()
    intents: tuple[DispatchIntent, ...] = ()
    results: Mapping[int, DispatchResult] = {}

    @property
    def reopen(self) -> Optional[int]:
        """今の再開のセグメントの再開の記録の ID（最も新しい有効な再開の記録。無ければ None で、再開の前のセグメント）。"""
        return self.reopens[-1].comment_id if self.reopens else None

    def segment(self) -> tuple[DispatchIntent, ...]:
        """今の再開のセグメントの有効な意図の記録（集計は「再開:」の行の値だけで分け、投稿時刻を比べない）。"""
        return tuple(i for i in self.intents if i.reopen == self.reopen)

    def used(self, slot: str) -> int:
        return sum(1 for i in self.segment() if i.slot == slot)


def _turn_key(turn: Optional[int], comment_id: int) -> int:
    """「順番:」の無い記録は、ほかと重ならない 1 回に数える（重なりを見分けられない記録を除くと上限が働かない）。"""
    return turn if turn is not None else -comment_id


def dispatch_slots(comments: Sequence[Authored], writer: int, approval: int) -> DispatchSlots:
    """アカウント ID `writer`（token の利用者）が書いた承認 `approval` の記録から、有効な再開の記録と、スロット・再開・順番の組ごとに
    コメントの ID が最も小さい 1 件だけを有効とした意図の記録を決める（設計の「起動の 1 回ごとの確定」）。"""
    got = release_approval.dispatch_records_of(comments, writer)
    first = release_approval.first_per_key
    reopens = first([r for r in got.reopens if r.approval == approval], lambda r: _turn_key(r.turn, r.comment_id), lambda r: r.comment_id)
    mine = [i for i in got.intents if i.approval == approval]
    intents = first(mine, lambda i: (i.slot, i.reopen, _turn_key(i.turn, i.comment_id)), lambda i: i.comment_id)
    ids = {i.comment_id for i in intents}
    results: dict[int, DispatchResult] = {}
    for r in sorted(got.results, key=lambda r: r.comment_id):
        if r.intent in ids:
            results.setdefault(r.intent, r)
    return DispatchSlots(tuple(reopens), tuple(intents), results)
