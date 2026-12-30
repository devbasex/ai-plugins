"""実行 1 件の状態の合図（`status_signal`）の中身: `ndf run --status <番号>` の 1 件と同じ形の項目を、記録から組む（#7710）。

記録を書いた直後に、書いたプロセスの中で組む。管理先（GitHub・Redmine）は読まないので、止まった後に Issue が閉じたこと
（`report.CLOSED_AFTER_STOP`）は入らない。
"""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ndf.core import places
from ndf.domains.run.status_signal import Signal
from ndf.domains.run import detach, report, spend, stops

# 見える状態に入れない項目: 時間・使用量と、名前が `_at` で終わる時刻（最後に変わった時刻など）
_UNSEEN = {"since", "seconds", "days", *spend.RECORDED}
# 理由の文の中の、待った時間（`order.waiting_text`・`run_progress.stalled_reason`・`pairs.half_text`）
_ELAPSED = re.compile(r"\d+ (分|日たった)")


def visible(value: Any) -> Any:
    """`--status` の項目から、時刻・時間・使用量（理由の文の中の待った時間を含む）を除いた見える状態。元の値を後で変えても動かない。"""
    if isinstance(value, Mapping):
        shown = {k: visible(v) for k, v in value.items() if k not in _UNSEEN and not k.endswith("_at")}
        if isinstance(shown.get("reason"), str):
            shown["reason"] = _ELAPSED.sub(r"\1", shown["reason"])
        return shown
    return [visible(v) for v in value] if isinstance(value, list | tuple) else value


def read_run_signal(folder: Path, data: Mapping[str, Any]) -> Signal:
    """記録の保存先 `folder` へ書いたばかりの記録 `data` の Issue の、今の状態の合図。"""
    number = data["issue"]
    clone = str(places.layout_main_dir(folder))
    (item,) = report.progress_rows(folder, [number], stops.read(folder, [number]), with_steps=True)

    def body() -> dict[str, Any]:
        return {"clone": clone, "item": detach.with_tmux(folder, os.environ, [item])[0]}

    return Signal(f"run-{hashlib.sha256(clone.encode()).hexdigest()[:16]}-{number}.json", visible(item), body)
