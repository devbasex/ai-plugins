"""会話の始めに、そのリポジトリの待っている `ndf ask` の質問の短い ID と要約を渡す guard（#7576）。

会話の ID は切り替えで変わるので、出した会話によらず、同じリポジトリの質問をすべて並べる。回答を引き受けるかは、会話が
`ndf ask wait` で決める。設計は issues/7572/design.md の決定 7。

- NDF が起動した AI（`NDF_AI_CHILD` と、中継の役が `params.ai_roles` の会話）には出さない
- 子どもの会話には、見守る人宛ての中身を出さないよう、件数だけを書く。設定を読めず子どもの会話か分からないときも同じ
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from ndf.core import settings
from ndf.domains.ask import files, kids, summary
from ndf.domains.hooks.guards import butler
from ndf.domains.hooks.verdict import Verdict, advise

HEAD = (
    "【ndf-ask】回答か捌くのを待っている質問 {count} 件。人に聞かれたら `ndf ask show <ID>` で中身を読んでから回答する。\n"
    "前の会話が出した質問の回答を引き受けるなら `ndf ask wait <ID>` を背景で打つ。"
)
CHILD_HEAD = "【ndf-ask】回答を待っている質問 {count} 件。"
MORE = "- ほか {count} 件は `ndf ask list`（受け付けで捌くのを待つものは `ndf ask list --intake`）で見る"


def check(ctx, svc) -> Optional[Verdict]:
    if ctx.ndf_child or butler.relay_role() in svc.params["ai_roles"]:
        return None
    opened = settings.opened_from(Path(ctx.cwd) if ctx.cwd else None, ctx.env)
    found = files.waiting_questions(svc.state_dir, opened.main) if opened.main is not None else []
    if not found:
        return None
    if settings.read_leniently(lambda: kids.is_child_session(opened), True):
        return advise(CHILD_HEAD.format(count=len(found)))
    return advise(_listed(found, svc.params["shown"], svc.params["chars"]))


def _listed(found: list[dict[str, Any]], shown: int, chars: int) -> str:
    """質問 `found` の始めの `shown` 件を 1 行ずつ並べ、超えた分は件数だけを書く。"""
    rows = [f"- {summary.waiting_line(q, chars)}" for q in found[:shown]]
    more = [MORE.format(count=len(found) - shown)] if len(found) > shown else []
    return "\n".join([HEAD.format(count=len(found)), *rows, *more])
