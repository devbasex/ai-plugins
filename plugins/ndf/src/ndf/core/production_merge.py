"""マージ先が自動反映の本番チャネルかの判定の部品（#4409 の決定 2）。

hook（`domains.hooks.strict`）と `ndf ci merge` が同じ規則で判定するために、規則をここだけに置く。
hook は環境が無いときシステムの python3 で動くため、標準ライブラリと標準ライブラリだけで書いた `ndf.identity` だけを読む。
値の意味と呼ぶ側の扱いは #4409 の設計の表「判定の部品が返す値」にある。
"""

from __future__ import annotations

import json
from enum import Enum
from collections.abc import Mapping
from typing import Callable, Optional

from ndf import identity

# 判定に読むマージ先の設定のファイル（リポジトリの根からのパス）
PROJECT_FILE = identity.FIXED_WORDS["ndf_settings_dir"] + "/project.json"
# 未公開環境の定義のファイル（リポジトリの根からのパス。#5037）
ENVIRONMENTS_FILE = identity.FIXED_WORDS["ndf_settings_dir"] + "/environments.json"
# `branch_strategy.release` の届け先の行の並びのキー
DELIVERIES = "deliveries"


class Verdict(str, Enum):
    """マージ先と設定から決まる判定の値。"""

    # マージ先が本番チャネル（`branches.production`）でない
    NOT_PRODUCTION = "not_production"
    # 本番チャネルで、マージした時点で利用者へ届く行がある
    AUTOMATIC = "automatic"
    # 本番チャネルで、届け先の行が手動だけか空（別のリリースの手順で届ける）
    MANUAL = "manual"
    # 本番チャネルで、`deliveries` が無く `cd` が null（ブランチ戦略のプリセットの形）
    UNSET = "unset"
    # 設定を読めない・形が違う
    UNKNOWN = "unknown"


# 承認の証跡が無いときの `ndf ci merge --production-gate` の終え方。stop は承認待ち、defer はマージせずに ok、stale は
# approval_stale（工程が組むプランの値 `progress.invoke.PRODUCTION_GATE` も同じ語を使う）
STOP, DEFER, STALE = "stop", "defer", "stale"
GATES = (STOP, DEFER, STALE)

# 承認が要る値（`ndf ci merge` の扱い。`UNKNOWN` は工程の PR かを見分けられないので求めない。#5133 の決定 5）
_NEEDS_APPROVAL = frozenset({Verdict.AUTOMATIC, Verdict.UNSET})
# 本番へ反映され得る値（承認資料の行と証跡の値。`UNKNOWN` を含む）
_REACHES = frozenset({Verdict.AUTOMATIC, Verdict.UNSET, Verdict.UNKNOWN})


def on_channel(row: object, channel: str) -> bool:
    """届け先の行がチャネルの語 `channel`（`production`・`base`）に当たるか。`channel` の省略・`null` の行はどのチャネルにも当たる。

    届け先の選び方の規則はここだけに置く。`ndf ci merge` と hook の判定、承認資料の届け先（`forms_decide.reaches`）、
    リリース記録の届け先（`production_delivery.production_delivery`）が同じ規則を使う。
    """
    return isinstance(row, Mapping) and row.get("channel") in (None, channel)


def on_production_channel(row: object) -> bool:
    """届け先の行が本番チャネル（`channel` の語 `production`）に当たるか。"""
    return on_channel(row, "production")


def automatic_row(row: object) -> bool:
    """本番に適用される自動反映の行か。"""
    return on_production_channel(row) and isinstance(row, dict) and row.get("kind") != "manual"


def automatic_rows(section: object) -> Verdict:
    """`branch_strategy` のセクションの `release` だけを見た値（マージ先を見ない。hook が使う）。例外を投げない。"""
    release = section.get("release") if isinstance(section, dict) else None
    if not isinstance(release, dict):
        return Verdict.UNKNOWN
    if DELIVERIES in release:
        rows = release[DELIVERIES]
        if not isinstance(rows, list):
            return Verdict.UNKNOWN
        return Verdict.AUTOMATIC if any(automatic_row(r) for r in rows) else Verdict.MANUAL
    if "cd" not in release:
        return Verdict.UNKNOWN
    cd = release["cd"]
    if cd is None:
        return Verdict.UNSET
    return Verdict.AUTOMATIC if isinstance(cd, dict) else Verdict.UNKNOWN


def judge(section: object, base: str) -> Verdict:
    """マージ先 `base` の判定。`branches.production` と違えば `NOT_PRODUCTION`、同じなら `automatic_rows` の値。"""
    branches = section.get("branches") if isinstance(section, dict) else None
    production = branches.get("production") if isinstance(branches, dict) else None
    if not isinstance(production, str) or not production:
        return Verdict.UNKNOWN
    if base != production:
        return Verdict.NOT_PRODUCTION
    return automatic_rows(section)


def start_of(text: Optional[str], default: str) -> Optional[str]:
    """既定ブランチの設定の本文 `text` から、開発の起点の名前を決める。

    ファイルが無い（None）か、`branch_strategy`・`branches`・`base` のどれかの欄が無ければ既定ブランチ `default`。`base` が空でない
    文字列ならその名前。JSON として読めない・`branch_strategy` か `branches` が object でない・`base` が空か文字列でなければ None
    （起点を決められない）。明示された `null` は欄の省略と同じにせず、型の誤りとして None にする。
    """
    if text is None:
        return default
    try:
        data = json.loads(text)
    except ValueError:  # noqa: NDF401 ファイル: 読めない設定は起点を決められないとして None で返し、呼ぶ側が止める
        return None
    if not isinstance(data, dict):
        return None
    held = data
    for key in ("branch_strategy", "branches"):
        if key not in held:
            return default
        held = held[key]
        if not isinstance(held, dict):
            return None
    if "base" not in held:
        return default
    base = held["base"]
    return base if isinstance(base, str) and base else None


def production_of(text: Optional[str]) -> Optional[str]:
    """既定ブランチの設定の本文 `text` の `branch_strategy.branches.production`。ファイル・欄が無い・読めない・空なら None。"""
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError:  # noqa: NDF401 ファイル: 読めない設定は本番の名前を決められないとして None で返す
        return None
    held: object = data
    for key in ("branch_strategy", "branches", "production"):
        held = held.get(key) if isinstance(held, dict) else None
    return held if isinstance(held, str) and held else None


def pr_touches(tip: object, head: object, fork: Callable[[], object]) -> bool:
    """PR が比べる相手のブランチの値を変えるか。相手の先頭 `tip` と PR の head `head` の値が同じなら変えない（`fork` を呼ばない）。

    違うときだけ分岐点の値 `fork()` を読み、head が分岐点と同じなら変えない（head が古いだけ）。分岐点とも違えば変える。
    """
    if tip == head:
        return False
    return fork() != head


def judge_project_text(text: Optional[str], base: str, *, source_repo: str, repo: str) -> Verdict:
    """マージ先のブランチの設定のファイルの本文 `text`（無ければ None）での `judge`。読めなければ `UNKNOWN`。

    本文を読んだリポジトリ `source_repo` が対象のリポジトリ `repo` と違うときも `UNKNOWN`（大文字小文字は区別しない）。
    """
    if source_repo.lower() != repo.lower() or text is None:
        return Verdict.UNKNOWN
    try:
        data = json.loads(text)
    except ValueError:
        return Verdict.UNKNOWN
    return judge(data.get("branch_strategy") if isinstance(data, dict) else None, base)


def needs_approval(v: Verdict, outside: bool = False) -> bool:
    """`ndf ci merge` がマージの前に承認の証跡を求めるか。`outside` は工程の PR と決まらなかったこと（呼ぶ側が決める）。"""
    return v in _NEEDS_APPROVAL and not outside


def reaches_production(v: Verdict) -> bool:
    """承認資料の行と証跡の「本番へ反映されるか」の値。"""
    return v in _REACHES
