"""計画の窓口: 人への報告と人の質問を受け持つ会話（オーガナイザー）の記録（#6162）。

`ndf queue` のコマンドが、打った会話のセッション ID（`CLAUDE_CODE_SESSION_ID`）を計画ごとに 1 つだけ `window.json` に書く。
別の会話が `ndf queue` を打てば窓口はその会話へ移り、`--leave` は打った会話が窓口なら外し、計画を回すプロセスが居なくなったと
`--wait` が知らせたら外す。hook や AI は窓口を推して決めない。

中継の下の会話の Stop の起床の hook（`hooks.queue_watch`）は、このファイルだけを読んで、自分の会話が窓口かを見分ける。
窓口なら `ndf queue --wait` を張り、知らせで会話を起床させる。記録は計画の周の始めに計画（DBOS）の `window` へも写す。
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf import identity
from ndf.domains.relay import signals

WINDOW = "window.json"
# 計画（DBOS の記録）に写す窓口の項目
KEY = "window"


def session_of(environ: Mapping[str, str]) -> Optional[str]:
    """コマンドを打った会話のセッション ID。会話の外（端末・tmux の中の計画）なら None。"""
    return environ.get(identity.env_name("claude-session")) or None  # noqa: NDF501 利用者の入力: 空の値は会話の外として扱う


def read_window(folder: Path) -> Optional[dict[str, Any]]:
    """今の窓口（`session`・`cwd`・`after`・`at`）。無い・読めない・形が違うなら None。"""
    try:
        got = json.loads((folder / WINDOW).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 無い・書きかけの記録は、窓口が無いとみなす
        return None
    shaped = isinstance(got, dict) and isinstance(got.get("session"), str) and isinstance(got.get("cwd"), str)
    return got if shaped and isinstance(got.get("after"), int) else None


def claim(folder: Path, session: str, cwd: Path, after: int) -> None:
    """`session` の会話を計画の窓口にする。`after` は見張りが最初に待つ事象の番号（打った時点の最後の番号）。

    同じ会話がもう一度実行したときは、前の見張りの続きの番号を残す。"""
    found = read_window(folder)
    if found is not None and found["session"] == session:
        after = found["after"]
    signals.replace_json(folder / WINDOW, {"session": session, "cwd": str(cwd), "after": after, "at": time.time()})


def leave_window(folder: Path, session: Optional[str]) -> bool:
    """`session` の会話が窓口なら外す。外したら真。"""
    found = read_window(folder)
    if found is None or session is None or found["session"] != session:
        return False
    (folder / WINDOW).unlink(missing_ok=True)
    return True


def close_window(folder: Path) -> None:
    """窓口を外す（計画を回すプロセスが居ない）。"""
    (folder / WINDOW).unlink(missing_ok=True)


def move_after(folder: Path, session: str, after: int) -> None:
    """窓口が `session` のままなら、見張りが次に待つ番号を `after` へ進める（会話へ渡した待ちの結果の最後の番号）。"""
    found = read_window(folder)
    if found is not None and found["session"] == session:
        signals.replace_json(folder / WINDOW, {**found, "after": after})
