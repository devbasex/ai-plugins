"""`ndf queue --status` の結果: 計画の記録と中断の求めから、項目と数を組む。何も進めず、外の口（GitHub・AI）も読まない。"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.contracts import result
from ndf.core import places
from ndf.domains.queue import concurrency, plan, priority, scope
from ndf.domains.queue.account_usage import LIMITED, RESETS
from ndf.domains.queue.pause import paused
from ndf.domains.queue.shape import (
    ANSWERS,
    APPROVALS,
    BASE_RED,
    NEWER_VERSION,
    RELEASE_ASK,
    REPEATED,
    VERIFYING,
    initial,
    new_entry,
    slots_used,
)
from ndf.domains.run import report

# 認証が切れて判断と新しい ndf run を止めている項目の result
AUTH_STOPPED = "auth_stopped"
# 状態の形のバージョン。項目を消すか意味を変えるときに上げ、足すだけなら上げない
STATE_FORMAT = 1


def release_outlook(state: Mapping[str, Any], main: str) -> dict[str, Any]:
    """リポジトリ 1 つの次のバージョンを出す見込み（`ndf queue --status` で利用先の会話が読む。#5938）。

    `state` は見込みの種類: `asking`（人の回答を待つ）・`starting`（次に起動する）・`held`（デフォルトブランチの CI か認証で止めている）・
    `not_yet`（直近の判断は出さないと決めた）・`unjudged`（まだ判断していない）。`level` はバージョン種別、`reason` は判断の根拠の値。"""
    entry = {**new_entry(), **state["repos"][main]}
    last = next((j for j in reversed(state["judgments"]) if j["repo"] == main and "answer" in j), None)
    out: dict[str, Any] = {
        "level": None,
        "reason": None if last is None else last["answer"]["evidence"],
        "judged_at": None if last is None else last["at"],
    }
    if (ask := entry[RELEASE_ASK]) is not None:
        return {**out, "state": "asking", "level": ask["level"], "reason": ask["question"]}
    if entry["release"]:
        held = [f"デフォルトブランチ {entry[BASE_RED]['branch']} の CI が落ちている"] if entry[BASE_RED] else []
        held += [f"認証が切れている（{kind}）" for kind in entry["auth"]]
        return {**out, "state": "held" if held else "starting", "level": entry["release"], **({"held": held} if held else {})}
    return {**out, "state": "unjudged" if last is None else "not_yet"}


def _repo_items(main: str, entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """リポジトリ 1 つの Issue とバージョンを出す質問の項目。"""
    rows = [("running", n, None) for n in entry["running"]]
    rows += [("queued", n, None) for n in entry["queue"]]
    rows += [("stuck", s["issue"], s["reason"]) for s in entry["stuck"]]
    rows += [("asking", a["issue"], a["question"]) for a in entry["asks"]]
    rows += [(VERIFYING, v["issue"], v["reason"]) for v in entry[VERIFYING]]  # 確かめ待ち: reason は残りの条件
    rows += [("locked", lk["issue"], f"他のマシン {lk['machine']} が流している") for lk in entry["locked"]]
    rows += [(REPEATED, r["cause"], f"同じ失敗（{r['kind']}）: {' '.join(f'#{n}' for n in r['issues'])}") for r in entry[REPEATED]]
    rows += [("answered", a["issue"], "承認した" if a["approved"] else f"却下した: {a['reason']}") for a in entry[ANSWERS]]
    items = [{"kind": "issue", "name": f"#{n}", "repo": main, "result": kind, "reason": why} for kind, n, why in rows]
    for a in entry[APPROVALS]:  # 承認待ち: 承認の材料（`ndf run` の記録の approval）を添えて問う（#5918）
        asked = {"kind": "issue", "name": f"#{a['issue']}", "repo": main, "result": "asking", "reason": a["question"]}
        items.append({**asked, "approval": a["approval"]})
    if (ask := entry[RELEASE_ASK]) is not None:
        scope = {k: ask[k] for k in ("since", "lines", "pulls")}
        items.append({"kind": "release", "name": ask["level"], "repo": main, "result": "asking", "reason": ask["question"], **scope})
    return items


def _stopping(main: str, entry: Mapping[str, Any]) -> int:
    """まだ動いている `ndf run` の数（中断で止まるのを待つもの）。"""
    records = report.issue_records(places.resolve("ndf-run", Path(main)), entry["running"])
    return sum(1 for d in records if d["issue"] in entry["running"] and report.busy_elsewhere(d))


def state_result(tool: str, folder: Path, runner: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """計画の状態の結果 JSON。`runner` は計画を回しているプロセスの記録（回していなければ None）。"""
    found = plan.last_cycle(folder)
    state = found.data if found is not None and found.data else initial()
    entries = {main: {**new_entry(), **stored} for main, stored in state["repos"].items()}  # 前の形の計画に、後から足した項目を補う
    items = [item for main, entry in entries.items() for item in _repo_items(main, entry)]
    attach = runner.get("attach") if runner is not None else None
    items += [
        {"kind": "auth", "name": kind, "repo": main, "result": AUTH_STOPPED, "reason": why, "attach": attach}
        for main, entry in entries.items()
        for kind, why in entry["auth"].items()
    ]
    stopping = sum(_stopping(main, entry) for main, entry in entries.items())
    pause = paused(folder)
    phase = "running" if pause is None else "pausing" if stopping else "paused"
    ranks, allowed = priority.priorities(folder), scope.scopes(folder)
    limit, running = concurrency.saved_limit(folder) or state.get(concurrency.LIMIT), slots_used({"repos": entries})
    metrics = {
        "status_version": STATE_FORMAT,
        "state": phase,
        "stopping": stopping if pause is not None else 0,
        "cycle": state["cycle"],
        concurrency.LIMIT: limit,
        "running": running,
        "repos": [
            {
                "repo": m,
                priority.RANK: ranks.get(m),
                scope.SCOPE: allowed.get(m),
                "queue": e["queue"],
                "running": e["running"],
                "leaving": e["leaving"],
                "next_release": release_outlook(state, m),
            }
            for m, e in entries.items()
        ],
        "runner": runner,
        "usd": state["usd"],
        "wishes": state["wishes"],
        "judgments": state["judgments"],
        "usage": state.get("usage"),
        NEWER_VERSION: state.get(NEWER_VERSION),
    }
    summary = f"計画の状態は {phase}。{len(items)} 件の Issue が計画にある。流している ndf run は {running} 件（上限は {limit or '未定'}）"
    if (usage := state.get("usage")) is not None and usage["state"] == LIMITED:
        summary += f"。すべてのアカウントが上限なので、リセット（{usage[RESETS] or '分からない時刻'}）まで新しい ndf run を始めない"
    if (moved := state.get(NEWER_VERSION)) is not None and runner is None:
        summary += (
            f"。NDF の新しいバージョン {moved['to']} で起動し直すために止まっている（動いていたのは {moved['from']}）。"
            f"動き出さなければ {moved['entrypoint']} queue --detach で続ける。実行できなければ NDF を入れ直す"
        )
    return result.result(tool, result.OK, summary, items=items, metrics=metrics)
