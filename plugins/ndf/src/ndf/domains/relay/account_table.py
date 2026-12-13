"""端末で読む `ndf relay account list` の表（#4003 #5878）。

ふつうの端末の幅（80 桁。全角は 2 桁）に収まるよう、列を絞って短く出す。識別（メールアドレス）・種類・取れなかった理由の符号は
JSON（`list_rows` の行）にだけ置き、理由は理由のある行だけ表の下に `名前: 理由` で出す。時刻は利用者の時間帯で年月日時分まで出す。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from ndf.contracts import internal, text_view
from ndf.domains.relay import account_registry
from ndf.domains.relay.accounts import FULL

# 窓ごとの使用率とリセットの時刻のキー（`list_rows` の行）
_FIVE, _SEVEN = account_registry.WINDOWS
_WINDOWS = tuple((w, f"{w}_resets_at") for w in account_registry.WINDOWS)
# 状態の列の短い表記（JSON の `state` は変えない）。取れなかった行は理由を表の下へ出し、列は「取れない」にする
_SHORT_STATE = {account_registry.RELOGIN_STATE: "要再登録", "環境変数の設定": "環境変数", "保存した設定": "保存済み"}
UNREAD_STATE = "取れない"
TIME_FORMAT = "%Y-%m-%d %H:%M"


def local_time(at: Optional[str]) -> Optional[str]:
    """ISO 8601 の時刻を利用者の時間帯の `YYYY-MM-DD HH:MM` にする。無ければ None（`-`）。"""
    return None if not at else datetime.fromtimestamp(internal.epoch(at)).strftime(TIME_FORMAT)


def next_reset(row: dict[str, Any]) -> Optional[str]:
    """次のリセットの時刻（ISO 8601）。上限の行は上限に当たった窓のリセット（両方なら遅いほう）、ほかは早く来るほう。"""
    resets = [(row.get(p), row[r]) for p, r in _WINDOWS if row.get(r)]
    if row.get("state") == "上限":
        full = [at for p, at in resets if p is not None and p >= FULL]
        return max(full, key=internal.epoch) if full else None
    return min((at for _, at in resets), key=internal.epoch, default=None)


def _percent(key: str) -> Any:
    return lambda row: f"{row[key]:g}%" if row.get(key) is not None else None


def _monthly(row: dict[str, Any]) -> Optional[str]:
    usd = row.get(account_registry.MONTHLY_USD)
    return f"${usd:g}" if usd is not None else None


def _state(row: dict[str, Any]) -> str:
    state = str(row["state"])
    if row.get("error") and state != account_registry.RELOGIN_STATE:
        return UNREAD_STATE
    return _SHORT_STATE[state] if state in _SHORT_STATE else state.split("（")[0]


# 表の列（`result.emit` の columns。名前の前の `*` は指定のアカウント）
LIST_COLUMNS: tuple[text_view.Column, ...] = (
    ("名前", lambda r: ("* " if r.get("pinned") else "  ") + str(r["name"])),
    ("5h", _percent(_FIVE)),
    ("7d", _percent(_SEVEN)),
    ("月の額", _monthly),
    ("状態", _state),
    ("次のリセット", lambda r: local_time(next_reset(r))),
    ("取得時刻", lambda r: local_time(r.get(account_registry.FETCHED_AT))),
)


def list_text(obj: dict[str, Any]) -> str:
    """一覧の結果を人が読む文にする。表の下に、取れなかった理由のある行だけ `名前: 理由` を並べる。"""
    reasons = [f"{r['name']}: {r['error']}" for r in obj["items"] if isinstance(r, dict) and r.get("error")]
    text = text_view.render_text(obj, LIST_COLUMNS)
    return "\n".join([text, "", "取れなかった理由:", *reasons]) if reasons else text
