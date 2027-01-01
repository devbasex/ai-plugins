"""`ndf supervisor` の計画の事象: 計画に起きた変化を番号の順に計画の `events` へ残す（#5980）。

`ndf supervisor --wait` が、渡された番号より後の事象を読んで前の待ちからの変化を組む。待ちをすぐに終えるかは
`is_urgent` が決め、急がない事象（終わった Issue・確かめ待ちなど）はためて、次に戻るときの報告に載せる（#8003）。番号は 1 から増え、直近の `KEPT` 件だけを残す。
計画の前と後を比べるだけの純粋な関数で、外の操作は持たない。耐久ワークフローの流し直しで変わらないよう、時刻は持たない。
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any, Optional

from ndf.core import sub_repository
from ndf.domains.hooks import out_of_scope
from ndf.domains.queue.open_pulls import planned
from ndf.domains.queue.shape import (
    APPROVALS,
    CONTINUES,
    CUT,
    ESCALATED,
    FACTS,
    KNOWN,
    MAIN_BEHIND,
    OUTAGE,
    REPEATED,
    VERIFYING,
    escalated_rows,
    in_flight,
    person_held,
    unapproved_issues,
    waiting_issues,
)
from ndf.domains.queue.wish_runs import POSITIONS, REFLECTED, REFUSED
from ndf.domains.run.spend import Spend

EVENTS, VERSION, IDLE = "events", "version", "idle"
KEPT = 500
# `name` が Issue でなく PR の番号である事象だけが持つ項目。人が読む文の番号の書き方を分ける（#7219）
PULL = "pull"
# 事象の種類。質問・止まり・同じ失敗・確かめ待ち・オーガナイザーへ上げたもの（`ESCALATED`。#6488）は `ndf supervisor --status` の項目の result と同じ語
ASKING, STUCK, DONE = "asking", "stuck", "done"
# 人の作業待ち（本文の `human:` の行）。人が回答すれば進む質問（asking）と分ける（#6423）
HUMAN_WORK = "human_work"
RELEASED, NDF_BUG, PAUSED, JUDGED = "released", "ndf_bug", "paused", "judged"
# 棚卸しが終わった（#6439）
STOCKTAKE = sub_repository.STOCKTAKE
# 課題発見が終わった（#6576）
DISCOVERED = "discovered"
# 計画が流す中で起票した Issue を、流してよい範囲へ入れられなかった（#6683。`filed`）
FILED_OUTSIDE = "filed_outside"
# 人の要望を判断が反映した・断った（#6486。`wish_runs`）。断ったら会話へ知らせるため待ちを終える
WISH_REFLECTED, WISH_REFUSED = "wish_reflected", "wish_refused"
# 要望の事象 → 要望の結果（`--wait` の項目の result）
WISHES = {WISH_REFLECTED: REFLECTED, WISH_REFUSED: REFUSED}
# 運用の Issue をオーガナイザーへ渡した・その検証リクエストに人が回答した（`operations`。#7175）
HANDED, OPERATION_ANSWERED = "handed", "operation_answered"
# 人の回答が届いた（`replies`。#7633）
HUMAN_ANSWERED = "human_answered"
# テーマの残りを待たせている止まりがある・人が止めた実行の、止めた理由が無くなった（`theme_stalls`。#7242）
THEME_HELD, RERUN_WANTED = "theme_held", "rerun_wanted"
# メインディレクトリの早送りを見送ったままベースブランチが進み、古い設定で動いている（#7394）
MAIN_DIR_BEHIND = "main_dir_behind"
# その事象の `name` と、`--status`・`--wait` の項目の `kind`
MAIN_DIR = "main_dir"
# ワーカーかレフェリーが範囲外の Issue を見つけた。急がないので待ちを終えず、次に戻るときの報告と `--status` に載せる（#7568）
OUT_OF_SCOPE = out_of_scope.KEY
# Vision への提案から作ったものの効き目が決まった。急がないので待ちを終えず、次に戻るときの報告に載せる（#7962）
EFFECT_MEASURED = "effect_measured"
# 切れていた接続が戻った。止まった Issue と続けた Issue をまとめて 1 回だけ知らせる（`connections`。#7642）
CONNECTION_BACK = "connection_back"
# `CONNECTION_BACK` の事象が持つ、続けられなかった Issue の数（#8003）
NOT_RESUMED = "not_resumed"
# レフェリーの判断が見つけた事象の `name`（ワーカーの分は、流していた Issue の番号）
JUDGE_NAME = "judge"
# 待ちをすぐに終える事象の種類。中身で決まる種類は `is_urgent` が分ける
WAKE = frozenset(
    {
        *(ASKING, HUMAN_WORK, STUCK, REPEATED, NDF_BUG, RELEASED, IDLE, PAUSED, STOCKTAKE, DISCOVERED, FILED_OUTSIDE, WISH_REFUSED),
        *(ESCALATED, HANDED, OPERATION_ANSWERED, HUMAN_ANSWERED, THEME_HELD, RERUN_WANTED, MAIN_DIR_BEHIND, CONNECTION_BACK),
    }
)
# 人の回答を知らせる事象。窓口が替わっても、渡していないものから渡す（#7633）
REPLIED = frozenset({HUMAN_ANSWERED, OPERATION_ANSWERED})
# 人への知らせの種類（`notices`）→ 事象の種類
_OF_NOTICE = {"question": ASKING, "approval": ASKING, HUMAN_WORK: HUMAN_WORK, "failure": REPEATED, "release_failed": STUCK, "done": PAUSED}


def events_of(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    """計画に残る事象（番号の順）。前の形の計画には `events` が無いので空。"""
    return list(state[EVENTS]) if EVENTS in state else []


def is_urgent(event: Mapping[str, Any]) -> bool:
    """待ちをすぐに終える事象か。反映した要望は理由があるとき、棚卸しは人の判断待ちがあるとき、接続の回復は続けられなかった Issue が
    あるときだけ急ぐ（#8003）。値を持たない前のバージョンの事象は急ぐとみなす。"""
    if event["kind"] == WISH_REFLECTED:
        return event["reason"] is not None
    needs = {STOCKTAKE: "pending", CONNECTION_BACK: NOT_RESUMED}.get(event["kind"])
    if needs is not None and needs in event:
        return bool(event[needs])
    return event["kind"] in WAKE


def last_number(state: Mapping[str, Any]) -> int:
    """最後の事象の番号。まだ無ければ 0。"""
    events = events_of(state)
    return int(events[-1]["seq"]) if events else 0


def add_event(
    state: dict[str, Any], kind: str, repo: Optional[str], name: str, reason: Optional[str] = None, used: Optional[Mapping[str, Any]] = None
) -> None:
    """事象を 1 件足す。`name` は Issue の番号（`#<番号>`）・バージョンなど。`used` は判断の使用量（`Spend.fields` の項目）。
    計画で流す PR の事象には、`name` が PR の番号であることを残す（`mark_pull`）。"""
    spent = Spend().fields() if used is None else {k: used[k] for k in Spend().fields()}
    event = {"seq": last_number(state) + 1, "kind": kind, "repo": repo, "name": name, "reason": reason, **spent}
    state[EVENTS] = [*events_of(state), event][-KEPT:]
    entry = state["repos"][repo] if repo in state["repos"] else {}
    if name in {f"#{n}" for n in planned(entry)}:
        mark_pull(state)


def mark_pull(state: dict[str, Any]) -> None:
    """最後に足した事象の `name` が PR の番号であることを残す。PR は済むと計画から外れるので、読むときに計画からは見分けられない（#7219）。"""
    state[EVENTS][-1][PULL] = True


def note_stocktake(state: dict[str, Any], main: str, done: bool, name: str, reason: str, found: Mapping[str, Any]) -> None:
    """棚卸しの結果を足す。終わったら `STOCKTAKE`、止まったら `STUCK`。`found` は `--wait` の項目に写す結果の値（直した件数など。#6439）。"""
    add_event(state, STOCKTAKE if done else STUCK, main, name, reason)
    state[EVENTS][-1].update(found)


def _silent_issues(state: Mapping[str, Any], entry: Mapping[str, Any]) -> dict[str, set[int]]:
    """流し終えた種類ごとの、変化としない Issue。"""
    known = {s["issue"] for s in entry[STUCK] if s.get(KNOWN)}
    return {
        STUCK: known.union(entry[CUT] if state.get(OUTAGE) is not None else ()),
        VERIFYING: set(),
        CONTINUES: set(),
        # 終わっていない: 足された着手の条件を待つ（#6617）・人が保留して止まった（#6986）。流し終えたなら、先に保留を外してある
        DONE: waiting_issues(entry) | person_held(entry),
    }


def note_ended(state: dict[str, Any], main: str, before: Sequence[int], pulls: Collection[int] = ()) -> None:
    """流していた Issue（`before`）のうち流し終えたものを、終わった・確かめ待ち・続きがある（#6608）・止まったに分けて足す。
    `pulls` は、流していたもののうち計画で流す PR（済むと計画から外れるので、外れる前に読んだもの）。

    承認待ちは人への知らせ（`note_notice`）が、Issue の承認が無いための止まりは `ndf ask` の質問が人へ伝えるので足さず（#7680）、取り合いに負けてキューへ戻った Issue と、前に足した止まりと同じ止まり（#6157）と、
    流している間に足された着手の条件を待つ Issue（#6617）は変化としない。接続の切れで待ったか止まった Issue の止まりは、
    接続が戻ったときの 1 件（`CONNECTION_BACK`）にまとめる（#7642）。"""
    entry = state["repos"][main]
    entry.setdefault(CONTINUES, [])  # 前の形の計画の途中の周には項目が無い
    reasons = {kind: {row["issue"]: row["reason"] for row in entry[kind]} for kind in (STUCK, VERIFYING, CONTINUES)}
    elsewhere = {*entry["running"], *entry["queue"], *(a["issue"] for a in entry[APPROVALS]), *unapproved_issues(entry)}
    silent = _silent_issues(state, entry)
    titles = {f["issue"]: f["title"] for f in entry[FACTS]} if FACTS in entry else {}
    for number in before:
        kind = next((k for k, found in reasons.items() if number in found), DONE)
        if number in elsewhere or number in silent[kind]:
            continue
        add_event(state, kind, main, f"#{number}", reasons[kind][number] if kind in reasons else None)
        if number in titles:
            state[EVENTS][-1]["title"] = titles[number]
        if number in pulls:
            mark_pull(state)


def note_notice(state: dict[str, Any], main: str, kind: str, name: str, text: str) -> None:
    """人への知らせ（質問・承認待ち・人の作業待ち・同じ失敗・中断の完了）を足す。"""
    add_event(state, _OF_NOTICE[kind], main, name, text)


def note_effects(state: dict[str, Any], main: str, effects: Sequence[Mapping[str, Any]]) -> None:
    """この周に決まった、Vision への提案の効き目（行のある Issue `issue` と 1 行の知らせ `effect`）を足す。"""
    for found in effects:
        add_event(state, EFFECT_MEASURED, main, f"#{found['issue']}", found["effect"])


def note_judged(state: dict[str, Any], main: str, judged: Mapping[str, Any]) -> None:
    """判断 1 回の使用量と、起票した NDF の不具合（起票できた止まりは計画の `blocked` に入る）を足す。"""
    add_event(state, JUDGED, main, "judge", judged.get("error"), judged)
    for bug in judged["answer"]["ndf_bugs"] if "answer" in judged else []:
        if bug["issue"] in state["repos"][main]["blocked"]:
            add_event(state, NDF_BUG, main, f"#{bug['issue']}", bug["title"])


def note_wishes(state: dict[str, Any], main: str, rows: Sequence[Mapping[str, Any]]) -> None:
    """判断に届いた要望ごとの結果（`wish_runs.outcomes` の行）を足す。name は要望の文、reason は断った理由か、反映した要望の中で
    失敗した操作（無ければ None。#6730）。反映した後の待機中の位置も残す（#7696）。"""
    for row in rows:
        kind = WISH_REFUSED if row["result"] == REFUSED else WISH_REFLECTED
        add_event(state, kind, main, row["text"], "。".join(row["reasons"]) if row["reasons"] else None)
        state[EVENTS][-1][POSITIONS] = row[POSITIONS]


def note_escalated(state: dict[str, Any], main: str, before: Sequence[Mapping[str, Any]]) -> None:
    """レフェリーがこの判断で新しくオーガナイザーへ上げたもの（`before` に無いもの）を足す。人へは知らせない（#6488）。"""
    known = [(e["issue"], e["kind"], e["what"]) for e in before]
    for e in escalated_rows(state["repos"][main]):
        if (e["issue"], e["kind"], e["what"]) not in known:
            add_event(state, ESCALATED, main, f"#{e['issue']}", f"{e['what']}: {e['reason']}")


def note_out_of_scope(state: dict[str, Any], main: str, name: str, rows: Sequence[Mapping[str, Any]], pull: bool = False) -> None:
    """`name`（流していた Issue の番号か `JUDGE_NAME`）の AI が見つけた範囲外の Issue を足す。流し直しで同じ記録を読んでも重ねない。
    起票はしない。`pull` は `name` が計画で流す PR の番号か（#7568）。"""
    told = {(e["name"], e["reason"]) for e in out_of_scope_events(state) if e["repo"] == main}
    for reason in dict.fromkeys(out_of_scope.shown_line(row) for row in rows):
        if (name, reason) in told:
            continue
        add_event(state, OUT_OF_SCOPE, main, name, reason)
        if pull:
            mark_pull(state)


def out_of_scope_events(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    """計画に残る、見つけた範囲外の Issue の事象（番号の順）。"""
    return [e for e in events_of(state) if e["kind"] == OUT_OF_SCOPE]


def behind_text(behind: Mapping[str, Any]) -> str:
    """メインディレクトリの遅れ（`MAIN_BEHIND` の値）を人が読む文。"""
    files = f"。塞いでいるファイル: {'、'.join(behind['files'])}" if behind["files"] else ""
    return f"メインディレクトリが {behind['behind']} コミット遅れ、古い設定で動いている: {behind['reason']}{files}"


def note_main_behind(state: dict[str, Any], main: str, behind: Optional[Mapping[str, Any]]) -> None:
    """メインディレクトリの遅れを計画に写し、遅れ始めたときだけ事象を足す。遅れが続く間は、理由や数が変わっても足さない（#7394）。"""
    entry = state["repos"][main]
    if behind is not None and entry.get(MAIN_BEHIND) is None:
        add_event(state, MAIN_DIR_BEHIND, main, MAIN_DIR, behind_text(behind))
    entry[MAIN_BEHIND] = behind


def note_start(state: dict[str, Any], main: str, name: str, failed: Optional[str], resumed: bool = False) -> None:
    """起動の結果を写す。起動できれば流すものが無い状態を終え、できなければ止まりとして足す。

    待つステップで止めていた `ndf verify` の続き（`resumed`）は、待ち終わったかを見るだけで終わることがあるので、起動では終えない。
    先へ進んだと分かったときに `end_idle` で終える（#7042）。"""
    if failed is not None:
        add_event(state, STUCK, main, name, failed)
    elif not resumed:
        end_idle(state)


def end_idle(state: dict[str, Any]) -> None:
    """流すものが無い状態を終える。次に流すものが無くなれば、また足す。"""
    state[IDLE] = None


def idle_reason(state: Mapping[str, Any], releasing: bool) -> Optional[str]:
    """休みに入る計画が何も流していなければ、その理由。流しているもの（バージョンを出すものを含む）があれば None。"""
    if releasing or in_flight(state) > 0:
        return None
    queued = sum(len(e["queue"]) for e in state["repos"].values())
    return f"何も流していない。キューの {queued} 件を流せない" if queued else "何も流していない。キューも空"


def _measured_version(seen: Mapping[str, Any]) -> Optional[str]:
    """測ったバージョン。測れない・前の形の記録なら None。"""
    return None if seen["metrics"] is None else seen["metrics"].get("version")


def new_version(entry: Mapping[str, Any], seen: Mapping[str, Any]) -> Optional[str]:
    """前に測ってから新しく出たバージョン。出ていないか、初めて測ったなら None。"""
    version, known = _measured_version(seen), entry.get(VERSION)
    return None if version is None or known is None or known == version else version


def note_looked(state: dict[str, Any], looked: Mapping[str, Any]) -> None:
    """測った値から、新しく出たバージョンと、流すものが無い状態に入ったことを足す。流せない間は、理由（キューの件数を含む）が
    変わらなければ 1 回だけ足す。"""
    for main, seen in looked["repos"].items():
        entry, version = state["repos"][main], _measured_version(seen)
        if new_version(entry, seen) is not None:
            add_event(state, RELEASED, main, str(version))
        if version is not None:
            entry[VERSION] = version
    reason = looked.get(IDLE)
    if reason is not None and reason != state.get(IDLE):
        add_event(state, IDLE, None, "queue", reason)
        state[IDLE] = reason
