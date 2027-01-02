"""`ndf supervisor` が棚卸しを流す時期と結果（#6439）。

Skill `backlog-refinement` は差分の棚卸しをリリースごとに、見直しと大整理を起動の判定つきで流すと決めているが、起動する所が無かった。
そこで計画が次の時期に差分の棚卸しを待たせ（`STOCKTAKE_RUN` の `due`）、スロットが空いたら子プロセス（`stocktake_run`）で流す。

| リポジトリ | 流す時期 | 差分の起点 |
| --- | --- | --- |
| バージョンを持つ | 新しいバージョン（タグ）が出たのを測ってから、上限の設定 `queue.stocktake-releases` の秒の後。間に出たバージョンもまとめて 1 回（#8175） | まとめた最初のバージョンの前のバージョン（前のリリースのタグ） |
| バージョンを持たない（`rules.release.versioned` が偽か、リリースの形が無い） | 設定のキー `queue.stocktake_interval_seconds` の秒ごと | 前の基準を測ったときのデフォルトブランチの先頭 |

差分の棚卸しが失敗するか起動できなければ、次の時期の棚卸しは、その回の起点から見る（`_due_from`。#8223）。時期は早めない。

流している棚卸しは AI を呼ぶので、同時に流す数の上限に 1 本と数え（`shape.slots_used`）、スロットが空いたときだけ起動する。流している
`ndf run` は止めない。見直しと大整理の判定、1 つのリポジトリにつき 1 本の排他は子プロセスが持つ。

メインリポジトリの設定（`sub_patrols`）で決まるサブリポジトリでは、棚卸しを選んだもの（設定に書いていないものを含む）だけを、その設定に間隔があれば
間隔で、無ければ新しいバージョンごとに流す。周の読み取りで決まりを計画に写し（`RULE`）、ほかの計画と共有する記録に始めると書けたものだけを待たせる。
記録には、棚卸しが済ませた所（間隔ならデフォルトブランチの先頭、リリースならそのバージョン。`TO`）も残す（#7271）。

終わった棚卸しの結果（直した件数・閉じた件数・人の判断待ち・本人に付けた Issue の番号）は `STOCKTAKE_LAST` に残して `--status` に出し、事象にして `--wait` に出す。
人の判断待ち（承認の要る反映）は、人の承認へ直に出さずにレフェリーへ渡す（`referee.settle_stocktake`。#6505）。取り返しのつきにくい
やらない（Issue を閉じる）だけは、1 件ずつ `ndf ask` の質問にしてオーナーへ出す。承認の回答とレフェリーが反映すると決めた番号は、
次の棚卸しへ渡す（`World.stocktake`）。

対応する Issue の無い PR（`stocktake_pulls`。#7121）は、扱いと理由を同じ結果に出す。進めると決めた PR と作った Issue を計画へ入れ、
人に聞くと決めた PR は人に問う事象にする。
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from functools import partial
from typing import TYPE_CHECKING, Any, Optional

from ndf.core import tracker
from ndf.domains.backlog.model import DIFF
from ndf.domains.queue import elapsed, events, history, planned_pulls, referee, stocktake_pulls, verify_plan
from ndf.domains.queue.patrol_rules import finish_shared, patrol_rule
from ndf.domains.queue.stocktake_asks import AFTER, OTHER, WONT_DO
from ndf.domains.queue.stocktake_run import ASSIGNED, CARRIED, PULLS, SAME, SINCE, assigned_text, empty_result, interval, releases_interval
from ndf.domains.queue.shape import (
    DISCOVER_RANKS,
    DISCOVER_RANKS_AT,
    RETRYING,
    RUNNING,
    STOCKTAKE_HELD,
    STOCKTAKE_LAST,
    STOCKTAKE_RUN,
    STOCKTAKE_SINCE,
    issue_name,
    last_result,
    retry_text,
    stocktaking,
    tried,
)
from ndf.domains.queue.sub_patrols import INTERVAL, STOCKTAKE
from ndf.domains.run import lock, record, upgrade

if TYPE_CHECKING:
    from ndf.domains.queue.patrol_record import Record
    from ndf.domains.queue.world import World

# 起動の種類・事象の種類・項目の種類（`ndf supervisor` の --status と --wait の items の kind）
KIND = events.STOCKTAKE
# 待たせている棚卸しの状態（流しているものは `shape.RUNNING`）と、ほかが進める棚卸しのロックが外れるのを待つ状態（#6648）
DUE, BUSY = "due", "busy"
# 新しいバージョンの棚卸しを、ほかの計画と共有する記録に書いてから待たせるまでの状態
CLAIMING = "claiming"
# 計画のリポジトリの、メインリポジトリの設定で決まる棚卸しの決まりの項目。その設定で決めなければ None。
# 値は動かすか（`runs`）と間隔の秒（`interval`。新しいバージョンごとなら None）
RULE = "stocktake_rule"
# 待たせている棚卸しの、共有の記録に残す、済ませた所のキー（共有しない棚卸しには無い）
TO = "to"
# 待たせている棚卸しのうち、順位を付けるためだけのものに付けるフラグ
RANKS_ONLY = "ranks_only"
# 最後に終わった棚卸しの結果の、見終えていない変更の起点。無ければ None（#8223 の前の記録には項目が無い）
UNSEEN = "unseen"


def due_row(since: str, why: str) -> dict[str, Any]:
    """待たせる棚卸しの項目の値（差分の起点と理由）。"""
    return {"state": DUE, SINCE: since, "why": why}


def rank_row(entry: Mapping[str, Any], head: str, why: str) -> dict[str, Any]:
    """順位を付けるためだけに、今の先頭 `head` から待たせる棚卸しの項目の値。まだ見ていない変更が残っていれば、それも見る。"""
    row = _due_from(entry, head, why)
    return {**row, RANKS_ONLY: True} if row[SINCE] == head else row


def _unseen(run: Mapping[str, Any], got: Mapping[str, Any]) -> dict[str, Optional[str]]:
    """棚卸し `run` の結果 `got` に足す、差分を見終えずに止まったときの起点（`UNSEEN`）。差分の後の見直し・大整理だけが止まったものと、
    順位を付けるためだけのものは、見ていない変更を残さない。"""
    looked = got["error"] is None or any(row["depth"] == DIFF and row["error"] is None for row in got["depths"])
    return {UNSEEN: None if looked or RANKS_ONLY in run else run[SINCE]}


def _due_from(entry: Mapping[str, Any], since: str, why: str, seen: Optional[Record] = None) -> dict[str, Any]:
    """待たせる棚卸しの項目の値。まだ見ていない変更が `since` の前から残っていれば、そこを起点にする（#8223）。
    ほかの計画と共有する記録 `seen` が済ませた所を持てば、失敗では進まず、ほかの計画の成功も入るので、手元の失敗より先に採る。"""
    done = None if seen is None else seen.commit
    last = entry.get(STOCKTAKE_LAST)
    start = done or (None if last is None else last.get(UNSEEN)) or since
    return due_row(start, why if start == since else f"{why}。棚卸しが済んだ所に合わせ、差分の起点は {start} にする")


def note_releases(state: dict[str, Any], looked: Mapping[str, Any]) -> None:
    """測った値で新しいバージョンが出ていれば、前のバージョンを起点に、まとめている版上げへ足す（起点と時刻は最初のもの。#8175）。
    `events.note_looked` が前のバージョンを書き換える前に呼ぶ。棚卸しを待たせている・流している間の版上げも残す。"""
    for main, seen in looked["repos"].items():
        entry = state["repos"][main]
        version = events.new_version(entry, seen)
        rule = entry.get(RULE)
        by_release = rule is None or (rule["runs"] and rule["interval"] is None)
        if version is not None and by_release:
            held = entry.get(STOCKTAKE_HELD) or {SINCE: str(entry[events.VERSION]), "at": record.now()}
            entry[STOCKTAKE_HELD] = {**held, events.VERSION: version}


def _take_releases(entry: dict[str, Any]) -> None:
    """まとめている版上げが、最初の版上げから間隔を過ぎ、待たせている・流している棚卸しが無ければ、最初の起点の差分の棚卸しを待たせる。
    設定を読めない間と、棚卸しを選んでいない間は、まとめたまま残す。"""
    held, rule = entry.get(STOCKTAKE_HELD), entry[RULE]
    if held is None or not patrols(entry) or entry.get(STOCKTAKE_RUN) is not None or elapsed.looked_lately(held, releases_interval()):
        return
    if rule is None:
        entry[STOCKTAKE_RUN] = _due_from(entry, held[SINCE], _held_text(held))
    else:  # 起点は、共有の記録を読む `_claim_release` が決め直す
        entry[STOCKTAKE_RUN] = {**due_row(held[SINCE], _held_text(held)), "state": CLAIMING, TO: held[events.VERSION]}
    entry[STOCKTAKE_HELD] = None


def _held_text(held: Mapping[str, Any]) -> str:
    return f"バージョン {held[events.VERSION]} までが出た（差分の起点は、まとめた最初の版上げの前のバージョン {held[SINCE]}）"


def observe(world: World, state: dict[str, Any], main: str, entry: dict[str, Any]) -> None:
    """終わった棚卸しの結果を読み、リリースを持たないリポジトリでは間隔が過ぎたら次の棚卸しを待たせる。"""
    now = datetime.now(timezone.utc)
    _read_ended(world, state, main, entry, now)
    _resume_busy(world, main, entry)
    if entry["leaving"]:
        return
    entry[RULE] = _read_rule(world, state, main, entry)
    _take_releases(entry)
    if entry[RULE] is None:
        _schedule_by_interval(world, main, entry, now)
        return
    try:
        _claim_release(world, main, entry)
        _schedule_shared(world, main, entry, now)
    except Exception as exc:  # noqa: BLE001 外部コマンド: git・GitHub のどの失敗でも、計画は止めずに次の周で決め直す
        print(f"{main} の棚卸しを流すかを決められない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)


def _read_rule(world: World, state: Mapping[str, Any], main: str, entry: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """メインリポジトリの設定で決まる決まり（`RULE` の値）。読めない間は流さない。"""
    try:
        rule = patrol_rule(world, state, main, entry, STOCKTAKE)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 設定・git のどの失敗でも、計画は止めずに次の周で読み直す
        print(f"{main} の棚卸しの決まりを読めない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return {"runs": False, "interval": None}
    return None if rule is None else {"runs": rule.runs, "interval": rule.frequency.get(INTERVAL)}


def patrols(entry: Mapping[str, Any]) -> bool:
    """棚卸しを自動で流すリポジトリか（メインリポジトリの設定が、棚卸しを選んでいないサブリポジトリだけ偽）。"""
    rule = entry.get(RULE)  # 前のバージョンの計画は項目を持たない
    return rule is None or bool(rule["runs"])


def _claim_release(world: World, main: str, entry: dict[str, Any]) -> None:
    """新しいバージョンの棚卸しを、共有の記録に始めると書けたら待たせる。ほかの計画がそのバージョンを済ませていれば外し、流している間は次の周で見直す。"""
    run = entry.get(STOCKTAKE_RUN)
    if run is None or run["state"] != CLAIMING:
        return
    seen = world.patrol_record(main, STOCKTAKE) if patrols(entry) else None
    if not patrols(entry) or (seen is not None and seen.commit == run[TO]):
        entry[STOCKTAKE_RUN] = None
    elif world.begin_patrol(main, STOCKTAKE, seen):
        entry[STOCKTAKE_RUN] = {**run, **_due_from(entry, run[SINCE], run["why"], seen)}


def shared_since(since: Optional[Mapping[str, Any]], seen: Optional[Record]) -> Optional[Mapping[str, Any]]:
    """手元の基準 `since` と、ほかの計画と共有する前回の記録のうち、新しいほうの基準。記録がまだ済ませた所を持たなければ、起点は手元のまま。"""
    if seen is None or (since is not None and seen.before(since["at"])):
        return since
    commit = seen.commit or (None if since is None else since["commit"])
    return None if commit is None else {"at": seen.at, "commit": commit}


def _schedule_shared(world: World, main: str, entry: dict[str, Any], now: datetime) -> None:
    """メインリポジトリの設定の間隔が、ほかの計画の棚卸しも含めた前回から過ぎ、始めると書けたら、差分の棚卸しを待たせる。初めて見たリポジトリは今を基準にする。"""
    seconds = entry[RULE]["interval"]
    if not patrols(entry) or seconds is None or entry.get(STOCKTAKE_RUN) is not None or world.stocktaking(main):
        return
    since: Optional[Mapping[str, Any]] = entry.get(STOCKTAKE_SINCE)
    if since is not None and elapsed.looked_lately(since, seconds):
        return
    seen = world.patrol_record(main, STOCKTAKE)
    since = entry[STOCKTAKE_SINCE] = shared_since(since, seen)
    if since is not None and elapsed.looked_lately(since, seconds):
        return
    head = world.head(main)
    if since is not None:
        if not world.begin_patrol(main, STOCKTAKE, seen):
            return
        why = f"前の基準（{since['at']}）から、設定の間隔が過ぎた"
        entry[STOCKTAKE_RUN] = {**_due_from(entry, str(since["commit"]), why, seen), TO: head}
    entry[STOCKTAKE_SINCE] = {"at": now.isoformat(timespec="seconds"), "commit": head}


def _read_ended(world: World, state: dict[str, Any], main: str, entry: dict[str, Any], now: datetime) -> None:
    """流していた棚卸しが終わっていれば、結果を計画と事象に残し、人の判断待ちのうち、やらないを `ndf ask` の質問にし、
    ほかをレフェリーへ渡す。"""
    if not stocktaking(entry) or world.stocktaking(main):
        return
    got = world.stocktake_result(main)
    busy = got.get(lock.BUSY)
    # ほかが棚卸しを進めていて始めなかったものは、失敗に数えない（#6648）
    history.note_end(entry, KIND, None, None if busy is not None else got["error"], history.child_usage(got))
    if busy is not None:  # ほかが棚卸しを進めていた。止まりにせず、知らせず、外れるのを待つ（#6648）
        entry[STOCKTAKE_RUN] = {**entry[STOCKTAKE_RUN], "state": BUSY, "why": busy["reason"], SAME: busy[SAME]}
        return
    if TO in entry[STOCKTAKE_RUN]:
        finish_shared(world, main, STOCKTAKE, None if got["error"] is not None else entry[STOCKTAKE_RUN][TO])
    # 残りが確かめる予定のある check: の行だけの Issue は、待てば確かめ直すので、「漏れた」という調べのリクエストにしない（#7188）
    awaiting = verify_plan.awaiting_checks(entry)
    pending = [p for p in got["pending"] if p["action"] != OTHER or p["issue"] not in awaiting]
    got = {**got, "pending": pending}
    unseen = _unseen(entry[STOCKTAKE_RUN], got)
    entry[STOCKTAKE_RUN] = None
    entry[STOCKTAKE_LAST] = {
        "at": now.isoformat(timespec="seconds"),
        **got,
        **unseen,
        **tried(entry.get(STOCKTAKE_LAST), got["error"], upgrade.OWN_VERSION),
    }
    events.note_stocktake(state, main, got["error"] is None, _depth_names(got), result_text(got, partial(issue_name, entry)), counts(got))
    _take_pulls(state, main, entry, got)
    failed = []
    for row in got["pending"]:
        if row["action"] != WONT_DO:
            referee.hand_stocktake(entry, row)
            continue
        try:
            world.ask_stocktake(main, row)
        except Exception as exc:  # noqa: BLE001 外部コマンド: 1 件の質問を残せなくても、ほかの質問と計画は続ける
            failed.append(f"{issue_name(entry, row['issue'])}: {type(exc).__name__}: {exc}")
        events.add_event(state, events.ASKING, main, f"#{row['issue']}", pending_text(row))
    if failed:
        print(
            f"{main} の棚卸しの人の判断待ち {len(failed)} 件を ndf ask の質問にできない: {' / '.join(failed[:10])}",
            file=sys.stderr,
            flush=True,
        )


def _take_pulls(state: dict[str, Any], main: str, entry: dict[str, Any], got: Mapping[str, Any]) -> None:
    """棚卸しが扱いを決めた PR を計画へ写す（#7121）。人に聞く PR は、前の棚卸しで聞いてから変わっていなければ重ねて問わない。"""
    rows = got[PULLS] if PULLS in got else []
    planned_pulls.plan_settled(entry, rows)
    for row in rows:
        if row["action"] == stocktake_pulls.ASK and row["error"] is None and not row.get(CARRIED):
            events.add_event(state, events.ASKING, main, f"#{row['pr']}", stocktake_pulls.asking_text(row))
            events.mark_pull(state)


def _resume_busy(world: World, main: str, entry: dict[str, Any]) -> None:
    """ほかが進める棚卸しのロックが外れたら、そのロックが同じ差分を進めていれば起動せずに待ちを外し、違えば同じ差分の起点で待たせる（#6648）。"""
    run = entry.get(STOCKTAKE_RUN)
    if run is None or run["state"] != BUSY:
        return
    try:
        if world.stocktake_busy(main):
            return
    except Exception as exc:  # noqa: BLE001 外部コマンド: git のどの失敗でも、待ったまま次の周で読み直す
        print(f"{main} のほかが進める棚卸しのロックを読めない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return
    kept = {key: run[key] for key in (TO, RANKS_ONLY) if key in run}
    if run[SAME] and TO in run:
        finish_shared(world, main, STOCKTAKE, run[TO])
    waiting = {**due_row(str(run[SINCE]), f"ほかが進めていた棚卸しが終わった（差分の起点 {run[SINCE]}）"), **kept}
    entry[STOCKTAKE_RUN] = None if run[SAME] else waiting


def _schedule_by_interval(world: World, main: str, entry: dict[str, Any], now: datetime) -> None:
    """リリースを持たないリポジトリで、前の基準から間隔が過ぎたら、基準のコミットを起点に差分の棚卸しを待たせる。
    初めて見たリポジトリは、今を基準にするだけで流さない。バージョンを持つリポジトリは基準だけを進める（版上げの後に流す）。"""
    since: Optional[Mapping[str, Any]] = entry.get(STOCKTAKE_SINCE)
    if entry.get(STOCKTAKE_RUN) is not None or world.stocktaking(main):  # 動いている間は基準を測らない
        return
    if since is not None and (now - datetime.fromisoformat(since["at"])).total_seconds() < interval():
        return
    try:
        head = world.head(main)
        unversioned = since is not None and not world.versioned(main)
    except Exception as exc:  # noqa: BLE001 外部コマンド: git・GitHub のどの失敗でも、計画は止めずに次の周で測り直す
        print(f"{main} の棚卸しの間隔の基準を測れない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return
    if since is not None and unversioned:
        entry[STOCKTAKE_RUN] = _due_from(entry, str(since["commit"]), f"リリースを持たないので、前の基準（{since['at']}）から間隔が過ぎた")
    entry[STOCKTAKE_SINCE] = {"at": now.isoformat(timespec="seconds"), "commit": head}


def startable(main: str, entry: Mapping[str, Any], world: World) -> bool:
    """待たせている棚卸しを起動するか（空きの数は呼び手が見る）。このマシンで動いていれば 2 本目を起動しない。"""
    run = entry.get(STOCKTAKE_RUN)
    return run is not None and run["state"] == DUE and not world.stocktaking(main)


def settle_launch(state: dict[str, Any], main: str, failed: Optional[str]) -> None:
    """起動の結果を計画へ写す。起動できなければ待たせた棚卸しを捨て、理由を結果と事象に残す（次の時期に同じ起点からまた流す）。
    起動できたら、計画が起票して順位を付けさせる番号は棚卸しへ渡したので空にする（#6576）。"""
    entry = state["repos"][main]
    run = entry[STOCKTAKE_RUN]
    if failed is None:
        entry[STOCKTAKE_RUN] = {**run, "state": RUNNING}
        entry[DISCOVER_RANKS], entry[DISCOVER_RANKS_AT] = [], None
        return
    entry[STOCKTAKE_RUN] = None
    got = {**empty_result(run[SINCE]), "error": f"棚卸しを起動できない: {failed}"}
    at = record.now()
    entry[STOCKTAKE_LAST] = {**got, **_unseen(run, got), "at": at, **tried(entry.get(STOCKTAKE_LAST), got["error"], upgrade.OWN_VERSION)}
    events.note_stocktake(state, main, False, _depth_names(got), result_text(got, partial(issue_name, entry)), counts(got))


def counts(got: Mapping[str, Any]) -> dict[str, Any]:
    """項目に添える棚卸しの結果の値（`--wait` は、事象がこの値を持つかで棚卸しの項目と見分ける）。"""
    charged = {k: list(got[k]) for k in (ASSIGNED, PULLS) if k in got}
    return {"fixed": got["fixed"], "closed": got["closed"], "pending": [dict(p) for p in got["pending"]], **charged}


def _depth_names(got: Mapping[str, Any]) -> str:
    return "・".join(row["depth"] for row in got["depths"]) or KIND


def result_text(got: Mapping[str, Any], shown: Callable[[int], str] = tracker.issue_ref) -> str:
    """棚卸しの結果の 1 文。`shown` は Issue の番号の書き方。"""
    said = f"棚卸し（{_depth_names(got)}。差分の起点 {got[SINCE]}）: 直した {got['fixed']} 件・閉じた {got['closed']} 件・人の判断待ち {len(got['pending'])} 件{assigned_text(got, shown)}"
    return said if got["error"] is None else f"{said}。止まった: {got['error']}"


def pending_text(row: Mapping[str, Any]) -> str:
    """人に問う判断待ち 1 件の文。承認した後に何が起きるかを書く。"""
    return f"棚卸しが {row['action']} にするかを問う（承認すると{AFTER[row['action']]}）: {row['reason']}。ndf ask で回答する"


def status_items(main: str, entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """`--status` の棚卸しの項目: 待たせている・流している・ほかが進める棚卸しのロックが外れるのを待つ（locked。#6648）棚卸しと、最後に終わった棚卸しの結果。失敗した棚卸しは課題発見と同じく、
    続けて決めた回数失敗するまで次の時期に流し直す（`RETRYING`）として出し、前のバージョンで起きた失敗は出さない（#6633）。"""
    items = []
    if (run := entry.get(STOCKTAKE_RUN)) is not None:
        shown = {RUNNING: "running", BUSY: "locked", DUE: "queued", CLAIMING: "queued"}[run["state"]]
        items.append({"kind": KIND, "name": "diff", "repo": main, "result": shown, "reason": run["why"]})
    elif (held := entry.get(STOCKTAKE_HELD)) is not None and patrols(entry):
        why = f"{_held_text(held)}。続く版上げとまとめるため、{held['at']} から {releases_interval():g} 秒待つ"
        items.append({"kind": KIND, "name": "diff", "repo": main, "result": "queued", "reason": why})
    if (last := entry.get(STOCKTAKE_LAST)) is not None and (shown := last_result(last, upgrade.OWN_VERSION)) is not None:
        said = result_text(last, partial(issue_name, entry))
        reason = retry_text(last, "次の時期（新しいバージョンか間隔の後）に棚卸しを", said) if shown == RETRYING else said
        items.append({"kind": KIND, "name": _depth_names(last), "repo": main, "result": shown, "reason": reason, **counts(last)})
    return items
