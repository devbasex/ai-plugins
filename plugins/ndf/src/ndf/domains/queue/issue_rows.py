"""`ndf supervisor --status` に出す、リポジトリ 1 つの Issue の行（項目の result・番号・理由）を、計画の項目から組む。何も進めず、外の口も読まない。

行に題・待っている理由・質問の ID を添えて項目にするのは `status`。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.domains.queue import (
    admission_rows,
    arrival,
    authors,
    debt_first,
    decisions,
    earlier_asks,
    holds,
    open_pulls,
    owned,
    referee,
    start_waits,
    verify_cycle,
    verify_plan,
)
from ndf.domains.queue.events import HUMAN_WORK
from ndf.domains.queue.shape import (
    ANSWERS,
    CHOSEN,
    CONTINUES,
    ESCALATED,
    OLD_PLANS,
    OWNED,
    REPEATED,
    UNAPPROVED,
    UNBLOCK,
    VERIFYING,
    WAITS,
    escalated_rows,
    issue_name,
    open_asks,
    outside_scope,
    may_ask,
    owned_issues,
    repeated_issues,
    shown_issues,
    verifying_issues,
    waiting_issues,
)

# 本文の着手の条件が揃うのを待つ Issue の項目の result: 人の作業が残る・ほかの条件だけが残る（#6154）
WAITING_ON = "waiting_on"
# 回答した承認の項目の result
ANSWERED = "answered"
# blocked by でキューに入らない Issue の項目の result と、リポジトリごとに出す件数の上限（全体の件数は `blocked_total`）
BLOCKED, BLOCKED_SHOWN = "blocked", 20
# blocked by が閉じたら判断を待たずにキューの先頭へ戻す Issue（計画の `unblock`）の項目の理由。件数の上限によらず出す（#6792）
REQUEUE_WHY = "開いた blocked by が閉じたら、判断を待たずにキューの先頭へ戻す"
# オーガナイザーへ上げたものの種類 → `--status` の理由の頭（並びは出す順）。閉じた Issue の作業場所は、未保存の変更があるので消せない
# （確かめと削除のリクエスト。#6751）
ESCALATED_WORDS = {referee.STUCK_KIND: "止まりが直らない", referee.WORKTREE_KIND: "作業場所を消せない", referee.LOOP_KIND: "待ちが輪になる"}


def blocked_only(entry: Mapping[str, Any]) -> list[int]:
    """開いた blocked by だけが流さない理由の Issue（計画のほかの項目に出るもの・流してよい範囲の外・外している途中は除く）。"""
    if entry["leaving"]:
        return []
    elsewhere = {*shown_issues({**entry, "blocked": []}), *outside_scope(entry, entry["blocked"])}
    return [n for n in entry["blocked"] if n not in elsewhere]


# 他のマシンが流している Issue の、オーナーとして出す項目
_MACHINE, _STEP, _PROGRESSED_AT = _HOLDER_FIELDS = ("machine", "step", "progressed_at")


def lock_holders(entry: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """他のマシンが流している Issue の項目の名前 → マシンと進み具合。"""
    return {f"#{lk['issue']}": {k: lk.get(k) for k in _HOLDER_FIELDS} for lk in entry["locked"]}


def _holder_text(locked: Mapping[str, Any]) -> str:
    """他のマシンが流している Issue の、マシンと進み具合。前のバージョンの NDF が掛けたロックは進み具合を持たない。"""
    step, at = locked.get(_STEP) or "不明", locked.get(_PROGRESSED_AT) or "不明"
    return f"他のマシン {locked[_MACHINE]} が流している（工程: {step}・最後に進んだ時刻: {at}）"


def issue_rows(entry: Mapping[str, Any], asked: Mapping[decisions.Key, Mapping[str, Any]]) -> list[tuple[str, int, Optional[str]]]:
    """リポジトリ 1 つの Issue の（項目の result・番号・理由）。承認待ち（`APPROVALS`）は材料を添えるので入れない。
    `asked` は出した決めることの質問（`decisions.asked`）。"""
    rows = [("running", n, None) for n in [*entry["running"], *verify_cycle.running_verifies(entry)]]
    rows += _queued_rows(entry) + _blocked_rows(entry)
    repeated = repeated_issues(entry)  # 流すのをやめた Issue は、判断を待つ止まりと重ねて出さない
    rows += [("stuck", s["issue"], s["reason"]) for s in entry["stuck"] if s["issue"] not in repeated]
    rows += [("asking", a["issue"], a["question"]) for a in open_asks(entry)]  # 条件待ちの Issue は問わない（#6423）
    waiting = waiting_issues(entry)  # 条件待ちの Issue は、確かめ待ちと重ねて出さない
    rows += [(VERIFYING, v["issue"], v["reason"]) for v in entry[VERIFYING] if v["issue"] not in waiting]  # 確かめ待ち: reason は残りの条件
    rows += [(VERIFYING, n, f"ndf verify の待つステップで、{at} まで待つ") for n, at in verify_cycle.waiting_verifies(entry)]  # #6667
    shown = {*entry["running"], *entry["queue"], *verifying_issues(entry), *waiting}  # 流し直した・並べた続きは重ねて出さない
    # 続きがある: reason は残りの件数（#6608）
    rows += [(CONTINUES, c["issue"], c["reason"]) for c in entry[CONTINUES] if c["issue"] not in shown]
    rows += _approval_rows(entry) + held_rows(entry, asked)
    others = owned_issues(entry)  # ほかの計画が受け持つ Issue は、どこが受け持つかだけを出す（#7877）
    return [row for row in rows if row[1] not in others] + [(OWNED, n, text) for n, text in owned.held_texts(entry).items()]


def _queued_rows(entry: Mapping[str, Any]) -> list[tuple[str, int, Optional[str]]]:
    """キューの Issue の行。理由が重なれば、後に入れたものを出す。"""
    whys = {n: f"動作を止めている不具合なので、リファクタリングより前に流す: {why}" for n, why in debt_first.stopping_whys(entry).items()}
    whys.update({row["issue"]: row["text"] for row in debt_first.debt_states(entry)})  # 起票からの日数（#7254）
    whys.update(open_pulls.planned(entry))  # 計画で流す PR は、流すと決めた理由を出す（#7119）
    outside = authors.outside_texts(entry, outside_scope(entry, entry["queue"]))  # 始まらないので、流す理由より先に伝える（#7613）
    whys.update({n: f'{why}なので始まらない。流すなら ndf supervisor --ask "{issue_name(entry, n)} を流す"' for n, why in outside.items()})
    return [("queued", n, whys.get(n)) for n in entry["queue"]]


def _blocked_rows(entry: Mapping[str, Any]) -> list[tuple[str, int, Optional[str]]]:
    """開いた blocked by だけで流さない Issue の行。待ちが外れたら流すものを先に全部出し、残りは件数 `BLOCKED_SHOWN` で切る（#6792）。"""
    blocked, requeue = blocked_only(entry), set(entry[UNBLOCK])
    rows = [(BLOCKED, n, REQUEUE_WHY) for n in blocked if n in requeue]
    return rows + [(BLOCKED, n, None) for n in blocked if n not in requeue][:BLOCKED_SHOWN]


def _approval_rows(entry: Mapping[str, Any]) -> list[tuple[str, int, Optional[str]]]:
    """題と本文の確かめか本人の承認を待つ Issue の行（#7597）。流すと選ばれていないものは件数 `BLOCKED_SHOWN` で切る（番号のすべては
    `metrics.repos` の `outside_why` にある）。開発中に止まったものは、止まった工程を添える。"""
    waiting = sorted(admission_rows.shown_rows(entry), key=lambda row: not row[CHOSEN])
    chosen = sum(1 for row in waiting if row[CHOSEN])
    rows = [(UNAPPROVED, r["issue"], _approval_text(r)) for r in waiting[: chosen + BLOCKED_SHOWN]]
    stopped = entry[UNAPPROVED] if UNAPPROVED in entry else []  # 前の形の計画の途中の周には項目が無い
    return rows + [
        (UNAPPROVED, r["issue"], f"開発中に止まり、承認か内容の戻しを待っている（工程: {r['step']}）: {r['reason']}") for r in stopped
    ]


def _approval_text(row: Mapping[str, Any]) -> str:
    why = authors.WHYS[row["why"]]
    return why if row["reason"] == why else f"{why}: {row['reason']}"


def held_rows(entry: Mapping[str, Any], asked: Mapping[decisions.Key, Mapping[str, Any]]) -> list[tuple[str, int, Optional[str]]]:
    """条件待ち・人の要望で待たせている・オーガナイザーへ上げた・他のマシンが持つ・流すのをやめた・回答した Issue の行。"""
    up, covered = referee.escalated_decisions(entry), earlier_asks.rows_left_to_asks(entry)
    checks = verify_plan.check_waits(entry)
    late = verify_cycle.arrivals_by_issue(entry)
    rows = [
        _with_arrival(_with_regather(_waiting_item(w, asked, up, covered, may_ask(entry, w["issue"])), checks), late) for w in entry[WAITS]
    ]
    rows += [(WAITING_ON, n, text) for n, text in holds.hold_texts(entry).items()]  # 人の要望で待たせている（#6628・#6830）
    rows += [
        (ESCALATED, e["issue"], f"{words}（{e['what']}）: {e['reason']}")
        for kind, words in ESCALATED_WORDS.items()
        for e in escalated_rows(entry)
        if e["kind"] == kind
    ]
    rows += [("locked", lk["issue"], _holder_text(lk)) for lk in entry["locked"]]
    rows += [(HUMAN_WORK, o["issue"], o["text"]) for o in (entry[OLD_PLANS] if OLD_PLANS in entry else ()) if o["using"]]  # #7902
    rows += [(REPEATED, n, f"同じ失敗: {r['kind']}") for r in entry[REPEATED] for n in r["issues"]]
    rows += [(ANSWERED, a["issue"], "承認した" if a["approved"] else f"却下した: {a['reason']}") for a in entry[ANSWERS]]
    return rows


def _waiting_item(
    row: Mapping[str, Any],
    asked: Mapping[decisions.Key, Mapping[str, Any]],
    up: set[decisions.Key],
    covered: set[decisions.Key],
    may_ask: bool,
) -> tuple[str, int, str]:
    """本文の着手の条件が揃うのを待つ Issue 1 件の（項目の result・番号・理由）。決めることが残れば、オーガナイザーへ上げた（`up`）なら
    決めることと回答の仕方を、先の質問への回答で決まるなら（`covered`）その回答を待つことを、まだならレフェリーが決めるのを待つことを、人の作業が残れば人がすることを理由にする。
    この計画が受け持てていなければ（`may_ask` が偽）、人の作業は頼まない（#7902）。"""
    found = start_waits.decisions_of(row)
    if any((row["issue"], c["text"]) in up for c in found):
        return ESCALATED, row["issue"], f"レフェリーが決められなかった: {decisions.decisions_text(row, asked)}"
    if any((row["issue"], c["text"]) in covered for c in found):
        return WAITING_ON, row["issue"], f"先に出した承認の質問への回答を待つ: {' / '.join(c['text'] for c in found)}"
    if found:
        return WAITING_ON, row["issue"], f"レフェリーが決めるのを待つ: {' / '.join(c['text'] for c in found)}"
    if start_waits.human_work_of(row) and not may_ask:
        return WAITING_ON, row["issue"], "どの計画が受け持つかを確かめられるまで、人の作業を頼まない"
    if start_waits.human_work_of(row):
        return HUMAN_WORK, row["issue"], start_waits.human_work_text(row)
    return WAITING_ON, row["issue"], f"着手の条件が揃うのを待つ: {start_waits.wait_text(row)}"


def _with_regather(item: tuple[str, int, str], checks: list[dict[str, Any]]) -> tuple[str, int, str]:
    """条件待ちの行 `item` の理由に、確かめられなかった `check:` の行を次に集める時刻を足す（#7188）。待つ行が無ければそのまま。"""
    result_, number, reason = item
    text = verify_plan.regather_text([c for c in checks if c["issue"] == number])
    return item if text is None else (result_, number, f"{reason}。{text}")


def _with_arrival(item: tuple[str, int, str], late: Mapping[int, Sequence[Mapping[str, str]]]) -> tuple[str, int, str]:
    """条件待ちの行 `item` の理由に、変更が届くのを待つ `check:` の行の、待っているものと説明を足す（#7245）。"""
    result_, number, reason = item
    texts = dict.fromkeys(arrival.arrival_text(r) for r in (late[number] if number in late else ()))
    return (result_, number, f"{reason}。{' / '.join(texts)}") if texts else item
