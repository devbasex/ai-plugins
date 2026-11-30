"""外のオーガナイザーのレーンの停止を、知らせのファイル（`notices/<id>.json`）へ書く（#4304 の決定 12）。

ラッパーの状態が止まりになったときに 1 回呼ぶ。同じレーンがもう一度止まれば、止まりの時刻が違うので別の知らせになる
（`external.notice_body`）。書けなくてもラッパーは止めず、理由を返して呼び手が記録に残す。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Optional

from ndf.domains.relay import signals
from ndf.progress.plan import external


def stall(environ: Mapping[str, str], version: str, reason: str) -> Optional[str]:
    """停止の知らせを書く。書けなかった理由を返す（書いた・外のオーガナイザーのレーンでなければ None）。"""
    root, lane = external.organizer_dir(environ), external.organizer_lane(environ)
    if root is None or not lane:
        return None
    fields = {"kind": "lane_stalled", "lane": lane, "with": [], "files": [], "detail": reason, "at": signals.now_iso()}
    try:
        external.write_notice(root, external.notice_body(fields, version))
    except (OSError, external.ExchangeError) as exc:
        return f"停止の知らせを書けなかった（{type(exc).__name__}）: {exc}"
    return None
