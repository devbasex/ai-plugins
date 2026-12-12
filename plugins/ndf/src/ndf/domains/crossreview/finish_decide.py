"""収束ループの終わり方から結果を決める（#2370・#2444。純粋な関数）。

- 指摘は 1 件ずつ「直した」「見送った（理由）」「未解決」のどれかで終わる。組み直しが残した「足すべき内容」
  （設計のプランの `--findings`）も指摘の候補として同じ 3 つで扱い、どれにもならなかった件は欠け（gaps）に載せる
- 未解決・扱わなかった足すべき内容・理由の無い見送りが 1 件でもあれば `incomplete`（gaps つき）で止まる。
  プランは `incomplete` のルートへ進み、gaps は承認資料の「未確認の点」になる
- `stop_on_hold`（単位の経路。#4369 の決定 14）なら、人の判断を待つ指摘（区分 `defer` が `needs_user`・無い・知らない値の
  見送り）も欠け（`held_finding`）にして `incomplete` で止まる。ほかの停止は変えない
- 上限（`max_rounds`）・振動（`oscillating`）・途中の誤り（`errored`）で終わっても、欠けが 0 件なら ok で次の工程へ進み、そう決めた理由を
  decisions に残す（conductor が手で review を飛ばさない）。1 ラウンドも終わらずに誤りで終わったら `work_stopped`。
  最後のラウンドが誤りで終わった（`Review.stop` が `work_stopped`。責了の条件がそろわない）ら、欠けが 0 件でも `work_stopped`
- 収束の妨げにならない重さ（`minor`・`nit`。`criteria_decide.blocking`）の未解決の指摘は欠けにしない（#3941）
- 線引きで直さずに残した指摘（`parked`）は、欠けにも未解決の件数にも入れない（#3780）
- プロジェクト MVV の項目に反する指摘（`mvv`）と、NDF が機械で確かめて作った指摘（`by_ndf`。MVV の根拠の記述の誤り）の未解決は、欠けの種類を分ける。
  最後の head で根拠の記述を確かめられなかったとき・PR に届いていないコミットに誤りがあるときも同じ種類の欠けにし、この種類が 1 件でもあれば、次の工程へ進まない
  `mvv_unresolved` で止まる（#4076）
- 最後のラウンドで critical の無い修正を、修正担当の自己レビューと関連するテストの成功で終えた（責了。`signed_off`）ら、収束と
  同じくレビュー済みとして扱い、判断も注意も足さない（#4850 の決定 3）
- ラウンドテストがテストの修正の回数を使い切っても落ちた（`test_failed`）ら、収束にも責了にもせず `test_failed` で止まる。
  テストを実行できなかった（`Review.stop`。`wait_timeout`・`infra_wait`・`deps_missing`）ら、欠けによらずその停止理由で止まる（#4850 の決定 6）
- 一部の相手役が起動し直しても結果を残さなかった（`incomplete_reviewers`。#3941）ら、欠けによらず `work_stopped` で止まる
  （読めなかった相手役の分を収束に数えない）
- 承認ゲートの判定に要る MVV の記録の行（`deferred`）を書けなかったら、どの終わり方より優先して `mvv_record_failed`
  で止まる（記録が無いと承認ゲートが PR を省けるため。#3959）
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.contracts import review_gaps
from ndf.contracts.exit_codes import OK, STOPPED
from ndf.domains.crossreview import criteria_decide, store
from ndf.domains.records import mvv_decide

# 指摘の終わり方
FIXED = mvv_decide.REVIEW_FIXED
SKIPPED = mvv_decide.REVIEW_DEFERRED
UNRESOLVED = mvv_decide.REVIEW_UNRESOLVED
OUTCOMES = (FIXED, SKIPPED, UNRESOLVED)
# 決めた（直した・見送った）終わり方
DECIDED = (FIXED, SKIPPED)
# 収束ループの終わり方
CONVERGED = "converged"
# 最後のラウンドで critical の無い修正を修正担当の自己レビューとテストの成功で終えた（責了。#4850 の決定 3）
SIGNED_OFF = "signed_off"
# レビュー済みとして扱う終わり方
REVIEWED = (CONVERGED, SIGNED_OFF)
MAX_ROUNDS = "max_rounds"
# 前々ラウンドの指摘が前ラウンドで消えて戻った（`ndf.core.converge.oscillation`）
OSCILLATING = "oscillating"
ERROR = "errored"
# 最後のラウンドが誤りで終わったときの停止理由の種類（不変条件 I4）
WORK_STOPPED = "work_stopped"
# 一部の相手役が起動し直しても結果を残さなかった（#3941）と、ラウンドテストがテストの修正の回数を使い切っても落ちた
# （停止理由の表の種類と同じ名前。#4850 の決定 6）
INCOMPLETE_REVIEWERS, TEST_FAILED = "incomplete_reviewers", "test_failed"
LINT_FAILED = "lint_failed"
FINALS = (CONVERGED, SIGNED_OFF, MAX_ROUNDS, OSCILLATING, ERROR, INCOMPLETE_REVIEWERS, TEST_FAILED, LINT_FAILED)
# 要約の欄（終わり方より先に当てる停止理由の種類と詳細・最後のラウンドテストの記録・責了の記録）。後ろの 2 つはラウンドの記録の欄の名前でもある
STOP, TESTS, SIGNED = "stop", "tests", "signed_off"
# ラウンドの記録の、そのラウンドで作ったコミットと、新しい指摘の出所の数のキー。指摘の行の出所のキーと、出所の種類（#4850 の決定 10）
FIXES, ORIGINS, ORIGIN = "fixes", "origins", "origin"
ORIGIN_FIX, ORIGIN_CHANGE, ORIGIN_EARLIER, ORIGIN_UNKNOWN = "fix", "change", "earlier", "unknown"
ORIGIN_KINDS = (ORIGIN_FIX, ORIGIN_CHANGE, ORIGIN_EARLIER, ORIGIN_UNKNOWN)
# ラウンドテストの記録の `status`（`round_tests` が決める）と、収束の妨げにならない状態（#4850 の決定 6・不変条件 I3）
TEST_PASSED, TEST_FAILURE, TEST_NONE, TEST_UNRUNNABLE, TEST_NOT_RUN = "passed", "failed", "none", "unrunnable", "not_run"
TESTS_SETTLED = (TEST_PASSED, TEST_NONE, TEST_UNRUNNABLE)
# ラウンドテストの前に上限で止まったラウンド（修正の前の判定で止めた。#5108 の (b)）の記録の、止まる時点のラウンドテストの設定の
# ハッシュのキー。ラウンドテストの記録（`TESTS` の `settings`）の代わりに、開き直しでレビューの条件を比べるのに使う
STOPPED_TEST_SETTINGS = "stopped_test_settings"
CARRIED = "carried_handed"  # 要約の、止まったラウンドから引き継いだ足すべき内容（#5108）
# 欠けの種類
GAP_UNRESOLVED = review_gaps.GAP_UNRESOLVED
GAP_UNHANDLED = review_gaps.GAP_UNHANDLED
GAP_NO_REASON = "skip_without_reason"
GAP_MVV = review_gaps.GAP_MVV
# 人の判断を待つ指摘（`stop_on_hold` のときだけ）
GAP_HELD = "held_finding"
# 延長ラウンドが要るのに予備延長枠が残らない（#4850 の決定 4）
GAP_NO_EXTENSION = review_gaps.GAP_NO_EXTENSION
# 延長枠切れの停止で、最後のラウンドの修正のコミットを相手役がまだ読んでいない（名前は `last_round`。#5120）
GAP_UNREVIEWED_FIX, UNREVIEWED_FIX_NAME = review_gaps.GAP_UNREVIEWED_FIX, review_gaps.UNREVIEWED_FIX_NAME
# 要約の延長枠切れの欄（`required`: 続けるのに要る `limits.extension_rounds`、`unreviewed_fix`: 最後の修正が読まれていないか）
EXTENSION, EXTENSION_REQUIRED = "extension", "required"
# 承認ゲートの判定に要る MVV の記録の行を書けなかった（#3959）
RECORD_FAILED = "mvv_record_failed"
# NDF が機械で確かめて作った指摘かどうかの欄（要約の指摘）
BY_NDF = "by_ndf"
# 根拠の記述を確かめられたかの欄（ラウンドの記録と要約）と、確かめられなかった欠けの名前
MVV_CHECKED = "mvv_checked"
CITATION_CHECK = review_gaps.CITATION_CHECK
# PR に届いていないコミットで見つけた根拠の記述の誤りの欄（要約では件数、状態ファイルでは中身）と、その欠けの名前
UNSENT_CITATIONS = review_gaps.UNSENT_CITATIONS


class Finding(NamedTuple):
    """レビューの指摘 1 件。足すべき内容を扱った件は、その `id` を持つ。`severity` は重要度（分からなければ None）、
    `mvv` は反する MVV の項目（無ければ None）、`by_ndf` は NDF が機械で確かめて
    作った指摘か。`defer` は見送りの区分（無ければ None）、`parked` は線引きで直さずに残した指摘か。
    `shown` は、本文と理由に非公開の事情がありうる指摘（設計の不足と、修正担当の分類を待つ指摘）の、承認資料へ書いてよい文（ほかの指摘は None）。"""

    id: str
    text: str
    outcome: str
    reason: Optional[str]
    severity: Optional[str] = None
    mvv: Optional[str] = None
    by_ndf: bool = False
    defer: Optional[str] = None
    parked: bool = False
    shown: Optional[str] = None


def blocking(f: Finding) -> bool:
    """収束の妨げになる指摘か（重要度の分からない指摘は妨げになる側）。"""
    return criteria_decide.blocking(criteria_decide.severity_of(f.severity))


class Handed(NamedTuple):
    """組み直しが残した足すべき内容 1 件。"""

    id: str
    text: str


class Review(NamedTuple):
    """収束ループの終わり方・終えたラウンドの数・指摘。`mvv_checked` は、終わり方を決めた head で PR の足した根拠の記述を
    確かめられたか（承認済みの MVV が無ければ真）。`unsent_citations` は、修正を送れずに手元に残ったコミットで見つけた誤りの件数
    （中身は PR に無いので指摘にしない）。`stop` はラウンドテストか静的解析を実行できずに止まったときの停止理由（`wait_timeout`・
    `infra_wait`・`deps_missing` など）と、止まった検査の名前を含む説明の文で、欠けの判定より先に当てる。`incomplete`（延長ラウンドが残らない）と `work_stopped`（最後のラウンドが
    誤りで終わった）の `stop` は、指摘を数えた後に当てる。`tests` は最後のラウンドテストの記録（`rounds[].tests`。無ければ None。#4850）。
    `signed_off` は責了の記録（`rounds[].signed_off`。責了でなければ None）。`extension` は延長枠切れの停止の `required` と
    `unreviewed_fix`（#5120）。`carried` は、上限で止まった結果を返すときに、止まったラウンドから引き継いだまだ決めていない
    足すべき内容（`--findings` で渡し直さなくても結果の判定で扱う。要約に保存して `finish` が読み戻す。#5108）。"""

    final: str
    rounds: int
    findings: tuple[Finding, ...]
    mvv_checked: bool = True
    unsent_citations: int = 0
    stop: Optional[tuple[str, str]] = None
    tests: Optional[dict[str, Any]] = None
    signed_off: Optional[dict[str, Any]] = None
    extension: Optional[dict[str, Any]] = None
    carried: tuple[Handed, ...] = ()


class Verdict(NamedTuple):
    """結果の status と種類・要約・欠け・判断・注意。"""

    status: str
    kind: Optional[str]
    summary: str
    gaps: tuple[dict[str, str], ...]
    decisions: tuple[dict[str, str], ...]
    warnings: tuple[str, ...]


def _gap(kind: str, name: str, reason: str) -> dict[str, str]:
    return {"kind": kind, "name": name, "reason": reason}


def _gap_text(f: Finding) -> str:
    """欠けに載せる指摘の文。根拠の記述の誤りの本文は、文書のパスと根拠欄の中身を含むので載せない。
    設計の不足と、修正担当の分類を待つ指摘の本文は、承認資料が PR に載りうるので、公開してよい文（`shown`）に置き換える（#5304 の決定 6）。"""
    if f.by_ndf:
        return f"NDF が見つけた根拠の記述の誤り（中身は PR の記録のコメントの指摘 {f.id} にある）"
    return f.shown or f.text or f"指摘 {f.id} の本文が無い"


def _left_open(f: Finding) -> bool:
    """決めずに残った、収束の妨げになる指摘か（線引きで直さずに残した指摘は数えない）。"""
    return f.outcome == UNRESOLVED and blocking(f) and not f.parked


def _open_gap(f: Finding) -> dict[str, str]:
    """未解決の指摘の欠け。重要度が尺度（表 severities）にあれば `severity` で載せ、無いか尺度に無ければ欄を省く（#5120）。"""
    gap = _gap(GAP_MVV if f.mvv or f.by_ndf else GAP_UNRESOLVED, f.id, _gap_text(f))
    severity = criteria_decide.severity_of(f.severity)
    return {**gap, "severity": severity} if severity is not None else gap


def _finding_gaps(findings: Sequence[Finding], *, mvv_checked: bool = True, unsent_citations: int = 0) -> list[dict[str, str]]:
    gaps = [_open_gap(f) for f in findings if _left_open(f)]
    gaps += [_gap(GAP_NO_REASON, f.id, f"見送った理由が無い: {_gap_text(f)}") for f in findings if f.outcome == SKIPPED and not f.reason]
    if not mvv_checked:
        reason = "PR が足した根拠の記述が承認済みの MVV に合うかを、最後のコミットで確かめられなかった（原因は注意にある）"
        gaps.append(_gap(GAP_MVV, CITATION_CHECK, reason))
    if unsent_citations:
        reason = f"PR に届いていない手元のコミットに、根拠の記述の誤りが {unsent_citations} 件ある（中身は状態ファイルにある。直すか送って打ち直す）"
        gaps.append(_gap(GAP_MVV, UNSENT_CITATIONS, reason))
    return gaps


def _held(f: Finding) -> bool:
    """人の判断を待つ指摘か。区分が承認ゲートの保留になる見送りなら当たる。"""
    return f.outcome == SKIPPED and mvv_decide.defer_holds(f.defer)


def _held_gaps(findings: Sequence[Finding], gaps: Sequence[Mapping[str, str]]) -> list[dict[str, str]]:
    """人の判断を待つ指摘のうち、同じ名前の欠けが `gaps` に無いものの欠け。"""
    named = {g["name"] for g in gaps}
    return [_gap(GAP_HELD, f.id, _gap_text(f)) for f in findings if _held(f) and f.id not in named]


# 扱わなかった足すべき内容の欠けの文。設計の不足かは分類で初めて分かるので、分類の無い本文は承認資料へ書かない（#5304 の決定 6）
UNHANDLED_TEXT = "レビューで直したとも見送ったとも決めていない（足すべき内容の本文は手元の記録だけにある）"


def _handed_decision(h: Handed, found: Finding) -> dict[str, str]:
    """足すべき内容 1 件の判断。判断は PR に載りうるので、本文を伏せる指摘（`shown` のあるもの）は、根拠にも本文でなく id を書く。"""
    said = "直した" if found.outcome == FIXED else f"見送った（理由: {found.shown or found.reason}）"
    return {"decision": f"足すべき内容 {h.id} を{said}", "basis": h.id if found.shown else h.text or h.id}


def _settled(found: Finding) -> bool:
    """直した、または理由を添えて見送った（終わり方は `_bad_input` が 3 種に限っている）。"""
    return found.outcome == FIXED or (found.outcome == SKIPPED and bool(found.reason))


def _handed_to_settle(review: Review, handed: Sequence[Handed]) -> tuple[Handed, ...]:
    """判定で扱う足すべき内容。引き継いだものは、id と本文の組が同じものだけを重なりとして除く。"""
    given = set(handed)
    return (*handed, *(h for h in review.carried if h not in given))


def undecided(handed: Sequence[Handed], rows: Mapping[str, Mapping[str, Any]]) -> list[Handed]:
    """まだ決めていない足すべき内容。`rows` は id → 指摘の行で、`handed` の id の行だけを引く。同じ id でも本文が違えば、前の本文への決定は
    当てない（同じ位置の足すべき内容の差し替え。PR 5584 の r2-2）。修正を送れずに未解決へ戻した指摘は、決めたことにならない。"""
    return [h for h in handed if (row := rows.get(h.id)) is None or row.get("outcome") not in DECIDED or row.get("text") != h.text]


def withheld_rows(waiting: Iterable[tuple[str, Any, str]], left: Sequence[Handed]) -> list[dict[str, Any]]:
    """結果 JSON の `outputs.withheld` の行。`waiting` は修正担当の分類を待つ指摘の（id, 重要度, 本文）、`left` はまだ決めていない
    足すべき内容。同じ id と本文は 1 件にする。"""
    rows = [{"id": fid, "severity": severity, "text": text} for fid, severity, text in waiting]
    known = {(r["id"], r["text"]) for r in rows}
    return rows + [{"id": h.id, "severity": None, "text": h.text} for h in dict.fromkeys(left) if (h.id, h.text) not in known]


def unpublished(review: Review, handed: Sequence[Handed]) -> list[dict[str, Any]]:
    """要約から判定し直す `finish` の `outputs.withheld`（区分の無いまま公開用の文を持つ指摘が、修正担当の分類を待つ指摘である）。"""
    waiting = ((f.id, f.severity, f.text) for f in review.findings if f.shown and f.defer is None)
    given = _handed_to_settle(review, handed)
    ids = {h.id for h in given}
    return withheld_rows(waiting, undecided(given, {f.id: f._asdict() for f in review.findings if f.id in ids}))


def _handed(handed: Sequence[Handed], findings: Sequence[Finding]) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """足すべき内容ごとの判断と、扱わなかった件の欠け。未解決の件の欠けは `_finding_gaps` が持つ。"""
    by_id = {f.id: f for f in findings}
    decisions, gaps = [], []
    for h in handed:
        found = by_id.get(h.id)
        if found is None or found.text != h.text:  # 同じ位置の別の本文への決定を当てない
            gaps.append(_gap(GAP_UNHANDLED, h.id, UNHANDLED_TEXT))
        elif _settled(found):
            decisions.append(_handed_decision(h, found))
    return decisions, gaps


def _counts(findings: Sequence[Finding]) -> str:
    n = {o: sum(1 for f in findings if f.outcome == o and (o != UNRESOLVED or _left_open(f))) for o in OUTCOMES}
    light = sum(1 for f in findings if f.outcome == UNRESOLVED and not blocking(f))
    tail = f"・軽い指摘 {light}" if light else ""
    return f"指摘 {len(findings)} 件（直した {n[FIXED]}・見送った {n[SKIPPED]}・未解決 {n[UNRESOLVED]}{tail}）"


def _mvv_left(gaps: Sequence[Mapping[str, str]], findings: Sequence[Finding]) -> list[str]:
    """MVV に関わる欠けの名前（反する項目があれば添える）。"""
    items = {f.id: f.mvv for f in findings}
    names = [g["name"] for g in gaps if g["kind"] == GAP_MVV]
    return [f"{name}（{items[name]}）" if items.get(name) else name for name in names]


def _limit_decision(review: Review) -> dict[str, str]:
    return {
        "decision": f"収束ループは {review.final} で終わったが、欠けが 0 件なので次の工程へ進む",
        "basis": f"{review.rounds} ラウンド・{_counts(review.findings)}。見送りはすべて理由を持ち、足すべき内容はすべて扱った",
    }


def _bad_input(review: Review) -> Optional[str]:
    if review.final not in FINALS:
        return f"収束ループの終わり方 {review.final!r} を知らない（{'・'.join(FINALS)} のどれか）"
    unknown = sorted({f.outcome for f in review.findings} - set(OUTCOMES))
    if unknown:
        return f"指摘の終わり方 {'・'.join(unknown)} を知らない（{'・'.join(OUTCOMES)} のどれか）"
    return None


def finish(
    review: Review, handed: Sequence[Handed] = (), record_failed: Optional[Mapping[str, Any]] = None, *, stop_on_hold: bool = False
) -> Verdict:
    """終わり方と指摘・足すべき内容から結果を決める。`stop_on_hold` が真なら、人の判断を待つ指摘を `held_finding` の欠けにする。
    `record_failed` は承認ゲートの判定に要る MVV の記録の行を書けなかったときの
    書けなかった行（`rows`）と注意（`cause`）で、あれば普段の判定の後に `mvv_record_failed` へ変える（欠けと判断は残す）。"""
    verdict = _finish(review, handed, stop_on_hold)
    if not record_failed:
        return verdict
    rows = record_failed.get("rows")
    n = len(rows) if isinstance(rows, list) else 0
    head = f"承認ゲートの判定に要る MVV の記録の行 {n} 件を書けない（保存先を直して打ち直す）"
    summary = f"{head}。本来の終わり方は {verdict.kind or verdict.status}: {verdict.summary}"
    cause = record_failed.get("cause")
    warnings = (*verdict.warnings, *([cause] if isinstance(cause, str) else []))
    return Verdict(STOPPED, RECORD_FAILED, summary, verdict.gaps, verdict.decisions, warnings)


def _early(review: Review) -> Optional[Verdict]:
    """指摘を数える前に決まる結果（入力の誤り・ラウンドテストか静的解析を実行できない停止・1 ラウンドも終えない誤り）。無ければ None。"""
    bad = _bad_input(review)
    if bad is not None:
        return Verdict(STOPPED, "invalid", bad, (), (), ())
    if review.stop is not None and review.stop[0] not in ("incomplete", WORK_STOPPED):
        return Verdict(STOPPED, review.stop[0], review.stop[1], (), (), ())
    if review.final == ERROR and review.rounds == 0:
        return Verdict(STOPPED, "work_stopped", "収束ループが 1 ラウンドも終えずに誤りで終わった", (), (), ())
    return None


# 直しの回数を使い切って落ちたまま残した終わり方の、結果の種類と理由
_LEFT_BROKEN = {
    TEST_FAILED: (TEST_FAILED, "テストの修正の回数を使い切っても関連するテストが落ちる。コマンドは items"),
    LINT_FAILED: ("check_failed", "直しの回数を使い切っても静的解析の違反が残る"),
}


def _finish(review: Review, handed: Sequence[Handed], stop_on_hold: bool) -> Verdict:
    early = _early(review)
    if early is not None:
        return early
    decisions, gaps = _handed(_handed_to_settle(review, handed), review.findings)
    gaps = _finding_gaps(review.findings, mvv_checked=review.mvv_checked, unsent_citations=review.unsent_citations) + gaps
    counts = _counts(review.findings)
    if review.stop is not None and review.stop[0] == "incomplete":  # 予備延長枠を使い切った（ラウンドを足さずに人へ戻す。#4850 の決定 4）
        gaps += _extension_gaps(review)
        return Verdict(STOPPED, "incomplete", f"{review.stop[1]}。{counts}", tuple(gaps), tuple(decisions), ())
    if review.final == INCOMPLETE_REVIEWERS:
        summary = f"{review.rounds} ラウンドで {review.final}（相手役が起動し直しても差分を読めなかった。理由は warnings）。{counts}"
        return Verdict(STOPPED, "work_stopped", summary, tuple(gaps), tuple(decisions), ())
    if review.final in _LEFT_BROKEN:
        kind, why = _LEFT_BROKEN[review.final]
        return Verdict(STOPPED, kind, f"{review.rounds} ラウンドで {review.final}（{why}）。{counts}", tuple(gaps), tuple(decisions), ())
    left = _mvv_left(gaps, review.findings)
    if left:
        summary = f"{review.rounds} ラウンドで {review.final}。MVV に関わる未解決が残る: {'・'.join(left)}。{counts}・欠け {len(gaps)} 件"
        return Verdict(STOPPED, "mvv_unresolved", summary, tuple(gaps), tuple(decisions), ())
    if stop_on_hold:
        gaps += _held_gaps(review.findings, gaps)
    if gaps:
        summary = f"{review.rounds} ラウンドで {review.final}。{counts}・欠け {len(gaps)} 件"
        return Verdict(STOPPED, "incomplete", summary, tuple(gaps), tuple(decisions), ())
    if review.stop is not None:  # ここまで残る stop は、最後のラウンドの誤りだけ
        summary = f"{review.rounds} ラウンドで {review.final}。{review.stop[1]}。{counts}"
        return Verdict(STOPPED, WORK_STOPPED, summary, (), tuple(decisions), ())
    warnings: tuple[str, ...] = ()
    if review.final not in REVIEWED:
        decisions.append(_limit_decision(review))
        warnings = (f"収束ループは {review.final} で終わった（欠けは 0 件）",)
    return Verdict(OK, None, f"{review.rounds} ラウンドで {review.final}。{counts}", (), tuple(decisions), warnings)


def extension_record(required: int, unreviewed_fix: bool) -> dict[str, Any]:
    """延長枠切れの停止の記録（`Review.extension`）。`required` は続けるのに要る `limits.extension_rounds`、`unreviewed_fix` は
    最後のラウンドの修正を相手役がまだ読んでいないか。キーは読む側の `_extension_gaps` とそろえる（#5120）。"""
    return {EXTENSION_REQUIRED: required, GAP_UNREVIEWED_FIX: unreviewed_fix}


def _extension_gaps(review: Review) -> list[dict[str, str]]:
    """延長枠切れの欠け。名前は続けるのに要る値（`extension_rounds>=<要る値>`）で、最後のラウンドの修正を相手役がまだ読んでいなければ
    `last_round` の欠けを足す（#5120）。要る値の無い要約（駆動を通さずに作ったもの）は、これまでの名前 `rounds` のまま。"""
    ext = review.extension if review.extension is not None else {}
    required = ext.get(EXTENSION_REQUIRED)
    name = review_gaps.required_name(required) if type(required) is int else "rounds"
    gaps = [_gap(GAP_NO_EXTENSION, name, review.stop[1] if review.stop else "")]
    if ext.get(GAP_UNREVIEWED_FIX):
        gaps.append(_gap(GAP_UNREVIEWED_FIX, UNREVIEWED_FIX_NAME, "最後のラウンドで直した修正を、レビューする AI がまだ読んでいない"))
    return gaps


def _id_of(item: dict[str, Any], prefix: str, i: int) -> str:
    """辞書の `id`。無ければ順の番号から作る（`<prefix>-<1 からの番号>`）。"""
    return str(item["id"]) if "id" in item else f"{prefix}-{i + 1}"


def _text_of(item: dict[str, Any]) -> str:
    """足すべき内容の本文（text・summary・name の順に、空でない最初の値）。"""
    return next((str(item[k]) for k in ("text", "summary", "name") if item.get(k)), "")


def as_findings(raw: Sequence[Any]) -> tuple[Finding, ...]:
    """指摘の辞書（`id`・`text`・`outcome`・`reason`・`defer`）の並びを読む。形が違えば `ValueError`。"""
    out = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict) or not isinstance(item.get("outcome"), str):
            raise ValueError(f"指摘 {i} の形が違う（outcome の文字列を持つ辞書）")
        reason = item.get("reason")
        name = _id_of(item, "finding", i)
        text = str(item["text"]) if "text" in item else ""
        severity = criteria_decide.severity_of(item.get("severity"))
        why = reason if reason else None  # noqa: NDF501 ファイル: 理由の無い指摘の結果は理由を持たない
        mvv = item.get("mvv")
        item_mvv = mvv if isinstance(mvv, str) else None
        found = Finding(name, text, item["outcome"], why, severity, item_mvv, bool(item.get(BY_NDF)))
        defer = item.get(mvv_decide.REVIEW_DEFER)
        shown = item.get("shown")
        found = found._replace(defer=defer if isinstance(defer, str) else None, parked=bool(item.get("parked")))
        out.append(found._replace(shown=shown if isinstance(shown, str) else None))
    return tuple(out)


def as_review(data: Mapping[str, Any]) -> Review:
    """要約（`summary_of` の形）を読む。指摘の形が違えば `ValueError`、ラウンドの数が整数でなければ 0。根拠の記述の確かめの成否が
    無い要約（駆動を通さずに作ったもの）は、確かめる対象が無かったとみなす。"""
    findings = store.list_of(data, store.FINDINGS)
    rounds = data.get(store.ROUNDS)
    unsent = data.get(UNSENT_CITATIONS)
    count = unsent if type(unsent) is int else 0
    done = rounds if type(rounds) is int else 0
    stop = data.get(STOP)
    stopped = (str(stop[0]), str(stop[1])) if isinstance(stop, list) and len(stop) == 2 else None
    tests, signed = data.get(TESTS), data.get(SIGNED)
    review = Review(str(data.get("final")), done, as_findings(findings), data.get(MVV_CHECKED) is not False, count)
    extension = data.get(EXTENSION)
    return review._replace(
        stop=stopped,
        tests=tests if isinstance(tests, dict) else None,
        signed_off=signed if isinstance(signed, dict) else None,
        extension=extension if isinstance(extension, dict) else None,
        carried=as_handed(store.list_of(data, CARRIED)),
    )


def summary_of(review: Review, pr: int) -> dict[str, Any]:
    """要約の形（終わり方・ラウンドの数・指摘・根拠の記述の確かめの成否・PR に届いていない誤りの件数・元の PR 番号）。`as_review` が読む。"""
    return {
        "final": review.final,
        store.ROUNDS: review.rounds,
        store.FINDINGS: [dict(f._asdict()) for f in review.findings],
        MVV_CHECKED: review.mvv_checked,
        UNSENT_CITATIONS: review.unsent_citations,
        "pr": pr,
        **({STOP: list(review.stop)} if review.stop is not None else {}),
        **({TESTS: review.tests} if review.tests is not None else {}),
        **({SIGNED: review.signed_off} if review.signed_off is not None else {}),
        **({EXTENSION: review.extension} if review.extension is not None else {}),
        **({CARRIED: [dict(h._asdict()) for h in review.carried]} if review.carried else {}),
    }


def as_handed(items: Sequence[Any]) -> tuple[Handed, ...]:
    """組み直しの結果 JSON の items（辞書か文字列）を足すべき内容にする。`id` が無ければ順の番号から作る。"""
    out = []
    for i, item in enumerate(items):
        if isinstance(item, str):
            out.append(Handed(f"rebuild-{i + 1}", item))
        elif isinstance(item, dict):
            out.append(Handed(_id_of(item, "rebuild", i), _text_of(item)))
        else:
            raise ValueError(f"足すべき内容 {i} の形が違う（文字列か辞書）")
    return tuple(out)
