"""端末で読む `ndf relay account list` の表（#4003 #5878 #5933）。

表は 1 件を 1 行で、出すときの端末の幅（全角は 2 桁。端末でなければ 80 桁）に収める。狭いときに縮める順は `fit_columns` が持つ（#8078）。
識別（メールアドレス）・種類・API キーの月の額・取れなかった理由の符号は JSON（`list_rows` の行）にだけ置き、理由は理由のある行だけ
表の下に `名前: 理由` で出す。時刻は利用者の時間帯で出す（5 時間の窓のリセットと取得時刻は時分、7 日の窓のリセットとログインの期限は月日時分）。

行は起動に使う順（`account_decide.ranked`。付与の残りに入りきる API キーを含む）に並べ、続けて上限のものを使えるようになる時刻
（上限の窓のリセット）の早い順に置く。リセットの分からない行（使用率を取れなかったもの・従量の接続・並びに入らない API キー）は最後に元の順で置く。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Optional, Sequence

from ndf.contracts import internal, text_view
from ndf.domains.relay import account_decide, account_registry, login_expiry

# 窓ごとの使用率のキー（`list_rows` の行。リセットの時刻は `<窓>_resets_at`）
_FIVE, _SEVEN = account_registry.WINDOWS
# 状態の列の短い表記（JSON の `state` は変えない）。取れなかった行は理由を表の下へ出し、列は「取れない」にする
_SHORT_STATE = {account_registry.RELOGIN_STATE: "要再登録", "環境変数の設定": "環境変数", "保存した設定": "保存済み"}
UNREAD_STATE = "取れない"
CLOCK_FORMAT = "%H:%M"  # 5 時間の窓のリセットと取得時刻（5 時間以内・打った時刻の後）
DAY_FORMAT = "%m-%d %H:%M"  # 7 日の窓のリセットとログインの期限


def local_time(at: Optional[str], fmt: str = DAY_FORMAT) -> Optional[str]:
    """ISO 8601 の時刻を利用者の時間帯の `fmt` の形にする。無ければ None（`-`）。"""
    return None if not at else datetime.fromtimestamp(internal.epoch(at)).strftime(fmt)


def use_order(
    rows: Sequence[dict[str, Any]],
    usages: Sequence[account_decide.Usage],
    need: account_decide.Need,
    busy: Mapping[str, Sequence[account_decide.Need]],
) -> list[dict[str, Any]]:
    """一覧の行を起動に使う順に並べ、上限の行を使えるようになる早い順に続ける。ほかの行は後ろに元の順で置く。
    指定のアカウント（`pinned`）は明示として先に置く。"""
    names = [str(r["name"]) for r in rows if r.get("kind") == "oauth" and not r.get("error")]
    names += [u.name for u in usages if account_decide.metered(u.name)]  # 付与の残りに入りきる API キー（#5935）
    pinned = [str(r["name"]) for r in rows if r.get("kind") == "oauth" and r.get("pinned")]
    order = account_decide.ranked(None, usages, names, need, pinned, busy)
    place = {n: i for i, n in enumerate(order)}

    def key(r: dict[str, Any]) -> tuple[int, float]:
        name = (account_decide.KEY_PREFIX if r.get("kind") == "api_key" else "") + str(r["name"])
        if r.get("kind") in ("oauth", "api_key") and name in place:
            return 0, float(place[name])
        back = _back_at(r)
        return (1, back) if back is not None else (2, 0.0)

    return sorted(rows, key=key)


def _back_at(row: Mapping[str, Any]) -> Optional[float]:
    """上限の行が使えるようになる時刻（上限に達した窓のリセットのうち遅いもの）。上限でないか分からなければ None。"""
    if row.get("kind") != "oauth" or row.get("error"):
        return None
    limit = account_decide.full_percent()
    full = [row.get(f"{w}_resets_at") for w in (_FIVE, _SEVEN) if row.get(w) is not None and row[w] >= limit]
    if not full or not all(full):
        return None
    return max(internal.epoch(str(at)) for at in full)


def _percent(key: str) -> Any:
    return lambda row: f"{row[key]:g}%" if row.get(key) is not None else None


def _state(row: dict[str, Any]) -> str:
    state = str(row["state"])
    if row.get("error") and state != account_registry.RELOGIN_STATE:
        return UNREAD_STATE
    return _SHORT_STATE[state] if state in _SHORT_STATE else state.split("（")[0]


_TRAINING = {True: "On", False: "Off", None: "不明"}


def _marked_name(row: dict[str, Any]) -> str:
    return ("* " if row.get("pinned") else "") + str(row["name"])


_NAME = "名前"
_TRAINING_HEAD, _FIVE_RESET, _SEVEN_RESET, _LOGIN, _FETCHED = "学習", "5h reset", "7d reset", "login limit", "取得"

# 表の列（`result.emit` の columns。名前の前の `*` は指定のアカウント）
LIST_COLUMNS: tuple[text_view.Column, ...] = (
    (_NAME, _marked_name),
    ("5h", _percent(_FIVE)),
    ("7d", _percent(_SEVEN)),
    ("状態", _state),
    (_TRAINING_HEAD, lambda r: _TRAINING[r["training"]] if "training" in r else None),
    (_FIVE_RESET, lambda r: local_time(r.get(f"{_FIVE}_resets_at"), CLOCK_FORMAT)),
    (_SEVEN_RESET, lambda r: local_time(r.get(f"{_SEVEN}_resets_at") or r.get("grant_expires_at"))),  # API キーは付与の有効期限
    (_LOGIN, lambda r: local_time(r.get(login_expiry.EXPIRES))),
    (_FETCHED, lambda r: local_time(r.get(account_registry.FETCHED_AT), CLOCK_FORMAT)),
)
DEFAULT_WIDTH = 80  # 端末でない（パイプ・ファイル）か、端末の幅を読めないときの表の幅
NARROW_GAP = " "  # 幅が足りないときの列の間
# 列の間を詰めても幅に入らないとき、入るまで省く列の順。ここに無い列（名前・使用率・状態）は省かない
DROP_ORDER = (_FETCHED, _TRAINING_HEAD, _FIVE_RESET, _SEVEN_RESET, _LOGIN)


def _table_width(rows: list[dict[str, Any]], columns: Sequence[text_view.Column], gap: str) -> int:
    return max(text_view.display_width(line) for line in text_view.table_lines(rows, columns, gap))


def fit_columns(rows: list[dict[str, Any]], width: int) -> tuple[Sequence[text_view.Column], str]:
    """表が `width` 桁に収まる列と列の間。列の間を詰め、`DROP_ORDER` の順に列を省き、それでも入らなければ名前の末尾を切る。"""
    if _table_width(rows, LIST_COLUMNS, text_view.COLUMN_GAP) <= width:
        return LIST_COLUMNS, text_view.COLUMN_GAP
    for count in range(len(DROP_ORDER) + 1):
        columns = [c for c in LIST_COLUMNS if c[0] not in DROP_ORDER[:count]]
        if _table_width(rows, columns, NARROW_GAP) <= width:
            return columns, NARROW_GAP
    rest = columns[1:]  # 名前のほか
    room = max(width - _table_width(rows, rest, NARROW_GAP) - len(NARROW_GAP), text_view.display_width(_NAME))
    return [(_NAME, lambda r: text_view.clip(_marked_name(r), room)), *rest], NARROW_GAP


def list_text(obj: dict[str, Any], width: Optional[int] = None) -> str:
    """一覧の結果を、表が `width` 桁（端末の幅が無ければ `DEFAULT_WIDTH`）に収まる人が読む文にする。表の下に、使用率か学習の設定を取れなかった理由のある行だけ `名前: 理由` を並べる。"""
    rows = [r for r in obj["items"] if isinstance(r, dict)]
    errors = [f"{r['name']}: {r['error']}" for r in rows if r.get("error")]
    unread = [f"{r['name']}: {r['training_reason']}" for r in rows if "training" in r and r["training"] is None]
    text = text_view.render_text(obj, *fit_columns(rows, width or DEFAULT_WIDTH))
    for title, lines in (("取れなかった理由:", errors), ("学習の設定を確かめられない理由:", unread)):
        if lines:
            text = "\n".join([text, "", title, *lines])
    return text
