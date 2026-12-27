"""`ndf supervisor` の休みの間の読み取り: 流している `ndf run` の状態・マシン間で共有するもの・デフォルトブランチの CI・認証・使用率を計画へ写す。

外の読み取りの失敗では計画を止めず、前の値のまま次の読み直しに任せる。

デフォルトブランチの最新のコミットの CI が落ちている間は（`queue_guard`。周の休みの間も読み直す）、直す Issue のほかの `ndf run` の
マージを止める求め（`order.hold_merges`）を書き、直す Issue（無ければ起票。題が同じなら作らない）をキューの先頭に入れ、バージョンを出さない。
直す Issue は計画の `base_red` に 1 件だけ持つ。CI が通ったら求めを消し、止めたマージが続く（#5894）。
落ちたジョブがすべてジョブの準備（ランナーの用意・イメージの取得）で落ちていれば、直す Issue を流す前に上限の回数まで AI を使わずに
流し直し、終わるまでマージを止めておく（`_rerun_setup`。#6660）。
止めるのは定期実行（schedule）でない必須のチェックが落ちたときだけで、ほかの落ちたチェックは開いた Issue にするだけにする（`base_loose`）。
直す Issue が閉じていれば開き直し、落ちたチェックが変わったら本文に今の失敗を書く。開けなければ流さない（#6094）。

NDF の新しいバージョンのために止まった `ndf run`（`NEWER_VERSION`）は、どの工程でも止まりとして数えず、続きを起動する（#5966）。
必須のチェックが現れずに止まった `ndf run`（`CHECK_MISSING`）は失敗に数えず、`queue.same_failures` 回までは続きを起動し、
それでも現れなければ止まりとして判断へ渡す（#6061）。
プロセスが消えた `ndf run`（`report.LOST`）も、同じ工程で続けて落ちたら `queue.same_failures` 回までは続きを起動し、超えたら止まりとして
判断へ渡す。工程が進めば数え直し、中断と新しいバージョンへの切り替えによる続きは数えない（#7330）。
止まりは種類ごとに数え、同じ失敗が続いたらその種類を流すのをやめる（`failures`。#5893）。
残りにコードの作業がある `partial` で終わった Issue は、確かめ待ちに置かず計画の `continues` に残りの件数と残し、続きがあることを
判断へ渡す出来事にする。キューに別の Issue があっても、判断が今の優先順位で続きを並べる（#6557・#6608）。

動いているのに記録が決まった時間変わらない `ndf run`（`STALLED`）は、`ndf run --stop` と同じ口で止めてから止まりとして判断へ渡す（#5892）。
止まりを確かめられなければ、プロセスが終わるまで流しているまま残し、スロットを空けない（#6295）。
止めた `ndf run` が工程の境目に来ずにプロセスごと終わった（固まっていた。`FROZEN`）なら、判断を待たずに止まった工程から流し直す。
流し直すのは `CHECK_MISSING` と同じく `queue.same_failures` 回までで、超えたら止まりとして判断へ渡す（#6424）。
流している間に `## 着手の条件` へ行が足されて止まった `ndf run`（`claims.ADDED_WAITS`）は止まりにも失敗にも数えず、条件待ち（`start_waits`）に置き、
揃ったら止まった工程の続きから流す（#6617）。
同じ Issue・同じ工程の止まりは一度だけ事象にして判断へ渡し、止まりでない状態を読むまでは事象にも判断の出来事にもしない（`noticed`。#6157）。

マシン間の取り合いは GitHub だけで防ぐ（#5926）。周の初めに、リポジトリごとにマシン間のロック（`ndf run` が掛ける git ref。
`domains.run.lock`）を 1 回で読み、他のマシンが流している Issue（計画の `locked`）を流さない。このマシンのロックのうち、`ndf run` が
動いている Issue のものだけをここで延ばし、閉じた Issue のものは外す。止まった・並べただけの Issue のものは期限で外れる（`own_locks`。#5994・#6127）。取り合いに負けた `ndf run` は止まりにせずキューへ戻し、ロックが外れたら流す。
意味の順序は GitHub の Issue の依存（blocked by）で共有する。判断の AI が見つけた順序（回答の `blocked_by`）を依存へ足し、
開いた blocked by が残る Issue（計画の `blocked`）は流さない。判断の AI が外すと決めた依存（回答の `remove_blocked_by`）は外す。
相手がすべて、マージ済みで確かめだけが残る Issue なら待たない（#6117）。
流すと決めた・止まった Issue（計画の `unblock`）は、blocked by がすべて閉じたら、判断を待たずにキューの先頭へ戻す（#6068）。

会話で回答を受ける承認待ち（`approvals`）は、Issue が閉じたか、承認する PR が外でマージされたか閉じられたら外し、その理由を判断へ渡す出来事にする。
人の承認（`answers`）とは記録せず、続きも起動しない。読めなければ外さずに残す（#6390）。

本文の `## 着手の条件` が揃うのを待つ Issue（ラベル `ndf: waiting`）は、周ごとに読む量を抑えて条件を確かめ、揃うまで流さず、
揃ったらラベルを外して判断を待たずにキューの先頭へ入れる（`start_waits`。#6154）。

失敗した版上げは、理由が挙げた PR がすべてマージ済みになったら、見回りで残りの工程（本番ブランチを戻す・GitHub Release・デプロイ）を
確かめ、済んでいれば計画から外し、残っていれば何が残るかを理由にする。人が手で直した後も失敗と出続けないためである（#6384）。

ディスクの空きも休みの読み直しのたびに確かめ（`disk_space`。PC 本体の空きを渡されていれば小さい方）、下回ったリポジトリは新しい Issue と
課題発見を始めず、計画の `disk` に理由を残す（状態には `kind: disk` の項目で出る）。流している `ndf run` と続きは止めない。
空きが足りていても `queue.tidy-interval` の秒ごとに、閉じた Issue の作業場所（PR が無く、未コミットの変更も未 push のコミットも無いもの）と、
閉じた Issue の `ndf run` が作ったコンテナを片付ける。消せない作業場所はオーガナイザーへ確かめと削除をリクエストする（`_tidy`。#6751）。

認証（gh・`claude auth status`・クラウド）は休みの読み直しのたびに確かめる（#5895）。切れたリポジトリは判断と新しい `ndf run`（続きと
バージョンを出すものを含む）を始めず、計画の `auth` に種類と理由を残す（状態には attach のコマンドと一緒に出る）。流している `ndf run` は
止めず、ほかのリポジトリは流し続ける。認証を直すと、次の読み直しで止めた所（キュー・続き）から進む。
"""

from __future__ import annotations

import sys
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from ndf.contracts import limits
from ndf.core import issue_body, places
from ndf.domains.ask import files, intake, verify
from ndf.domains.queue import (
    debt_first,
    answers,
    base_fix_text,
    decisions,
    design_moves,
    filed,
    history,
    holds,
    open_pulls,
    operations,
    own_locks,
    referee,
    release_fixes,
    release_run,
    run_progress,
    start_waits,
    theme_files,
    themes,
    ticket_target,
    trigger,
    verifications,
    verify_cycle,
)
from ndf.domains.queue.failures import (
    count_failure,
    drop_closed_failures,
    drop_repeated,
    forget_issue,
    forget_lost_elsewhere,
    forget_user_stops,
    lost_reason,
    note_lost,
    release_older_repeated,
    release_version_stops,
    same_failure_key,
)
from ndf.domains.queue.pause import overdue
from ndf.domains.queue.scope import INSIDE, SCOPE
from ndf.domains.queue.settle_release import AUTO_LEVEL
from ndf.domains.queue.sub_patrols import DEBT
from ndf.domains.queue.shape import (
    BUSY,
    AB_STOPS,
    AGAIN,
    APPROVALS,
    BASE_LOOSE,
    BASE_RED,
    CHECK_MISSING,
    CI_WAITING,
    CONTINUES,
    DISK,
    FILTER_FAULT,
    DONE,
    FROZEN,
    ESCALATED,
    FACTS,
    FAILED,
    FACTS_AT,
    FINISHED,
    FIX_ENDED,
    KNOWN,
    LAUNCH,
    LOOSE,
    NEWER_VERSION,
    NOTICED,
    PAIR_RELEASES,
    PARENTS,
    PATROL,
    RELEASE_ANSWER,
    RELEASE_ASK,
    RELEASE_HELD,
    RELEASE_RETRY,
    RELEASE_RUN,
    RELEASE_STOP,
    RELEASE_TOLD,
    REPEATED,
    RERUNS,
    LOST_RUNS,
    RETRIED,
    RUNNING,
    SLOT_WANTED,
    STALLED,
    STUCK,
    TALK_CALLS,
    VERIFYING,
    WAITING,
    WAITS,
    drop_number,
    drop_row,
    drop_rows,
    failed_pulls,
    fix_of,
    issue_name,
    locked_issues,
    put_fix_first,
    release_row,
    release_state,
    replace_row,
    requeue_unblocked,
    shown_issues,
    waiting_issues,
)
from ndf.domains.run.ci_rerun import LIMIT as RERUN_LIMIT
from ndf.domains.run import claims, flow, halt, on_github, queue_slot, record, report, talks
from ndf.domains.run import material as approval_material

if TYPE_CHECKING:
    from ndf.domains.queue.world import World


# 続きを起動する回数に上限（`queue.same_failures`）のある状態
_LIMITED = (CHECK_MISSING, FROZEN, report.LOST)


def _sort_run(
    entry: dict[str, Any], number: int, got: Optional[str], step: Optional[str], reason: Optional[str], retries: int
) -> tuple[bool, Optional[str]]:
    """流している Issue 1 件の状態を計画へ写す。計画に残すか（流し続ける・続きを起動する）と、判断へ渡す出来事を返す。

    中断で止まったものは、再開の後に初めて読んでも止まりにせず続きを起動する（止まりの理由で個別の `--stop` と見分ける。#5974）。
    他のマシンがロックを持つ Issue で止まったのは取り合いに負けたので、止まりにせずキューの先頭へ戻す（ロックが外れたら流す）。
    必須のチェックが現れずに止まったものは、`retries` 回までは続きを起動し、超えたら止まりにする（#6061）。
    プロセスが消えたものも同じ工程で続けて `retries` 回までで、スロットを待つ間の読み直しは数えない（#7330）。
    スロットを待つ続きは（承認の材料を作り直す続きも。#6590）続きのまま残し、動き出したか終わったものは続きから外す（スロットの数を実際に合わせる。#5976）。
    見回りで流し直す続き（`CHECK_MISSING`）は `patrol` にも置き、スロットの空きを待たずに起動させる（#6098）。"""
    waited = number in entry[AGAIN]
    entry.setdefault(PATROL, [])  # 前の形の計画の途中の周には項目が無い
    entry.setdefault(CONTINUES, [])
    entry.setdefault(LOST_RUNS, [])
    forget_lost_elsewhere(entry, number, step)
    known = _known_stall(entry, number, got, step)
    drop_number(entry, AGAIN, number)
    drop_number(entry, PATROL, number)
    drop_row(entry, CONTINUES, number)  # 続きを流した。partial で終わったら `_settle_runs` が残りを読み直す（#6608）
    if got == flow.STOPPED and claims.waits_added(reason) and number in waiting_issues(entry):
        return False, None  # 足された着手の条件を待つ。止まりにも失敗にも数えず、揃ったら止まった工程の続きから流す（#6617）
    if got in STUCK and number in locked_issues(entry):
        if number not in entry["queue"]:
            entry["queue"].insert(0, number)
        return False, None
    if got == flow.PARTIAL:  # 確かめ待ちへ置く。判断は回さない（次の判断の材料に載る）
        replace_row(entry, VERIFYING, {"issue": number, "reason": reason})
        return False, None
    if got == report.LOST and not waited and not note_lost(entry, number, step, retries):
        return _put_stuck(entry, {"issue": number, "state": got, "step": step, "reason": lost_reason(reason)}, known)
    if _paused_or_lost(got, reason) or (waited and got == flow.WAITING):
        entry[AGAIN].append(number)
        return True, None
    if got in {*FINISHED, flow.WAITING}:  # 承認待ちは人に問う（`answers.ask_issue`）。失敗として数えず、判断も回さない
        return False, None
    if got in (CHECK_MISSING, FROZEN) and _patrol_again(entry, number, waited, retries):
        return True, None
    if got in STUCK:
        return _put_stuck(entry, {"issue": number, "state": got, "step": step, "reason": reason}, known)
    return True, None


def _patrol_again(entry: dict[str, Any], number: int, waited: bool, retries: int) -> bool:
    """見回りで流し直す続きに置いたか。流し直した回数が `retries` に達していれば置かずに偽。
    スロットを待つ間（`waited`）に読み直しても、流し直した回数に数えない。"""
    if not waited:
        if entry[RETRIED].count(number) >= retries:
            return False
        entry[RETRIED].append(number)
    entry[AGAIN].append(number)
    entry[PATROL].append(number)
    return True


def _paused_or_lost(got: Optional[str], reason: Optional[str]) -> bool:
    """失敗でなく中断で終わった実行か（プロセスが消えた・新しいバージョンへ替える・`ndf supervisor` の中断）。続きを起動する。"""
    return got in (report.LOST, NEWER_VERSION) or (got == halt.USER_STOP and reason in (halt.PAUSE_REASON, halt.PAUSE_NOW_REASON))


def _known_stall(entry: dict[str, Any], number: int, got: Optional[str], step: Optional[str]) -> bool:
    """読んだ状態が、前に事象にした記録の変わらない止まり（`STALLED`）と同じ Issue・種類・工程か（#6157）。
    理由の文は経過の分で毎周変わるので比べない。違えば前の止まりを外す（次の止まりは新しい事象になる）。"""
    seen = {"issue": number, "state": got, "step": step}
    if seen in entry.setdefault(NOTICED, []):  # 前の形の計画の途中の周には項目が無い
        return True
    drop_row(entry, NOTICED, number)
    return False


def _put_stuck(entry: dict[str, Any], row: dict[str, Any], known: bool) -> tuple[bool, Optional[str]]:
    """止まった Issue を計画の `stuck` へ置き、判断へ渡す出来事を返す。記録の変わらない止まりは覚え、知らせた止まりと同じなら
    フラグ `known` を付けて、判断が扱いを決めるまで事象にも判断の出来事にもしない（#6157）。
    人の要望で待たせている Issue は、止まりに置かず出来事にもしない（待たせる 1 行だけで出し、待ちが外れたら `read_holds` が扱う。#6803）。"""
    if row["issue"] in holds.holding(entry):
        return False, None
    if known:
        replace_row(entry, "stuck", {**row, KNOWN: True})
        return False, None
    if row["state"] == STALLED:
        entry[NOTICED].append({k: row[k] for k in ("issue", "state", "step")})
    replace_row(entry, "stuck", row)
    return False, f"{issue_name(entry, row['issue'])} が止まった（{row['state']}: {row['reason']}）"


def _resume_settled(world: World, main: str, entry: dict[str, Any]) -> list[str]:
    """GitHub の上の承認かマージを待つ `ndf run` と版上げのうち、済んだものの続きを起動する（人の回答も判断も待たない。#6011）。
    会話で回答を受ける承認待ちは、Issue が閉じたか PR が外でマージされたか閉じられたら外し、判断へ渡す出来事を返す（#6390）。PR がマージされたものは続きも起動する（#7180）。

    版上げの続きには `--approve` を付けない。GitHub の上の手続きが済んだことを、会話の承認の代わりにしないためである。"""
    happened: list[str] = []
    for row in list(entry[APPROVALS]):
        note = row["approval"].get(on_github.KEY)
        if note is None:
            with _keep_previous(f"{issue_name(entry, row['issue'])} の Issue と PR の状態を読めない"):  # 外さずに残し、次の周で読み直す
                happened += answers.drop_ended(world, main, entry, row)
            continue
        with _keep_previous(f"{issue_name(entry, row['issue'])} の PR の承認とマージを読めない"):
            if world.settled_on_github(main, note):
                answers.resume_waiting(entry, row["issue"])
    run = entry[RELEASE_RUN]
    if release_state(entry) != WAITING or on_github.KEY not in run["approval"]:
        return happened
    with _keep_previous(f"版上げが待つ {run['approval']['pr']} の承認とマージを読めない"):
        if world.settled_on_github(main, run["approval"][on_github.KEY]):
            entry[RELEASE_RUN], entry["release"], entry[RELEASE_HELD] = None, run["level"], None
    return happened


@contextmanager
def _keep_previous(failure: str) -> Iterator[None]:
    """外の読み取り 1 件の失敗を `failure` と理由にして標準エラーへ出し、計画を前の値のまま続ける（次の周で読み直す）。"""
    try:
        yield
    except Exception as exc:  # noqa: BLE001 外部コマンド: git・GitHub のどの失敗でも、計画は止めずに次の周で読み直す
        print(f"{failure}: {exc}", file=sys.stderr, flush=True)


def _read_shared(world: World, main: str, entry: dict[str, Any]) -> None:
    """マシン間で共有するもの（他のマシンのロック・blocked by・流してよい範囲の中の Issue）を読んで計画へ写し、このマシンの動いている `ndf run` と渡している運用の Issue のロックを延ばす。
    読めなければ前の値のまま続ける（`ndf run` が掛けるロックが取り合いを防ぐ）。"""
    with _keep_previous("ロックを読めない"):
        entry["locked"] = own_locks.locked_rows(world, main, entry)
        _drop_taken_approvals(entry)
    with _keep_previous("Issue の依存を読めない"):
        entry["blocked"] = sorted(world.blocked(main))
        requeue_unblocked(entry)
    with _keep_previous("子の Issue を持つ Issue を読めない"):
        entry[PARENTS] = sorted(world.parents(main))
        entry["queue"] = [n for n in entry["queue"] if n not in entry[PARENTS]]
    verify_cycle.read_watched(world, main, entry)
    apply_verifications(world, main, entry)
    apply_decisions(world, main, entry)
    note_intake(world, main)
    read_waits(world, main, entry)
    read_holds(world, main, entry)
    verify_cycle.drop_watched(entry)  # blocked by・着手の条件・人の要望の待ちから戻った分も外す（#6890）
    with _keep_previous("必要でなくなった作る前の承認を取り下げられない"):
        design_moves.withdraw_unneeded(world, main, entry)
    with _keep_previous("設計の承認を要求の承認に置き換えられない"):
        design_moves.replace_designs(world, main, entry)
    ask_decisions(world, main, entry)
    read_facts(world, main, entry)
    read_scope(world, main, entry)
    with _keep_previous("テーマを読めない"):
        themes.put_themes(entry, rows := world.theme_rows(main))
        debt_first.put_debts(entry, rows, datetime.now(timezone.utc))
        theme_files.put_files(entry, rows, lambda numbers: world.run_files(main, numbers))


def _drop_taken_approvals(entry: dict[str, Any]) -> None:
    """他のマシンがロックを取った Issue の承認の質問を外し、キューの先頭へ戻す（ロックが外れたら流す。#6396）。

    先頭はロックを持つマシンが進めるので、このマシンの記録の承認の材料は古い先頭のままである。質問を残すと、承認しても先頭が
    合わずに戻ってくるうえ、本物の質問と並ぶ。Issue は計画の `locked` として、続けているマシンの名前と一緒に出る。"""
    for number in [row["issue"] for row in entry[APPROVALS] if row["issue"] in locked_issues(entry)]:
        drop_row(entry, APPROVALS, number)
        if number not in entry["queue"]:
            entry["queue"].insert(0, number)


def apply_verifications(world: World, main: str, entry: dict[str, Any]) -> None:
    """人が回答した検証リクエストで対象の Issue を変え、結果を残す（#6389）。変えられなければ次のサイクルでやり直す。
    条件待ちを読む前に行い、チェックを付けた条件をこのサイクルで揃ったと読む。起票した不具合は流してよい範囲へ入れる（#6683）。"""
    for question in verifications.unapplied(main):
        with _keep_previous(f"検証リクエスト {question['id']} の回答で Issue を変えられない"):
            if (got := verifications.apply_once(main, question, world.apply_verification)) is not None:
                filed.note_filed(entry, [got["filed"]], verify.target_issue(question))
                operations.note_reply(entry, question)  # 運用の Issue なら --wait が戻る（#7175）


def apply_decisions(world: World, main: str, entry: dict[str, Any]) -> None:
    """人が回答した決めることの質問で対象の Issue を変え、結果を残す（#6437）。変えられなければ次のサイクルでやり直す。
    条件待ちを読む前に行い、チェックを付けた行をこのサイクルで揃ったと読む。"""
    for question in decisions.unapplied_decisions(main):
        with _keep_previous(f"決めることの質問 {question['id']} の回答で Issue を変えられない"):
            applied = world.apply_decision(main, question)
            start_waits.keep_baseline(entry[WAITS], applied["number"], applied["before"], applied["after"])
            decisions.keep_applied(main, question["id"], applied)


def _settled_line(question: Mapping[str, Any]) -> str:
    """オーガナイザーが回答した・取り下げた質問を、Issue の本文の `## 進行` に残す 1 行。"""
    if question["state"] == files.RETRACTED:
        retraction = question[files.RETRACTED]
        text = f"{question['question']}（理由: {retraction['reason']}・{retraction['at']}）"
        return issue_body.progress_line(issue_body.ORGANIZER_RETRACTED, text)
    answer = question["answer"]
    text = f"{question['question']} → {files.said(answer)}（{answer['at']}）"
    return issue_body.progress_line(issue_body.ORGANIZER_ANSWERED, text)


def note_intake(world: World, main: str) -> None:
    """オーガナイザーが受け付けで回答した・取り下げた質問を、Issue の本文の `## 進行` に 1 行残す（#6518）。
    決めることへの回答は `apply_decisions` が回答の行を残すので、ここでは残さない。残せなければ次のサイクルでやり直す。"""
    with _keep_previous("オーガナイザーが捌いた質問を Issue に残せない"):
        folder = places.resolve("ndf-ask", Path(main))
        for question in intake.unnoted(folder, main):
            world.note_progress(main, question["intake"]["issue"], _settled_line(question))
            intake.keep_noted(folder, question["id"])


def ask_decisions(world: World, main: str, entry: dict[str, Any]) -> None:
    """条件待ちの Issue に残る `decide:` の行のうち、レフェリーが決められずにオーガナイザーへ上げたものを、`ndf ask` の質問にして
    1 回だけ出す（#6437・#6488）。人だけが回答する行（設計の承認など）は、判断を待たずに上げて同じ周で出す（#6640）。
    決まった行の上げた記録は消す。出せなければ次のサイクルで出し直す。"""
    referee.prune_decisions(entry)
    referee.escalate_gates(entry)
    up = referee.decision_reasons(entry)
    for number, condition in [k for k in decisions.to_ask(entry[WAITS], decisions.asked(main)) if k in up]:
        with _keep_previous(f"{issue_name(entry, number)} の決めることを質問にできない"):
            world.ask_decision(main, number, condition, up[(number, condition)])


def read_waits(world: World, main: str, entry: dict[str, Any]) -> None:
    """本文の `## 着手の条件` が揃うのを待つ Issue を読み、揃ったものをラベルを外してキューの先頭へ入れる（#6154）。
    `check:` の行を持っていた Issue は、マージ後の確かめが済んだので、キューへ入れずに閉じる（#6386）。
    人の要望で人の作業を待たせた Issue は、キューへ入れずに判断し直す（#6330）。
    条件待ちの Issue は、停止理由によらず止まり（`stuck`）から外し、条件待ちの 1 行だけで出す。条件待ちから外れてキューにも
    入らず閉じてもいない Issue は、止まった `ndf run` の記録があれば止まりへ戻す（#6523・#6782）。
    `ndf run` が流している Issue で本文に章がまだ無いものは、章が書かれるまで条件待ちにしない（#6804）。
    読めなければ前の値のまま続け、ラベルを外せなかった Issue は次の周で外し直す。"""
    before = waiting_issues(entry)
    with _keep_previous("条件待ちの Issue を読めない"):
        rows = start_waits.written_rows(ticket_target.waiting_with_named(world, main, entry), {*entry["running"], *locked_issues(entry)})
        watched = verify_cycle.watched_issues(entry)  # `count:` の行は検知だけが読み、揃っても流さない（#6890）
        waits = start_waits.refreshed_waits([r for r in rows if r["number"] not in watched], entry[WAITS])
        _read_conditions(world, main, entry, waits)
        entry[WAITS] = waits
        start_waits.keep_people(entry)
    freed: list[int] = []
    closed: set[int] = set()
    for row in [w for w in entry[WAITS] if not start_waits.unmet_of(w)]:
        if start_waits.verified(row):  # マージ後の確かめ（check:）が残っていた Issue は ndf run へ流し直さずに閉じる（#6386）
            with _keep_previous(f"{issue_name(entry, row['issue'])} の確かめが済んだが閉じられない"):
                world.close(main, row["issue"], start_waits.VERIFIED, "着手の条件がすべて済んだ（`check:` の行は ndf verify が確かめた）")
                entry[WAITS] = [w for w in entry[WAITS] if w["issue"] != row["issue"]]
                closed.add(row["issue"])
            continue
        with _keep_previous(f"{issue_name(entry, row['issue'])} の条件待ちのラベルを外せない"):
            done = start_waits.unticked_human(row)
            if done:  # 始める直前に本文だけを読んでも、済んだと分かるようにする（#7093）
                world.tick_human(main, row["issue"], done)
            world.unlabel_waiting(main, row["issue"])
            freed.append(row["issue"])
    start_waits.free_waits(entry, start_waits.rejudge_people(entry, freed))
    waiting = waiting_issues(entry)
    entry["stuck"] = [s for s in entry["stuck"] if s["issue"] not in waiting]
    _restore_stuck(world, main, entry, sorted(before - waiting - closed - set(entry["queue"])))


def _read_conditions(world: World, main: str, entry: Mapping[str, Any], waits: Sequence[dict[str, Any]]) -> None:
    """条件待ちの行 `waits` の、名指しした Issue の状態と、読む時期の来た検索の件数を読んで写す。
    「変更要求」の回答がある設計の PR がマージ済みかも読む。読めなければ、次の周で読み直す（#7192）。"""
    for row in waits:
        if (design := row.get(start_waits.REDESIGN)) is not None and start_waits.unmet_of(row):
            with _keep_previous(f"{issue_name(entry, row['issue'])} の設計の PR を読めない"):
                row[start_waits.REDESIGNING] = world.design_merged(main, row["issue"], design)
    refs, queries = start_waits.due_reads(waits, datetime.now(timezone.utc), limits.seconds(start_waits.COUNT_EVERY))
    if refs or queries:
        start_waits.mark_reads(waits, *world.condition_states(main, refs, queries), record.now())


def hold_unready(world: World, main: str, entry: dict[str, Any], numbers: Sequence[int]) -> bool:
    """キューから始める直前の Issue `numbers` の本文を読み、着手の条件が揃っていないものにラベルを付けて条件待ちへ戻す。戻したものがあるか（#7093）。
    ラベルが外れてキューにある間に、本文へ条件が足されることがあるためである。本文を読めなければ、キューに入ったときに揃っていたとして始める。
    ラベルを付けられなくても始めず、次の周で付け直す。"""
    waits: list[dict[str, Any]] = []
    with _keep_previous("これから始める Issue の着手の条件を読めない"):
        waits = start_waits.queued_waits(world.queued_rows(main, numbers))
    with _keep_previous("これから始める Issue が名指しした Issue と検索を読めない（揃っていないとする）"):
        _read_conditions(world, main, entry, waits)
    waits = [w for w in waits if start_waits.blocks_start(w)]
    for row in waits:
        with _keep_previous(f"{issue_name(entry, row['issue'])} に条件待ちのラベルを付けられない"):
            world.wait_added(main, row["issue"])
    entry[WAITS] = [*entry[WAITS], *waits]
    return bool(waits)


def read_holds(world: World, main: str, entry: dict[str, Any]) -> None:
    """人の要望で待たせている Issue の待つ相手を読み、条件が揃ったものを判断を待たずにキューの先頭へ戻す（#6628）。
    読めなければ、このリポジトリの流している Issue とロックだけで決め、読めなかった相手は次の周で読み直す。
    着手の条件か blocked by が先に解けてキューへ戻った Issue も、待たせている間はキューから外す（#6814）。
    待たせている Issue は、停止理由によらず止まり（`stuck`）から外し、待たせる 1 行だけで出す。待ちが外れてキューにも条件待ちにも
    入らなかった Issue は、止まった `ndf run` の記録があれば止まりへ戻す（#6803）。"""
    before = holds.holding(entry)
    if not before:
        return
    states: dict[holds.Ref, dict[str, bool]] = {}
    refs = holds.refs_to_read(entry)
    if refs:
        with _keep_previous("待たせている Issue の待つ相手を読めない"):
            states = world.hold_states(main, refs)
    holds.free_holds(entry, states, entry["name"])
    held = holds.holding(entry)
    entry["queue"] = [n for n in entry["queue"] if n not in held]
    entry["stuck"] = [s for s in entry["stuck"] if s["issue"] not in held]
    _restore_stuck(world, main, entry, sorted(before - held - waiting_issues(entry) - set(entry["queue"])))


def _restore_stuck(world: World, main: str, entry: dict[str, Any], left: Sequence[int]) -> None:
    """条件待ちか人の要望の待ちから外れ、キューに入らなかった Issue `left` のうち、止まった `ndf run` の記録があるものを止まり（`stuck`）へ戻す。
    待つ間は止まりを外している（`read_waits`・`read_holds`・`settle_answer`）ので、待ちが外れたら止まりの扱いを判断へ戻すためである（#6523・#6782・#6803）。"""
    if not left:
        return
    with _keep_previous("条件待ちから外れた Issue の ndf run の記録を読めない"):
        for number, (got, step, reason) in world.run_states(main, left).items():
            if got in {*STUCK, report.LOST} and reason != run_progress.NO_RECORD:
                why = lost_reason(reason) if got == report.LOST else reason
                replace_row(entry, "stuck", {"issue": number, "state": got, "step": step, "reason": why})


def read_scope(world: World, main: str, entry: dict[str, Any]) -> None:
    """流してよい範囲の中の Issue を読んで計画へ写す。読めなければ前の値のまま続ける（前の値が無ければ何も流さない）。"""
    with _keep_previous("流してよい範囲の Issue を読めない"):
        ticket_target.copy_scope(entry, world.in_scope(main, entry[SCOPE]))


def read_release_hold(world: World, main: str, entry: dict[str, Any]) -> None:
    """待たせている自動の PATCH を、まだ待たせるかを測り直して計画へ写す（#6076）。読めない間は待たせたままにする。
    版上げが動いている間は、その前のバージョンから測ってしまうので測らない。

    MINOR・MAJOR を人へ問うている間（版上げの承認を待つ間も。#7138）は、そのことをほかのマシンへ知らせ、ほかのマシンが問うている間は
    自動の PATCH を待たせる（#6874）。"""
    if entry.get(RELEASE_ASK) is not None or (release_state(entry) == WAITING and entry[RELEASE_RUN]["level"] != AUTO_LEVEL):
        with _keep_previous("バージョンを出すかを問うていることを、ほかのマシンへ知らせられない"):
            world.share_release_ask(main)
    automatic = entry["release"] == AUTO_LEVEL and entry.get(RELEASE_ANSWER) is None and release_state(entry) in (None, FAILED)
    with _keep_previous("自動の PATCH を待たせるかを読めない"):
        asker = world.release_asked_by(main) if automatic else None
        if asker is not None:
            entry[RELEASE_HELD] = f"他のマシン {asker} が MINOR・MAJOR を出すかを人に問うているので、質問が終わるまで待つ"
        elif entry["release"] and entry.get(RELEASE_HELD) and not world.releasing(main):
            # 対になる Issue の使う側がこのバージョンを待っていれば、待たせずに出す（#7229）
            entry[RELEASE_HELD] = None if entry.get(PAIR_RELEASES) else world.release_hold(main)


def read_facts(world: World, main: str, entry: dict[str, Any]) -> None:
    """計画に出る Issue の題と blocked by の相手を、読んだ時刻と一緒に計画へ残す（`--status` が使う。#5998）。読めなければ前の値のまま。"""
    numbers = [n for n in shown_issues(entry) if n not in open_pulls.planned(entry)]  # PR は Issue の管理先で読まない（#7119）
    if not numbers:
        return
    with _keep_previous("Issue の題と blocked by を読めない"):
        entry[FACTS] = world.issue_facts(main, numbers)
        entry[FACTS_AT] = record.now()
        drop_closed(entry)


def drop_closed(entry: dict[str, Any]) -> None:
    """読んだ題の行が閉じていると示す Issue を、止まり（`stuck`）と人への質問（`asks`）とキューから外す。閉じた Issue には回答のしようがなく、
    流さないので、判断の材料にも残さない（題の行も外す。#6313）。流すのをやめた種類から戻した Issue も、閉じていればここで外れる（#6322）。"""
    closed = {f["issue"] for f in entry[FACTS] if f.get("closed")}
    drop_closed_failures(entry, closed)  # 閉じた Issue は、続いた失敗にも流すのをやめた種類にも入れない（#6679）
    held = {*(s["issue"] for s in entry["stuck"]), *(a["issue"] for a in entry["asks"]), *entry["queue"]}
    # オーガナイザーへ上げたものも、閉じれば外す（#6488）。閉じた Issue の作業場所のリクエストは、作業場所が消えるまで残す（#6751）
    held |= {e["issue"] for e in entry[ESCALATED] if e["kind"] != referee.WORKTREE_KIND}
    gone = closed & held
    if not gone:
        return
    entry["queue"] = [n for n in entry["queue"] if n not in gone]
    for key in ("stuck", "asks", FACTS):
        drop_rows(entry, key, gone)
    entry.setdefault(CONTINUES, [])  # 前の形の計画の途中の周には項目が無い
    drop_rows(entry, CONTINUES, closed)
    entry[ESCALATED] = [e for e in entry[ESCALATED] if e["issue"] not in closed or e["kind"] == referee.WORKTREE_KIND]


def _open_fix(world: World, main: str, entry: Mapping[str, Any], red: Mapping[str, Any]) -> Optional[int]:
    """開いた直す Issue の番号。無ければ起票し、閉じていれば開き直し、落ちたチェックが変わったら本文に今の失敗を書く（#6094）。
    起票か開き直しができなければ None（閉じた Issue を流さない。次の間隔でやり直す）。"""
    fix = fix_of(entry)
    try:
        if fix is None:
            fix = world.umbrella(main, f"デフォルトブランチ {red['branch']} の CI が落ちている", base_fix_text.base_fix_body(red))
        elif entry[BASE_RED].get("failed") != red["failed"]:
            world.append(main, fix, base_fix_text.base_fix_body(red))
        world.reopen(main, fix)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 起票できなくてもマージは止め、次の間隔で起票し直す
        print(f"{main} のデフォルトブランチを直す Issue を開けない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return None
    return fix


def _note_loose(world: World, main: str, entry: dict[str, Any], red: Optional[Mapping[str, Any]]) -> None:
    """マージを止めない落ちたチェック（必須でない・定期実行）を、開いた Issue にするだけにする。同じコミットの同じ失敗は起票し直さない（#6094）。

    失敗が一度消えても知らせた失敗を覚え、同じコミットで知らせた失敗がまた見えても開き直さない。判断が閉じた Issue を、
    定期実行の成否の行き来のたびに開き直さないためである（#6235）。
    同じ題の Issue を使い回すときは、落ちたチェックの章を今のコミットと失敗に置き換えてから開き直す。判断が古い本文を読んで
    「直っている」と閉じ、次の失敗でまた開くのを繰り返さないためである（#6504）。"""
    loose = [] if red is None else list(red[LOOSE])
    seen = entry.get(BASE_LOOSE)
    if not loose:
        return
    if seen is not None and seen["commit"] == red["commit"] and set(loose) <= set(seen["failed"]):
        return
    try:
        number = world.notice(
            main, f"デフォルトブランチ {red['branch']} の必須でないチェックが落ちている", base_fix_text.loose_body(red, loose)
        )
        world.rewrite(main, number, base_fix_text.FAILED_HEADING, base_fix_text.loose_section(red, loose))
        world.reopen(main, number)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 起票できなくても計画は止めず、次の間隔で起票し直す
        print(f"{main} の必須でないチェックの失敗を起票できない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return
    entry[BASE_LOOSE] = {"commit": red["commit"], "failed": loose, "issue": number}


def guard_repo(world: World, main: str, entry: dict[str, Any]) -> None:
    """1 つのリポジトリのデフォルトブランチの CI を読み、マージの止めと直す Issue を計画へ写す。読めなければ前のまま。
    マージを止めるのは、定期実行でない必須のチェックが落ちたときだけ（#6094）。"""
    try:
        red = world.base_ci(main)
    except Exception:  # noqa: BLE001, NDF401 外部コマンド: git・GitHub のどの失敗でも、前の止めを保って次の間隔で読み直す
        return
    _note_loose(world, main, entry, red)
    if red is None or not red["failed"]:
        if entry[BASE_RED] is not None and not _rerunning(world, main, entry):
            world.lift_merges(main)
            entry[BASE_RED] = None
        return
    if _rerun_setup(world, main, entry, red):  # ジョブの準備だけで落ちたなら、AI を起動せずに流し直す（#6660）
        return
    before = entry[BASE_RED]
    fix = _open_fix(world, main, entry, red)
    if before is not None and before["issue"] not in (None, fix):  # 開けなかった・置き換えた直す Issue をキューに残さない
        drop_number(entry, "queue", before["issue"])
    entry[BASE_RED] = {**{k: v for k, v in red.items() if k != LOOSE}, "issue": fix}
    if before is not None and before.get(FIX_ENDED) and (before["commit"], before["failed"]) == (red["commit"], red["failed"]):
        entry[BASE_RED][FIX_ENDED] = True
    world.hold_merges(main, fix, f"デフォルトブランチ {red['branch']} の CI が落ちている（{', '.join(red['failed'])}）")
    put_fix_first(entry)


def _rerun_setup(world: World, main: str, entry: dict[str, Any], red: Mapping[str, Any]) -> bool:
    """落ちた必須のチェックがジョブの準備だけで落ちていれば、同じコミットで上限の設定 `run.ci-rerun` の回数まで AI を使わずに流し直し、
    マージを止めて真を返す（直す Issue を流さない。#6660）。テストのステップの失敗・上限を超えた・読めないなら何もせず偽（直す Issue を流す）。"""
    before = entry[BASE_RED]
    done = before[RERUNS] if before is not None and before["commit"] == red["commit"] and RERUNS in before else 0
    if done >= int(limits.value(RERUN_LIMIT, "attempts")):
        return False
    try:
        sent = world.rerun_setup(main, red["commit"], red["failed"])
    except Exception as exc:  # noqa: BLE001 外部コマンド: 流し直せなければ、今までどおり直す Issue を流す
        print(f"{main} のデフォルトブランチの落ちたジョブを流し直せない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return False
    if sent is False:
        return False
    entry[BASE_RED] = {**{k: v for k, v in red.items() if k != LOOSE}, "issue": fix_of(entry), RERUNS: done + 1 if sent else done}
    names = ", ".join(red["failed"])
    world.hold_merges(main, fix_of(entry), f"デフォルトブランチ {red['branch']} の CI がジョブの準備で落ちたので流し直している（{names}）")
    return True


def _rerunning(world: World, main: str, entry: Mapping[str, Any]) -> bool:
    """流し直した CI がまだ終わっていないか（終わるまでマージの止めを外さない）。読めなければ偽（止めを外し、落ちていれば次の読み直しで止め直す）。"""
    if RERUNS not in entry[BASE_RED]:
        return False
    try:
        return not world.base_settled(main)
    except Exception:  # noqa: BLE001, NDF401 外部コマンド: 読めなければ止めを外し、落ちていれば次の間隔で止め直す
        return False


def read_usage(world: World) -> list[dict[str, Any]]:
    """アカウントごとの使用率の行。読めなければ空（絞らない）。"""
    try:
        return world.usage()
    except Exception as exc:  # noqa: BLE001 ファイル: 使用率の記録が読めなくても計画は止めない
        print(f"アカウントの使用率を読めない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return []


def worktree_request(item: Mapping[str, Any], name: str) -> str:
    """消せなかった閉じた Issue の作業場所の、確かめと削除のリクエストの文（#6751）。`name` は番号（`shape.issue_name` の形）。"""
    trees = "・".join(item["worktrees"]) or item["name"]
    return (
        f"Issue {name} は閉じたが、{item['reason']}ので作業場所 {trees} を自動では消さない。"
        f"中身を確かめ、残す必要が無ければ git worktree remove --force <作業場所> と git branch -D {item['name']} で消す"
    )


def _tidy(world: World, main: str, entry: dict[str, Any]) -> None:
    """空きが足りていても間隔ごとに、閉じた Issue の作業場所とコンテナを片付ける。未保存の変更で消せない作業場所は、オーガナイザーへ
    確かめと削除をリクエストする（前のリクエストは今の残りで置き換える）。片付けられなければ前のリクエストのまま次の間隔で読み直す（#6751）。"""
    with _keep_previous("閉じた Issue の作業場所とコンテナを片付けられない"):
        kept = world.tidy(main)
        if kept is None:
            return
        entry[ESCALATED] = [e for e in entry[ESCALATED] if e["kind"] != referee.WORKTREE_KIND]
        for item in kept:
            referee.escalate(
                entry, referee.WORKTREE_KIND, item["issue"], item["name"], worktree_request(item, issue_name(entry, item["issue"]))
            )


def _disk_reason(world: World, main: str, entry: Mapping[str, Any]) -> dict[str, Optional[str]]:
    """空きの不足の理由を `{"disk": 理由か None}` で返す。確かめられなければ空（計画の値を変えない）。下回ったら標準エラーで知らせる（#6751）。"""
    try:
        low = world.disk_low(main)
    except Exception as exc:  # noqa: BLE001 ファイル: 空きの設定を読めなくても計画は止めず、次の読み直しで確かめ直す
        print(f"{main} のディスクの空きを確かめられない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return {}
    if low and low != entry.get(DISK):
        print(f"{main} のディスクの空きが足りない: {low}", file=sys.stderr, flush=True)
    return {DISK: low}


def _check_auth(world: World, main: str, entry: Mapping[str, Any]) -> Optional[dict[str, str]]:
    """切れている認証の種類と理由（通れば空）。確かめられなければ None。切れ方が変わったら標準エラーで知らせる。"""
    try:
        expired = world.auth(main)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 確かめの失敗は切れとみなさず、測る側の失敗として扱う
        print(f"{main} の認証を確かめられない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return None
    if expired and expired != entry["auth"]:
        print(f"{main} の認証が切れたので、判断と新しい ndf run を止める: {expired}", file=sys.stderr, flush=True)
    return expired


def _with_told(level: str, approval: Mapping[str, Any], told: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """MINOR・MAJOR の版上げの承認の材料に、判断の AI の材料 `told`（利用者への影響・種別の理由・元に戻す方法）を足す（#7138）。
    別の種別の材料は使わず、取れなかったとする。本番ブランチを戻す PR（バージョンを持たない）には足さない。"""
    if level == AUTO_LEVEL or "version" not in approval:
        return dict(approval)
    given = told["release_material"] if told is not None and told["level"] == level else None
    return {**approval, **approval_material.told_release_items(given)}


def _observe_release(world: World, main: str, entry: dict[str, Any]) -> None:
    """起動した版上げが終わっていれば結果を読み、承認待ちなら人への質問に、失敗なら理由つきで計画に残す。完了なら外す（#6010）。
    一時的な失敗は、上限の設定の回数までは失敗として残さず、間を置いて同じ幅で流し直す（`release_run.next_retry`。#6622）。
    承認待ちと失敗では、前の判断が残した次の版上げも捨てる（同じ所で止まるだけなので、次の判断が決め直す）。"""
    if release_state(entry) != RUNNING or world.releasing(main):
        return
    got, level = world.release_result(main), entry[RELEASE_RUN]["level"]
    history.note_end(entry, history.RELEASE, None, got["reason"] if got["state"] == FAILED else None, None)
    retried, entry[RELEASE_RETRY] = entry.get(RELEASE_RETRY), None
    if got["state"] == DONE:
        entry[RELEASE_RUN] = None
        filed.note_filed(entry, got["filed"] if "filed" in got else [], patrol=DEBT)  # 負債の Issue を流してよい範囲へ入れる（#6683）
        return
    entry["release"] = None
    if got.pop(release_run.TRANSIENT, False):
        entry[RELEASE_RETRY] = release_run.next_retry(retried, got["reason"], datetime.now(timezone.utc))
        if entry[RELEASE_RETRY] is not None:  # 一時的な失敗は、間を置いて人の要望なしに流し直す（#6622）
            entry[RELEASE_RUN], entry["release"] = None, level
            return
    if got["state"] == BUSY:  # ほかが版上げを進めている。止まりにせず、ロックが外れるのを待つ（#6648）
        entry[RELEASE_RUN] = release_row(level, BUSY, got["reason"])
        return
    if got["state"] == WAITING:
        got["approval"] = _with_told(level, got["approval"], entry.get(RELEASE_TOLD))
    if got["state"] == WAITING and on_github.KEY in got["approval"]:
        got["reason"] = f"{level} の版上げ: {got['approval'][on_github.KEY]['how']}。済むと、回答なしで続きを流す"
    elif got["state"] == WAITING:  # 問うのは PR の先頭・CI・衝突が揃ってから（#6399）
        entry[RELEASE_RUN] = answers.ask_release(world, main, level, got)
        return
    entry[RELEASE_RUN] = release_row(level, **got)


def _adopt_release_by_hand(world: World, main: str, entry: dict[str, Any]) -> None:
    """手で打った版上げ（`ndf run --release`）が承認ゲートで止まっていれば、承認待ちとして計画に載せる（#6475）。

    起動した版上げが無いか失敗したか、ロックが外れるのを待つとき（手で打った版上げがロックを持つ間に起動した版上げは、ロックを取れない）だけ載せ、
    人の「まだ出さない」の止めがあれば載せない。承認の回答は、起動した版上げの承認待ちと同じく `ndf supervisor --approve release` で受ける。"""
    if release_state(entry) not in (None, FAILED, BUSY) or entry[RELEASE_STOP] is not None or world.releasing(main):
        return
    with _keep_previous("手で打った版上げの承認待ちを読めない"):
        got = world.waiting_release(main)
        if got is not None:
            approval = _with_told(got["level"], got["approval"], None)  # 判断を通っていないので、材料は取れなかったとする
            entry[RELEASE_RUN] = answers.ask_release(world, main, got["level"], {"state": WAITING, "approval": approval})
            entry["release"] = None


def _recheck_busy_release(world: World, main: str, entry: dict[str, Any]) -> None:
    """ほかが進めていてロックを取れなかった版上げを、ロックが外れたら判断し直す（#6648）。出していない変更が残っていれば、人の要望なしに
    同じ幅で起動し（先に出したバージョンの後の分だけが次のバージョンになる）、残っていなければ（先に出したバージョンにすべて入った）起動せずに待ちを外す。"""
    if release_state(entry) != BUSY:
        return
    with _keep_previous("ほかが進める版上げのロックを読めない"):
        if world.release_busy(main):
            return
        level, entry[RELEASE_RUN] = entry[RELEASE_RUN]["level"], None
        entry["release"] = level if world.release_pending(main) else None


def _recheck_failed_release(world: World, main: str, entry: dict[str, Any]) -> None:
    """失敗した版上げの理由が挙げた PR がすべてマージ済みになったら、残りの工程を確かめる。済んでいれば失敗を外し、残っていれば
    何が残るかを理由にする（理由に PR を残し、次の見回りでも確かめ直す）。理由が PR を挙げていなければ何もしない（#6384）。"""
    if release_state(entry) != FAILED:
        return
    run = entry[RELEASE_RUN]
    pulls = failed_pulls(str(run["reason"]))
    if not pulls:
        return
    with _keep_previous(f"失敗した版上げの理由の {' '.join(f'#{n}' for n in pulls)} を読めない"):
        if not all(world.pull_merged(main, n) for n in pulls):
            return
        left = world.release_left(main)
        if not left:
            entry[RELEASE_RUN] = None
            return
        named = " ".join(f"#{n}" for n in pulls)
        reason = f"{named} はマージ済みだが、版上げの残りの工程がある: {' / '.join(left)}"
        entry[RELEASE_RUN] = release_row(run["level"], FAILED, reason)


def _count_failures(world: World, main: str, entry: dict[str, Any], failed: Collection[int]) -> list[str]:
    """止まりに置いた Issue `failed` を失敗として数え、判断へ渡す出来事を返す。"""
    happened: list[str] = []
    for row in [s for s in entry["stuck"] if s["issue"] in failed]:
        if row["state"] not in (halt.USER_STOP, CHECK_MISSING):  # 人が意図して止めた・CI の側の止まりは、Issue の失敗として数えない
            happened += count_failure(world, main, entry, row["issue"], row["step"], row["reason"])
    return happened


def _put_continues(entry: dict[str, Any], lefts: Mapping[int, int]) -> list[str]:
    """残りにコードの作業がある partial の Issue（番号 → 残り）を、続きを流すのを待つ Issue へ置き、判断へ渡す出来事を返す。"""
    happened = []
    for n, left in sorted(lefts.items()):
        drop_row(entry, VERIFYING, n)  # 残りにコードの作業がある partial は確かめ待ちに置かず、次の判断が流す（#6557）
        reason = continue_reason(left)
        replace_row(entry, CONTINUES, {"issue": n, "reason": reason})
        happened.append(f"{issue_name(entry, n)} の{reason}")  # キューに別の Issue があっても、判断が今の優先順位で続きを並べる（#6608）
    return happened


def _settle_runs(world: World, main: str, entry: dict[str, Any], states: Mapping[int, tuple[Any, ...]]) -> list[str]:
    """流している `ndf run` の状態 `states` から、終わったもの・止まったものを計画へ写し、判断へ渡す出来事を返す。"""
    running = entry["running"]
    happened: list[str] = []
    retries = int(world.limits(main)["same_failures"]) if any(states[n][0] in _LIMITED for n in running) else 0
    sorted_runs = {n: _sort_run(entry, n, *states[n], retries) for n in running}
    happened += _put_continues(entry, _code_left(world, main, [n for n in running if states[n][0] == flow.PARTIAL]))
    for n in running:
        if states[n][0] in FINISHED:
            forget_issue(entry, n)  # 済んだ実行の前の失敗は、続いた失敗に数えない（#6679）
    failed = {n: event for n, (_keep, event) in sorted_runs.items() if event is not None}
    happened += [*failed.values(), *_count_failures(world, main, entry, failed)]
    entry["running"] = [n for n in running if sorted_runs[n][0]]
    entry[RETRIED] = [n for n in entry[RETRIED] if n in entry["running"]]
    entry[LOST_RUNS] = [row for row in entry[LOST_RUNS] if row["issue"] in entry["running"]]
    if _queue_freed(entry, running, failed, states):
        happened.append("キューが空いた")
    return happened


def _planned_stops(entry: Mapping[str, Any]) -> dict[int, set[str]]:
    """計画が止まりか流すのをやめた種類として持つ Issue と、その失敗の種類（`same_failure_key`）。

    起動の失敗（`LAUNCH`）は `ndf run` の記録に残らず、記録の理由は前の実行のものなので入れない。"""
    kinds = {s["issue"]: {same_failure_key(s.get("step"), s["reason"])} for s in entry["stuck"]}
    for item in entry[REPEATED]:
        for n in item["issues"]:
            kinds.setdefault(n, set()).add(item["kind"])
    skipped = {*entry["running"], *waiting_issues(entry), *(s["issue"] for s in entry["stuck"] if s.get("state") == LAUNCH)}
    return {n: found for n, found in sorted(kinds.items()) if n not in skipped}


def _replace_stops(
    world: World, main: str, entry: dict[str, Any], planned: Mapping[int, set[str]], states: Mapping[int, tuple[Any, ...]]
) -> list[str]:
    """人が直に流した `ndf run` が計画の理由（`planned`）と別の理由で止まっていれば、計画の止まりを新しい理由に替え、
    判断へ渡す出来事を返す（#7014）。

    比べるのは失敗で止まった記録だけにする。固まった実行を計画が止めた記録（人の止まりか、落ちたと読める）の理由は、
    計画が持つ「固まっている」より原因から遠い。"""
    happened: list[str] = []
    for n, kinds in planned.items():
        got, step, reason = states[n]
        if got not in (flow.STOPPED, CHECK_MISSING) or reason == run_progress.NO_RECORD or kinds == {same_failure_key(step, reason)}:
            continue
        drop_repeated(entry, {n})
        _keep, event = _put_stuck(entry, {"issue": n, "state": got, "step": step, "reason": reason}, False)
        happened += [] if event is None else [event]
        if got != CHECK_MISSING:  # CI の側の止まりは、Issue の失敗として数えない
            happened += count_failure(world, main, entry, n, step, reason)
    return happened


def continue_reason(left: int) -> str:
    """続きのある partial の理由（`--wait` と `--status` の reason。#6608）。`left` は残りの受け入れ条件の件数。"""
    return f"続きがある（残り {left} 件）"


def _code_left(world: World, main: str, partial: Sequence[int]) -> dict[int, int]:
    """`partial` で終わった Issue `partial` のうち、残りにコードの作業がある（流し直せる）Issue と残りの件数。読めなければ空にし、
    確かめ待ちに置く（次の判断の材料が作り直した確かめ待ちで計画を直す）。"""
    left: dict[int, int] = {}
    if partial:
        with _keep_previous("partial の残りを読めない"):
            left = world.code_left(main, partial)
    return left


def _queue_freed(entry: Mapping[str, Any], running: Sequence[int], failed: Iterable[int], states: Mapping[int, tuple[Any, ...]]) -> bool:
    """前に流していた `running` のうち、止まり `failed` でも承認待ちでもないものが終わり、キューが空になったか。"""
    known = {s["issue"] for s in entry["stuck"] if s.get(KNOWN)}  # 知らせた止まりと同じ止まりは、キューが空いたことにも数えない
    ended = set(running) - {*entry["running"], *failed, *known}
    return any(states[n][0] != flow.WAITING for n in ended) and not entry["queue"]


def new_in_scope(entry: Mapping[str, Any]) -> list[str]:
    """キューが空なら、流してよい範囲の中で前の判断のときに無かった Issue を、判断へ渡す出来事にする（#6508）。

    キューが空いたこと（`_queue_freed`）は流していた実行が終わったときだけ出るので、手の空いたリポジトリでは新しい Issue を拾えない。
    出来事は Issue ごとに 1 つで、判断の最短の間隔の間は貯めてまとめて渡す。前の判断が範囲の Issue を残していない（初めての判断の前・前の形の計画）なら出さない。
    """
    seen = None if entry["last"] is None else entry["last"].get(INSIDE)
    if seen is None or entry["queue"]:
        return []
    known = {*seen, *verify_cycle.watched_issues(entry)}
    return [f"流してよい範囲に新しい Issue: {issue_name(entry, n)}" for n in entry[INSIDE] if n not in known]


def observe_repo(world: World, main: str, entry: dict[str, Any], pause: Optional[Mapping[str, Any]]) -> list[str]:
    """1 つのリポジトリの流している `ndf run` の状態を読んで計画を直し、判断へ渡す出来事を返す。"""
    release_version_stops(entry)
    forget_user_stops(entry)
    release_older_repeated(entry)
    _read_shared(world, main, entry)
    world.sweep_scratch(main)
    _tidy(world, main, entry)
    entry[TALK_CALLS] = talks.swept(entry[TALK_CALLS])  # 残す期間を過ぎた判断の会話の記録を消す（#6565）
    with _keep_previous("A/B テストの群の集計を読めない"):
        entry[AB_STOPS] = world.ab_stops(main)  # 途中でやめた群（知らせに出す。#6567）
    _observe_release(world, main, entry)
    _recheck_busy_release(world, main, entry)
    _recheck_failed_release(world, main, entry)
    _adopt_release_by_hand(world, main, entry)
    with _keep_previous("リリースの変更要求の直しを進められない"):  # 済んだ所は計画に残り、次の周が続きから行う（#7280）
        release_fixes.observe_fixes(world, main, entry)
    read_release_hold(world, main, entry)
    planned = _planned_stops(entry)
    states = world.run_states(main, [*entry["running"], *planned])
    _stop_stalled(world, main, entry, states)
    # 他のマシンがロックを取った Issue の承認待ちは古い先頭のものなので問わない（`_sort_run` がキューへ戻す。#6396）
    for n in [n for n in entry["running"] if states[n][0] == flow.WAITING and n not in {*locked_issues(entry), *entry[AGAIN]}]:
        replace_row(entry, APPROVALS, answers.ask_issue(world, main, n, states[n][1]))
    _wait_added(world, main, entry, states)
    fix = fix_of(entry)
    if fix in entry["running"] and states[fix][0] in FINISHED:
        entry[BASE_RED][FIX_ENDED] = True
    happened = _settle_runs(world, main, entry, states)
    happened += _replace_stops(world, main, entry, planned, states)
    happened += _resume_settled(world, main, entry)
    happened += new_in_scope(entry)
    answers.recheck(world, main, entry)
    read_slots(world, main, entry)
    with _keep_previous("開いている PR を読めない"):  # 上限に達したら新しい Issue を始めない（#6979）
        stopped = [s["issue"] for s in entry["stuck"] if s.get("state") == halt.USER_STOP]
        # 人が止めた実行と着手の条件を待つ Issue の PR は数えない（#6999）
        entry[open_pulls.KEY] = open_pulls.sort_out(world.open_pulls(main), entry["running"], stopped, waiting_issues(entry))
    if pause is not None and entry["running"]:
        world.hold(main, entry["running"], overdue(pause))
    return happened


def _stop_stalled(world: World, main: str, entry: dict[str, Any], states: dict[int, tuple[Any, ...]]) -> None:
    """進まない `ndf run` は止めてから判断へ渡す。止まりの記録が残るので、判断で戻せば止まった工程から続く。
    止まりを確かめられない `ndf run` はまだ動いているので、流しているままスロットを空けない（次の周で読み直す。#6295）。"""
    stalled = [n for n in entry["running"] if states[n][0] == STALLED]
    if not stalled:
        return
    unconfirmed = world.stop(main, stalled)
    states.update({n: (flow.RUNNING, None, None) for n in unconfirmed})
    _mark_frozen(world, main, [n for n in stalled if n not in unconfirmed], states)


def read_slots(world: World, main: str, entry: dict[str, Any]) -> None:
    """流している `ndf run`（流し直すものを除く）のスロットの状態を読み、マージを待つ実行と取り直しを待つ実行を残す。"""
    slots = world.run_slots(main, [n for n in entry["running"] if n not in entry[AGAIN]])
    entry[CI_WAITING] = [n for n, got in slots.items() if got in (queue_slot.FREED, queue_slot.WANTED)]  # マージを待つ間は数えない（#6641）
    entry[SLOT_WANTED] = [n for n, got in slots.items() if got == queue_slot.WANTED]


def _wait_added(world: World, main: str, entry: dict[str, Any], states: Mapping[int, tuple[Any, ...]]) -> None:
    """流している間に着手の条件が足されて止まった `ndf run` の Issue を、条件待ち（`WAITS`）に置く（#6617）。まだ条件待ちに無ければ、
    本文を変えずにラベルを付け、この周で条件待ちの行を足す（判断がこの周に流し直さない）。付けられなければ今までどおり止まりにする。"""
    for n in entry["running"]:
        got, _step, reason = states[n]
        if got != flow.STOPPED or not claims.waits_added(reason) or n in waiting_issues(entry):
            continue
        with _keep_previous(f"{issue_name(entry, n)} の足された着手の条件を待てない（止まりにする）"):
            entry[WAITS] = [*entry[WAITS], *start_waits.refreshed_waits([world.wait_added(main, n)], [])]


def _mark_frozen(world: World, main: str, stopped: Sequence[int], states: dict[int, tuple[Any, ...]]) -> None:
    """止めた `stopped` のうち、工程の境目に来ずにプロセスごと終わった（記録が落ちたと読める `lost`）ものを、固まっていた（`FROZEN`）にする。
    理由は止まりの理由（固まったことと、最後に工程を記録した時刻）のまま残す（#6424）。"""
    if not stopped:
        return
    after = world.run_states(main, stopped)
    for n in stopped:
        if after[n][0] == report.LOST:
            states[n] = (FROZEN, *states[n][1:])


def look_repo(world: World, main: str, entry: Mapping[str, Any], happened: Sequence[str], at: datetime, resting: bool) -> dict[str, Any]:
    """1 つのリポジトリの認証を確かめ、起点を測る。`happened` は出来事と人の要望、`resting` は中断の間（判断しない）。"""
    expired = _check_auth(world, main, entry)
    checked = {} if expired is None else {"auth": expired}  # 確かめられなければ計画の値を変えない
    checked.update(_disk_reason(world, main, entry))  # 作業場所を作るときだけでなく、読み直しのたびに空きを確かめる（#6751）
    checked[FILTER_FAULT] = ticket_target.fault_reason(world, main, entry)
    if expired or checked[FILTER_FAULT]:
        return {"metrics": None, "reasons": [], **checked}
    try:
        measured = world.measure(main, entry["last"])
    except Exception as exc:  # noqa: BLE001 外部コマンド: git・GitHub のどの失敗でも、計画は止めずに次の間隔で測り直す
        return {"metrics": None, "reasons": [], "error": f"{type(exc).__name__}: {exc}", **checked}
    reasons = [] if resting else trigger.judge_reasons(measured, entry["last"], at, world.limits(main), happened)
    return {"metrics": measured._asdict(), "reasons": reasons, **checked}
