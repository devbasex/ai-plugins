"""`ndf run`・`ndf supervisor` の AI の呼び出しを、どの形（新しい会話・続ける会話・セクレタリー）で呼ぶかを決める（#6564）。

判断の関数はファイルも通信も使わず、組み合わせを表でテストする（作ってある形の一覧だけは、読み込むときに設定のスキーマから読む）。設計は docs/ndf/detail/secretary.md の「共通の口」。
今作ってある形は `fresh`（呼び出しのたびに新しい `claude -p`）と `resume`（前の会話を `claude -p --resume` で続ける。#6565）と
`secretary`（tmux に常駐する対話の Claude に任せる。#6566）で、`ab`（A/B テスト。#6567）は呼び出しに渡された群（`arm`）の形を
設定の値として読む。群が渡されていなければ `fresh` にする。群の割り当ては `ab_decide` が決める。
`compare`（判断の比べ方。#7567）も同じに読み、並べて解かせる形は `queue.judge_compare` が渡す。

| 会話のキー | 設定の値 | セクレタリーを使えるか（`Ready`） | 形 | 替えた理由（`fallback`） |
| --- | --- | --- | --- | --- |
| 無い | どれでも | - | `fresh` | 無い |
| ある | まだ作っていない形 | - | `fresh` | `unbuilt` |
| ある | `secretary` | tmux が無い・中継を起動できない・CI の中 | `fresh` | `unavailable` |
| ある | `secretary` | 信頼していないリポジトリ | `fresh` | `untrusted` |
| ある | `secretary` | 使えるのが API キーだけ | `fresh` | `api_key` |
| ある | `secretary` | 同じ会話のキーで落ちた回数が上限（`run.talk-secretary` の `count`）に達した | `fresh` | `crashed` |
| ある | 作ってある形 | 上のどれにも当たらない | 設定の値 | 無い |

続ける会話で、前の会話を続けるか新しく始めるか（`carry`）と、新しく始めた理由（`reset`）:

| 前の呼び出し | 今の形 | 区切り | 続けるか | 理由 |
| --- | --- | --- | --- | --- |
| 無い・続ける会話でない | どれでも | - | 新しく始める | 無い |
| 続ける会話 | 続ける会話でない | - | 新しく始める | `setting` |
| 続ける会話 | 続ける会話 | 前の会話が文脈の上限を超えて失敗した（`Prompt is too long`。#6917） | 新しく始める | `context` |
| 続ける会話 | 続ける会話 | 終わりから時間が過ぎた | 新しく始める | `idle` |
| 続ける会話 | 続ける会話 | 会話の記録を読めない | 新しく始める | `lost` |
| 続ける会話 | 続ける会話 | 文脈の量が上限を超えた | 新しく始める | `context` |
| 続ける会話 | 続ける会話 | どれにも当たらない | 続ける | 無い |

続けようとした会話を起動したアカウントで読めなければ、呼び手が新しく始め、理由を `account` にする。
続けた会話が文脈の上限を超えて失敗したら、呼び手が新しく始めてもう一度呼び、理由を `context` にする（#6917）。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.contracts import limits
from ndf.core import settings

# 設定の選べる値。SSOT は設定のスキーマの `run.talk` の選べる値（`queue.judge_talk` は `ab` の代わりに `compare` を持つ）
FORMS: tuple[str, ...] = tuple(settings.definition("run.talk").schema["enum"])
# 会話の対応（`talks`）のスキーマ
TALKS_SCHEMA = "schemas/talks.schema.json"
# 今の形（呼び出しのたびに新しい `claude -p` を起動する）と、続ける会話（同じ会話のキーの 2 回目からは
# `claude -p --resume <会話の ID>` で続ける。#6565）と、セクレタリー（tmux に常駐する対話の Claude。#6566）
# 最後の値 `ab` は形でなく、A/B テストで群（`ARMS`）の形を割り当てる設定の値（#6567）
FRESH, RESUME, SECRETARY, AB = FORMS
# `queue.judge_talk` だけの値。計画の判断は `fresh` で呼び、並べて解かせる形は呼び出しが渡す（`queue.judge_compare`。#7567）
COMPARE = "compare"
# A/B テストの群（作ってある 3 つの形）
ARMS = (FRESH, RESUME, SECRETARY)
# 今の形で呼んだ理由（`fallback`。SSOT は会話の対応のスキーマの選べる値）: 選んだ形をまだ作っていない・セクレタリーを使えない
# （tmux か中継が無い・CI の中、信頼していないリポジトリ、API キーしか無い、同じ会話のキーで落ちた回数が上限に達した。#6566）
_FALLBACKS = contracts.load_schema(TALKS_SCHEMA)["$defs"]["talks"]["items"]["properties"]["calls"]["items"]["properties"]["fallback"][
    "enum"
]
UNBUILT, UNAVAILABLE, UNTRUSTED, API_KEY, CRASHED = (v for v in _FALLBACKS if v is not None)
# セクレタリーの上限の設定。`count` は同じ会話のキーのセクレタリーが落ちた回数の上限（達したら、そのキーの残りの呼び出しを今の形で呼ぶ）
SECRETARY_LIMIT = "run.talk-secretary"
CRASH_LIMIT = int(limits.value(SECRETARY_LIMIT, "count"))
# セクレタリーの中継の名前の頭（`ndf run` の Issue ごと・`ndf supervisor` の判断）

# 会話のキーの頭（`ndf run` の Issue ごと・`ndf supervisor` の判断）
RUN_PREFIX, JUDGE_PREFIX = "run:", "supervisor:"
# 会話のキーの頭 → 形を決める設定のキー
SETTING_KEYS = {RUN_PREFIX: "run.talk", JUDGE_PREFIX: "queue.judge_talk"}
# 会話のキーの頭 → セクレタリーの中継の名前の頭（#6566）
RELAY_HEADS = {RUN_PREFIX: "secretary-run-", JUDGE_PREFIX: "secretary-judge-"}


# 続ける会話を新しく始めた理由: 設定を戻した・前の呼び出しから時間が過ぎた・会話の記録を読めない・文脈の量が上限を超えた・
# 起動したアカウントで会話を読めない。判断のセクレタリーを替えた理由は、文脈の量（`CONTEXT`）と、2 回続けて回答しなかった（#8077）
SETTING, IDLE, LOST, CONTEXT, ACCOUNT, UNANSWERED = "setting", "idle", "lost", "context", "account", "unanswered"


class Ready(NamedTuple):
    """セクレタリーを使えるかの事実: tmux と中継があるか（CI の中なら偽）・リポジトリを信頼しているか・
    サブスクリプションのアカウントで起動できるか・同じ会話のキーで落ちた回数。"""

    relay: bool
    trusted: bool
    subscription: bool
    crashes: int = 0


class Form(NamedTuple):
    """呼ぶ形と、今の形から替えた理由（替えていなければ None）と、A/B テストの群（設定が `ab` でなければ None。#6567）。"""

    form: str
    fallback: Optional[str] = None
    arm: Optional[str] = None


def decide(setting: str, key: Optional[str], ready: Optional[Ready] = None, arm: Optional[str] = None) -> Form:
    """設定の値 `setting` と会話のキー `key`（None なら会話を続けない呼び出し）から、呼ぶ形を決める。

    `ready` はセクレタリーを使えるかの事実で、形が `secretary` のときだけ読む（無ければ使えない）。
    `arm` は A/B テストの群か比べる形で、設定が `ab`・`compare` のときだけ読み、その形を設定の値として決める（無ければ `fresh`）。"""
    if key is None:
        return Form(FRESH)
    if setting in (AB, COMPARE):
        return decide(chosen_form(setting, arm), key, ready)._replace(arm=chosen_form(setting, arm))
    if setting not in FORMS:
        return Form(FRESH, UNBUILT)
    if setting == SECRETARY:
        blocked = unusable(ready)
        if blocked is not None:
            return Form(FRESH, blocked)
    return Form(setting)


def chosen_form(setting: str, arm: Optional[str]) -> str:
    """設定の値 `setting` が選ぶ形。`ab`・`compare` なら渡された形 `arm`（無ければ `fresh`）、ほかは設定の値のまま（#6567・#7567）。"""
    return (arm or FRESH) if setting in (AB, COMPARE) else setting


def unusable(ready: Optional[Ready]) -> Optional[str]:
    """セクレタリーを使えない理由（`fallback`）。使えれば None。"""
    if ready is None or not ready.relay:
        return UNAVAILABLE
    if not ready.trusted:
        return UNTRUSTED
    if not ready.subscription:
        return API_KEY
    if ready.crashes >= CRASH_LIMIT:
        return CRASHED
    return None


def setting_key(key: str) -> str:
    """会話のキー `key` の形を決める設定のキー（`run:` なら `run.talk`、`supervisor:` なら `queue.judge_talk`）。"""
    return SETTING_KEYS[key[: key.index(":") + 1]]


def run_key(repo: str, number: int) -> str:
    """`ndf run` の Issue ごとの会話のキー。"""
    return f"{RUN_PREFIX}{repo}:{number}"


def judge_key(repo: str) -> str:
    """`ndf supervisor` の判断のリポジトリごとの会話のキー。"""
    return f"{JUDGE_PREFIX}{repo}:judge"


def judge_step(repo: str, prior: Optional[Mapping[str, Any]], arm: Optional[str] = None) -> dict[str, Any]:
    """`ndf supervisor` の判断の呼び出しに渡す、会話の項目: 会話のキー・前の呼び出しの記録・並べて解かせる形（計画の判断では None）。"""
    return {"talk": judge_key(repo), "talk_prior": prior, "talk_arm": arm}


def relay_name(key: str) -> str:
    """会話のキー `key` のセクレタリーの中継の名前（`secretary-run-<リポジトリ>-<番号>`・`secretary-judge-<リポジトリ>`）。

    中継の名前に使えない文字（リポジトリの `/` など）は `-` にする。オーガナイザーの中継の名前（`session`）とは重ならない。"""
    head = key[: key.index(":") + 1]
    rest = key[len(head) :]
    body = rest[: -len(":judge")] if head == JUDGE_PREFIX else rest
    return RELAY_HEADS[head] + re.sub(r"[^A-Za-z0-9._-]", "-", body)


class Carry(NamedTuple):
    """続ける会話の ID（None なら新しく始める）と、前の会話を続けずに新しく始めた理由（前の会話が無ければ None）。"""

    session: Optional[str]
    reset: Optional[str] = None


def carry(
    form: str,
    prior: Optional[Mapping[str, Any]],
    idle: float = 0.0,
    context: Optional[int] = None,
    bounds: tuple[float, int] = (0.0, 0),
    overflowed: bool = False,
) -> Carry:
    """今の形 `form` の呼び出しが、同じ会話のキーの前の呼び出し `prior`（記録の `talk_calls` の 1 件。無ければ None）の会話を続けるか。

    `idle` は前の呼び出しの終わりからの秒、`context` は前の会話の文脈の量（会話の記録を読めなければ None）、
    `bounds` は新しく始める区切り（秒と文脈の量の上限）、`overflowed` は前の会話が文脈の上限を超えて失敗したか（#6917）。
    この 4 つは、今の形が続ける会話のときだけ読む。"""
    if prior is None or prior.get("form") != RESUME or not prior.get("session"):
        return Carry(None)
    if form != RESUME:
        return Carry(None, SETTING)
    if overflowed:
        return Carry(None, CONTEXT)
    if idle > bounds[0]:
        return Carry(None, IDLE)
    if context is None:
        return Carry(None, LOST)
    if context > bounds[1]:
        return Carry(None, CONTEXT)
    return Carry(prior["session"])
