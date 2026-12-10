"""工程の終わりの判断（純粋な関数。N8a・#2293・#1893・#2067）。

- スプリントを閉じる条件 2: リリース後テストの記録があれば、フラグを問わず見る。不合格の行を持つ課題は閉じない
  （フラグの付け忘れで不合格の課題を閉じない）。不合格が無く保留（not_run）の行を持つ課題は、閉じるかを人が決める（#3855）
- 閉じる条件の要否（#4580）: 流れの設定で外した条件と理由（excluded・reason）と、今回の呼び出しで記録を求めたか（enforced）を
  分けて返す。外しても、渡した記録の不合格では閉じない
- 閉じた後の確かめ直し（#4735 の決定 2）: `close_verdict` が閉じる条件 1〜3 をまとめて判定し、`after_close` が `records close-release`
  の閉じた課題を開き直すかを決める
- クリーンアップの工程の記録: 課題の本文の進行のセクションで、工程「クリーンアップ」の行が未チェックならチェックを付ける。記録済みなら
  打ち直さない
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.domains.release import record_decide
from ndf.progress import flow
from ndf.progress.flow import CloseRule
from ndf.progress.records import ISSUE_SECTION, SECTION_END

# クリーンアップの工程の名前（進行のセクションの行）
CLEANUP_STAGE = "クリーンアップ"
# 課題を閉じてよいかの判定（閉じてよい / 閉じない / 人が決める）
CLOSE = "close"
KEEP = "keep"
ASK = "ask"


def _rows_of(issue: int, verification: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """記録のうち、その課題の行。"""
    return [r for r in verification if r.get("number") == issue]


class _Outcomes(NamedTuple):
    """課題の行の、すべて合格か・failed の行・not_run の行。"""

    passed: bool
    failed: list[Mapping[str, Any]]
    not_run: list[Mapping[str, Any]]


def _outcomes(mine: list[Mapping[str, Any]]) -> _Outcomes:
    """その課題に絞り込み済みの行から、合格の判定と failed・not_run の行。"""
    return _Outcomes(
        passed=bool(mine) and all(r.get("result") == "passed" for r in mine),
        failed=[r for r in mine if r.get("result") == "failed"],
        not_run=[r for r in mine if r.get("result") == "not_run"],
    )


def _rows_with(issue: int, verification: Optional[Iterable[Mapping[str, Any]]], outcome: str) -> list[Mapping[str, Any]]:
    if verification is None:
        return []
    return getattr(_outcomes(_rows_of(issue, verification)), outcome)


def blocking_rows(issue: int, verification: Optional[Iterable[Mapping[str, Any]]]) -> list[Mapping[str, Any]]:
    """課題を閉じない、リリース後テストの行（その課題の failed。記録が無ければ空）。"""
    return _rows_with(issue, verification, "failed")


def waiting_rows(issue: int, verification: Optional[Iterable[Mapping[str, Any]]]) -> list[Mapping[str, Any]]:
    """閉じるかを人が決める、リリース後テストの行（その課題の not_run。記録が無ければ空）。"""
    return _rows_with(issue, verification, "not_run")


class Verdict(NamedTuple):
    """課題を閉じてよいか（`CLOSE` / `KEEP` / `ASK`）・理由・テストで確認できたか・反映の判定（`--records` のときだけ）。"""

    decided: str
    reason: str
    verified: bool
    release: Optional[dict[str, Any]] = None


def verdict(issue: int, verification: Optional[Iterable[Mapping[str, Any]]], enforced: bool) -> Verdict:
    """課題を閉じてよいかと理由。`enforced` は記録を求める（記録が無ければ閉じない）。

    記録があれば条件 2 を必ず見る。failed があれば not_run の有無に依らず閉じない（悪い方を優先する）。
    """
    if verification is None:
        if enforced:
            return Verdict(KEEP, "リリース後テストの記録が無い", False)
        return Verdict(CLOSE, "リリース後テストの記録が無い（条件 2 を見ない）", False)
    got = _outcomes(_rows_of(issue, verification))
    if got.failed:
        return Verdict(KEEP, f"リリース後テストに不合格の行が {len(got.failed)} 件ある", got.passed)
    if got.not_run:
        return Verdict(ASK, f"保留（not_run）の行が {len(got.not_run)} 件ある。閉じるかを人が決める", got.passed)
    return Verdict(CLOSE, "リリース後テストに不合格と保留の行が無い", got.passed)


# 数える行が無く、確認対象のハッシュ値が今と違う行か持たない行がある課題を閉じない理由（#4735）
WAITING_RETEST = "再検証待ち（確認対象のハッシュ値が今と同じテストの行が無く、違う行か持たない行だけがある）"
# 訂正で確認対象が変わったか足された課題で、今の値の行がまだ無い
WAITING_CORRECTED = "再検証待ち（訂正で確認対象が変わったか足され、今の値のテストの行がまだ無い）"


class Targets(NamedTuple):
    """`records` の `acceptance_targets`（対応の記録がある値だけ）。`values` は課題ごとのハッシュ値、`changed` は訂正で変わったか足された課題。"""

    values: dict[int, str]
    changed: frozenset[int]


def acceptance_targets_of(view: Mapping[str, Any]) -> Optional[Targets]:
    """`records` の出力の `acceptance_targets`。無ければ None（対応の記録が無い値は今の判定のまま）。"""
    rows = view.get("acceptance_targets")
    if not isinstance(rows, list):
        return None
    return Targets({r["issue"]: r["target"] for r in rows}, frozenset(r["issue"] for r in rows if r.get("changed")))


def current_rows(issue: int, rows: Sequence[Mapping[str, Any]], target: Optional[str]) -> tuple[list[Mapping[str, Any]], bool]:
    """課題の行のうち確認対象のハッシュ値が `target` と同じ行と、違う行か持たない行があるか。`target` が None なら数える行は無い。"""
    mine = _rows_of(issue, rows)
    same = [r for r in mine if target is not None and r.get("target") == target]
    return same, len(same) != len(mine)


def _waiting(issue: int, held: Targets, stale: bool, checks: Sequence[Mapping[str, Any]], enforced: bool, excluded: bool) -> Optional[str]:
    """数える行の無い課題を閉じない理由（設計（分割）の `close-check` の表の 2〜4 行目）。当たらなければ None（今の扱い）。"""
    if stale:
        return WAITING_RETEST
    if enforced:
        return "その課題の確認対象のハッシュ値が今と同じリリース後テストの行が無い"
    if not excluded and issue in held.changed and checks:
        return WAITING_CORRECTED
    return None


def _versioned_verdict(issue: int, checks: Sequence[Mapping[str, Any]], held: Optional[Targets], enforced: bool, excluded: bool) -> Verdict:
    """バージョン番号を持つ代表の判定。対応の記録があれば、課題の数える行を持つ最後の 1 件の行で出す。"""
    if held is None:
        return verdict(issue, list(checks[-1]["issues"]) if checks else None, enforced)
    target = held.values.get(issue)
    counted = [current_rows(issue, c["issues"], target) for c in checks]
    last = next((rows for rows, _stale in reversed(counted) if rows), None)
    if last is not None:
        return verdict(issue, last, enforced)
    why = _waiting(issue, held, any(stale for _rows, stale in counted), checks, enforced, excluded)
    if why is not None:
        return Verdict(KEEP, why, False)
    return verdict(issue, [] if checks else None, enforced)


class Reflection(NamedTuple):
    """反映の判定（結果 JSON の `outputs.release`）。`missing` はまだの届け先、`unconfirmed` は CD の結果でなく確かめた届け先と区分。"""

    complete: bool
    missing: list[str]
    unconfirmed: list[dict[str, str]]


def _release_view(rep: record_decide.Record, releases: list[record_decide.Record], targets: tuple[str, ...]) -> Reflection:
    """反映の判定。数えるのは `record_decide.counted_records` の記録だけ。"""
    counted = record_decide.counted_records(releases, rep, targets)
    missing = record_decide.missing_in(counted, targets)
    unconfirmed = [{"name": t, "kind": k} for t in targets if (k := _confirmed_by(counted, t)) is not None and k != record_decide.CD]
    return Reflection(not missing, list(missing), unconfirmed)


def _confirmed_by(counted: list[record_decide.Record], name: str) -> Optional[str]:
    """届け先 `name` の反映を最初に記録した記録の確かめ方（`confirmation` の値。反映の記録が無ければ None）。"""
    for r in counted:
        if name in r.environments and r.confirmation is not None and name in r.confirmation:
            return r.confirmation[name]
    return None


def records_verdict(issue: int, view: Mapping[str, Any], enforced: bool, excluded: bool = False) -> Verdict:
    """`release-steps records --version` の outputs 1 つから、課題を閉じてよいか（設計書の「close-check の結果」）。

    バージョン付きの代表（`targets` を持たない）は、同じ値・単位の最後のテストの記録 1 件を `verdict` で判定し、`release` は None。
    バージョンの無い代表は、反映がそろったかを見てから、対象の届け先ごとに `record_decide.pair_verdict` で判定する
    （悪い方を優先する: 反映がそろわない → 不合格 → 再検証待ち → 保留 → 行の無い届け先 → 合格）。

    `acceptance_targets` があれば（対応の記録がある値。#4735）、確認対象のハッシュ値が今と同じ行だけを数える。数える行が無い課題は
    `_waiting` の順で閉じない。`excluded` は設定でリリース後テストの条件を外したか（外せば訂正の後の再検証を求めない）。"""
    rep_json = view["release"]
    targets = tuple(view["targets"]) if view["targets"] is not None else None
    held = acceptance_targets_of(view)
    if rep_json is not None and targets is None:
        checks = record_decide.verifications_of(view["verifications"], rep_json.get("version"), rep_json.get("unit"))
        return _versioned_verdict(issue, checks, held, enforced, excluded)._replace(release=None)
    rep = record_decide.parse_record_json(rep_json) if rep_json is not None else None
    if rep is None or targets is None:
        missing = [] if targets is None else list(targets)
        return Verdict(KEEP, "今回のリリースのリリース記録が無い", False, Reflection(False, missing, [])._asdict())
    releases = [r for r in (record_decide.parse_record_json(j) for j in view[record_decide.RELEASES]) if r is not None]
    reflection = _release_view(rep, releases, targets)
    release = reflection._asdict()
    if not reflection.complete:
        return Verdict(KEEP, f"反映がそろっていない（まだの届け先: {', '.join(reflection.missing)}）", False, release)
    checks = record_decide.verifications_of(view["verifications"], rep.version, rep.unit)
    waits: dict[str, str] = {}
    if held is not None:
        checks, waits = _stale_waits(issue, checks, targets, held, excluded)
    return _targets_verdict(issue, checks, targets, enforced, release, waits)


def _stale_waits(
    issue: int, checks: list[Mapping[str, Any]], targets: tuple[str, ...], held: Targets, excluded: bool
) -> tuple[list[Mapping[str, Any]], dict[str, str]]:
    """数える行だけにしたテストの記録と、数える行が無い届け先のうち閉じない理由のある届け先（届け先 → 理由）。

    数える行が無い届け先では、その組の行はどれもハッシュ値が今と違うか持たない（`_waiting` の `stale`）。"""
    counted = record_decide.current_checks(checks, held.values)
    waits: dict[str, str] = {}
    for t in targets:
        if record_decide.pair_verdict(counted, t, issue) is not None:
            continue
        why = _waiting(issue, held, bool(record_decide.pair_rows(checks, t, issue)), checks, False, excluded)
        if why is not None:
            waits[t] = why
    return counted, waits


def _targets_verdict(
    issue: int,
    checks: list[Mapping[str, Any]],
    targets: tuple[str, ...],
    enforced: bool,
    release: dict[str, Any],
    waits: Mapping[str, str],
) -> Verdict:
    """反映がそろったバージョンの無い代表の、対象の届け先ごとの判定（悪い方を優先する: 不合格 → 再検証待ち → 保留 → 行の無い届け先 → 合格）。

    `waits` は数える行が無く閉じない理由のある届け先（`_stale_waits`。対応の記録の無い値では空）。"""
    got = {t: record_decide.pair_verdict(checks, t, issue) for t in targets}
    failed = [t for t, v in got.items() if v == "failed"]
    if failed:
        return Verdict(KEEP, f"リリース後テストが不合格の届け先がある: {', '.join(failed)}", False, release)
    if waits:
        listed = ", ".join(f"{t}（{why}）" for t, why in waits.items())
        return Verdict(KEEP, f"再検証待ちの届け先がある: {listed}", False, release)
    waiting = [t for t, v in got.items() if v == "not_run"]
    if waiting:
        return Verdict(ASK, f"保留（not_run）の届け先がある: {', '.join(waiting)}。閉じるかを人が決める", False, release)
    absent = [t for t, v in got.items() if v is None]
    if absent and enforced:
        return Verdict(KEEP, f"その課題の行を持つリリース後テストの記録が無い届け先がある: {', '.join(absent)}", False, release)
    if absent:
        return Verdict(CLOSE, f"その課題の行が無い届け先がある（条件 2 を見ない）: {', '.join(absent)}", False, release)
    return Verdict(CLOSE, "対象の届け先のすべてでリリース後テストに合格した", True, release)


class Condition(NamedTuple):
    """閉じる条件 1 つの扱い。`excluded` は設定で外したか、`reason` はその理由、`enforced` は今回の呼び出しで求めるか。"""

    excluded: bool
    reason: Optional[str]
    enforced: bool


def conditions_of(rules: Mapping[str, CloseRule], require: bool) -> dict[str, Condition]:
    """閉じる条件ごとの扱い（結果 JSON では `Condition._asdict()` の形）。

    `--require` に当たる条件（リリース後テストの記録）は `--require` があり外していないときだけ求める。
    ほかの条件（振り返りの行）は外していなければ求める（行は手順書の AI が確かめる）。
    """
    flagged = flow.require_flag_condition()
    out: dict[str, Condition] = {}
    for name, rule in rules.items():
        excluded = not rule.required
        enforced = not excluded and (require if name == flagged else True)
        out[name] = Condition(excluded, rule.reason if excluded else None, enforced)
    return out


# 最終工程（`records close-release --stage`）。`デプロイ` は条件 1、`リリース後テスト` は条件 2、`振り返り` は「振り返り:」の行で満たす
DEPLOY, VERIFY, RETRO = "デプロイ", "リリース後テスト", "振り返り"
FINAL_STAGES = (DEPLOY, VERIFY, RETRO)
# 「振り返り:」の行が無いか、最後のリリース記録より前のコメントを指す課題を閉じない理由
NO_RETRO = "「振り返り:」の行が無いか、最後のリリース記録より前に投稿されたコメントを指す"


def needs_retro(stage: str, conditions: Mapping[str, Condition]) -> bool:
    """最終工程が `振り返り` で、「振り返り:」の行（`--require` に当たらない条件）を設定で外していないか。"""
    flagged = flow.require_flag_condition()
    return stage == RETRO and any(c.enforced for name, c in conditions.items() if name != flagged)


def close_verdict(issue: int, view: Mapping[str, Any], conditions: Mapping[str, Condition], stage: str, retro_after: bool) -> Verdict:
    """設計（分割）の「閉じる条件の判定」。`records_verdict` の合否（条件 1・2）に、`stage` の最終工程の記録（条件 3）を足す。

    記録そのものを求めるのは `--require`（`conditions` の `enforced`）か `stage` が `リリース後テスト` のときで、設定で外していないこと。
    `retro_after` は、本文の「振り返り:」の行が最後のリリース記録より後に投稿されたコメントを指すか。閉じる前と確かめ直すときの両方が呼ぶ。"""
    tested = conditions[flow.require_flag_condition()]
    enforced = tested.enforced or (stage == VERIFY and not tested.excluded)
    got = records_verdict(issue, view, enforced, tested.excluded)
    if got.decided == KEEP or retro_after or not needs_retro(stage, conditions):
        return got
    return Verdict(KEEP, NO_RETRO, got.verified, got.release)


class ClosedEntry(NamedTuple):
    """`records close-release` が閉じた 1 件。`target` は閉じたときの確認対象のハッシュ値、`closed_at` は close の応答の時刻。

    チケットでは、完了を送る前に `closed_at` を空にして書き、読み直した時刻で埋める（空は、送信が届いたかをまだ確かめていない 1 件）。"""

    issue: int
    target: str
    closed_at: str


# 閉じた後の扱い（`after_close`）: 閉じたままにする・開き直す・触らずに報告する
STAY, REOPEN, REPORT = "keep", "reopen", "report"


def after_close(entry: ClosedEntry, targeted: bool, closable: bool, state: str, closed_at: str) -> str:
    """このコマンドが閉じた課題の、確かめ直した後の扱い。

    今閉じていないか `closed_at` が違えば（後で誰かが開いたか閉じ直した）`report`。対象から外れたか、読み直した記録で閉じてよく
    ならなければ `reopen`。ほかは `keep`（確認対象のハッシュ値が `entry.target` と違うだけでは開き直さない）。"""
    if state != "CLOSED" or closed_at != entry.closed_at:
        return REPORT
    if not targeted or not closable:
        return REOPEN
    return STAY


def excluded_note(conditions: Mapping[str, Condition]) -> str:
    """閉じる報告へ転記する、設定で外した条件と理由（無ければ空）。"""
    names = [f"{name}（{c.reason}）" for name, c in conditions.items() if c.excluded]
    return f"。設定で外した条件: {', '.join(names)}" if names else ""


def _stage_line(stage: str) -> re.Pattern[str]:
    return re.compile(rf"^- \[( |x)\] {re.escape(stage)}(?:[^\S\n].*)?$", re.MULTILINE)


def mark_stage(body: str, stage: str, stamp: str) -> Optional[str]:
    """進行のセクションの工程の行にチェックを付けた本文。記録済み・セクションか行が無ければ None（書き換えない）。"""
    start = body.find(ISSUE_SECTION)
    if start < 0:
        return None
    end = body.find(SECTION_END, start)
    stop = end if end >= 0 else len(body)
    m = _stage_line(stage).search(body, start, stop)
    if m is None or m.group(1) == "x":
        return None
    return body[: m.start()] + f"- [x] {stage} — {stamp}" + body[m.end() :]
