"""設定の見回りの覚え書き（#7953）: 出した質問とその材料・まだ書いていない回答・聞き直すキー・聞かないキーを、調べの間をまたいで残す。

`ndf run` の記録の保存先の 1 つのファイルに置き、調べの子のプロセスだけが読み書きする。見た時刻・数の並び・作った Issue は、計画のリポジトリの
項目（`ndf.domains.queue.setting_patrol`）が持つ。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.core import json_files
from ndf.core.setting_decisions import Now, Value
from ndf.domains.project import setting_questions as sq
from ndf.domains.queue.setting_patrol_asks import Left

FILE = "setting-patrol.json"


class Rest(StrEnum):
    """前提が変わるまで、キーを聞かない理由。"""

    WITHDRAWN = "taken_back"  # 質問が、回答なしで取り下げられた
    KEPT = "kept"  # 人が「今のままにする」と回答した
    UNSETTLED = "unsettled"  # 聞き直しても、値が決まらない
    MIGRATE = "migrate"  # 人が消してよいと回答した、Issue では消せない名前（外したキーなど）


class Resting(NamedTuple):
    """聞かないキー 1 つ。`facts` は、そのときの前提（事実の名前 → 粗い段階の値）。"""

    why: str
    detail: str
    at: str
    facts: Mapping[str, Any]


class Asked(NamedTuple):
    """出した質問 1 件。`material` は方針と運用の質問の、`gaps` は足りない点の質問の、回答から値を決める材料。
    `by_hand` は、直してよいと回答しても Issue で直せないキー（外したキーと、PC の設定のファイルに残る名前）。`facts` は、質問を出したときの前提。"""

    question: str
    keys: Sequence[str]
    bundled: bool = False
    material: Optional[sq.Material] = None
    gaps: Optional[Mapping[str, sq.Gap]] = None
    by_hand: Sequence[str] = ()
    facts: Mapping[str, Any] = {}


class Answer(NamedTuple):
    """人の回答から決まり、まだ書いていないこと 1 つ。`value` が None なら、設定のキーでない名前を直してよいという回答。

    `same` は、質問を出したときの値と同じか。`digest` は、ブランチ戦略の差分のハッシュ。`facts` は、質問を出したときの前提。"""

    value: Optional[Value]
    ident: str
    said: str
    at: str
    same: bool = False
    digest: Optional[str] = None
    facts: Mapping[str, Any] = {}


class Gap(NamedTuple):
    """人に 1 回だけ聞き直すキー。"""

    left: Left
    at: str


@dataclass
class Book:
    """覚え書きの全体。`seen` は決めてあるキーの、決定の時刻とそのときの前提、`items` は載せた Issue が記録なしで閉じた対応の項目。
    `phase` は段階の質問への回答、`setup` は「NDF の設定を行うか」への回答（`setting_choice` の値か `setting_patrol_round.WITHDRAWN`）、`setup_reason` はその理由、`started` は「行う」の後に質問をまとめて出したか。"""

    asks: dict[str, Asked] = field(default_factory=dict)
    outcomes: dict[str, Answer] = field(default_factory=dict)
    context: dict[str, Left] = field(default_factory=dict)
    gaps: dict[str, Gap] = field(default_factory=dict)
    resting: dict[str, Resting] = field(default_factory=dict)
    seen: dict[str, tuple[str, Mapping[str, Any]]] = field(default_factory=dict)
    items: list[str] = field(default_factory=list)
    phase: Optional[Answer] = None
    setup: Optional[str] = None
    setup_reason: Optional[str] = None
    started: bool = False

    def save(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        json_files.write_json(folder / FILE, dict(vars(self)))


def load_book(folder: Path) -> Book:
    """前の調べの覚え書き。無ければ空。"""
    got = json_files.read_json(folder / FILE)
    if got is None:
        return Book()
    return Book(
        asks={ident: _asked_at(row) for ident, row in got["asks"].items()},
        outcomes={key: _answer_at(row) for key, row in got["outcomes"].items()},
        context={key: _left_at(row) for key, row in got["context"].items()},
        gaps={key: Gap(_left_at(row[0]), row[1]) for key, row in got["gaps"].items()},
        resting={key: Resting(*row) for key, row in got["resting"].items()},
        seen={key: (row[0], row[1]) for key, row in got["seen"].items()},
        items=got["items"],
        phase=None if got["phase"] is None else _answer_at(got["phase"]),
        setup=got["setup"],
        setup_reason=got["setup_reason"],
        started=got["started"],
    )


def same_facts(before: Mapping[str, Any], now: Mapping[str, Any]) -> bool:
    """前提が変わっていないか。どちらかで読めなかった事実は、変わったとみなさない。"""
    return all(before[name] == now[name] for name in before.keys() & now.keys())


def is_since(at: str, than: str) -> bool:
    """日時 `at` が `than` 以後か。決定の記録は秒までなので、秒で比べる。"""
    return datetime.fromisoformat(at) >= datetime.fromisoformat(than).replace(microsecond=0)


# --- JSON から戻す（名前付きの組は、並びとして書かれる） ---


def _now_at(row: Sequence[Any]) -> Now:
    return Now(Value(*row[0]), row[1], row[2])


def _left_at(row: Sequence[Any]) -> Left:
    return Left(_now_at(row[0]), *row[1:])


def _answer_at(row: Sequence[Any]) -> Answer:
    return Answer(None if row[0] is None else Value(*row[0]), *row[1:])


def _asked_at(row: Sequence[Any]) -> Asked:
    question, keys, bundled, material, gaps, by_hand, *facts = row  # 前のバージョンが書いた行には、前提が無い
    return Asked(
        question,
        keys,
        bundled,
        None
        if material is None
        else sq.Material({key: _now_at(one) for key, one in material[0].items()}, *material[1:5], tuple(material[5])),
        None if gaps is None else {key: sq.Gap(_now_at(one[0]), *one[1:]) for key, one in gaps.items()},
        by_hand,
        *facts,
    )
