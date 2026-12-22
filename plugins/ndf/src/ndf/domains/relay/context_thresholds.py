"""文脈の切り替えの 2 つの値（判断開始の値・運用上限）を 1 つの規則で解く（#3995 の決定 1・5・#6247）。

値は設定のキー `relay.context_decide_from`・`relay.context_limit` から引く（スコープの重ね方と、環境変数 `NDF_CONTEXT_LIMIT` が
運用上限を替えることは `ndf.core.settings` が決める）。どこにも書いていなければ上限の設定（`contracts/limits/context.decide-from.json`・
`contracts/limits/context.limit.json`）の値を使う。判断開始の値が運用上限を上回れば同じ値へ下げる。上限の設定の引き方は
呼び出し元が渡す（hook と `ndf relay context` は検証を通さず直に読む `hooks.tables.policy_value`。上限の設定の形は `ndf check`
と CI が確かめる。中継のラッパーは `ndf.contracts.limits.value`）。判定の記録の語
（継続・拒否・再起動と再起動の理由）もここに置く。標準ライブラリだけに依存する。
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Callable, Mapping, NamedTuple, Optional

from ndf.core import settings as core

DECIDE_FROM = "context.decide-from"  # 上限の設定の方針の名前（判断開始の値）
LIMIT = "context.limit"  # 上限の設定の方針の名前（運用上限）
AUTO_COMPACT = "context.auto-compact"  # 上限の設定の方針の名前（中継の子に渡す Claude Code の自動圧縮の窓。#6289・#7023）
AUTO_COMPACT_FIRST = (
    "運用上限 {limit} が Claude Code の自動圧縮の窓（{auto}）以上なので、中継の切り替えより先に自動圧縮が動き、切り替えは起きない"
)
DEFAULT, FROM_ENV = "default", "env"
# 値の名前 → 設定のキー
KEYS = {"decide_from": "relay.context_decide_from", "limit": "relay.context_limit"}
MIN_SAMPLES = 3  # 見込みに使う中央値の標本の下限


class Verdict(StrEnum):
    """判定の記録の verdict の値。"""

    CONTINUE = "継続"
    DENY = "拒否"
    RESTART = "再起動"


class Reason(StrEnum):
    """再起動の理由（判定の記録の列の値。過去の行が持つ値と同じ並び）。"""

    CAPACITY = "容量"
    LIMIT = "運用上限"
    COST = "費用"
    INDEPENDENCE = "独立性"
    MANUAL = "手動"
    CUT_POINT = "カットポイント"
    WAIT = "待ち"


class Thresholds(NamedTuple):
    """そのセッションで効く 2 つの値。`sources` は値ごとの出所（default・env・決めたスコープ）と、無視した環境変数（ignored）・
    読めなかった設定の理由（unread。hook だけ）。"""

    decide_from: int
    limit: int
    sources: dict[str, str]

    def as_dict(self) -> dict[str, Any]:
        return self._asdict()


def thresholds(environ: Mapping[str, str], value: Callable[[str, str], Any], opened: Optional[core.Settings] = None) -> Thresholds:
    """設定の 2 つの値を解き、判断開始の値 ≤ 運用上限にそろえて返す。

    `opened` は値を読む場所から見た設定（省けばリポジトリの無い、`environ` だけの設定）。出所は、どこにも書いていなければ
    `default`、環境変数なら `env`、ほかは値を決めたスコープの名前。環境変数が正の整数でなければ既定のまま、出所の `ignored` に
    変数名だけを書く（生値は判定の記録と標準出力へ渡さない。誤って入れた認証情報などを残さないため）。設定のファイルが読めなければ
    `core.SettingsError`、上限の設定に行が無ければ `value` の例外をそのまま上げる。
    """
    opened = core.Settings(None, None, environ) if opened is None else opened
    defaults = {"decide_from": int(value(DECIDE_FROM, "count")), "limit": int(value(LIMIT, "count"))}
    got, sources = {}, {}
    for name, key in KEYS.items():
        found = opened.resolve(key)
        if found.scope == core.DEFAULT:
            got[name], sources[name] = defaults[name], DEFAULT
        else:
            got[name], sources[name] = int(found.value), FROM_ENV if found.scope == core.LAUNCH else found.scope
        if any(u.reason == core.INVALID for u in found.unused):
            sources["ignored"] = str(found.definition.rules.env)
    decide_from, limit = got["decide_from"], got["limit"]
    if decide_from > limit:
        decide_from, sources["decide_from"] = limit, sources["limit"]
    return Thresholds(decide_from, limit, sources)


def auto_compact_first(got: Thresholds, value: Callable[[str, str], Any]) -> list[str]:
    """運用上限が自動圧縮の窓以上なら、切り替えが起きないことを知らせる 1 文（#6289）。下回れば空。"""
    auto = int(value(AUTO_COMPACT, "count"))
    return [AUTO_COMPACT_FIRST.format(limit=got.limit, auto=auto)] if got.limit >= auto else []


def lenient(environ: Mapping[str, str], value: Callable[[str, str], Any], opened: core.Settings) -> Thresholds:
    """hook の読み方: 設定のファイルが読めなければ止めずに上限の設定の値で動き、出所の `unread` に理由を残す（計測の記録へ渡す）。"""
    try:
        return thresholds(environ, value, opened)
    except core.SettingsError as exc:
        decide_from, limit = int(value(DECIDE_FROM, "count")), int(value(LIMIT, "count"))
        return Thresholds(min(decide_from, limit), limit, {"decide_from": DEFAULT, "limit": DEFAULT, "unread": str(exc)})
