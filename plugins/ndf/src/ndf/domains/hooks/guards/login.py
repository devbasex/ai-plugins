"""ログインの期限が近い・切れたアカウントを会話の AI へ伝え、再登録の案内を始めさせる guard（#7049）。

資格情報の読み取りは macOS で `security` を起動するので、hook では行わない。hook は記録（`<状態の保存先>/hooks/login-notice.json`）だけを見て、
`relay.login-check` の間隔を過ぎていれば裏の処理（`ndf.domains.relay.login_notice`）を切り離して起動し、待たない。結果は次の hook が伝える。

- `next_at`: 次に調べる時刻。起動する hook が先に進めるので、同時に始まった会話のうち 1 つだけが起動する
- `rows`: 裏の処理が書いた、伝える対象（名前と期限の文）。次に調べるときに捨てるので、登録し直したアカウントは残らない
- `told`: 伝えた時刻（名前 → 時刻）。同じアカウントは `relay.login-notice` の `interval` に 1 回だけ伝える

Slack への予告の記録（登録簿の `.login-notice.json`）とは分ける。同じ記録を使うと、先に知らせた側がもう一方を止める。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Mapping, Optional

from ndf.adapters import login_files
from ndf.domains.hooks import outbox, tables, training_watch
from ndf.domains.hooks.verdict import Verdict, advise
from ndf.domains.relay import signals

CHECK_MODULE = "ndf.domains.relay.login_notice"
SKILL = "account-relogin"
TEXT = (
    "【ログインの期限】ログインの期限が近いか、切れたアカウントがある: {rows}。"
    "利用者へ短く伝えて再登録を促し、応じたら Skill {skill} の手順で最後まで案内する（頼まれた作業は止めない）"
)
# 時刻の読み取り（テストが差し替える）
clock = time.time


def record_path(state_dir: Path) -> Path:
    return tables.hooks_dir(state_dir) / "login-notice.json"


def read_notices(path: Path) -> dict[str, Any]:
    """記録の中身。無いか壊れていれば、まだ調べていない記録。"""
    found = login_files.read_object(path)
    return {"next_at": 0, "rows": [], "told": {}} if found is None else found


def start_login_check(state_dir: Path, env: Mapping[str, str]) -> None:
    """裏の処理を切り離して起動する（待たない）。"""
    outbox.start_module(CHECK_MODULE, str(state_dir), env)


def unattended(env: Mapping[str, str]) -> bool:
    """人のいない実行か。`claude -p` と SDK の起動は、Claude Code が `CLAUDE_CODE_ENTRYPOINT` を `sdk-` で始まる値にする。"""
    entry = env.get("CLAUDE_CODE_ENTRYPOINT")
    return bool(env.get("NDF_AI_CHILD") or env.get("NDF_FACTORY_RUN")) or (entry is not None and entry.startswith("sdk-"))


def claim_rows(state_dir: Path, env: Mapping[str, str], now: float) -> list[str]:
    """今伝える対象の文。伝えた時刻を先に記録する。調べる時刻を過ぎていれば、古い対象を捨てて裏の処理を起動する。"""
    path = record_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with signals.held(training_watch.watch_lock(path), 0) as got:
        if not got:
            return []
        state = read_notices(path)
        every = tables.policy_value("relay.login-notice", "interval")
        told = {name: at for name, at in state["told"].items() if now - every < at <= now}
        if state["next_at"] <= now:
            next_at = now + tables.policy_value("relay.login-check", "seconds")
            signals.replace_json(path, {"next_at": next_at, "rows": [], "told": told})
            start_login_check(state_dir, env)
            return []
        rows = [row for row in state["rows"] if row["name"] not in told]
        if rows:
            signals.replace_json(path, {**state, "told": {**told, **{row["name"]: now for row in rows}}})
    return [row["text"] for row in rows]


def check(ctx, svc) -> Optional[Verdict]:
    if unattended(ctx.env):
        return None
    rows = claim_rows(svc.state_dir, ctx.env, clock())
    return advise(TEXT.format(rows="・".join(rows), skill=SKILL)) if rows else None
