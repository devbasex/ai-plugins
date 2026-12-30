"""起動した版上げ（`ndf run --release`）の終わりを計画へ写す: 完了・承認待ち・失敗・流し直し・ほかの版上げのロックの待ち（#6010）。

`observe` が周ごとに呼ぶ。待ちの間の確かめ直し（ロックが外れたか・失敗の理由の PR がマージされたか）は `observe` が持つ。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from ndf.domains.queue import answers, filed, history, release_run
from ndf.domains.queue.settle_release import AUTO_LEVEL
from ndf.domains.queue.shape import (
    BUSY,
    DONE,
    FAILED,
    RELEASE_RETRY,
    RELEASE_RUN,
    RELEASE_TOLD,
    RUNNING,
    WAITING,
    kept_approval,
    release_row,
    release_state,
)
from ndf.domains.queue.sub_patrols import DEBT
from ndf.domains.run import gate_brief, on_github
from ndf.domains.run import material as approval_material

if TYPE_CHECKING:
    from ndf.domains.queue.world import World


def with_told(level: str, approval: Mapping[str, Any], told: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """MINOR・MAJOR の版上げの承認の材料に、判断の AI の材料 `told`（利用者への影響・種別の理由・元に戻す方法）を足す（#7138）。
    別の種別の材料は使わず、取れなかったとする。本番ブランチを戻す PR（バージョンを持たない）には足さない。"""
    if level == AUTO_LEVEL or "version" not in approval:
        return dict(approval)
    given = told["release_material"] if told is not None and told["level"] == level else None
    return gate_brief.with_impact({**approval, **approval_material.told_release_items(given)})


def _note_release_end(entry: dict[str, Any], got: Mapping[str, Any]) -> None:
    """版上げの終わりを履歴へ残す。ロックを取れなかったもの（`BUSY`）は、失敗とせずに、ロックのオーナーを含む理由を残す（#7740）。"""
    if got["state"] == BUSY:
        history.keep_ended(entry, history.Row(history.RELEASE, history.END, reason=got["reason"]))
    else:
        history.note_end(entry, history.RELEASE, None, got["reason"] if got["state"] == FAILED else None, None)


def observe_release(world: World, main: str, entry: dict[str, Any]) -> None:
    """起動した版上げが終わっていれば結果を読み、承認待ちなら人への質問に、失敗なら理由つきで計画に残す。完了なら外す（#6010）。
    一時的な失敗は、上限の設定の回数までは失敗として残さず、間を置いて同じ幅で流し直す（`release_run.next_retry`。#6622）。
    人の承認は、`BUSY` と流し直しの後の起動へ引き継ぐ（`answers.release_again`。#7740）。
    承認待ちと失敗では、前の判断が残した次の版上げも捨てる（同じ所で止まるだけなので、次の判断が決め直す）。"""
    if release_state(entry) != RUNNING or world.releasing(main):
        return
    got, run = world.release_result(main), entry[RELEASE_RUN]
    level = run["level"]
    _note_release_end(entry, got)
    retried, entry[RELEASE_RETRY] = entry.get(RELEASE_RETRY), None
    if got["state"] == DONE:
        entry[RELEASE_RUN] = None
        filed.note_filed(entry, got["filed"] if "filed" in got else [], patrol=DEBT)  # 負債の Issue を流してよい範囲へ入れる（#6683）
        return
    entry["release"] = None
    if got.pop(release_run.TRANSIENT, False):
        entry[RELEASE_RETRY] = release_run.next_retry(retried, got["reason"], datetime.now(timezone.utc))
        if entry[RELEASE_RETRY] is not None:  # 一時的な失敗は、間を置いて人の要望なしに流し直す（#6622）
            answers.release_again(entry, run)
            return
    if got["state"] == BUSY:  # ほかが版上げを進めている。止まりにせず、ロックが外れるのを待つ（#6648）
        entry[RELEASE_RUN] = release_row(level, BUSY, got["reason"], **kept_approval(run))
        return
    if got["state"] == WAITING:
        got["approval"] = with_told(level, got["approval"], entry.get(RELEASE_TOLD))
    if got["state"] == WAITING and on_github.KEY in got["approval"]:
        got["reason"] = f"{level} の版上げ: {got['approval'][on_github.KEY]['how']}。済むと、回答なしで続きを流す"
    elif got["state"] == WAITING:  # 問うのは PR の先頭・CI・衝突が揃ってから（#6399）
        entry[RELEASE_RUN] = answers.ask_release(world, main, level, got)
        return
    entry[RELEASE_RUN] = release_row(level, **got)
