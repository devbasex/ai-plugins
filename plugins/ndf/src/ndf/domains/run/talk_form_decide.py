"""`ndf run`・`ndf supervisor` の AI の呼び出しを、どの形（新しい会話・続ける会話・セクレタリー）で呼ぶかを決める（#6564）。

ファイルも通信も使わない判断だけの関数で、組み合わせを表でテストする。設計は docs/ndf/detail/secretary.md の「共通の口」。
今作ってある形は `fresh`（呼び出しのたびに新しい `claude -p`）だけで、`resume`・`secretary`・`ab` は後の Issue で足す。

| 会話のキー | 設定の値 | 形 | 替えた理由（`fallback`） |
| --- | --- | --- | --- |
| 無い | どれでも | `fresh` | 無い |
| ある | 作ってある形 | 設定の値 | 無い |
| ある | まだ作っていない形 | `fresh` | `unbuilt` |
"""

from __future__ import annotations

from typing import NamedTuple, Optional

# 今の形: 呼び出しのたびに新しい `claude -p` を起動する
FRESH = "fresh"
# 作ってある形（設定のスキーマの `run.talk`・`queue.judge_talk` の選べる値と同じにする）
FORMS = (FRESH,)
# 選んだ形をまだ作っていないので、今の形で呼んだ
UNBUILT = "unbuilt"

# 会話のキーの頭（`ndf run` の Issue ごと・`ndf supervisor` の判断）
RUN_PREFIX, JUDGE_PREFIX = "run:", "supervisor:"
# 会話のキーの頭 → 形を決める設定のキー
SETTING_KEYS = {RUN_PREFIX: "run.talk", JUDGE_PREFIX: "queue.judge_talk"}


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
