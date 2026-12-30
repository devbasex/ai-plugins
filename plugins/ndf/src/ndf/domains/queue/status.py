"""`ndf supervisor --status` の結果: 計画の記録と中断の求めから、項目と数を組む。何も進めず、外の口（GitHub・AI）も読まない。

まだ流していない Issue（キューで待機するものと、開いた blocked by が残ってキューに入らない前工程待ちのもの）には、待っている理由を種類の値で `waits` に並べる。
待機中の Issue には、計画の全体（リポジトリをまたぐ）で何番目に始まる見込みか（`start_forecast`）も `start_position` に出す（#7228）。
本文の `## 着手の条件` が揃うのを待つ Issue は、人の作業が残れば人の作業待ち（`human_work`。reason は人がすることと済んだことの書き方）、
ほかは条件待ち（`waiting_on`。reason は揃っていない条件）として出す（#6154）。
人の作業待ちの項目は、人の作業を 1 件ずつ分けた形（文・手順・行える場所・元の Issue）を `human_rows` に持つ（#7064）。
人の要望で、ある Issue が始まる（か閉じる）まで待たせている Issue は、条件待ち（`waiting_on`。reason は待つ相手と条件）として出す（#6628）。決めるだけの `decide:` の行が残れば、人の作業より先に
レフェリーが決めるのを待つ条件待ち（`waiting_on`）として出し、レフェリーが決められずにオーガナイザーへ上げた行は、オーガナイザーへ上げたもの
（`escalated`。reason は決めることと回答の仕方）として出す（#6437・#6488）。直らずにオーガナイザーへ上げた止まりも `escalated` で出す。
流している Issue がマージの前で先の PR などを待っていれば、reason に待っている相手と時間を出す（#6271）。
記録が古いままなら、待っている相手でなく固まっていることと最後に工程を記録した時刻を出す（#6424）。
blocked by が閉じたらキューの先頭へ戻す Issue（`unblock`）は、件数の上限によらず blocked の項目に理由を添えて出す（#6792）。
題と blocked by の相手は周が計画に残した値（`shape.FACTS`）で、読んだ時刻を `metrics.repos` の `facts_at` に出す（#5998）。
回答を待つ検証リクエスト（`ndf ask`）は、計画の外でも `verification` の項目に出し、reason に回答の仕方を書く（#6389）。
`ndf ask` の質問を指す asking の行（決めることの質問・検証リクエスト）は、その ID を `asks` に持つ（#6475）。
オーガナイザーの受け付けにある質問は `asks` に持たず、捌くのを待つ数を `metrics.intake` に出す（#6518）。
棚卸しは、待たせている・流しているものと最後に終わったものの結果（直した件数・閉じた件数・人の判断待ち）を `stocktake` の項目に出す（#6439）。
残りにコードの作業がある `partial` で終わり、まだ流し直していない Issue は、終わったでなく続きがある（`continues`。reason は残りの件数）として出す（#6608）。
計画が起票した確かめの Issue も待機中（`queued`）として `position` 付きで出し、同じ環境の確かめが `parallel` に達して始められなければ、
`waits` に環境の待ち（`environment`）を出す（#6624）。
確かめの Issue の項目は、待機中・流している間・待つステップのどれでも、確かめる元の Issue の番号（`verifies`）と環境の名前（`environment`）を持つ（#6667）。
バージョンの確認のまとめの項目は、確認がまだ残る元の Issue の番号を `verifies` に持つ（`environment` は持たない。#6720）。
オーガナイザーへ渡している運用の Issue は `handed` として、次の手順と行う人を reason と `operation` に、回答を待つ検証リクエストを `asks` に出す（#7175）。
流している Issue の項目は、スロットの状態（`slot`）を持ち、マージの工程にいれば、その中で何をしているか（`merge_phase`）を持つ。
スロットを使っている数（`metrics.running`）の内訳を `metrics.running_by` に出す（#6766）。
版上げの項目は、手で始めたものも計画が始めたものも同じ形で 1 つだけ出し、ステップ・PR・始めた時刻を持つ（#7043）。出すバージョンを `version` に持ち、質問への回答を断ったら理由と受け取れる文の例を `refused_answer` に持つ（#6880）。
主リポジトリとサブリポジトリの対になる Issue のうち、片方だけ済んだ組は、済んでからの日数（`days`）を持つ `pair` の項目に出す。口を作る側を待つ
使う側は `waits` に `counterpart`（済むのを待つ）か `counterpart_version`（変更を含むバージョンが出るのを待つ）を持つ（#7229）。
同じファイルを変えそうな、同じテーマの先の Issue が終わるのを待つ Issue は `waits` に `same_files` と相手の Issue を持つ（#7242）。
`ndf run` が作った開いている PR が上限に達したリポジトリの待機中の Issue は `waits` に `open_pulls` を持ち、数えた PR と上限は
`metrics.repos` の `open_pulls` に出る（#6979）。受け入れテストの行は、待っているものと一緒に `metrics.acceptance_tests` に出す（`acceptance`。#7246）。数えなかった PR と理由は同じ項目の `skipped` と要約の文に出る（#6999）。"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import launch_slot
from ndf.contracts import result
from ndf.core import places, settings, tracker
from ndf.domains.ask import store as ask_store
from ndf.domains.ask import intake, kids, verify, window
from ndf.domains.queue import (
    acceptance,
    arrival,
    authors,
    concurrency,
    connections,
    debt_first,
    decisions,
    discover,
    dependency_patrol,
    doc_patrol,
    doc_split,
    events,
    health,
    holds,
    open_pulls,
    operations,
    pairs,
    patrol_times,
    person_holds,
    plan,
    priority,
    referee,
    release_fixes,
    release_run,
    run_progress,
    scope,
    start_forecast,
    start_waits,
    starts,
    stocktake,
    theme_files,
    token_use,
    upgrade_issue,
    verifications,
    verify_cycle,
    verify_plan,
)
from ndf.domains.queue import runner as runners
from ndf.domains.queue.account_usage import LIMITED, RESETS
from ndf.domains.queue.answers import HELD
from ndf.domains.queue.events import HUMAN_WORK, MAIN_DIR, MAIN_DIR_BEHIND
from ndf.domains.queue.pause import paused
from ndf.domains.queue.settle_release import NEXT_VERSIONS, REFUSED, release_brief
from ndf.domains.queue.shape import (
    AGAIN,
    ANSWERS,
    APPROVALS,
    APPROVED,
    BASE_RED,
    BUSY,
    CI_WAITING,
    CONTINUES,
    DISK,
    FILTER_FAULT,
    GONE_KEYS,
    MAIN_BEHIND,
    ESCALATED,
    FACTS,
    FACTS_AT,
    FAILED,
    HANDED,
    NEWER_VERSION,
    BLOCKED_BY,
    PAIR_WAITS,
    RELEASE_ASK,
    RELEASE_HELD,
    RELEASE_RUN,
    RELEASE_STOP,
    REPEATED,
    RUNNING,
    DEBTS,
    THEMES,
    UNBLOCK,
    VERIFYING,
    WAITING,
    WAITS,
    ci_waiting,
    discovering,
    escalated_rows,
    handed_issues,
    initial,
    issue_name,
    locked_issues,
    new_entry,
    open_asks,
    outside_scope,
    release_changes,
    repeated_issues,
    run_slot,
    shown_issues,
    slots_used,
    urgent_issues,
    stocktaking,
    verifying,
    verifying_issues,
    waiting_issues,
)
from ndf.domains.relay import queue_window
from ndf.domains.run import flow, gate_brief, material, queue_slot, release_progress, report, stops, talks, transfers
from ndf.domains.run.spend import Spend

# 認証が切れて判断と新しい ndf run を止めている項目の result
AUTH_STOPPED = "auth_stopped"
# ディスクの空きが下限を下回り、新しい Issue を始めないリポジトリの項目の result（#6751）
DISK_LOW = "disk_low"
# 対象のチケットの抽出条件を使えないので、新しい Issue を始めないリポジトリの結果（#7178）
FILTER_STOPPED = "filter_stopped"
# 公開の設定から外したキーが残っているので、判断も起動もしないリポジトリの結果（#7719）
GONE_STOPPED = "gone_keys_stopped"
# 承認を待つが、PR の先頭・CI・衝突が揃うまで問わない項目の result（#6399）
APPROVAL_HELD = "approval_held"
# 状態の形のバージョン。項目を消すか意味を変えるときに上げ、足すだけなら上げない。
# 上げるのは、読み手（nd-factory の nd ランタイム）が新しいバージョンを読めるリリースが出た後にする（#6645）
STATE_FORMAT = 1
# 窓口の会話に計画の見張りが付かないことの 1 文（#6506）
NO_WATCH = "窓口の会話（{session}）には起床の hook の登録が無いので、会話が止まっても計画の見張り（ndf supervisor --wait）は付かない"
# 待っている理由の種類: 待機（ほかの理由が無い）・前工程待ち（blocked by）・アカウントの上限・認証切れ・中断中・ほかのマシンが流している
SLOT, ACCOUNT_LIMIT, AUTH, PAUSED, OTHER_MACHINE = "slot", "account_limit", "auth", "paused", "other_machine"
# 待っている理由の種類: 確かめの Issue の環境が、同じ環境を同時に使う数（`parallel`）に達している（#6624）
ENVIRONMENT = "environment"
# 待っている理由の種類: 運用の Issue の、同時に渡す数が上限・「後で」にして渡し直さない間（#7175）
HANDS_FULL, POSTPONED_WAIT = "operations_full", "postponed"
# 本文の着手の条件が揃うのを待つ Issue の項目の result: 人の作業が残る・ほかの条件だけが残る（#6154）
WAITING_ON = "waiting_on"
# blocked by でキューに入らない Issue の項目の result と、リポジトリごとに出す件数の上限（全体の件数は `blocked_total`）
BLOCKED, BLOCKED_SHOWN = "blocked", 20
# blocked by が閉じたら判断を待たずにキューの先頭へ戻す Issue（計画の `unblock`）の項目の理由。件数の上限によらず出す（#6792）
REQUEUE_WHY = "開いた blocked by が閉じたら、判断を待たずにキューの先頭へ戻す"
# オーガナイザーへ上げたものの種類 → `--status` の理由の頭（並びは出す順）。閉じた Issue の作業場所は、未保存の変更があるので消せない
# （確かめと削除のリクエスト。#6751）
ESCALATED_WORDS = {referee.STUCK_KIND: "止まりが直らない", referee.WORKTREE_KIND: "作業場所を消せない", referee.LOOP_KIND: "待ちが輪になる"}


# 結果の metrics のリポジトリの、担当者の絞りについて知らせることの項目（`_assignee_note`）
ASSIGNEE_NOTE = "assignee_note"


# 計画を回しているプロセスの、AI の起動の待ち（`metrics`。#7737）
LAUNCH_WAIT = "launch_wait"


def stop_text(entry: Mapping[str, Any], stop: Mapping[str, Any]) -> str:
    """計画の項目 `entry` に人の「まだ出さない」（`stop`）を残していることと、その解き方（#6110）。変更要求の直しを待つなら、待っている Issue（#7280）。"""
    if release_changes(entry):
        return release_fixes.fixes_text(entry)
    until = f"か、{issue_name(entry, stop['until'])} が閉じると 1 回だけもう一度問う" if stop["until"] is not None else ""
    return (
        "人が「まだ出さない」と回答したので、バージョンを出すかをもう一度問わず、出さない。"
        f"解くには ndf supervisor --ask で出すと回答する（例「minor で出す」「本番へ出す」）{until}"
    )


# 起動した版上げの状態 → 次のバージョンを出す見込みの種類と、項目の result。承認を受けたものの見込みは、ほかの出す前のバージョンと同じに決める
_OF_RELEASE_RUN = {
    RUNNING: ("running", "running"),
    WAITING: ("asking", "asking"),
    APPROVED: (None, "answered"),
    FAILED: ("failed", "stuck"),
    BUSY: ("held", "locked"),  # ほかが進める版上げのロックが外れるのを待つ。止まりにしない（#6648）
}


def release_outlook(state: Mapping[str, Any], main: str) -> dict[str, Any]:
    """リポジトリ 1 つの次のバージョンを出す見込み（`ndf supervisor --status` で利用先の会話が読む。#5938）。

    `state` は見込みの種類: `asking`（人の回答を待つ。版上げの PR の承認を含む）・`running`（版上げが動いている）・`failed`（直近の版上げが失敗した）・`starting`（次に起動する）・`held`（デフォルトブランチの CI・認証・前のバージョンからの最短の間隔で止めている。ほかのマシンかプロセスが進める版上げのロックが外れるのを待つときも。#6648）・
    `not_yet`（直近の判断は出さないと決めた）・`stopped`（人が「まだ出さない」と回答したのでもう一度問わない。#6110）・`unjudged`（まだ判断していない）。
    `level` はバージョン種別、`reason` は判断の根拠の値。`stopped` では `reason` が止めの解き方で、`until` が添えた条件の Issue。"""
    entry = {**new_entry(), **state["repos"][main]}
    last = next((j for j in reversed(state["judgments"]) if j["repo"] == main and "answer" in j), None)
    out: dict[str, Any] = {
        "level": None,
        "reason": None if last is None else last["answer"]["evidence"],
        "judged_at": None if last is None else last["at"],
    }
    if (ask := entry[RELEASE_ASK]) is not None:
        return {**out, "state": "asking", "level": ask["level"], "reason": ask["question"]}
    if (run := entry[RELEASE_RUN]) is not None and (kind := _OF_RELEASE_RUN[run["state"]][0]) is not None:
        return {**out, "state": kind, "level": run["level"], "reason": out["reason"] if run["reason"] is None else run["reason"]}
    if (stop := entry[RELEASE_STOP]) is not None:
        return {**out, "state": "stopped", "reason": stop_text(entry, stop), "until": stop["until"]}
    if entry["release"]:
        held = _held_reasons(entry)
        return {**out, "state": "held" if held else "starting", "level": entry["release"], **({"held": held} if held else {})}
    return {**out, "state": "unjudged" if last is None else "not_yet"}


def _held_reasons(entry: Mapping[str, Any]) -> list[str]:
    """次のバージョンを出すのを止めている理由（デフォルトブランチの CI・認証・前のバージョンからの最短の間隔）。"""
    held = [f"デフォルトブランチ {entry[BASE_RED]['branch']} の CI が落ちている"] if entry[BASE_RED] else []
    held += [f"認証が切れている（{kind}）" for kind in entry["auth"]]
    return [*held, entry[RELEASE_HELD]] if entry[RELEASE_HELD] else held


def _blocked_only(entry: Mapping[str, Any]) -> list[int]:
    """開いた blocked by だけが流さない理由の Issue（計画のほかの項目に出るもの・流してよい範囲の外・外している途中は除く）。"""
    if entry["leaving"]:
        return []
    elsewhere = {*shown_issues({**entry, "blocked": []}), *outside_scope(entry, entry["blocked"])}
    return [n for n in entry["blocked"] if n not in elsewhere]


def _waiting_kinds(entry: Mapping[str, Any], number: int, common: list[str], own: frozenset[str]) -> list[str]:
    """待っている理由のうち、種類だけで示すもの（引数は `_waiting_reasons` と同じ）。"""
    given = number in operations.marked_issues(entry)  # オーガナイザーへ渡す運用の Issue。スロットを使わない（#7175）
    # 急ぎの Issue は、マージ待ちが満杯でも始める（#6820）
    skipped = {starts.MERGE_FULL} if given or number in urgent_issues(entry) else set()
    skipped |= {connections.AI_WAIT} if given else {HANDS_FULL}  # 運用の Issue を渡すのに AI は使わない
    kinds = [kind for kind in common if kind not in skipped]
    kinds += [AUTH] if entry["auth"] else []
    kinds += [OTHER_MACHINE] if number in locked_issues(entry) else []
    kinds += starts.queue_holds(entry, number, set(own))
    kinds += [POSTPONED_WAIT] if number in operations.postponed_issues(entry) else []
    return kinds


def _waiting_reasons(entry: Mapping[str, Any], number: int, common: list[str], own: frozenset[str] = frozenset()) -> list[dict[str, Any]]:
    """まだ流していない Issue が待っている理由のすべて。`common` は計画の全体にかかる理由の種類、`own` はこのマシンの計画のリポジトリの名前。
    空きスロットがあっても始めない理由（`starts.queue_holds`）も並べ、`slot` はほかの理由が無いときだけ出す（#6795）。"""
    waits: list[dict[str, Any]] = [{"kind": kind} for kind in _waiting_kinds(entry, number, common, own)]
    if number in entry["blocked"]:
        waits.append({"kind": BLOCKED_BY, "issues": next((f[BLOCKED_BY] for f in entry[FACTS] if f["issue"] == number), [])})
    waits += [{"kind": w["kind"], "issues": [{k: w[k] for k in ("repo", "number")}]} for w in entry[PAIR_WAITS] if w["issue"] == number]
    if clashing := starts.file_holders(entry, number):  # 同じファイルを変えそうな先の Issue（#7242・#7254）
        waits.append({"kind": theme_files.SAME_FILES, "issues": [{"repo": entry["name"], "number": n} for n in clashing]})
    if (busy := verify_cycle.busy_environment(entry, number)) is not None:
        waits.append({"kind": ENVIRONMENT, "environment": busy})
    if verify_cycle.held_for_arrival(entry, number):
        waits.append({"kind": arrival.ARRIVAL})  # 確かめの Issue の変更が、確かめる環境に届くのを待つ（#7245）
    return waits or [{"kind": SLOT}]


def _holder_text(locked: Mapping[str, Any]) -> str:
    """他のマシンが流している Issue の、マシンと進み具合。前のバージョンの NDF が掛けたロックは進み具合を持たない。"""
    step, at = locked.get("step") or "不明", locked.get("progressed_at") or "不明"
    return f"他のマシン {locked['machine']} が流している（工程: {step}・最後に進んだ時刻: {at}）"


def _issue_rows(entry: Mapping[str, Any], asked: Mapping[decisions.Key, Mapping[str, Any]]) -> list[tuple[str, int, Optional[str]]]:
    """リポジトリ 1 つの Issue の（項目の result・番号・理由）。承認待ち（`APPROVALS`）は材料を添えるので入れない。
    `asked` は出した決めることの質問（`decisions.asked`）。"""
    rows = [("running", n, None) for n in [*entry["running"], *verify_cycle.running_verifies(entry)]]
    pulls = open_pulls.planned(entry)  # 計画で流す PR は、流すと決めた理由を出す（#7119）
    whys = {n: f"動作を止めている不具合なので、リファクタリングより前に流す: {why}" for n, why in debt_first.stopping_whys(entry).items()}
    whys.update({row["issue"]: row["text"] for row in debt_first.debt_states(entry)})  # 起票からの日数（#7254）
    whys.update(pulls)
    outside = authors.outside_texts(entry, outside_scope(entry, entry["queue"]))  # 始まらないので、流す理由より先に伝える（#7613）
    whys.update({n: f'{why}なので始まらない。流すなら ndf supervisor --ask "{issue_name(entry, n)} を流す"' for n, why in outside.items()})
    rows += [("queued", n, whys.get(n)) for n in entry["queue"]]
    rows += _blocked_rows(entry)
    repeated = repeated_issues(entry)  # 流すのをやめた Issue は、判断を待つ止まりと重ねて出さない
    rows += [("stuck", s["issue"], s["reason"]) for s in entry["stuck"] if s["issue"] not in repeated]
    rows += [("asking", a["issue"], a["question"]) for a in open_asks(entry)]  # 条件待ちの Issue は問わない（#6423）
    waiting = waiting_issues(entry)  # 条件待ちの Issue は、確かめ待ちと重ねて出さない
    rows += [(VERIFYING, v["issue"], v["reason"]) for v in entry[VERIFYING] if v["issue"] not in waiting]  # 確かめ待ち: reason は残りの条件
    rows += [(VERIFYING, n, f"ndf verify の待つステップで、{at} まで待つ") for n, at in verify_cycle.waiting_verifies(entry)]  # #6667
    shown = {*entry["running"], *entry["queue"], *verifying_issues(entry), *waiting}  # 流し直した・並べた続きは重ねて出さない
    # 続きがある: reason は残りの件数（#6608）
    rows += [(CONTINUES, c["issue"], c["reason"]) for c in entry[CONTINUES] if c["issue"] not in shown]
    return rows + _held_rows(entry, asked)


def _blocked_rows(entry: Mapping[str, Any]) -> list[tuple[str, int, Optional[str]]]:
    """開いた blocked by だけで流さない Issue の行。待ちが外れたら流すものを先に全部出し、残りは件数 `BLOCKED_SHOWN` で切る（#6792）。"""
    blocked, requeue = _blocked_only(entry), set(entry[UNBLOCK])
    rows = [(BLOCKED, n, REQUEUE_WHY) for n in blocked if n in requeue]
    return rows + [(BLOCKED, n, None) for n in blocked if n not in requeue][:BLOCKED_SHOWN]


def _held_rows(entry: Mapping[str, Any], asked: Mapping[decisions.Key, Mapping[str, Any]]) -> list[tuple[str, int, Optional[str]]]:
    """条件待ち・人の要望で待たせている・オーガナイザーへ上げた・他のマシンが持つ・流すのをやめた・回答した Issue の行。"""
    up = referee.escalated_decisions(entry)
    checks = verify_plan.check_waits(entry)
    late = verify_cycle.arrivals_by_issue(entry)
    rows = [_with_arrival(_with_regather(_waiting_item(w, asked, up), checks), late) for w in entry[WAITS]]
    rows += [(WAITING_ON, n, text) for n, text in holds.hold_texts(entry).items()]  # 人の要望で待たせている（#6628・#6830）
    rows += [
        (ESCALATED, e["issue"], f"{words}（{e['what']}）: {e['reason']}")
        for kind, words in ESCALATED_WORDS.items()
        for e in escalated_rows(entry)
        if e["kind"] == kind
    ]
    rows += [("locked", lk["issue"], _holder_text(lk)) for lk in entry["locked"]]
    rows += [(REPEATED, n, f"同じ失敗: {r['kind']}") for r in entry[REPEATED] for n in r["issues"]]
    rows += [("answered", a["issue"], "承認した" if a["approved"] else f"却下した: {a['reason']}") for a in entry[ANSWERS]]
    return rows


def _decision_questions(main: str, entry: Mapping[str, Any]) -> dict[decisions.Key, dict[str, Any]]:
    """出した決めることの質問。決めることを待つ Issue が無ければ、状態の保存先を読まない。"""
    if not any(start_waits.decisions_of(w) for w in entry[WAITS]):
        return {}
    try:
        return decisions.asked(main)
    except places.PlaceError:  # ファイル: 消えたリポジトリの質問は読めない。回答の仕方を添えずに出す
        return {}


def _handed_items(main: str, entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """オーガナイザーへ渡している運用の Issue の項目: 次の手順と行う人・回答を待つ検証リクエストの ID（#7175）。
    渡している Issue が無ければ、状態の保存先を読まない。"""
    if not (given := handed_issues(entry)):
        return []
    try:
        requests = verifications.waiting_requests(main)
    except places.PlaceError:  # ファイル: 消えたリポジトリのリクエストは読めない。ID を添えずに出す
        requests = {}
    items = []
    for number in given:
        ids = [q["id"] for q in (requests[number] if number in requests else ())]
        item = {"kind": "issue", "name": f"#{number}", "repo": main, "result": HANDED, "reason": operations.handed_text(entry, number, ids)}
        row = operations.marked_row(entry, number)
        step = {} if row is None else {operations.KEY: operations.step_fields(row)}
        items.append({**item, **step, **({"asks": ids} if ids else {})})
    return items


def _waiting_item(row: Mapping[str, Any], asked: Mapping[decisions.Key, Mapping[str, Any]], up: set[decisions.Key]) -> tuple[str, int, str]:
    """本文の着手の条件が揃うのを待つ Issue 1 件の（項目の result・番号・理由）。決めることが残れば、オーガナイザーへ上げた（`up`）なら
    決めることと回答の仕方を、まだならレフェリーが決めるのを待つことを、人の作業が残れば人がすることを理由にする。"""
    found = start_waits.decisions_of(row)
    if any((row["issue"], c["text"]) in up for c in found):
        return ESCALATED, row["issue"], f"レフェリーが決められなかった: {decisions.decisions_text(row, asked)}"
    if found:
        return WAITING_ON, row["issue"], f"レフェリーが決めるのを待つ: {' / '.join(c['text'] for c in found)}"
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


def _with_links(approval: Mapping[str, Any], issue: Optional[int] = None, ticket: Optional[tracker.TicketLink] = None) -> dict[str, Any]:
    """承認の材料に、人との窓口のリンクを示す口が組む承認の行のリンク（`links`）を足す（#6487）。"""
    return {**approval, "links": window.approval_links(approval, issue, ticket)}


def _release_items(main: str, entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """リポジトリ 1 つの、バージョンを出す質問と起動した版上げの項目。"""
    items = []
    if (ask := entry[RELEASE_ASK]) is not None:
        scope = {k: ask[k] for k in ("since", "lines", "pulls")}
        versions = ask[NEXT_VERSIONS] if NEXT_VERSIONS in ask else {}  # 前の形の計画の質問は持たない
        version = versions[ask["level"]] if ask["level"] in versions else None
        asked = {"kind": "release", "name": ask["level"], "repo": main, "result": "asking", "reason": ask["question"], "version": version}
        refused = {REFUSED: ask[REFUSED]} if REFUSED in ask else {}  # 断った理由と受け取れる文の例（#6880）
        items.append({**asked, **scope, **refused, **material.release_items(ask), gate_brief.KEY: release_brief(ask, version)})
    return items + _release_run_items(main, entry)


# 残した進み具合の状態 → 版上げの項目の result。承認待ちは、計画が拾って問うまで問わない
_OF_PROGRESS = {flow.RUNNING: "running", flow.WAITING: APPROVAL_HELD, flow.STOPPED: "stuck", report.LOST: "stuck"}


def _release_run_items(main: str, entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """リポジトリ 1 つの版上げの項目（多くて 1 つ）。計画が始めたものも手で始めたものも、ステップ・PR・始めた時刻を持つ同じ形にする（#7043）。

    流している版上げは残した進み具合から出し、計画の状態と重ねない。流していなければ計画の状態を先に出し、計画に無い手で始めたものの
    止まりと承認待ちだけを、進み具合から出す。計画が「動いている」のままでも、始めたプロセスが消えていれば止まりにする。"""
    run = entry[RELEASE_RUN]
    try:
        folder = places.resolve("ndf-run", Path(main))
        progress = release_progress.read(folder)
        waiting = release_progress.wait_reason(folder)
    except places.PlaceError:  # ファイル: 消えたリポジトリの進み具合は読めない。ほかの項目はそのまま出す
        progress = waiting = None
    if progress is not None and (progress["result"] == flow.RUNNING or _progress_leads(folder, entry, progress)):
        return [_progress_item(main, progress)]
    if run is None:
        return []
    version = run["approval"].get("version") if "approval" in run else None  # 承認を待つ版上げの PR だけが持つ
    same = progress is not None and (_from_plan(folder, progress) or (version is not None and version == progress["version"]))
    return [_plan_item(main, run, version, progress if same else None, waiting)]


# 進み具合から版上げの項目へ写す値
_PROGRESS_FACTS = ("step", "pr", "started_at")


def _plan_item(
    main: str, run: Mapping[str, Any], version: Optional[str], progress: Optional[Mapping[str, Any]], waiting: Optional[str]
) -> dict[str, Any]:
    """計画の状態から組む版上げの項目。`progress` は同じ版上げの進み具合（無ければ None）、`waiting` は進み具合が持つ待っている理由。"""
    approval = {"approval": _with_links(run["approval"])} if run["state"] == WAITING else {}
    shown = APPROVAL_HELD if run.get(HELD) else _OF_RELEASE_RUN[run["state"]][1]
    facts = {k: None if progress is None else progress[k] for k in _PROGRESS_FACTS}
    reason = waiting if run["state"] == RUNNING and run["reason"] is None else run["reason"]
    row = {"kind": "release", "name": run["level"], "repo": main, "result": shown, "version": version}
    return {**row, **facts, "reason": reason, **approval}


def _progress_item(main: str, progress: Mapping[str, Any]) -> dict[str, Any]:
    """残した進み具合だけから組む版上げの項目。"""
    row = {"kind": "release", "name": progress["level"], "repo": main, "result": _OF_PROGRESS[progress["result"]]}
    approval = {"approval": _with_links(progress["approval"])} if "approval" in progress else {}
    return {**row, **{k: progress[k] for k in ("version", *_PROGRESS_FACTS, "reason")}, **approval}


def _progress_leads(folder: Path, entry: Mapping[str, Any], progress: Mapping[str, Any]) -> bool:
    """流していない進み具合を、計画の状態の代わりに出すか。計画に版上げが無ければ手で始めたものだけ（承認待ちは、人が「まだ出さない」と
    回答したか、そのバージョンが出ていれば出さない）、計画が「動いている」なら、計画が始めたプロセスがもう終わったときだけ。"""
    run = entry[RELEASE_RUN]
    if run is not None:
        return run["state"] == RUNNING and _from_plan(folder, progress)
    settled = progress["result"] == flow.WAITING and (entry[RELEASE_STOP] is not None or entry["version"] == progress["version"])
    return not progress["by_queue"] and not settled


def _from_plan(folder: Path, progress: Mapping[str, Any]) -> bool:
    """進み具合が、計画が最後に始めた版上げのものか。前に始めた版上げの残りを、始めたばかりの版上げのものと取り違えない。"""
    launched = release_run.started_at(folder) if progress["by_queue"] else None
    return launched is not None and datetime.fromisoformat(progress["started_at"]) >= launched


def _item_extras(
    main: str, entry: Mapping[str, Any], asked: Mapping[decisions.Key, Mapping[str, Any]]
) -> list[tuple[tuple[str, ...], str, dict[str, Any]]]:
    """Issue の項目に添える値の表: (当たる項目の result・添えるキー・項目の名前 → 値)。"""
    # 決めることを待つ Issue の行は、指す `ndf ask` の質問の ID を項目に持つ（#6475）
    asks = {f"#{w['issue']}": ids for w in entry[WAITS] if start_waits.decisions_of(w) and (ids := decisions.decision_ids(w, asked))}
    holders = {f"#{lk['issue']}": {k: lk.get(k) for k in ("machine", "step", "progressed_at")} for lk in entry["locked"]}
    facts = running_facts(main, entry)
    return [
        (("asking", ESCALATED), "asks", asks),
        ((HUMAN_WORK,), "human_rows", {f"#{w['issue']}": start_waits.human_rows_of(w) for w in entry[WAITS]}),
        (("running",), "reason", facts["reason"]),
        (("running",), "slot", running_slots(entry)),
        (("running",), "merge_phase", facts["merge_phase"]),
        (("running", "stuck"), "reason", emergency_stops(main, entry)),
        (("locked",), "holder", holders),
    ]


def _approval_items(main: str, entry: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    """承認待ち: 承認の材料（`ndf run` の記録の approval）を添えて問う（#5918）。揃うまでは問わない（#6399）。"""
    for a in entry[APPROVALS]:
        held = APPROVAL_HELD if a.get(HELD) else "asking"
        asked = {"kind": "issue", "name": f"#{a['issue']}", "repo": main, "result": held, "reason": a["question"]}
        # 計画で流す PR は GitHub の番号なので、Redmine のチケットへ結ばない（#7219）
        ticket = None if a["issue"] in open_pulls.planned(entry) else tracker.ticket_link(main, a["issue"], os.environ)
        yield {**asked, "approval": _with_links(a["approval"], a["issue"], ticket)}


def _repo_items(main: str, entry: Mapping[str, Any], common: list[str], own: frozenset[str] = frozenset()) -> list[dict[str, Any]]:
    """リポジトリ 1 つの Issue とバージョンを出す質問の項目。`common` は計画の全体にかかる待っている理由の種類、`own` はこのマシンの計画の
    リポジトリの名前（ほかのリポジトリが起票した Issue を見分ける）。"""
    asked = _decision_questions(main, entry)
    items = [{"kind": "issue", "name": f"#{n}", "repo": main, "result": kind, "reason": why} for kind, n, why in _issue_rows(entry, asked)]
    items += _handed_items(main, entry)
    extras = _item_extras(main, entry, asked)
    items += _approval_items(main, entry)
    titles = {f"#{f['issue']}": f["title"] for f in entry[FACTS]}
    targets = {f"#{n}": found for n, found in verify_cycle.verified_origins(entry).items()}
    late = {f"#{n}": rows for n, rows in verify_cycle.arrivals_by_issue(entry).items()}
    for item in items:
        item["title"] = titles.get(item["name"])
        if (origin := targets.get(item["name"])) is not None:  # 確認の Issue: 確かめる元の Issue と環境（#6667・#6720）
            item.update(origin)
        if item["name"] in late:  # 変更が届くのを待つ行（#7245）
            item["arrivals"] = late[item["name"]]
        for results, key, found in extras:  # 後の行が前の行の値を上書きする
            if item["result"] in results and item["name"] in found:
                item[key] = found[item["name"]]
        if item["result"] in ("queued", BLOCKED):
            number = int(item["name"][1:])
            item["position"] = entry["queue"].index(number) + 1 if item["result"] == "queued" else None
            item["waits"] = _waiting_reasons(entry, number, common, own)
    return items + _release_items(main, entry) + stocktake.status_items(main, entry) + discover.discover_items(main, entry)


def slots_by(entries: Mapping[str, Mapping[str, Any]]) -> dict[str, int]:
    """スロットを使っている数の内訳: `ndf run`（`run_slot` が使っているもの）・AI のステップの `ndf verify`・棚卸し・課題発見（#6766）。
    `entries` は項目を補ったリポジトリごとの計画で、合計は `shape.slots_used` と同じになる。"""
    found = entries.values()
    return {
        "run": sum(run_slot(e, n) == queue_slot.HELD for e in found for n in e["running"]),
        verify_cycle.KIND: sum(verifying(e) for e in found),
        stocktake.KIND: sum(stocktaking(e) for e in found),
        discover.KIND: sum(discovering(e) for e in found),
    }


def running_slots(entry: Mapping[str, Any]) -> dict[str, str]:
    """流している Issue のスロットの状態（#6766）。AI のステップを流している `ndf verify` は使っている。"""
    slots = {f"#{n}": run_slot(entry, n) for n in entry["running"]}
    return {**slots, **{f"#{n}": queue_slot.HELD for n in verify_cycle.running_verifies(entry)}}


def running_facts(main: str, entry: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    """流している Issue の `ndf run` の記録から行に添える値（キー → 項目の名前 → 値）。記録は 1 回だけ読む。

    `reason`: マージの前で先の PR などを待っているものの、待っている相手と時間（#6271）。記録が `queue.stall` の秒より古いままのものは、
    待っているのでなく固まっていることと、最後に工程を記録した時刻（#6424）。
    `merge_phase`: マージの工程にいるものの、その中で何をしているか（`report.merge_phase`。#6766）。"""
    rows = report.progress_rows(places.resolve("ndf-run", Path(main)), entry["running"]) if entry["running"] else []
    at = datetime.now(timezone.utc)
    reasons = {r["name"]: run_progress.stalled_reason(r, at) or (r["reason"] if r.get("waiting") else None) for r in rows}
    return {
        "reason": {name: why for name, why in reasons.items() if why is not None},
        "merge_phase": {r["name"]: r["merge_phase"] for r in rows if "merge_phase" in r},
    }


def emergency_stops(main: str, entry: Mapping[str, Any]) -> dict[str, str]:
    """流している・止まった Issue のうち、緊急停止で止めたもの（止まりの記録の `stops.EMERGENCY`）の、理由と止めた工程（#6425）。"""
    numbers = [*entry["running"], *(s["issue"] for s in entry["stuck"])]
    try:
        notes = stops.read(places.resolve("ndf-run", Path(main)), numbers) if numbers else {}
    except places.PlaceError:  # ファイル: 消えたリポジトリの止まりの記録は読めない。ほかの項目はそのまま出す
        return {}
    return {f"#{n}": f"{note['detail']}（止めた工程: {note.get('step')}）" for n, note in notes.items() if note["kind"] == stops.EMERGENCY}


def stopping_runs(main: str, entry: Mapping[str, Any]) -> int:
    """まだ動いている `ndf run` の数（中断で止まるのを待つもの）。"""
    records = report.issue_records(places.resolve("ndf-run", Path(main)), entry["running"])
    return sum(1 for d in records if d["issue"] in entry["running"] and report.busy_elsewhere(d))


def _auth_items(entries: Mapping[str, Mapping[str, Any]], runner: Optional[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """認証が切れて判断と新しい `ndf run` を止めているリポジトリの項目。`attach` は計画を回しているセッションへの入り方。"""
    attach = runner.get("attach") if runner is not None else None
    return [
        {"kind": "auth", "name": kind, "repo": main, "result": AUTH_STOPPED, "reason": why, "attach": attach}
        for main, entry in entries.items()
        for kind, why in entry["auth"].items()
    ]


def _disk_items(entries: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """ディスクの空きが下限を下回り、新しい Issue を始めないリポジトリの項目（#6751）。"""
    return [
        {"kind": "disk", "name": main, "repo": main, "result": DISK_LOW, "reason": entry[DISK]}
        for main, entry in entries.items()
        if entry[DISK]
    ]


def _filter_items(entries: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """対象のチケットの抽出条件を使えず、判断と新しい Issue を止めているリポジトリの項目（#7178）。"""
    return [
        {"kind": FILTER_FAULT, "name": main, "repo": main, "result": FILTER_STOPPED, "reason": entry[FILTER_FAULT]}
        for main, entry in entries.items()
        if entry.get(FILTER_FAULT)
    ]


def _gone_items(entries: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """公開の設定から外したキーが残り、判断と起動を止めているリポジトリの項目（#7719）。"""
    return [
        {"kind": GONE_KEYS, "name": main, "repo": main, "result": GONE_STOPPED, "reason": entry[GONE_KEYS]}
        for main, entry in entries.items()
        if entry.get(GONE_KEYS)
    ]


def _behind_items(entries: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """早送りを見送ったまま遅れているメインディレクトリの項目（#7394）。"""
    return [
        {
            **{"kind": MAIN_DIR, "name": main, "repo": main, "result": MAIN_DIR_BEHIND, "reason": behind["reason"]},
            **{key: behind[key] for key in ("behind", "files")},
        }
        for main, entry in entries.items()
        if (behind := entry[MAIN_BEHIND]) is not None
    ]


def _request_items() -> list[dict[str, Any]]:
    """回答を待つ検証リクエストの項目。name は ID、reason は 1 文と回答の仕方。"""
    folder = places.resolve("ndf-ask", Path.cwd())
    found = ask_store.questions(folder, False) if folder.is_dir() else []
    return [
        {
            "kind": verify.KIND,
            "name": q["id"],
            "repo": q["repo"],
            "result": "asking",
            "title": q["request"]["title"],
            "reason": f"{q['question']}。{verify.answer_guide(q['id'], guardian=kids.is_for_guardian(q))}",
            "asks": [q["id"]],
        }
        for q in found
        if q.get("kind") == verify.KIND
    ]


def _intake_count() -> int:
    """オーガナイザーの受け付けで、捌くのを待つ質問の数（#6518）。"""
    folder = places.resolve("ndf-ask", Path.cwd())
    found = ask_store.questions(folder, False) if folder.is_dir() else []
    return sum(intake.triage(q) is not None for q in found)


def _assignee_note(entry: Mapping[str, Any]) -> Optional[str]:
    """担当者で絞る設定のリポジトリで人へ知らせること: 本人を読めないので絞っていない・担当者のために対象が 0 件（直し方を添える）。
    無ければ None（#7113）。"""
    if entry[scope.ASSIGNEE] != scope.ME:
        return None
    if entry[scope.ASSIGNEE_UNREAD]:
        return "担当者で絞る設定だが、Issue の管理先から本人を読めない（token の利用者がボットのときも）ので、担当者で絞らずに流す"
    left = entry[scope.OUTSIDE_WHY]
    free, others = (len(left[why]) if why in left else 0 for why in (authors.NO_ASSIGNEE, authors.OTHER_ASSIGNEE))
    if entry[scope.INSIDE] or not free + others:
        return None
    return (
        f"本人が担当の Issue が 0 件なので、名指しした Issue のほかは新しく流さない（担当者なし {free} 件・ほかの人の担当 {others} 件）。"
        f"直すには、流す Issue の担当者に本人を付けるか、ndf settings set {settings.ISSUE_ASSIGNEE} {scope.ALL} --scope local で担当者で絞るのをやめる"
    )


def _doc_patrol(last: Optional[Mapping[str, Any]]) -> Optional[dict[str, Any]]:
    """最後の文書の巡回の時刻・契機・読んだ文書の数・使用量・結果の文（#7224）。まだ巡回していなければ None。"""
    return None if last is None else {k: last[k] for k in ("at", "trigger", "read", *Spend().fields(), "summary")}


def _token_use(kept: Optional[Mapping[str, Any]]) -> Optional[dict[str, Any]]:
    """AI を使った先ごとの、直近の期間と前の期間のトークンの量・割合・回数の表（#7275）。まだ測っていなければ None。"""
    tables = kept[health.TABLES] if kept is not None and health.TABLES in kept else {}
    if token_use.ITEM not in tables or kept is None:
        return None
    return {"at": kept[health.LOOKED][token_use.ITEM], "days": token_use.period().days, "rows": tables[token_use.ITEM]}


def _repo_metrics(main: str, entry: Mapping[str, Any], state: Mapping[str, Any]) -> dict[str, Any]:
    """リポジトリ 1 つの状態の値（優先と流してよい範囲の設定は呼び手が足す）。"""
    return {
        scope.AUTHORS: entry[scope.AUTHORS],
        scope.ASSIGNEE: entry[scope.ASSIGNEE],
        ASSIGNEE_NOTE: _assignee_note(entry),
        "outside": sum(map(len, entry[scope.OUTSIDE_WHY].values())),
        scope.OUTSIDE_WHY: entry[scope.OUTSIDE_WHY],
        "queue": entry["queue"],
        "running": entry["running"],
        THEMES: entry[THEMES],  # 残りのあるテーマごとの済み・残り・最後に進んだ日・人の指示（#7231）
        DEBTS: debt_first.debt_states(entry),  # リファクタリングの Issue ごとの、起票から始まるまでの日数（#7254）
        "leaving": entry["leaving"],
        "blocked_total": len(_blocked_only(entry)),
        FACTS_AT: entry[FACTS_AT],
        "next_release": release_outlook(state, main),
        open_pulls.KEY: entry[open_pulls.KEY],  # 数えた開いている PR と上限（#6979）
        **{key: kept["said"] if (kept := entry.get(key)) else None for key in (doc_split.DOC_SPLIT, upgrade_issue.UPGRADES, health.KEY)},
        token_use.KEY: _token_use(entry.get(health.KEY)),
        doc_patrol.DOC_LAST: _doc_patrol(entry.get(doc_patrol.DOC_LAST)),
        dependency_patrol.KEY: dependency_patrol.dependencies_status(entry),  # 依存の種類ごとの更新の担当と理由（#7705）
        patrol_times.KEY: entry[patrol_times.KEY],  # サブリポジトリの巡回の種類・頻度・次の時期（#7272）
    }


def _window(folder: Path) -> Optional[dict[str, Any]]:
    """今の窓口の会話と、計画の見張りが付くか（`watched` の無い旧い記録は None。#6506）。"""
    found = queue_window.read_window(folder)
    if found is None:
        return None
    watched = found.get(queue_window.WATCHED)
    return {"session": found["session"], "watched": watched if isinstance(watched, bool) else None}


def _state_text(metrics: Mapping[str, Any], count: int) -> str:
    """計画の状態の要約。`metrics` は結果の metrics、`count` は項目の件数。"""
    said = f"計画の状態は {metrics['state']}。{count} 件の Issue が計画にある。スロットを使っている ndf run は {metrics['running']} 件"
    said += f"（上限は {metrics[concurrency.LIMIT] or '未定'}）。スロットを使わずに CI とマージを待つ ndf run は {metrics[CI_WAITING]} 件"
    by = metrics["running_by"]  # スロットを使っている数の内訳（#6766）
    said += f"。スロットの内訳は ndf run {by['run']}・ndf verify {by[verify_cycle.KIND]}・棚卸し {by[stocktake.KIND]}・課題発見 {by[discover.KIND]}"
    return said + "".join(part for clause in _STATE_CLAUSES for part in clause(metrics))


def _outside_said(metrics: Mapping[str, Any]) -> list[str]:
    """流してよい範囲の外なので流さない Issue の数と、外にある理由ごとの数。"""
    outside = sum(row["outside"] for row in metrics["repos"])
    if not outside:
        return []
    counts = Counter(why for row in metrics["repos"] for why, numbers in row[scope.OUTSIDE_WHY].items() for _ in numbers)
    whys = "、".join(f"{authors.WHYS[why]}: {n} 件" for why, n in counts.items())
    return [f"。流してよい範囲の外なので流さない Issue が {outside} 件ある（{whys}）"]


def _assignee_said(metrics: Mapping[str, Any]) -> list[str]:
    """担当者の絞りについてリポジトリごとに知らせること（`_assignee_note`）。"""
    return [f"。{row['repo']} は{row[ASSIGNEE_NOTE]}" for row in metrics["repos"] if row[ASSIGNEE_NOTE]]


def _debts_said(metrics: Mapping[str, Any]) -> list[str]:
    """計画が起票したリファクタリングの Issue ごとの、起票から始まるまでの日数（#7254）。"""
    listed = [
        f"{row['repo']} の {tracker.shown_ref(row['repo'], debt['issue'])} は{debt['text']}"
        for row in metrics["repos"]
        for debt in row[DEBTS]
    ]
    return [f"。リファクタリング: {'、'.join(listed)}"] if listed else []


def _patrols_said(metrics: Mapping[str, Any]) -> list[str]:
    """メインリポジトリの設定で決まる、サブリポジトリごとの巡回の種類・頻度・次の時期（#7272）。"""
    return [f"。{row['repo']} の巡回: {patrol_times.patrols_text(found)}" for row in metrics["repos"] if (found := row[patrol_times.KEY])]


# AI の起動が待つ理由の種類 → 要約の文（#7737）
_LAUNCH_WAIT_TEXT = {
    launch_slot.SLOT: "重い起動のスロットの空きを待っている",
    launch_slot.MEMORY: "使えるメモリが下限より少ないので、空くのを待っている",
}


def _launch_wait_said(metrics: Mapping[str, Any]) -> list[str]:
    """AI の起動が資源を待っていて計画が進まないときの、理由・待った分・使っている実行（#7737）。"""
    wait = metrics[LAUNCH_WAIT]
    if wait is None:
        return []
    minutes = (datetime.now(timezone.utc) - datetime.fromisoformat(wait["since"])).total_seconds() / 60
    holders = f"。使っている実行: {wait['holders']}" if wait["holders"] else ""
    return [f"。計画は AI を起動できずに止まっている: {_LAUNCH_WAIT_TEXT[wait['reason']]}（{minutes:.0f} 分）{holders}"]


def _dependencies_said(metrics: Mapping[str, Any]) -> list[str]:
    """リポジトリごとの、依存の種類ごとの更新の担当と理由（#7705）。"""
    return [
        f"。{row['repo']} の依存の更新の担当: {dependency_patrol.dependencies_text(found)}"
        for row in metrics["repos"]
        if (found := row[dependency_patrol.KEY])
    ]


def _pulls_full_said(metrics: Mapping[str, Any]) -> list[str]:
    """開いている PR が上限に達したリポジトリごとの 1 文（#6979）。"""
    said = []
    for row in filter(open_pulls.full, metrics["repos"]):
        found = row[open_pulls.KEY]
        prs = "・".join(f"#{p['pr']}" for p in found["pulls"])
        said.append(
            f"。{row['repo']} は ndf run が作った開いている PR（{prs or 'なし'}）と PR を出す前の ndf run が上限 {found['limit']} 件に達したので、新しい Issue を始めない"
        )
    return said


def _pulls_skipped_said(metrics: Mapping[str, Any]) -> list[str]:
    """開いている PR の上限に数えなかった PR と理由（#6999）。"""
    said = []
    for row in metrics["repos"]:
        found = row[open_pulls.KEY]
        if found is not None and "skipped" in found and found["skipped"]:  # 前の形の計画には `skipped` が無い
            listed = "・".join(
                f"#{p['pr']}（{tracker.shown_ref(row['repo'], p['issue'])}。{open_pulls.WHYS[p['why']]}）" for p in found["skipped"]
            )
            said.append(f"。{row['repo']} の開いている PR の上限に数えなかった PR: {listed}")
    return said


def _usage_said(metrics: Mapping[str, Any]) -> list[str]:
    """すべてのアカウントが上限なら、リセットまで始めないこと。"""
    usage = metrics["usage"]
    if usage is None or usage["state"] != LIMITED:
        return []
    return [f"。すべてのアカウントが上限なので、リセット（{usage[RESETS] or '分からない時刻'}）まで新しい ndf run を始めない"]


def _window_said(metrics: Mapping[str, Any]) -> list[str]:
    """窓口の会話に計画の見張りが付かないこと（#6506）。"""
    found = metrics["window"]
    return [f"。{NO_WATCH.format(session=found['session'])}"] if found is not None and found["watched"] is False else []


def _newer_said(metrics: Mapping[str, Any]) -> list[str]:
    """NDF の新しいバージョンで起動し直すために止まっていること。"""
    moved = metrics[NEWER_VERSION]
    if moved is None or metrics["runner"] is not None:
        return []
    return [
        f"。NDF の新しいバージョン {moved['to']} で起動し直すために止まっている（動いていたのは {moved['from']}）。"
        f"動き出さなければ {moved['entrypoint']} queue --detach で続ける。実行できなければ NDF を入れ直す"
    ]


# 計画の状態の要約に、スロットの数の後へこの順に足す文（どれも「。」で始まる）
_STATE_CLAUSES = (
    _launch_wait_said,
    _debts_said,
    _outside_said,
    _assignee_said,
    _pulls_full_said,
    _pulls_skipped_said,
    _usage_said,
    _window_said,
    _newer_said,
    _patrols_said,
    _dependencies_said,
)


def _common_waits(state: Mapping[str, Any], entries: Mapping[str, Any], pausing: bool) -> list[str]:
    """計画の全体にかかる、まだ流していない Issue が待っている理由の種類（中断・アカウントの上限・マージ待ちで満杯・運用の Issue の同時に渡す数が上限）。"""
    usage = state.get("usage")
    common = [PAUSED] if pausing else []
    limited = usage is not None and usage["state"] == LIMITED
    common += [ACCOUNT_LIMIT] if limited else []
    slots = state.get(concurrency.LIMIT) if usage is None else usage["slots"]  # 周が使った上限（`plan_starts`）
    common += (
        [starts.MERGE_FULL] if not limited and slots is not None and starts.merge_full({**state, "repos": entries}, int(slots)) else []
    )
    return common + ([HANDS_FULL] if operations.hand_room({**state, "repos": entries}) <= 0 else [])


def _with_audience(item: dict[str, Any]) -> dict[str, Any]:
    """人へ問う項目に、子どものセッションでの宛て先を足す（#7510）。子ども宛ては Issue のマージの承認と遊んで確かめる回答だけである。"""
    if item["result"] != "asking":
        return item
    source = kids.OWN_WORK if item["kind"] == "issue" and "approval" in item else None
    audience = kids.audience_of(settings.opened_from(Path(item["repo"]), os.environ), source)
    return item if audience is None else {**item, kids.AUDIENCE: audience}


def _all_items(
    state: Mapping[str, Any], entries: Mapping[str, Any], common: list[str], runner: Optional[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """リポジトリごとの Issue とバージョンの項目と、認証・空き容量・メインディレクトリの遅れ・リクエストの項目。"""
    own = frozenset(e["name"] for e in entries.values() if e["name"])
    items = [
        item for main, entry in entries.items() for item in _repo_items(main, entry, common + connections.wait_kinds(state, main), own)
    ]
    stopped = _auth_items(entries, runner) + _disk_items(entries) + _filter_items(entries) + _gone_items(entries)
    return [_with_audience(item) for item in items + stopped + _behind_items(entries) + _request_items()]


def _with_person_holds(folder: Path, entries: Mapping[str, Any], items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """項目 `items` のうち、人が保留した Issue の行を、保留中の 1 行に替える（#6986）。周が写す前の保留もすぐに出すよう、計画の写しでなく
    SSOT を読む。"""
    held: dict[tuple[str, str], dict[str, Any]] = {}
    for main, entry in entries.items():
        titles = {f["issue"]: f["title"] for f in entry[FACTS]}
        moving = {*entry["running"], *verify_cycle.running_verifies(entry)} - set(entry[AGAIN])
        for n in person_holds.held_since(folder, main):
            row = {"kind": "issue", "name": f"#{n}", "repo": main, "result": person_holds.ON_HOLD, "title": titles.get(n)}
            held[main, row["name"]] = {**row, "reason": person_holds.STOPPING_WHY if n in moving else person_holds.WHY}
    return [i for i in items if i["kind"] != "issue" or (i["repo"], i["name"]) not in held] + list(held.values())


def _with_transfers(entries: Mapping[str, Any], items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """項目 `items` のうち、別のセッションへ渡した Issue の行を、渡した 1 行に替える（#7593）。受け取りは本文の章が持つので、コマンドが添える。"""
    given: dict[tuple[str, str], dict[str, Any]] = {}
    for main, entry in entries.items():
        titles = {f["issue"]: f["title"] for f in entry[FACTS]}
        for n, group in transfers.group_by_issue(transfers.groups_at(main)).items():
            told = {key: group[key] for key in ("lead", "state", "at")}
            row = {
                "kind": "issue",
                "name": f"#{n}",
                "repo": main,
                "result": transfers.TRANSFERRED,
                "title": titles.get(n),
                "transfer": told,
            }
            why = (
                "渡し終えた" if group["state"] == transfers.GIVEN else "渡す途中（流している実行が止まり、ロックとラベルが外れるのを待つ）"
            )
            given[main, row["name"]] = {**row, "reason": f"別のセッションへ{why}。戻すなら ndf supervisor --take-back"}
    return [i for i in items if i["kind"] != "issue" or (i["repo"], i["name"]) not in given] + list(given.values())


def _out_of_scope_items(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    """ワーカーとレフェリーが見つけた範囲外の Issue（計画に残る事象の分）。待ちの報告を受けていない会話も、ここで読める（#7568）。"""
    return [
        {"kind": "issue" if e["name"].startswith("#") else "queue", "result": e["kind"], **{k: e[k] for k in ("name", "repo", "reason")}}
        for e in events.out_of_scope_events(state)
    ]


def _pause_progress(entries: Mapping[str, Any]) -> tuple[str, int]:
    """中断した計画の状態の語と、まだ止まるのを待つ `ndf run` の数。"""
    stopping = sum(stopping_runs(main, entry) for main, entry in entries.items())
    return "pausing" if stopping else "paused", stopping


class Shown(NamedTuple):
    """`--status` に出す計画: 項目と、計画の停止と再開（`metrics.state`）と、止まるのを待つ Issue の数。"""

    items: list[dict[str, Any]]
    phase: str
    stopping: int


def _with_new_keys(state: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """計画のリポジトリごとの記録。前の形の計画に、後から足した項目を補う。"""
    return {main: {**new_entry(), **stored} for main, stored in state["repos"].items()}


def shown_plan(folder: Path, state: Mapping[str, Any], runner: Optional[Mapping[str, Any]]) -> Shown:
    """計画 `state` の、`--status` に出す項目と計画の停止と再開。"""
    entries, pausing = _with_new_keys(state), paused(folder) is not None
    items = _with_person_holds(folder, entries, _all_items(state, entries, _common_waits(state, entries, pausing), runner))
    items = _with_transfers(entries, items)
    forecast = start_forecast.start_positions({**state, "repos": entries}, pausing)
    for item in items:
        if "waits" in item:  # まだ流していない Issue。始まらない Issue は None で、理由は `waits` が持つ（#7228）
            item[start_forecast.KEY] = forecast.get((item["repo"], int(item["name"][1:])))
    items += pairs.half_items({**state, "repos": entries})  # 片方だけ済んだ組と日数（#7229）
    items += _out_of_scope_items(state)
    items += connections.outage_items(state)  # 接続できない相手と切れ始めた時刻（#7642）
    return Shown(items, *(_pause_progress(entries) if pausing else ("running", 0)))


def state_result(tool: str, folder: Path, runner: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """計画の状態の結果 JSON。`runner` は計画を回しているプロセスの記録（回していなければ None）。"""
    found = plan.last_cycle(folder)
    state = found.data if found is not None and found.data else initial()
    entries, usage = _with_new_keys(state), state.get("usage")
    items, phase, stopping = shown_plan(folder, state, runner)
    env = os.environ
    metrics = {
        "status_version": STATE_FORMAT,
        "state": phase,
        "stopping": stopping,
        "cycle": state["cycle"],
        concurrency.LIMIT: concurrency.saved_limit(env) or state.get(concurrency.LIMIT),
        "running": slots_used({"repos": entries}),
        CI_WAITING: ci_waiting({"repos": entries}),  # スロットを返して CI とマージを待つ ndf run（#6641）
        "running_by": slots_by(entries),  # running の内訳（#6766）
        # AI のステップの ndf verify の数・待つステップの ndf verify の数（#6386）
        "verifying": sum(verifying(e) for e in entries.values()),
        "verify_waiting": sum(verify_cycle.verify_waiting_count(e) for e in entries.values()),
        "verify_slots": 0,  # 廃止の予定。確かめのスロットはやめたが、バージョン 1 の形を保つために 0 で残す（#6624・#6645）
        "repos": [
            {"repo": m, priority.RANK: priority.rank_of(m, env), scope.SCOPE: scope.scope_of(m, env), **_repo_metrics(m, e, state)}
            for m, e in entries.items()
        ],
        "runner": runner,
        LAUNCH_WAIT: None if runner is None else runners.launch_wait(runner),
        "usd": state["usd"],
        "wishes": state["wishes"],
        "judgments": state["judgments"],
        "talks": talks.judge_rows(state["repos"].values()),  # 判断の会話の対応（#6564・#6565）
        "usage": usage,
        NEWER_VERSION: state.get(NEWER_VERSION),
        "window": _window(folder),
        "intake": _intake_count(),
        "acceptance_tests": [row for main, entry in entries.items() for row in acceptance.listed_tests(main, entry)],  # #7246
    }
    text = _state_text(metrics, len(items)) + connections.outage_said(state)
    return result.result(tool, result.OK, text, items=items, metrics=metrics)
