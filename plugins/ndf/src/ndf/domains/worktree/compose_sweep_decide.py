"""割り当ての無い環境（割り当て表に載らない、作業場所の compose のプロジェクト）の判定（純粋な関数）。

判定は上から順に当て、最初に当たったものにする。

| 判定 | 条件 | すること |
| --- | --- | --- |
| `testing` | テストの実行中（`docker compose run` の一時のコンテナが動いている） | 触らない |
| `absent` | 作業場所が無い | 外す |
| `merged` | ブランチがマージ済み | 外す |
| `idle` | 動いていて、最後に使ってから `idle` 秒を過ぎた（`idle` を渡したときだけ） | 止める |
| `over` | 動いている環境が上限を超えた分（使っていない時間の長いものから） | 止める |
| `keep` | どれでもない | 触らない |

`unidentified` は、ネットワークだけが残った環境のオーナーを見分けられないときの判定で、`compose_sweep_networks` が付ける（触らない）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional

TESTING, ABSENT, MERGED, IDLE, OVER, KEEP = "testing", "absent", "merged", "idle", "over", "keep"
UNIDENTIFIED = "unidentified"
REMOVES = (ABSENT, MERGED)
STOPS = (IDLE, OVER)
REASONS = {
    TESTING: "テストの実行中",
    ABSENT: "作業場所が無い",
    MERGED: "ブランチがマージ済み",
    IDLE: "使っていない",
    OVER: "動いている環境が上限を超えた",
    KEEP: "残す",
    UNIDENTIFIED: "コンテナの無いネットワークだけが残っているが、どのリポジトリの作業場所のものかを見分けられない",
}


@dataclass(frozen=True)
class Facts:
    """1 つの環境について読んだ事実。`last_used` は最後に使った時刻（エポック秒。`running` のときだけ使う）。"""

    name: str
    running: bool
    testing: bool
    absent: bool
    merged: bool
    last_used: float


def _alone(f: Facts, now: float, idle: Optional[float]) -> str:
    if f.testing:
        return TESTING
    if f.absent:
        return ABSENT
    if f.merged:
        return MERGED
    if f.running and idle is not None and now - f.last_used >= idle:
        return IDLE
    return KEEP


def decide(envs: Iterable[Facts], now: float, idle: Optional[float], limit: Optional[int]) -> dict[str, str]:
    """環境の名前 → 判定。`limit` は動かしておく数の上限（`None` は上限なし。実行中のものも数えるが止めない）。"""
    rows = list(envs)
    out = {f.name: _alone(f, now, idle) for f in rows}
    if limit is not None:
        left = [f for f in rows if f.running and out[f.name] in (TESTING, KEEP)]
        stoppable = sorted((f for f in left if out[f.name] == KEEP), key=lambda f: f.last_used)
        out.update({f.name: OVER for f in stoppable[: max(0, len(left) - limit)]})
    return out
