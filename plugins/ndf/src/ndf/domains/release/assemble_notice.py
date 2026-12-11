"""組み立て（`ndf release-steps assemble`）が作った PR を、GitHub Actions の実行の注記（`ASSEMBLED_NOTICE`）として残す（#5119）。

注記を読むのは耐久ワークフロー（`progress.plan.release_ports`）で、成功した実行のこの注記と一致する PR だけを自分の成果として使い、
片付ける。ブランチ名の書式と作成時刻だけでは、利用者が同じ書式で作った PR と見分けられないためである。
"""

from __future__ import annotations

import json
import os

from ndf.domains.release.assemble import Built
from ndf.values import ACTIONS_ENV, ASSEMBLED_NOTICE


def notice_made(built: Built) -> None:
    """GitHub Actions の中なら、作った PR の番号・ブランチ・HEAD を注記（`ASSEMBLED_NOTICE`）にして、この実行の結果に結び付ける。"""
    if os.environ.get(ACTIONS_ENV) != "true":
        return
    made = json.dumps({"pr": built.pr, "branch": built.branch, "head": built.facts.head}, ensure_ascii=False, separators=(",", ":"))
    # ワークフローのコマンドの値として、`%`・改行を符号化する（GitHub の決まり）
    escaped = made.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    print(f"::notice::{ASSEMBLED_NOTICE} {escaped}", flush=True)
