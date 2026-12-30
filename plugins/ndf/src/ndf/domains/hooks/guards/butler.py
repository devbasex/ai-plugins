"""バトラーの会話へ捌きの Skill を入れる guard（#6739）。

nd-factory のセッションは、バトラーを `ndf relay spawn --role butler` で起動する。Skill `butler` は
`disable-model-invocation: true` なので、会話が自分で読みにいくことは無い。起動の文に頼らず、役が `butler` の会話の
SessionStart で Skill（`params.skill`。plugin の根からの場所）の本文を、頭書きを除いて会話へ入れる。
再開（`resume`）は前の本文が会話に残っているので入れない。
"""

from __future__ import annotations

import os
from typing import Optional

from ndf.domains.hooks import tables
from ndf.domains.hooks.verdict import Verdict, advise

ROLE = "butler"
HEAD = f"【バトラー】この会話はバトラーである。捌きの手順は Skill {ROLE} で、本文を次に置く:"
FENCE = "---"


def relay_role() -> Optional[str]:
    """この会話の、会話の中継での役。中継の外なら None。"""
    return os.environ.get("NDF_RELAY_ROLE")


def is_ndf_ai(ctx, svc) -> bool:
    """NDF が起動した AI の会話か（工程の子の会話か、会話の中継での役が guard の表の `params.ai_roles` にある）。人へ向けた案内を出さない。"""
    return ctx.ndf_child or relay_role() in svc.params["ai_roles"]


def skill_text(relative: str) -> str:
    """Skill の本文。先頭の頭書き（`---` で囲んだ行）を除く。"""
    lines = (tables.PLUGIN_ROOT / relative).read_text(encoding="utf-8").splitlines()
    if lines and lines[0].strip() == FENCE:
        lines = lines[lines.index(FENCE, 1) + 1 :]
    return "\n".join(lines).strip()


def check(ctx, svc) -> Optional[Verdict]:
    if relay_role() != ROLE or ctx.payload.get("source") == "resume":
        return None
    return advise(f"{HEAD}\n\n{skill_text(svc.params['skill'])}")
