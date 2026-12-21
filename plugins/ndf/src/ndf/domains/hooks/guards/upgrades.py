"""会話の始めに、NDF の新しいバージョンに合わせていない設定が残っていれば、その数と打つコマンドを 1 行で知らせる guard（#6855）。

残りが無いとき・NDF の設定を持たないリポジトリ・会話の再開（前の案内が会話に残っている）では何も出さない。項目の中身と手順は、
会話の文脈を増やさないようコマンドだけが返す。読めない設定では案内を出さない（読む側のコマンドが止まって知らせる）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from ndf.core import upgrades
from ndf.domains.hooks.verdict import Verdict, advise


def check(ctx, svc) -> Optional[Verdict]:
    here = Path(ctx.cwd).resolve()
    top = next((base for base in (here, *here.parents) if (base / ".git").exists()), None)
    if top is None or ctx.payload.get("source") == "resume":
        return None
    repo = upgrades.folder_repo(top)
    if not upgrades.has_ndf_settings(repo) or not (left := upgrades.open_items(repo)):
        return None
    return advise(
        f"【NDF の設定】新しいバージョンに合わせていない設定が {len(left)} 件ある。"
        "`ndf settings upgrades` が、良くなることと手順を返す（対応か、行わない理由を記録すると、この案内は消える）"
    )
