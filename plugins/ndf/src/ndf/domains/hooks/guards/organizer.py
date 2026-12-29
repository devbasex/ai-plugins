"""オーガナイザーの目録を会話へ入れる guard（#6510）。目録と出来事の読み方は `ndf.domains.hooks.organizer` が持つ。

- SessionStart: NDF の設定（`.ndf/`）を持つリポジトリの会話へ目録を入れる。ビギナーモードの段階がある利用者には、
  書き方の指示を続けて入れる（#6701）。どの利用者にも、範囲外の Issue の決まり（`hooks.out_of_scope`）を続けて入れる。バトラーの会話も同じ
  （#7568）。再開（`resume`）は前の目録が会話に残っているので入れない
- PostToolUse の Bash: `ndf supervisor` の結果に出来事（承認ゲート・レフェリーの対処の頼み・人の作業・新しいバージョン）があれば、
  出来事ごとに使うコマンドを 1 行で添える

目録と書き方の指示は、人と話す会話にだけ入れる。`ndf run`・`ndf supervisor` の AI（`claude -p`）は利用者の設定を読まずに起動するが、
管理設定で有効にした plugin の hook は動く。そこで、NDF が起動した AI のマーカー（`NDF_AI_CHILD`）があれば SessionStart で何も入れない（#7532）。
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Optional

from ndf.domains.hooks import organizer, out_of_scope
from ndf.domains.hooks.guards import butler
from ndf.domains.hooks.verdict import Verdict, advise

_SUPERVISOR = re.compile(r"(?:^|[\s/])ndf\s+supervisor\b")


def check(ctx, svc) -> Optional[Verdict]:
    cwd = Path(ctx.cwd) if ctx.cwd else None
    if not ctx.tool:  # SessionStart（Tool を持たない事象。PostToolUse は Tool を持つ）
        if ctx.env.get("NDF_AI_CHILD") or ctx.payload.get("source") == "resume" or not organizer.uses_ndf(cwd, os.environ):
            return None
        # ワーカーとレフェリーの役の会話には、指示の側が渡すかを決めるので入れない（#7568）
        found = "" if butler.relay_role() in svc.params["ai_roles"] else f"\n{out_of_scope.rule_text()}"
        rules = (organizer.ticket_rule(cwd, os.environ), organizer.plain_writing_rule(cwd, os.environ), found)
        return advise(organizer.session_text(organizer.catalog_rows(cwd, os.environ), *rules))
    if ctx.tool != "Bash" or not _SUPERVISOR.search(ctx.command):
        return None
    response = ctx.payload.get("tool_response")
    out = response.get("stdout") if isinstance(response, dict) else None
    try:
        result = json.loads(out) if isinstance(out, str) else None
    except ValueError:  # noqa: NDF401 外部コマンド: JSON でない出力（--help など）には添えない
        return None
    text = organizer.hint_lines(result, organizer.catalog_rows(cwd, os.environ))
    return advise(text) if text else None
