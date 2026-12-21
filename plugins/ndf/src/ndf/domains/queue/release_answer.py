"""人が回答したバージョン種別を、そのバージョンが出るまで計画に持ち続ける（#6089）。

`ndf run --release` を起動しただけでは回答を捨てない。失敗しても回答を残し（起動し直すかは次の判断が決める。`settle`）、別のプロセスが
回答より狭いバージョン種別で出したら、人へ知らせて回答の種別で起動し直す。回答の前に新しいバージョンが出たら、質問を取り下げる（#6874）。計画の形を変えるだけで、外の操作は持たない。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ndf.domains.queue.events import VERSION
from ndf.domains.queue.shape import (
    APPROVED,
    BUSY,
    RELEASE_ANSWER,
    RELEASE_ASK,
    RELEASE_HELD,
    RELEASE_MISMATCH,
    RELEASE_RUN,
    RELEASE_WITHDRAWN,
    UNJUDGED,
    release_state,
)
from ndf.domains.queue.settle_release import NEXT_VERSIONS
from ndf.domains.release import version_decide


def withdraw_asks(state: dict[str, Any], looked: Mapping[str, Any]) -> None:
    """MINOR・MAJOR の質問の前のバージョン（`since`）より新しいバージョンが出ていたら、質問を取り下げる（#6874）。測れない回は変えない。

    質問の材料が、もう出した変更のものになるためである。残った変更でもう一度質問するかは、取り下げを出来事として渡した次の判断が決める。
    待っていた自動の版上げも、判断が決め直すまで起動しない。`events.note_looked` より先に呼ぶ（`since` を読めなかった質問は、計画の
    `version` と比べる）。"""
    for main, seen in looked["repos"].items():
        entry = state["repos"][main]
        ask, version = entry.get(RELEASE_ASK), None if seen["metrics"] is None else seen["metrics"].get("version")
        if ask is None or version is None:
            continue
        since = ask.get("since") or entry.get(VERSION)
        if since in (None, version):
            continue
        versions = sorted(ask[NEXT_VERSIONS].values()) if NEXT_VERSIONS in ask else []  # 前の形の計画の質問は持たない
        entry[RELEASE_WITHDRAWN] = {NEXT_VERSIONS: versions, "version": version, "reasked_at": None}
        entry[RELEASE_ASK] = entry["release"] = entry[RELEASE_HELD] = None
        if release_state(entry) == BUSY:
            entry[RELEASE_RUN] = None
        event = f"{version} が出たので、{since} の後の変更を {ask['level']} で出すかの質問を取り下げた（残った変更で出すかを決め直す）"
        entry[UNJUDGED] = [*entry[UNJUDGED], event]


def follow_releases(state: dict[str, Any], looked: Mapping[str, Any]) -> None:
    """測ったバージョンと、起動した版上げの状態（`RELEASE_RUN`）から、人の回答を終えるか、起動し直すかを計画へ写す。

    前に測ったバージョンと比べるので、計画の `version` を書き換える `events.note_looked` より先に呼ぶ。測れない回は変えない。"""
    for main, seen in looked["repos"].items():
        entry = state["repos"][main]
        if entry.get(RELEASE_ANSWER) is None or seen["metrics"] is None:
            continue
        known, version = entry.get(VERSION), seen["metrics"].get("version")
        if None not in (known, version) and known != version:
            _settle_version(entry, str(known), str(version))
        elif not entry["release"] and release_state(entry) is None:  # 版上げは完了したが、バージョンは出ていない
            entry[RELEASE_ANSWER] = None


def _start_again(entry: dict[str, Any]) -> None:
    entry["release"], entry[RELEASE_HELD] = entry[RELEASE_ANSWER], None


def _settle_version(entry: dict[str, Any], known: str, version: str) -> None:
    """新しいバージョンの種別を回答と比べる。回答より狭い種別で出たなら回答を残して起動し直し、ほかは回答を終える。"""
    answer, got = entry[RELEASE_ANSWER], version_decide.level_between(known, version)
    narrower = got is not None and version_decide.LEVELS.index(got) > version_decide.LEVELS.index(answer)
    if got is not None and got != answer:
        follow = (
            f"続けて {answer} で出す。止めるなら ndf supervisor --ask「まだ出さない」で回答する" if narrower else "回答した版上げは終える"
        )
        text = f"{answer} で出すという回答と違い、{got} の {version} が出た（前のバージョンは {known}）。{follow}"
        entry[RELEASE_MISMATCH] = {"version": version, "text": text}
    if narrower:
        _start_again(entry)
    else:
        entry["release"], entry[RELEASE_HELD], entry[RELEASE_ANSWER] = None, None, None
        if release_state(entry) == APPROVED:  # 続きを起動する前に、人が版上げの PR を直接マージした
            entry[RELEASE_RUN] = None
