"""段階（`phase`）の自動設定と見直しを、会話の hook から始めるきっかけと、リポジトリごとの見張りの記録（#7756）。

hook は通信も判定もしない。見張りの記録（`<状態の保存先>/hooks/phase-setup/<ハッシュ>.json`）だけを見て、確かめる時刻を過ぎていれば
裏の処理（`ndf.domains.project.phase_start`）を切り離して起動する。待たない。記録の項目は次のとおりである。

- `next_at`: 次に確かめる時刻。`running_until`: 裏の処理が動いているとみなす終わりの時刻
- `hold`: 段階が手元に無くても案内を出さない理由（`WAITING`・`PULLED`・`BEHIND`。無ければ None）
- `refs`: 利用者の push を待つと決めたときの、追跡参照のハッシュ（裏の処理が、push が済んだかを手元だけで見る。確かめる時刻を過ぎたら消し、判定からやり直させる）
- `judged`: 自動で書く対象でないと決まったか。決まったリポジトリでは、案内を待たせない
- `owed`: 裏の処理の間に `settings-missing` が見送った案内を、対象でなかったときに渡すか
- `notice`: まだ渡していない知らせ。渡した hook が消すので、1 回だけ出る
- `reviewed`: 見直しを案内したか、人が選んだ値と分かったか。以後は確かめない
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.core import upgrades
from ndf.core.approval_wait import INITIAL
from ndf.core.approval_wait import PHASE as PHASE
from ndf.domains.hooks import outbox, tables
from ndf.domains.relay import signals

CHECK_MODULE = "ndf.domains.project.phase_start"
WAITING, PULLED, BEHIND = "waiting", "pulled", "behind"
_EMPTY: dict[str, Any] = {
    "next_at": 0,
    "running_until": 0,
    "hold": None,
    "refs": None,
    "judged": False,
    "owed": False,
    "notice": None,
    "reviewed": False,
}


def phase_record_path(state_dir: Path, main: Path) -> Path:
    """メインディレクトリ `main` のリポジトリの見張りの記録。"""
    digest = hashlib.sha256(str(main.resolve()).encode("utf-8")).hexdigest()[:16]
    return tables.hooks_dir(state_dir) / "phase-setup" / f"{digest}.json"


def watch_record(path: Path) -> dict[str, Any]:
    """見張りの記録の中身。無い項目は、まだ確かめていないときの値。"""
    return {**_EMPTY, **signals.read_or_empty(path.parent / path.name)}


def _must_begin(state: Mapping[str, Any], project: Mapping[str, Any], now: float) -> bool:
    """裏の処理を起動するか。段階を人が決めたリポジトリでは起動しない。"""
    if state["running_until"] > now:
        return False
    if PHASE in project:
        return project[PHASE] == INITIAL and not state["reviewed"] and state["next_at"] <= now
    return state["hold"] == WAITING or state["next_at"] <= now


def begin_if_due(state_dir: Path, main: Path, env: Mapping[str, str], now: float, starting: bool) -> Optional[str]:
    """時刻を過ぎていれば裏の処理を起動し、まだ渡していない知らせを返す。`starting` は、会話の始まりの案内を出す事象か。"""
    path = phase_record_path(state_dir, main)
    project = upgrades.folder_repo(main).project()
    state = watch_record(path)
    if not _must_begin(state, project, now) and not state["notice"]:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    with signals.held(record_lock(path), 0) as got:
        if not got:
            return None
        state = watch_record(path)
        due, notice = _must_begin(state, project, now), state["notice"]
        after = {**state, "notice": None}
        if due:
            if state["next_at"] <= now:
                after |= {"next_at": now + tables.policy_value("phase-setup.recheck", "seconds"), "refs": None}
            after["running_until"] = now + tables.policy_value("project.phase-facts", "seconds")
            after["owed"] = starting and silenced(after, project, now)
        signals.replace_json(path, after)
    if due:
        start_judging(main, env)
    return notice


def silenced(state: Mapping[str, Any], project: Mapping[str, Any], now: float) -> bool:
    """段階が無いという案内を、裏の処理が終わるまで見送るか。"""
    return PHASE not in project and state["running_until"] > now and not state["judged"] and state["hold"] is None


def start_judging(main: Path, env: Mapping[str, str]) -> None:
    """裏の処理を切り離して起動する（待たない）。"""
    outbox.start_module(CHECK_MODULE, str(main), env, main)


def record_lock(path: Path) -> Path:
    """見張りの記録の排他のファイル。"""
    return path.with_name(f".{path.name}.lock")


def merge_record(path: Path, changes: Mapping[str, Any], wait: float) -> None:
    """裏の処理の結果 `changes` を見張りの記録へ重ねる。排他を取れなければ、次に確かめ直す。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with signals.held(record_lock(path), wait) as got:
        if got:
            signals.replace_json(path, {**watch_record(path), **changes})
