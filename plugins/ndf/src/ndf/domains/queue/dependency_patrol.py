"""依存の巡回（#7705・#7778）: 計画の周から、更新の担当の判定・更新の検索・上げるかの判断・起票を進める。

周の中で行うのは次のものだけで、AI は呼ばない。検索・判断・起票は長くかかるので、子プロセス（`dependency_run`）が続けて行う。
設定 `queue.dependencies` が偽のリポジトリと、メインリポジトリの設定（`sub_patrols`）で依存の巡回を選んでいないサブリポジトリでは何もしない（#7779）。

- `limits/queue.dependency-owner` の間隔ごとに 1 回、依存の種類ごとの担当と理由を決め（`dependency_owner`）、ほかの計画と共有する記録
  （`dependency_record`）と計画の項目 `KEY` に残す（`observe_dependencies`）。CI が失敗で終わった外部サービスの PR を `planned_pulls` へ足す。
  CI の途中・成功・下書き・フォークの PR と、ほかの人が担当している PR は足さない
- 担当を決めた後と、サブリポジトリの更新に気づいたときに、子プロセスを起動し、終わったら結果を計画に入れる（`observe_updates`）。
  計画に入っているサブリポジトリは周ごとの取得で、ほかは知らせ（`dependency_notice`）で気づく
- 人がわざと外した種類と依存は、受け持ちが無いことを、使っているバージョンの書かれていないサブリポジトリは、比べる元が無いことを、人へ 1 回だけ
  知らせる（`left_out_notices`）。知らせたものは共有の記録が持つので、ほかの計画も知らせない
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Optional

from ndf.contracts import limits
from ndf.domains.queue import elapsed, history, periodic_file
from ndf.domains.queue.dependency_judge import UNDECIDED, Decision
from ndf.domains.queue.dependency_kinds import KEY, kind_label
from ndf.domains.queue.dependency_owner import EXCLUDED, OWNER, SERVICE, SUPERVISOR, UNCOVERED, UNKNOWN
from ndf.domains.queue.dependency_run import UNPINNED, Asked
from ndf.domains.queue.dependency_services import POLICY
from ndf.domains.queue.open_pulls import PLANNED, planned
from ndf.domains.queue.patrol_rules import patrol_rule
from ndf.domains.queue.shape import URGENT, drop_number, urgent_issues
from ndf.domains.queue.sub_patrols import DEPENDENCIES
from ndf.domains.run import record

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 項目 `KEY` の中の、更新の確認の状態: 起動した時刻（動いていなければ None）・起動の元になった担当の判定の時刻・最後の結果・計画に入っているサブリポジトリ →
# 取得してある先頭とタグ・確かめ損ねて次に見るサブリポジトリ・止める Issue・最後の起動が失敗した理由（起動できれば None）
SEARCH = "search"
_NOT_SEARCHED: Mapping[str, Any] = {
    **{"began": None, "tick": None, "heard_at": None, "last": None},
    **{"states": {}, "missed": [], "stop": [], "fault": None},
}
_CHOICES = {Decision.UPGRADE: "上げる", Decision.SKIP: "見送る", **dict.fromkeys(UNDECIDED, "まだ決めていない")}
_NAMES = {SUPERVISOR: "ndf supervisor", EXCLUDED: "なし（人が外した）", UNKNOWN: "未定"}
_NEWS = "サブリポジトリの更新"


def _is_watched(world: World, state: Mapping[str, Any], main: str, entry: Mapping[str, Any]) -> bool:
    """依存の巡回をするリポジトリか。サブリポジトリは、メインリポジトリの設定で決まる。"""
    rule = patrol_rule(world, state, main, entry, DEPENDENCIES)
    return world.watches_dependencies(main) if rule is None else rule.runs


def observe_dependencies(world: World, state: Mapping[str, Any], main: str, entry: dict[str, Any], paused: bool = False) -> None:
    """間隔がたっていれば担当を決め直し、CI で落ちた PR を計画へ足す。読めなければ前の担当のまま、理由を残して次の間隔で見直す。"""
    if entry["leaving"] or paused or entry["auth"]:
        return
    kept = entry.get(KEY)  # 前のバージョンの計画は項目を持たない
    try:
        if not _is_watched(world, state, main, entry):
            entry[KEY] = None
            return
        if kept is not None and _search_of(kept)["began"] is not None:  # 確認の子と同じ記録を、同時に書かない
            return
        if kept is not None and elapsed.looked_lately(kept, limits.value(POLICY, "interval")):
            return
        got = world.look_dependencies(main)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 設定・git・GitHub のどの失敗でも、計画は止めずに次の間隔で見直す
        why = f"{type(exc).__name__}: {exc}"
        print(f"{main} の依存の更新の担当を決められない: {why}", file=sys.stderr, flush=True)
        before = kept if kept is not None else {"owners": {}, "tell": []}
        entry[KEY] = {**before, SEARCH: _search_of(before), "at": record.now(), "error": why}
        return
    entry[KEY] = {"at": record.now(), "owners": got.owners, "tell": got.tell, "error": got.error, SEARCH: _search_of(kept)}
    entry[PLANNED] = [*entry[PLANNED], *(row for row in got.failed if row["pr"] not in planned(entry))]


def _search_of(kept: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """更新の確認の状態。前のバージョンの計画は項目を持たない。"""
    return dict(kept[SEARCH] if kept is not None and SEARCH in kept else _NOT_SEARCHED)


def observe_updates(world: World, state: Mapping[str, Any], main: str, entry: dict[str, Any], paused: bool = False) -> list[str]:
    """終わった更新の確認を計画に入れ、見る時期が来たか、サブリポジトリの更新に気づいたら、次の確認を起動する。判断へ渡す文を返す。"""
    kept = entry.get(KEY)
    if kept is None or entry["leaving"]:
        return []
    search, happened = _search_of(kept), list[str]()
    if search["began"] is not None:
        if world.dependency_running(main):
            return []
        happened = _settle_look(world, main, entry, search)
    has_stopped = _stop_handed(world, main, entry, search)
    entry[KEY] = {**entry[KEY], SEARCH: search}
    # 止めた設定は、担当を決め直す（`observe_dependencies`）前のこの周から効かせる
    if paused or entry["auth"] or not _read_or_skip(f"{main} の依存を見るか", lambda: _is_watched(world, state, main, entry), False):
        return happened
    subs = _planned_subs(state, main)
    is_due = search["tick"] != kept["at"] or has_stopped
    if search["fault"] is not None and not is_due:  # 起動できなかった確認は、周ごとに試さず次の間隔でやり直す
        return happened
    noticed = [*search["missed"], *_noticed_subs(world, main, search, subs)]
    if is_due or noticed:
        _search_again(world, main, kept["at"], search, subs, sorted(set(noticed)))
    return happened


def _planned_subs(state: Mapping[str, Any], main: str) -> dict[str, str]:
    """計画に入っているほかのリポジトリの名前 → 場所。"""
    return {row["name"]: other for other, row in state["repos"].items() if other != main and row["name"] and not row["leaving"]}


def _search_again(world: World, main: str, judged_at: str, search: dict[str, Any], subs: Mapping[str, str], noticed: list[str]) -> None:
    """次の確認を起動し、状態 `search` に残す。`judged_at` は担当を決めた時刻、`noticed` は更新に気づいたサブリポジトリ。"""
    began = record.now()
    at = judged_at if search["tick"] != judged_at else began  # 起動が遅れた秒の分だけ、次に見る時刻が後ろへずれるのを防ぐ
    states = {
        name: seen
        for name, other in subs.items()
        if (seen := _read_or_skip(f"{main} の{_NEWS}", lambda o=other: world.dependency_state(o), None))
    }
    expected = [name for name, other in subs.items() if world.is_sub_repository(other)]
    search["tick"] = judged_at
    search["fault"] = _start_look(world, main, Asked(at, list(subs), list(subs), noticed, expected))
    if search["fault"] is None:  # 起動できなければ、気づいた更新を次の起動で読み直せるように、前の状態のまま残す
        search.update(began=began, heard_at=began, states=states, missed=noticed)


def _start_look(world: World, main: str, asked: Asked) -> Optional[str]:
    """確認の子プロセスを起動する。起動できなければ理由を返す。"""
    try:
        world.dependency_start(main, asked)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 設定・起動のどの失敗でも、計画は止めずに次の間隔でやり直す
        why = f"依存の更新の確認を起動できない: {type(exc).__name__}: {exc}"
        print(f"{main} の{why}", file=sys.stderr, flush=True)
        return why
    return None


def _read_or_skip(what: str, read: Callable[[], Any], empty: Any) -> Any:
    """確認を起動するかを決めるための読み取り。読めなければ `empty`（起動しない側の値）とし、次の周で読み直す。"""
    try:
        return read()
    except Exception as exc:  # noqa: BLE001 外部コマンド: git・GitHub のどの失敗でも、計画は止めずに次の周で読み直す
        print(f"{what}を読めない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return empty


def _noticed_subs(world: World, main: str, search: Mapping[str, Any], planned: Mapping[str, str]) -> list[str]:
    """前の確認より後に更新に気づいた、使っているサブリポジトリ。知らせは「見る時期が来た」としか読まない。"""
    used = [] if search["last"] is None else search["last"]["subs"]
    paths = {name.lower(): (name, other) for name, other in planned.items()}
    found = []
    for name, other in (paths[sub.lower()] for sub in used if sub.lower() in paths):
        seen = _read_or_skip(f"{main} の{_NEWS}", lambda o=other: world.dependency_state(o), None)
        if seen is not None and name in search["states"] and search["states"][name] != seen:
            found.append(name)
    outside = {sub.lower() for sub in used} - set(paths)
    if outside:
        since = datetime.fromisoformat(search["heard_at"])
        heard = _read_or_skip(f"{main} の{_NEWS}", lambda: world.dependency_notices(main, since), {})
        found += [name for name in heard if name.lower() in outside]
    return found


def _settle_look(world: World, main: str, entry: dict[str, Any], search: dict[str, Any]) -> list[str]:
    """終わった確認の結果を計画に入れる。"""
    got = world.dependency_result(main)
    _note_look_end(main, entry, got)
    last = got if got["error"] is None or search["last"] is None else {**search["last"], "error": got["error"]}
    search.update(began=None, last={k: last[k] for k in ("kinds", "subs", "left", "unread", "error")}, stop=got["stop"])
    if got["error"] is None:
        search["missed"] = []
    if got["owners"] is not None:
        entry[KEY] = {**entry[KEY], "owners": got["owners"]}
    entry[PLANNED] = [*entry[PLANNED], *(row for row in got["pulls"] if row["pr"] not in planned(entry))]
    return _plan_updates(entry, got["filed"])


def _note_look_end(main: str, entry: dict[str, Any], got: Mapping[str, Any]) -> None:
    """失敗したか費用のかかった確認の終わりを履歴に残し、失敗の理由を標準エラーへ出す。"""
    if got["error"] is not None or got["usd"]:
        seconds = None if got["seconds"] is None else float(got["seconds"])
        history.keep_ended(
            entry, history.Row(history.DEPENDENCY, history.END, None, seconds, "依存の更新の確認", got["error"], history.child_usage(got))
        )
    if got["error"] is not None:
        print(f"{main} の{got['error']}", file=sys.stderr, flush=True)


def _plan_updates(entry: dict[str, Any], filed: Sequence[Mapping[str, Any]]) -> list[str]:
    """更新の Issue `filed` を計画に入れ、判断へ渡す文を返す。脆弱性の直しは急ぎとして、キューの先頭に置く。"""
    if not filed:
        return []
    numbers = [row["number"] for row in filed]
    periodic_file.plan_filed(entry, numbers, patrol=DEPENDENCIES)
    urgent = [row["number"] for row in filed if row["urgent"]]
    if urgent:
        entry[URGENT] = sorted({*urgent_issues(entry), *urgent})
        entry["queue"] = [*(n for n in urgent if n not in {*entry["queue"], *entry["running"]}), *entry["queue"]]
    return [f"依存の巡回が、更新の Issue {'・'.join(f'#{n}' for n in numbers)} を起票したか、新しいバージョンに合わせた"]


def _stop_handed(world: World, main: str, entry: dict[str, Any], search: dict[str, Any]) -> bool:
    """外部サービスに任せる Issue の `ndf run` を止める。どれかが止まったら、Issue を閉じる確認を始めてよい。"""
    running = [n for n in search["stop"] if n in entry["running"]]
    if running:
        try:
            world.stop(main, running)
        except Exception as exc:  # noqa: BLE001 外部コマンド: 止める途中のどの失敗でも、計画は止めずに次の周で止め直す
            print(f"{main} の外部サービスに任せる Issue を止められない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
    ended = [n for n in search["stop"] if n not in running]
    for number in ended:
        drop_number(entry, "queue", number)
    search["stop"] = running
    return bool(ended)


def left_out_notices(main: str, entry: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    """人が外部サービスの対象から外した種類と依存、バージョンの書かれていないサブリポジトリの知らせ（キー・種類・本文）。"""
    kept = entry.get(KEY)
    if kept is None:
        return []
    said = "外部サービスも ndf supervisor も上げないので、新しいバージョンは人が見る"
    last = _search_of(kept)["last"]
    told = [] if last is None else last["left"]
    left = [key for key in told if not key.startswith(UNPINNED)]
    names = "・".join(key.partition("/")[2] for key in left)
    text = f"人が設定で対象から外した依存（{names}）は、更新の担当が無い。{said}"
    modules = [(f"{main}|dependency|{'|'.join(left)}", "module", text)] if left else []
    if unpinned := [key for key in told if key.startswith(UNPINNED)]:
        subs = "・".join(key.removeprefix(UNPINNED) for key in unpinned)
        why = f"サブリポジトリ（{subs}）は、使っているバージョンがこのリポジトリのどのファイルにも書かれていないので、更新を比べる元が無い"
        modules.append((f"{main}|dependency|{'|'.join(unpinned)}", "module", f"{why}。更新の Issue は作らない"))
    return modules + [
        (f"{main}|dependency|{kind}", kind, f"{kind_label(kind)} の依存の更新は、担当が無い。{kept['owners'][kind]['reason']}。{said}")
        for kind in kept["tell"]
    ]


def _status_row(kept: Mapping[str, Any], kind: str, row: Mapping[str, Any]) -> dict[str, Any]:
    """種類の担当に、次に見る時刻と直近の判断を足した行。`ndf supervisor` が見ていない種類は、次に担当を見直す時刻を出す。"""
    last = _search_of(kept)["last"]
    seen = None if last is None else last["kinds"].get(kind)
    again = datetime.fromisoformat(kept["at"]) + timedelta(seconds=limits.value(POLICY, "interval"))
    is_ours = row[OWNER] == SUPERVISOR or bool(row[UNCOVERED])
    at = seen["next_at"] if is_ours and seen is not None and seen["next_at"] is not None else again.isoformat()
    return {"kind": kind, "label": kind_label(kind), **row, "next_at": at, "judged": None if seen is None else seen["judged"]}


def dependencies_status(entry: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """`--status` に出す、最後に見た時刻・読めない理由・種類ごとの担当と理由・次に見る時刻・直近の判断。まだ見ていないか、見ないリポジトリなら None。"""
    kept = entry.get(KEY)
    if kept is None:
        return None
    search = _search_of(kept)
    last = search["last"]
    faults = [] if last is None else [last["error"], *(f"{name}: {why}" for name, why in last["unread"].items())]
    errors = [text for text in (kept["error"], search["fault"], *faults) if text is not None]
    return {
        "at": kept["at"],
        "error": "。".join(errors) if errors else None,
        "kinds": [_status_row(kept, kind, row) for kind, row in kept["owners"].items()],
    }


def _row_text(row: Mapping[str, Any]) -> str:
    owner = row["service"] if row[OWNER] == SERVICE else _NAMES[row[OWNER]]
    left = [f"{'・'.join(row[UNCOVERED])} は ndf supervisor"] if row[UNCOVERED] else []
    made, next_at = row["judged"], datetime.fromisoformat(row["next_at"]).astimezone().isoformat(timespec="minutes")
    judged = [] if made is None else [f"直近の判断は、{made['name']} {made['version']} を{_CHOICES[made['choice']]}: {made['reason']}"]
    return f"{row['label']} は{owner}（{'。'.join([row['reason'], *left, *judged, f'次に見るのは {next_at}'])}）"


def dependencies_text(found: Mapping[str, Any]) -> str:
    """`dependencies_status` の値を、人が読む 1 文にする。"""
    said = "、".join(_row_text(row) for row in found["kinds"]) or "依存を書いたファイルが無い"
    return said if found["error"] is None else f"{said}。読めないか書けないものがある: {found['error']}"
