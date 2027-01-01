"""`ndf supervisor` の設定の見回り（#7953。設計は issues/7718/design.md の「処理の流れ」）: 間隔を見て調べを始め、結果の Issue を作り、数を残す。

前の調べから 1 日（`queue.setting-patrol`）たったとき・NDF のバージョンが変わったとき・「NDF の設定を行うか」に回答したか `ndf settings setup` で
回答が変わったときに、子のプロセス（`setting_patrol_round`）で調べる。計画の周は、調べが終わるのを待たない。調べに失敗しても計画は止めず、理由を
残して次の間隔で調べ直す。

計画のリポジトリの項目 `setting_patrol` は、最後に調べた時刻と NDF のバージョン・調べごとの数の並び・作った Issue と出した質問・知らせを持つ。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Optional

from ndf import identity
from ndf.contracts import limits
from ndf.core import tracker
from ndf.core.setting_decisions import DECIDED, NOT_NEEDED, UNDECIDED
from ndf.domains.ask.setting_choice import NO, SETUP
from ndf.domains.queue import elapsed, periodic_file
from ndf.domains.queue.setting_patrol_book import Rest
from ndf.domains.queue.setting_patrol_counts import Part
from ndf.domains.queue.setting_patrol_round import KEY, LIMIT, WITHDRAWN
from ndf.domains.run import record

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

_PARTS = {Part.REPO: "リポジトリ", Part.PERSONAL: "PC と個人"}


def _patrol_entry(entry: Mapping[str, Any]) -> dict[str, Any]:
    """リポジトリの項目。`run` は動いている調べ、`setup_read` は調べを始めたときに clone したディレクトリの記録にあった回答。"""
    names = ("at", "version", "run", "error", "said", "setup", "setup_reason", "setup_read", "issue")
    empty = {**dict.fromkeys(names), "asks": [], "rows": [], "left": [], "notices": {}, "sent": {}}
    found = entry.get(KEY)  # 前のバージョンの計画は項目を持たない
    return empty if found is None else {**empty, **found}


def observe_settings(world: World, main: str, entry: dict[str, Any], paused: bool = False) -> list[str]:
    """終わった調べの結果を反映し、調べる時期なら始める。判断へ渡す出来事を返す。中断の間と、計画から外す途中は始めない。"""
    kept = _patrol_entry(entry)
    try:
        if kept["run"] is not None:
            return [] if world.settings_running(main) else _take_round(world, main, entry, kept)
        if not (entry["leaving"] or paused):
            _start_round(world, main, entry, kept)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 設定・git・GitHub のどの失敗でも、計画は止めずに次の間隔で調べ直す
        _note_failed(main, entry, _patrol_entry(entry), f"{type(exc).__name__}: {exc}")
    return []


def _note_failed(main: str, entry: dict[str, Any], kept: Mapping[str, Any], why: str) -> None:
    said = f"設定を調べられない: {why}"
    print(f"{main} の{said}", file=sys.stderr, flush=True)
    entry[KEY] = {**kept, "run": None, "at": record.now(), "version": _ndf_version(), "error": said}


def _ndf_version() -> str:
    return identity.version_of(identity.ROOT)


def _start_round(world: World, main: str, entry: dict[str, Any], kept: dict[str, Any]) -> None:
    periodic = not elapsed.looked_lately(kept, limits.value(LIMIT, "interval"))
    if not periodic and (kept["error"] is not None or not _wants_round_now(world, main, kept)):
        return
    at, last, still = record.now(), kept["issue"], world.settings_issues(main)
    world.settings_start(
        main,
        {
            "at": at,
            "periodic": periodic,
            "issue": None if last is None else {**last, "open": last["number"] in still},
            "others": any(last is None or number != last["number"] for number in still),
            "rows": kept["rows"],
            "sent": kept["sent"],
        },
    )
    entry[KEY] = {**kept, "run": {"at": at}, "version": _ndf_version(), "setup_read": world.settings_setup(main)}


def _wants_round_now(world: World, main: str, kept: Mapping[str, Any]) -> bool:
    """1 日を待たずに調べるか: NDF のバージョンが変わった・「NDF の設定を行うか」に回答した・記録の回答が変わった。"""
    if kept["version"] != _ndf_version() or any(a["question"] == SETUP and world.settings_settled(main, a["id"]) for a in kept["asks"]):
        return True
    written = world.settings_setup(main)
    return written is not None and written not in (kept["setup"], kept["setup_read"])


def _take_round(world: World, main: str, entry: dict[str, Any], kept: Mapping[str, Any]) -> list[str]:
    """終わった調べの結果を項目へ写し、載せるものがあれば Issue を 1 件作る。"""
    got = world.settings_result(main)
    if got["error"] is not None:
        _note_failed(main, entry, kept, got["error"])
        return []
    still = world.settings_issues(main)
    last = kept["issue"] if kept["issue"] is not None and kept["issue"]["number"] in still else None
    fresh = {name: got[name] for name in ("at", "setup", "setup_reason", "rows", "sent", "asks", "left")}
    notices = kept["notices"] if got["notices"] is None else got["notices"]
    done = {
        **kept,
        **fresh,
        "notices": notices,
        "run": None,
        "error": "。".join(got["troubles"]) if got["troubles"] else None,
        "issue": last,
    }
    entry[KEY] = {**done, "said": _waits_text(main, done, None)}
    draft = got["issue"]
    if draft is None or still:
        return []
    number = world.umbrella(main, draft["title"], draft["body"])
    done["issue"] = {"number": number, "keys": draft["keys"], "items": draft["items"]}
    entry[KEY] = {**done, "said": _waits_text(main, done, number)}
    periodic_file.plan_filed(entry, [number])
    return [f"NDF の設定を決める Issue {tracker.shown_ref(main, number)} を作った（ほかの Issue と同じく、待機へ入れるかを決める）"]


def _waits_text(main: str, kept: Mapping[str, Any], made: Optional[int]) -> str:
    """調べの結果の文: 作った Issue と、決めていないキーの待ち先。"""
    waits = [f"質問の回答 {len(kept['asks'])} 件"] if kept["asks"] else []
    if made is None and kept["issue"] is not None:
        waits.append(f"Issue {tracker.shown_ref(main, kept['issue']['number'])}")
    waits += [f"「行わない」と回答した{_declined_why(kept)}"] if kept["setup"] == NO else []
    waits += ["「NDF の設定を行うか」の回答が決まっていない（始めるなら `ndf settings setup yes`）"] if kept["setup"] == WITHDRAWN else []
    filed = f"設定の Issue {tracker.shown_ref(main, made)} を作った。" if made is not None else ""
    return f"{filed}待ち先: {'・'.join(waits) or '次の調べ'}"


def _declined_why(kept: Mapping[str, Any]) -> str:
    return (
        f"（理由: {kept['setup_reason']}。始めるなら `ndf settings setup yes`）"
        if kept["setup_reason"]
        else "（始めるなら `ndf settings setup yes`）"
    )


# --- `--status` と知らせ ---


def waiting_asks(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """この見回りが出し、回答を待つ質問（ID・質問の名前・質問と回答の仕方の文）。"""
    return list(_patrol_entry(entry)["asks"])


def settings_status(entry: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """`--status` に出す、設定の決定の数と、数の並び・待ち先・失敗の理由。まだ調べていなければ None。"""
    if entry.get(KEY) is None:
        return None
    kept = _patrol_entry(entry)
    shown = {
        name: kept[name] for name in ("at", "version", "error", "said", "setup", "setup_reason", "asks", "issue", "rows", "notices", "left")
    }
    return {**shown, "running": kept["run"] is not None, "counts": _latest_counts(kept["rows"])}


def _latest_counts(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """まとまりごとの最後の数と、前の回からの差。"""
    if not rows:
        return {}
    last, before = rows[-1]["counts"], rows[-2]["counts"] if len(rows) > 1 else None
    return {part: {**one, "change": None if before is None else one[UNDECIDED] - before[part][UNDECIDED]} for part, one in last.items()}


def patrol_text(found: Mapping[str, Any]) -> str:
    """`--status` の要約に足す、リポジトリ 1 つの文。"""
    parts = []
    for part, one in found["counts"].items():
        change = "" if one["change"] is None else f"（前の回から {one['change']:+d}）"
        number = f"決めた {one[DECIDED]}・まだ決めていない {one[UNDECIDED]}{change}・決めなくてよい {one[NOT_NEEDED]}"
        parts.append(f"{_PARTS[Part(part)]}は{number}")
    texts = ["、".join(parts), found["said"], *map(_stall_text, found["notices"].items()), found["error"], _left_text(found["left"])]
    return "。".join(text for text in texts if text)


def _left_text(left: Sequence[Mapping[str, Any]]) -> str:
    """聞き直さないキーと理由。人が「今のままにする」と回答したものは、知らせることが無いので除く。"""
    return "、".join(f"{one['key']}: {one['detail']}" for one in left if one["why"] != Rest.KEPT)


def _stall_text(row: tuple[str, Mapping[str, Any]]) -> str:
    part, notice = row
    why = "・".join(notice["reasons"]) or "まだ順番が来ていない"
    return f"{_PARTS[Part(part)]}の設定のうち、まだ決めていない {notice['left']} 個が、前の定期の調べから減っていない（{why}）"


def settings_notices(main: str, entry: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    """人へ知らせるもの（キー・名前・本文）: 回答を待つ設定の質問と、数が減らないこと。数か理由が変わるまで、キーは変わらない。"""
    kept = _patrol_entry(entry)
    asks = [(f"{main}|setting-ask|{one['id']}", one["id"], one["text"]) for one in kept["asks"]]
    stalls = [
        (f"{main}|setting-left|{part}|{one['left']}|{'・'.join(one['reasons'])}", KEY, _stall_text((part, one)))
        for part, one in kept["sent"].items()
    ]
    return asks + stalls
