"""学習の設定を 1 日に 1 回確かめるきっかけの guard（#6584）。時刻の見方と裏の処理の起動は `ndf.domains.hooks.training_watch` が持つ。

SessionStart のほか UserPromptSubmit でも見るので、何日も続く会話でも 1 日に 1 回は確かめる。
"""

from __future__ import annotations

import os
import time
from typing import Optional

from ndf.domains.hooks import training_watch
from ndf.domains.hooks.verdict import Verdict, advise


def check(ctx, svc) -> Optional[Verdict]:
    notice = training_watch.check_if_due(svc.state_dir, ctx.runtime, os.environ, time.time())
    return advise(f"【学習の設定】次の知らせを利用者へ短く伝える: {notice}") if notice else None
