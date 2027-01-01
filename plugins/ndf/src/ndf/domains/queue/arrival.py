"""変更が、確かめる環境に届いたかの判定（#7245。設計は docs/ndf/detail/queue-verify.md の「届くまで待つ」）。

ここは読んだ値から決めるだけで、git・GitHub・HTTP に触れない（読むのは `arrival_world`）。届いていない行は、待っているもの
（`waiting_for`）と説明（`note`）を持つ `Wait` にし、届いた行は None にする。

| 調べ方（`method_of`） | 届いたとするとき |
| --- | --- |
| `session_ndf`（設定 `verify.arrival.by`） | 変更を含む最初の Release が出て、入っている NDF と動いている会話の NDF がどれもそのバージョン以上 |
| `commit_header`（同じ） | URL の応答のヘッダーにあるコミットが、変更のマージのコミットを含む。`deploy_paths` があり、変えたファイルがどれにも当たらなければ、マージした |
| `release`（設定が無く、GitHub Release を作る） | 変更を含む Release が出た |
| `merge`（設定が無く、GitHub Release を作らないか、`verify.settled_at` が `staging`） | マージした |
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.domains.release import version_decide

# 調べ方の設定のキー。空なら、リポジトリの設定から決まる既定の調べ方にする
ARRIVAL_KEY = "verify.arrival"
SESSION_NDF, COMMIT_HEADER, BY_RELEASE, BY_MERGE = "session_ndf", "commit_header", "release", "merge"
# 待っているもの: 変更を含むリリース・リリースが確かめる環境に届くこと
RELEASE, ARRIVAL = "release", "arrival"
WAIT_WORDS = {RELEASE: "リリースを待つ", ARRIVAL: "届くのを待つ"}
# ヘッダーの値の中のコミットの番号（前後にバージョンや `g` が付いてもよい）
_COMMIT = re.compile(r"(?<![0-9a-f])[0-9a-f]{7,40}(?![0-9a-f])")

Wait = dict[str, str]


def method_of(setting: Mapping[str, Any], staging: bool, releases: bool) -> str:
    """調べ方。設定 `setting`（`verify.arrival`）があればそれ、無ければ、確認をクラウド検証環境で済ませるか（`staging`）と
    GitHub Release を作るか（`releases`）で決める。"""
    if setting:
        return str(setting["by"])
    return BY_RELEASE if releases and not staging else BY_MERGE


def held_until(waiting_for: str, note: str) -> Wait:
    return {"waiting_for": waiting_for, "note": note}


def arrival_text(wait: Mapping[str, str]) -> str:
    """待っているものと説明の文。"""
    return f"{WAIT_WORDS[wait['waiting_for']]}（{wait['note']}）"


def first_for_all(firsts: Sequence[Optional[str]]) -> Optional[str]:
    """変更のコミットごとの最初の Release `firsts` から、全部を含む最初の Release。1 つでもまだ出ていなければ None。"""
    known = [v for v in firsts if v is not None]
    return max(known, key=version_decide.parse) if known and len(known) == len(firsts) else None


def release_wait(first: Optional[str], latest: Optional[str]) -> Optional[Wait]:
    """変更を含む最初の Release `first` が出たか。`latest` は出ている最も新しいバージョン。"""
    if first is not None:
        return None
    return held_until(RELEASE, f"変更を含む Release がまだ無い。出ているバージョン: {'なし' if latest is None else latest}")


def _older(version: Optional[str], first: str) -> bool:
    """`version` が `first` より古いか、読めないか。"""
    if version is None or not version_decide.is_version(version):
        return True
    return bool(version_decide.parse(version) < version_decide.parse(first))


def version_wait(first: Optional[str], latest: Optional[str], used: Mapping[str, Optional[str]]) -> Optional[Wait]:
    """`release_wait` に加えて、使っている NDF `used`（入っている NDF と動いている会話の名前 → バージョン。読めなければ None）が
    どれも `first` 以上か。会話は始めたときのバージョンの Skill と hook を使い続けるので、入っている NDF だけでは決めない。"""
    shown = "・".join(f"{name} {'不明' if v is None else v}" for name, v in used.items())
    unreleased = release_wait(first, latest)
    if unreleased is not None:
        return {**unreleased, "note": f"{unreleased['note']}。今のバージョン: {shown}"}
    assert first is not None
    if not any(_older(v, first) for v in used.values()):
        return None
    return held_until(ARRIVAL, f"変更を含む {first} は出ている。今のバージョン: {shown}。古い会話は、始め直すと新しくなる")


def commit_in(value: str) -> Optional[str]:
    """ヘッダーの値 `value` の中のコミットの番号（最も長いもの）。無ければ None。"""
    return max(_COMMIT.findall(value.lower()), key=len, default=None)


def commit_wait(running: str, contained: bool) -> Optional[Wait]:
    """環境で動いているコミット `running` が変更のマージのコミットを含むか（`contained`）。"""
    if contained:
        return None
    return held_until(ARRIVAL, f"環境で動いているコミット {running[:10]} は、変更のマージのコミットを含まない")
