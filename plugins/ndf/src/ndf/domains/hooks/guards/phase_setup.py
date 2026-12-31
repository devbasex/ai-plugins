"""段階（`phase`）の自動設定と見直しの確かめを裏で始め、できた知らせを会話へ 1 回渡す guard（#7756）。

時刻の見方と裏の処理の起動は `ndf.domains.hooks.phase_watch` が持つ。SessionStart のほか UserPromptSubmit でも見るので、利用者の push が
済んだ後の入力でも始まる。NDF が起動した AI の会話では始めない。読めない設定では何もしない（読む側のコマンドが止まって知らせる）。
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Optional

from ndf.core import settings
from ndf.domains.hooks import phase_watch
from ndf.domains.hooks.guards import butler, settings_missing
from ndf.domains.hooks.verdict import Verdict, advise


def check(ctx, svc) -> Optional[Verdict]:
    main = settings.opened_from(Path(ctx.cwd) if ctx.cwd else None, os.environ).main
    if main is None or butler.is_ndf_ai(ctx, svc):
        return None
    starting = ctx.payload.get("source") in settings_missing.STARTS
    notice = phase_watch.begin_if_due(svc.state_dir, main, os.environ, time.time(), starting)
    return advise(notice) if notice else None
