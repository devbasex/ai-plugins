"""子どものセッションの指示を会話の先頭へ入れる guard（#7509）。段と字の表の読み方は `ndf.domains.ask.kids` が持つ。

- SessionStart: 段（設定 `kids.stage`）があれば指示を入れる。`order` を最も小さくし、ほかの案内より先に置く。再開（`resume`）でも、
  前の起動から段が変わっていることがあるので入れる
- UserPromptSubmit: 段か字の表が受けられない値なら、発言を理由を出して断る（SessionStart は会話を止められない）
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from ndf.core import settings
from ndf.domains.ask import kids
from ndf.domains.hooks.verdict import Verdict, advise, deny


def check(ctx, svc) -> Optional[Verdict]:
    opened = settings.opened_from(Path(ctx.cwd) if ctx.cwd else None, os.environ)
    # 設定のファイルを読めないときは、ほかの guard と同じく止めずに、理由を計測の記録へ渡す
    reason = settings.read_leniently(lambda: kids.stage_refusal(opened), None)
    if ctx.event == "UserPromptSubmit":
        return deny(f"キッズモードの設定が正しくないので、会話を進めない。{reason}") if reason else None
    text = "" if reason else settings.read_leniently(lambda: kids.child_instructions(opened), "")
    return advise(text) if text else None
