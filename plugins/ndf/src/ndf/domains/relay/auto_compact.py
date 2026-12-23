"""中継の子に、Claude Code の自動圧縮の窓（`--autocompact`）を渡す（#7023）。

渡さないと Claude Code の既定の窓で自動圧縮が動き、運用上限の切り替えより先に文脈が短くなることがある。値は上限の設定
`context.auto-compact` だけが持つ。Claude Code は窓より約 33,000 token 手前で圧縮し、窓の小さいモデルではモデルの窓を使う。
利用者が `--autocompact` を書いたときは足さない。`--autocompact` を受けると確かめたのは下限のバージョン（2.1.268）以上なので、
下限より古いか、バージョンを読めない claude にも足さない（知らない引数で起動に失敗させない）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Mapping, Optional, Sequence

from ndf.adapters import cli_floor
from ndf.adapters.claude import CLAUDE
from ndf.contracts import limits
from ndf.domains.relay import claude_args, context_thresholds

FLAG = "--autocompact"
USER_FLAG = f"利用者の {FLAG}"
UNVERIFIED = f"{FLAG} を受けるバージョンと確かめられない claude"


def unsent_reason(args: Sequence[str], env: Mapping[str, str], cwd: Path) -> Optional[str]:
    """窓を渡さない理由。渡すなら None。`args` は利用者が中継へ渡した起動引数、`env` は claude の実行ファイルを解く環境。"""
    if any(name == FLAG for name, _ in claude_args.options(args)):
        return USER_FLAG
    return None if cli_floor.meets("claude", CLAUDE, env, cwd) else UNVERIFIED


def with_window(argv: Sequence[str]) -> list[str]:
    """起動の引数の頭（`claude` と `--session-id`・`--resume` の 2 語）の直後に、窓の大きさを足した写し。"""
    return [*argv[:3], FLAG, str(int(limits.value(context_thresholds.AUTO_COMPACT, "count"))), *argv[3:]]
