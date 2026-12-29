"""人の操作を待つコマンドを前景で打つ呼び出しを止める guard（#6387）。

会話を起動したフロント（人との窓口の判定 `window_kind` が `screen` を選ぶ）があるとき、`gh auth refresh` のようにブラウザでの承認など人の操作を待つ
コマンド（`params.commands`）を前景で打つと、終わるまで会話が止まり、フロントから文を送っても進まない。Bash の
`run_in_background` で裏で流すよう返す。`bash -c` 系・`eval` の中身とラッパーのコマンドの後ろも見る（`ShellScript.waits`）。
"""

from __future__ import annotations

from typing import Optional

from ndf.domains.ask import window_kind
from ndf.domains.hooks.guards.shell import background_call
from ndf.domains.hooks.verdict import Verdict, deny

REASON = (
    "この会話には質問の受け手（フロント）があり、人の操作を待つコマンド（{command}）を前景で打つと会話が止まる。"
    "Bash の run_in_background で裏で流し、出力の URL やコードは `ndf ask open --language <言語>`（source は ndf-ask:human-action）で人へ伝える。"
)


def check(ctx, svc) -> Optional[Verdict]:
    if window_kind.asks_in_conversation(ctx.env) or background_call(ctx.tool_input):
        return None
    names = [tuple(name.split()) for name in svc.params["commands"]]
    for cmd in ctx.shell.waits:
        words = (cmd.body_name, *cmd.body_argv[1:])
        hit = next((name for name in names if words[: len(name)] == name), None)
        if hit is not None and not cmd.background:
            return deny(REASON.format(command=" ".join(hit)))
    return None
