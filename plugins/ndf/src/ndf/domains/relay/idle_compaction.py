"""中継の子の「空いている間の自動圧縮」（Claude Code の設定 `idleCompaction`）を止める（#6289）。

`idleCompaction` は既定で有効で、運用上限より少ない量（20 万トークン超）でも会話が約 1 時間空くと圧縮される。そうなると
引継ぎ文書を書く機会が無いまま文脈が短くなるので、中継は子の `--settings` に `idleCompaction: false` を渡す（利用者の設定の
ファイルは書き換えない）。利用者が `--settings` を渡したとき（`--settings` を 2 つにしない）と、どこかの設定の層が
`idleCompaction` を明示しているときは渡さず、利用者の値に従う。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping, Optional, Sequence

from ndf.adapters.claude import CLAUDE
from ndf.domains.relay import account_choice, account_effective
from ndf.domains.relay import account_registry as reg

KEY = "idleCompaction"
SETTINGS = json.dumps({KEY: False})  # 子の `--settings` に重ねる JSON
USER_FLAG = "利用者の --settings"


def kept(args: Sequence[str], environ: Mapping[str, str], cwd: Path) -> Optional[str]:
    """`idleCompaction` を渡さない理由（利用者の値の出所）。渡すなら None。

    `args` は利用者が中継へ渡した起動引数、`environ` は親の環境、`cwd` は子の作業ディレクトリ。設定のファイルは共有の設定
    ディレクトリ（`reg.shared_config_dir`）とプロジェクトのものを読むだけで書かない。"""
    if account_choice.has_settings(args):
        return USER_FLAG
    got = account_effective.effective_env(
        environ, reg.shared_config_dir(environ), cwd, [CLAUDE, *args], extra=account_effective.Extra(keys=(KEY,))
    )
    return got.key_origin.get(KEY)
