"""`ndf supervisor` が Vision への提案の回（`ndf discover --plan --aspect vision`）を起動し、1 つの質問で人に選んでもらい、「作る」だけを起票する
（#7961。設計は issues/7895/design.md の「処理の流れ」）。

トグル `features.vision_proposals` が Off のリポジトリでは何もせず、`--status` にも出さない。On なら周ごとに次の順で見て、どれにも当たらなければ起動する。
ここまで AI を呼ばない。起動は、課題発見と同じ 1 本のスロットを使い、課題発見とは同時に流さない。

| 起動しない理由 | 見る所 |
| --- | --- |
| MVV か Vision の章が無い | `.ndf/mvv.md` |
| 自動の提案を止めている | 設定 `queue.proposal_interval_seconds` が 0 |
| サブリポジトリで、メインが選んでいない | メインの設定 `queue.sub_patrols` の `proposals` |
| 前の提案への回答が済んでいない | 提案の台帳（ほかのマシンと共有する）と、まだ反映していない回答 |
| 前の回から間隔が過ぎていない | 巡回の記録の種類 `proposals`（ほかのマシンと共有する） |

回答は、提案の台帳へ選んだものを書く → 「作る」を起票する → 提案の台帳へ番号を書く → 質問に受け取りの記録を書く、の順に反映する。どこで落ちても次の周で
続きから反映し、Issue は目印で探して使うので 2 つ目を作らない。

計画のリポジトリの項目 `KEY` は、起動しない理由か次の時期（`why`）・起動してよいか（`due`）・読んだ巡回の記録のコミット（`seen`）・回答を反映できない
理由（`fault`）・回答を待つ質問（`asks`）・最後の回（`last`）を持つ。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, NamedTuple, Optional

from ndf.contracts import limits
from ndf.domains.ask import files, proposal_ask
from ndf.domains.queue import discover_run, history, periodic_file, proposal_asks, proposal_run
from ndf.domains.queue.patrol_rules import begin_shared, finish_shared, patrol_rule
from ndf.domains.queue.proposal_asks import ABOUT
from ndf.domains.queue.proposal_ledger import Ledger, Proposal, State
from ndf.domains.queue.shape import ASPECT, DISCOVER_RUN, RUNNING, discovering, issue_name, proposing
from ndf.domains.queue.sub_patrols import INTERVAL, PROPOSALS
from ndf.domains.run import lock, ref_notes

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 起動の種類と、計画のリポジトリの項目（巡回の種類の名前と同じ）
KIND = KEY = PROPOSALS
# 起動の直前に、ほかの計画が先に始めていたときの、起動しなかった理由（失敗ではない）
TAKEN = "ほかの計画が先に Vision への提案を始めた"
# 選んだもの → 提案の状態
_STATES = {proposal_ask.MAKE: State.CHOSEN, proposal_ask.LATER: State.LATER, proposal_ask.REJECT: State.DECLINED}


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _date_of(at: str) -> str:
    return datetime.fromisoformat(at).date().isoformat()


# --- 提案の質問 ---


def _asked_rows(ledger: Ledger, turn: Mapping[str, Any], at: str) -> list[Proposal]:
    """提案の回の結果 `turn` に残った提案を「回答待ち」で足した提案の台帳の行。後での提案を出し直すときは、前の記録に続ける。
    直すか消す提案を出した、効き目の無かった提案には、そのことを足す（次の回でまた求めない。#7962）。"""
    event = {"state": State.ASKED, "at": at, "reason": None, "machine": lock.machine()}
    origins = {got["origin"] for got in turn[proposal_run.KEY]} - {None}
    followed = {"state": State.FOLLOWED, "at": at, "reason": None}
    failed = {p.id for p in ledger.in_state(State.INEFFECTIVE) if p.issue in origins}
    rows = {p.id: p.with_event(followed) if p.id in failed else p for p in ledger.proposals}
    for got in turn[proposal_run.KEY]:
        before = rows[got["id"]].events if got["id"] in rows else []
        rows[got["id"]] = Proposal(
            id=got["id"],
            key=got["key"],
            title=got["title"],
            kind=got["kind"],
            vision={k: got["vision"][k] for k in ("digest", "head")},
            measure={**got["measure"], **got["expected_change"]},
            events=[*before, event],
            origin=got["origin"],
        )
    return list(rows.values())


def ask_people(world: World, main: str, turn: Mapping[str, Any]) -> None:
    """残った提案を提案の台帳に「回答待ち」で載せてから、1 つの質問にして出す。ほかの計画が先に提案の台帳を書いていれば `NoteError` で、質問を出さない。"""
    at, ledger = datetime.now(timezone.utc).isoformat(), world.proposal_ledger(main)
    about = [
        {"id": got["id"], files.ASKED_AT: at, "title": got["title"], "body": proposal_asks.proposal_issue(turn, got)}
        for got in turn[proposal_run.KEY]
    ]
    question = {**proposal_asks.proposal_question(turn, world.is_public(main)), ABOUT: about}
    if ledger.in_state(State.ASKED):
        raise ref_notes.NoteError("ほかの計画が先に提案を出した")
    _write_ledger(world, main, ledger, _asked_rows(ledger, turn, at))
    world.put_proposal_question(main, question)


# --- 回答を反映する ---


class _Pick(NamedTuple):
    """提案 1 件に選ばれたもの。"""

    state: State
    reason: Optional[str]


def _write_ledger(world: World, main: str, seen: Ledger, rows: Sequence[Proposal]) -> Ledger:
    written = world.write_proposals(main, seen, rows)
    if written is None:
        raise ref_notes.NoteError("ほかの計画が先に提案の台帳を書いた")
    return written


def _picks(question: Mapping[str, Any]) -> list[_Pick]:
    """終わった質問の、提案ごとに選ばれたもの（提案の並びの順）。取り下げた質問の提案は、どれも「後で」にする。"""
    if question["state"] == files.RETRACTED:
        return [_Pick(State.LATER, f"質問を取り下げた: {question[files.RETRACTED]['reason']}")] * len(question[ABOUT])
    chosen = {c["number"]: c for c in question["answer"][proposal_ask.CHOICES]}
    return [_Pick(_STATES[chosen[n]["choice"]], chosen[n]["reason"]) for n in range(1, len(question[ABOUT]) + 1)]


def _since_asked(ledger: Ledger, row: Mapping[str, str]) -> Optional[list[dict[str, Any]]]:
    """質問の提案 `row` を提案の台帳に載せた後の状態の記録。まだ何も決まっていなければ空、載せた記録が無ければ None。"""
    events = next((p.events for p in ledger.proposals if p.id == row["id"]), [])
    at = next((i for i, e in enumerate(events) if e["state"] == State.ASKED and e["at"] == row[files.ASKED_AT]), None)
    return None if at is None else events[at + 1 :]


def _apply_answer(world: World, main: str, question: Mapping[str, Any]) -> tuple[list[int], list[str]]:
    """終わった質問 1 つを提案の台帳と起票へ反映し、「作る」で起票した番号と、受けなかった提案の題を返す。途中で落ちた続きからでも同じ結果になる。"""
    ledger = world.proposal_ledger(main)
    pairs = list(zip(question[ABOUT], _picks(question), strict=True))
    fresh = {row["id"]: pick for row, pick in pairs if _since_asked(ledger, row) == []}
    if fresh:
        events = {ident: {"state": pick.state, "at": _utc_stamp(), "reason": pick.reason} for ident, pick in fresh.items()}
        ledger = _write_ledger(world, main, ledger, [p.with_event(events[p.id]) if p.id in events else p for p in ledger.proposals])
    filed, refused = [], []
    for row, pick in pairs:
        after = _since_asked(ledger, row)
        if not after or after[0]["state"] != pick.state:  # 人が別のマシンで「後で」へ移した後に届いた回答
            refused.append(row["title"])
        elif pick.state == State.CHOSEN:
            number = world.file_proposal(main, row, question[files.ASKED_AT])
            if after[-1]["state"] == State.CHOSEN:
                done = {"state": State.FILED, "at": _utc_stamp(), "reason": None}
                rows = [p.with_event(done, number) if p.id == row["id"] else p for p in ledger.proposals]
                ledger = _write_ledger(world, main, ledger, rows)
            filed.append(number)
    world.take_proposal_answer(main, question["id"])
    return filed, refused


def _settle_answers(world: World, main: str, entry: dict[str, Any], kept: dict[str, Any]) -> list[str]:
    """終わった質問を反映し、起票した Issue を計画へ入れて、判断へ渡す出来事を返す。反映できなければ理由を `fault` に残し、次の周でやり直す。"""
    happened: list[str] = []
    kept["fault"], kept["asks"] = None, []
    for question in world.proposal_questions(main):
        if question["state"] == files.WAITING:
            guide = proposal_ask.where_to_answer(question)
            kept["asks"].append({"id": question["id"], "text": f"{files.asked_text(question)}。{guide}"})
            continue
        try:
            filed, refused = _apply_answer(world, main, question)
        except Exception as exc:  # noqa: BLE001 外部コマンド: git・Issue の管理先のどの失敗でも、計画は止めずに次の周で反映し直す
            kept["fault"] = f"提案への回答（質問 {files.short_id(question['id'])}）を反映できない: {type(exc).__name__}: {exc}"
            print(f"{main} の{kept['fault']}", file=sys.stderr, flush=True)
            continue
        if filed:
            periodic_file.plan_filed(entry, filed, patrol=PROPOSALS)
            happened.append(f"人が「作る」と選んだ Vision への提案を {'・'.join(issue_name(entry, n) for n in filed)} に起票した")
        if refused:
            happened.append(f"Vision への提案 {'・'.join(refused)} への回答は、別のマシンで「後で」に移した後に届いたので受けなかった")
    return happened


# --- 起動する時期 ---


def _next_round(kept: Mapping[str, Any], started: Optional[str], ledger: Ledger, interval: float) -> Optional[datetime]:
    """次の回を始めてよい時刻。まだ 1 回も流していなければ None。結果の出なかった回の後は、課題発見の最短の間隔でやり直す。"""
    last = kept["last"]
    asked = [e["at"] for p in ledger.proposals for e in p.events if e["state"] == State.ASKED]
    times = [datetime.fromisoformat(at) for at in (started, *asked) if at]
    if last is not None and last["error"] and all(at <= datetime.fromisoformat(last["at"]) for at in times):
        return datetime.fromisoformat(last["at"]) + timedelta(seconds=limits.seconds(discover_run.TIMING))
    return max(times) + timedelta(seconds=interval) if times else None


def _waiting_text(ledger: Ledger, asks: Sequence[Mapping[str, str]]) -> str:
    waiting = ledger.in_state(State.ASKED)
    event = waiting[0].events[-1]
    named = f"質問 {files.short_id(asks[0]['id'])}。" if asks else ""
    return f"提案 {len(waiting)} 件が回答を待っている（{named}マシン {event['machine']}・{_date_of(event['at'])} から）。次の提案は回答の後"


def _hindrance(world: World, state: Mapping[str, Any], main: str, entry: Mapping[str, Any], kept: dict[str, Any]) -> Optional[str]:
    """起動しない理由。時期が来ていれば None で、`kept["seen"]` に読んだ巡回の記録のコミットを残す。"""
    if (lack := world.proposal_lack(main)) is not None:
        return f"自動の提案は動かない: {lack}"
    interval = world.proposal_interval(main)
    if interval <= 0:
        return f"自動の提案は止めている: `{proposal_run.INTERVAL}` が 0"
    rule = patrol_rule(world, state, main, entry, PROPOSALS)
    if world.is_sub_repository(main) if rule is None else not rule.runs:
        return "自動の提案は動かない: メインリポジトリの設定（`queue.sub_patrols` の `proposals`）で選んでいない"
    if kept["fault"] is not None:
        return str(kept["fault"])
    ledger = world.proposal_ledger(main)
    if ledger.in_state(State.ASKED):
        return _waiting_text(ledger, kept["asks"])
    record = world.patrol_record(main, PROPOSALS)
    kept["seen"] = "" if record is None else record.sha
    at = _next_round(kept, None if record is None else record.at, ledger, interval if rule is None else rule.frequency[INTERVAL])
    return None if at is None or at <= datetime.now(timezone.utc) else f"次の提案は {at.date().isoformat()} から"


def _last_text(last: Mapping[str, Any]) -> Optional[str]:
    """最後の回の 1 文。提案を出した回は、回答待ちの文に任せて None。"""
    head = f"前の回（{_date_of(last['at'])}）は"
    if last["error"]:
        return f"{head}結果を出さずに終わった: {last['error']}"
    if last["stops"]:
        return f"{head}途中でやめた: {' / '.join(last['stops'])}"
    if last["asked"]:
        return None
    counts = "・".join(f"{word} {n}" for word, n in last["dropped"].items())
    return f"{head}出す提案が無かった" + (f": {counts}" if counts else "")


# --- 計画の周が呼ぶ口 ---


def observe_proposals(world: World, state: dict[str, Any], main: str, entry: dict[str, Any]) -> list[str]:
    """終わった回の提案を質問にし、届いた回答を反映し、次の回を始めてよいかを決める。判断へ渡す出来事を返す。"""
    ended = _take_ended(world, main, entry)
    try:
        if entry["leaving"] or not world.proposals_on(main):
            entry[KEY] = None
            return []
        empty = {"why": None, "due": False, "seen": "", "fault": None, "asks": [], "last": None}
        before = entry.get(KEY)  # 前の形の計画と、初めて見るリポジトリには無い
        kept = entry[KEY] = {**empty, **({} if before is None else before), "due": False}
        if ended is not None:
            kept["last"] = _ask_ended(world, main, ended)
        happened = _settle_answers(world, main, entry, kept)
        if not proposing(entry):
            kept["why"] = _hindrance(world, state, main, entry, kept)
            kept["due"] = kept["why"] is None
        return happened
    except Exception as exc:  # noqa: BLE001 外部コマンド: 設定・git・質問のどの失敗でも、計画は止めずに次の周で読み直す
        why = f"自動の提案を始めてよいか決められない: {type(exc).__name__}: {exc}"
        print(f"{main} の{why}", file=sys.stderr, flush=True)
        if entry.get(KEY) is not None:
            entry[KEY]["why"] = why
        return []


def _take_ended(world: World, main: str, entry: dict[str, Any]) -> Optional[dict[str, Any]]:
    """終わった提案の回の結果。流していないか、まだ終わっていなければ None。"""
    if not proposing(entry) or world.discovering(main):
        return None
    got = world.propose_result(main)
    finish_shared(world, main, PROPOSALS)
    history.note_end(entry, discover_run.TOOL, None, got["error"], history.child_usage(got))
    entry[DISCOVER_RUN] = None
    return got


def _ask_ended(world: World, main: str, got: Mapping[str, Any]) -> dict[str, Any]:
    """終わった回に残った提案を人に聞き、`--status` に出す最後の回の記録を返す。"""
    error = got["error"] or got["stopped"]
    asked = bool(not error and got[proposal_run.KEY])
    if asked:
        try:
            ask_people(world, main, got)
        except Exception as exc:  # noqa: BLE001 外部コマンド: 提案の台帳か質問を書けない回は、結果の出なかった回として次の時期にやり直す
            print(f"{main} の提案を人に聞けない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            error, asked = f"提案を人に聞けない: {type(exc).__name__}: {exc}", False
    stops, dropped = ([], {}) if got["error"] else (got["errors"], got["dropped_counts"])
    return {"at": _utc_stamp(), "error": error, "asked": asked, "stops": stops, "dropped": dropped}


def proposals_startable(main: str, entry: Mapping[str, Any], world: World) -> bool:
    """提案の回を起動するか（空きの数は呼び手が見る）。課題発見と同時には流さない。"""
    kept = entry.get(KEY)
    return bool(kept and kept["due"]) and not entry["leaving"] and not discovering(entry) and not world.discovering(main)


def record_commit(entry: Mapping[str, Any]) -> str:
    """起動に添える、時期を決めるのに読んだ巡回の記録のコミット（まだ無ければ空）。"""
    return str(entry[KEY]["seen"])


def launch_proposals(world: World, main: str, commit: str) -> Optional[str]:
    """提案の回を起動する。巡回の記録が `commit` のままで、始めると書けたときだけ起動し、ほかの計画が先なら `TAKEN` を返す。"""
    if not world.discovering(main) and not begin_shared(world, main, PROPOSALS, commit):
        return TAKEN
    world.propose(main)
    return None


def settle_proposals_launch(state: dict[str, Any], main: str, failed: Optional[str]) -> None:
    """起動の結果を計画へ写す。起動できなければ、結果の出なかった回として次の時期にやり直す。"""
    entry = state["repos"][main]
    if failed is None:
        entry[DISCOVER_RUN] = {"state": RUNNING, "at": _utc_stamp(), ASPECT: proposal_run.VISION}
    elif failed != TAKEN:
        entry[KEY]["last"] = {"at": _utc_stamp(), "error": f"起動できない: {failed}", "asked": False, "stops": [], "dropped": {}}


# --- `--status` と知らせ ---


def status_text(entry: Mapping[str, Any]) -> Optional[str]:
    """`--status` に出す 1 文。トグルが Off なら None。"""
    kept = entry.get(KEY)
    if kept is None:
        return None
    running = f"提案を作っている（{entry[DISCOVER_RUN]['at']} から）" if proposing(entry) else None
    last = None if kept["last"] is None else _last_text(kept["last"])
    return "。".join(filter(None, [last, running or kept["why"] or "次の提案は、スロットが空いたら作る"]))


def proposal_notices(main: str, entry: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    """人へ知らせる、回答を待つ提案の質問（キー・名前・本文）。"""
    kept = entry.get(KEY)
    return [] if kept is None else [(f"{main}|proposal|{one['id']}", one["id"], one["text"]) for one in kept["asks"]]
