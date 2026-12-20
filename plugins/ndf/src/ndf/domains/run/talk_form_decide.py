"""`ndf run`・`ndf supervisor` の AI の呼び出しを、どの形（新しい会話・続ける会話・セクレタリー）で呼ぶかを決める（#6564）。

判断の関数はファイルも通信も使わず、組み合わせを表でテストする（作ってある形の一覧だけは、読み込むときに設定のスキーマから読む）。設計は docs/ndf/detail/secretary.md の「共通の口」。
今作ってある形は `fresh`（呼び出しのたびに新しい `claude -p`）と `resume`（前の会話を `claude -p --resume` で続ける。#6565）で、
`secretary`・`ab` は後の Issue で足す。

| 会話のキー | 設定の値 | 形 | 替えた理由（`fallback`） |
| --- | --- | --- | --- |
| 無い | どれでも | `fresh` | 無い |
| ある | 作ってある形 | 設定の値 | 無い |
| ある | まだ作っていない形 | `fresh` | `unbuilt` |

続ける会話で、前の会話を続けるか新しく始めるか（`carry`）と、新しく始めた理由（`reset`）:

| 前の呼び出し | 今の形 | 区切り | 続けるか | 理由 |
| --- | --- | --- | --- | --- |
| 無い・続ける会話でない | どれでも | - | 新しく始める | 無い |
| 続ける会話 | 続ける会話でない | - | 新しく始める | `setting` |
| 続ける会話 | 続ける会話 | 終わりから時間が過ぎた | 新しく始める | `idle` |
| 続ける会話 | 続ける会話 | 会話の記録を読めない | 新しく始める | `lost` |
| 続ける会話 | 続ける会話 | 文脈の量が上限を超えた | 新しく始める | `context` |
| 続ける会話 | 続ける会話 | どれにも当たらない | 続ける | 無い |

続けようとした会話を起動したアカウントで読めなければ、呼び手が新しく始め、理由を `account` にする。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, NamedTuple, Optional

from ndf.core import settings

# 作ってある形。SSOT は設定のスキーマの `run.talk` の選べる値（`queue.judge_talk` も同じ値を持つ）
FORMS: tuple[str, ...] = tuple(settings.definition("run.talk").schema["enum"])
# 今の形（呼び出しのたびに新しい `claude -p` を起動する）と、続ける会話（同じ会話のキーの 2 回目からは
# `claude -p --resume <会話の ID>` で続ける。#6565）
FRESH, RESUME = FORMS
# 選んだ形をまだ作っていないので、今の形で呼んだ
UNBUILT = "unbuilt"

# 会話のキーの頭（`ndf run` の Issue ごと・`ndf supervisor` の判断）
RUN_PREFIX, JUDGE_PREFIX = "run:", "supervisor:"
# 会話のキーの頭 → 形を決める設定のキー
SETTING_KEYS = {RUN_PREFIX: "run.talk", JUDGE_PREFIX: "queue.judge_talk"}


# 続ける会話を新しく始めた理由: 設定を戻した・前の呼び出しから時間が過ぎた・会話の記録を読めない・文脈の量が上限を超えた・
# 起動したアカウントで会話を読めない
SETTING, IDLE, LOST, CONTEXT, ACCOUNT = "setting", "idle", "lost", "context", "account"


class Form(NamedTuple):
    """呼ぶ形と、今の形から替えた理由（替えていなければ None）。"""

    form: str
    fallback: Optional[str] = None


def decide(setting: str, key: Optional[str]) -> Form:
    """設定の値 `setting` と会話のキー `key`（None なら会話を続けない呼び出し）から、呼ぶ形を決める。"""
    if key is None:
        return Form(FRESH)
    if setting in FORMS:
        return Form(setting)
    return Form(FRESH, UNBUILT)


def setting_key(key: str) -> str:
    """会話のキー `key` の形を決める設定のキー（`run:` なら `run.talk`、`supervisor:` なら `queue.judge_talk`）。"""
    return SETTING_KEYS[key[: key.index(":") + 1]]


def run_key(repo: str, number: int) -> str:
    """`ndf run` の Issue ごとの会話のキー。"""
    return f"{RUN_PREFIX}{repo}:{number}"


def judge_key(repo: str) -> str:
    """`ndf supervisor` の判断のリポジトリごとの会話のキー。"""
    return f"{JUDGE_PREFIX}{repo}:judge"


class Carry(NamedTuple):
    """続ける会話の ID（None なら新しく始める）と、前の会話を続けずに新しく始めた理由（前の会話が無ければ None）。"""

    session: Optional[str]
    reset: Optional[str] = None


def carry(
    form: str, prior: Optional[Mapping[str, Any]], idle: float = 0.0, context: Optional[int] = None, bounds: tuple[float, int] = (0.0, 0)
) -> Carry:
    """今の形 `form` の呼び出しが、同じ会話のキーの前の呼び出し `prior`（記録の `talk_calls` の 1 件。無ければ None）の会話を続けるか。

    `idle` は前の呼び出しの終わりからの秒、`context` は前の会話の文脈の量（会話の記録を読めなければ None）、
    `bounds` は新しく始める区切り（秒と文脈の量の上限）。この 3 つは、今の形が続ける会話のときだけ読む。"""
    if prior is None or prior.get("form") != RESUME or not prior.get("session"):
        return Carry(None)
    if form != RESUME:
        return Carry(None, SETTING)
    if idle > bounds[0]:
        return Carry(None, IDLE)
    if context is None:
        return Carry(None, LOST)
    if context > bounds[1]:
        return Carry(None, CONTEXT)
    return Carry(prior["session"])
