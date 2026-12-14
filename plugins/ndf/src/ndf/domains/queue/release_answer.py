"""人が回答したバージョン種別を、そのバージョンが出るまで計画に持ち続ける（#6089）。

`ndf run --release` を起動しただけでは回答を捨てない。別のマシンの版上げとのロックの取り合いなどで失敗したら同じバージョン種別で
起動し直し、別のプロセスが別のバージョン種別で出したら人へ知らせる。計画の形を変えるだけで、外の操作は持たない。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ndf.domains.queue.events import VERSION
from ndf.domains.queue.shape import RELEASE_ANSWER, RELEASE_HELD, RELEASE_MISMATCH
from ndf.domains.release import version_decide

# 起動した `ndf run --release` の結果（`world.World.release_outcome`）: 動いている・失敗した・ほか（成功・承認待ち・起動していない・分からない）
RUNNING, FAILED, ENDED = "running", "failed", "ended"
# 測った値（`observe.look_repo`）の中の、起動した `ndf run --release` の結果の項目
OUTCOME = "release_outcome"


def follow_releases(state: dict[str, Any], looked: Mapping[str, Any]) -> None:
    """測ったバージョンと、起動した `ndf run --release` の結果から、人の回答を終えるか、起動し直すかを計画へ写す。

    前に測ったバージョンと比べるので、計画の `version` を書き換える `events.note_looked` より先に呼ぶ。測れない回は変えない。"""
    for main, seen in looked["repos"].items():
        entry = state["repos"][main]
        if entry.get(RELEASE_ANSWER) is None or seen["metrics"] is None:
            continue
        known, version = entry.get(VERSION), seen["metrics"].get("version")
        if None not in (known, version) and known != version:
            _settle_version(entry, str(known), str(version))
        elif entry["release"]:  # まだ起動していない
            continue
        elif seen.get(OUTCOME) == FAILED:
            _start_again(entry)
        elif seen.get(OUTCOME) != RUNNING:  # 出すものが無かったなど。結果の分からない版上げは、二重に出さないよう起動し直さない
            entry[RELEASE_ANSWER] = None


def _start_again(entry: dict[str, Any]) -> None:
    entry["release"], entry[RELEASE_HELD] = entry[RELEASE_ANSWER], None


def _settle_version(entry: dict[str, Any], known: str, version: str) -> None:
    """新しいバージョンの幅を回答と比べる。回答より狭い幅で出たなら回答を残して起動し直し、ほかは回答を終える。"""
    answer, got = entry[RELEASE_ANSWER], version_decide.level_between(known, version)
    narrower = got is not None and version_decide.LEVELS.index(got) > version_decide.LEVELS.index(answer)
    if got is not None and got != answer:
        follow = f"続けて {answer} で出す。止めるなら ndf queue --ask「まだ出さない」で回答する" if narrower else "回答した版上げは終える"
        text = f"{answer} で出すという回答と違い、{got} の {version} が出た（前のバージョンは {known}）。{follow}"
        entry[RELEASE_MISMATCH] = {"version": version, "text": text}
    if narrower:
        _start_again(entry)
    else:
        entry["release"], entry[RELEASE_HELD], entry[RELEASE_ANSWER] = None, None, None
