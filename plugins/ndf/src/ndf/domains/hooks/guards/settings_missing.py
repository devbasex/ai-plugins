"""会話の始めに、段階（`phase`）かブランチ戦略の設定が無いことと、今の扱い・使う Skill を 1 回だけ知らせる guard（#7655。#7649 の決定 4）。

起動とクリアの SessionStart だけで出す（再開と圧縮の後は、前の案内が会話に残っている）。人が対応の記録（`.ndf/upgrades.json`）に
「行わない」と残した設定は、選んだ結果なので出さない。段階の自動の処理の間と、利用者の push を待つ間は、段階が無いと出さない（#7756）。読めない設定では案内を出さない（読む側のコマンドが止まって知らせる）。
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Optional

from ndf.core import approval_wait, settings, upgrades
from ndf.core.approval_wait import PHASE
from ndf.core.strategy_section import SECTION
from ndf.domains.hooks import organizer, phase_watch
from ndf.domains.hooks.guards import butler
from ndf.domains.hooks.verdict import Verdict, advise

STARTS = ("startup", "clear")
HEAD = "【ndf-settings】"
# 案内する設定のキー → 対応の項目の ID と、人へ見せる名前
_KEYS = {PHASE: ("phase", "phase（段階）"), SECTION: ("branch-strategy", f"{SECTION}（ブランチとリリースの形）")}
_STOPS = {
    None: "承認を待たずに NDF がマージする",
    approval_wait.GATE: "本番へのマージの前に承認で止まる",
    approval_wait.REVIEW: "本番へのマージの前に GitHub の PR の承認で止まる",
    approval_wait.MERGE: "人がマージするまで止まる",
}


def check(ctx, svc) -> Optional[Verdict]:
    if ctx.payload.get("source") not in STARTS or butler.is_ndf_ai(ctx, svc):
        return None
    cwd = Path(ctx.cwd) if ctx.cwd else None
    main = settings.opened_from(cwd, os.environ).main
    if main is None or not organizer.uses_ndf(cwd, os.environ):
        return None
    repo, state = upgrades.folder_repo(main), phase_watch.watch_record(phase_watch.phase_record_path(svc.state_dir, main))
    if phase_watch.silenced(state, repo.project(), time.time()):
        return None  # 対象でないと決まれば、裏の処理が次の入力で渡す
    text = missing_text(repo, held=state["hold"] is not None)
    return advise(text) if text else None


def missing_text(repo: upgrades.Repo, held: bool = False) -> str:
    """無い設定の案内。どちらもあるか、「行わない」と記録してあれば空。`held` なら、段階は自動の処理が待っているので挙げない。"""
    project = repo.project()
    decided = upgrades.decided_rows(repo)
    declined = {item for item, row in decided.items() if row["state"] == upgrades.DECLINED}
    missing = [k for k, (item, _) in _KEYS.items() if k not in project and item not in declined and not (held and k == PHASE)]
    if not missing:
        return ""
    if PHASE in missing:
        now, skill = f"運用中と同じ扱いで、{_STOPS[approval_wait.wait_of(project)]}", approval_wait.SETUP_SKILL
    else:
        now, skill = "既定のブランチへマージし、新しいバージョンを出すコマンドは使えない", approval_wait.RELEASE_SKILL
    names = " と ".join(_KEYS[k][1] for k in missing)
    return f"{HEAD}このリポジトリには {names} の設定が無い。今は{now}。値は人が選ぶ。使う Skill: {skill}"
