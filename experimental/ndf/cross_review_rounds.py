#!/usr/bin/env python3
"""cross-review のラウンドの実績の集計（実験版。#5120 の決定 1・5）。

過去の状態ファイルから PR と区分の組ごとの総ラウンド数を数え、設計書の決定 1 の規則に当てて、
`design_rounds`・`code_rounds`・`extension_rounds` を据え置くか動かすかを表で出す。単体テストは持たず、手元で打って確かめる。

    uv run --frozen --project . --all-extras python experimental/ndf/cross_review_rounds.py /tmp/ndf-rounds-example/.ndf/cross-review

リポジトリのルートで打つ。最後のパスは、状態ファイルを置いた場所に合わせて変える（置き場は空白で区切って 1 つ以上渡せる）。

置き場は `<owner>/<repo>/pr-<番号>/cross-review-pr<番号>-state.json` を持つディレクトリ。複数渡すと 1 つの標本に結合して規則を当てる。
状態ファイルを読むだけで、ロックを取らず書かない。
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path
from typing import NamedTuple, Sequence

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "plugins" / "ndf" / "src"))

from ndf.contracts import limits  # noqa: E402
from ndf.domains.crossreview import rounds_decide, settings, store  # noqa: E402

# 規則の下限（設計書の決定 1）。契約には置かない（読むのはこのスクリプトだけ）
MIN_SAMPLES = 30
COUNTED = ("converged", "signed_off", "max_rounds")
CARRIED = ".carried-"


class Group(NamedTuple):
    repo: str
    pr: int
    pool: str
    has_sections: bool
    normal: int
    extension: int
    verdict: str


class Collected(NamedTuple):
    groups: list[Group]
    skipped: int


def percentile(values: Sequence[int], q: float) -> int:
    """最近順位法。小さい順に並べ、順位 `ceil(q × 件数)` の値。空は `ValueError`。"""
    if not values:
        raise ValueError("values が空")
    ordered = sorted(values)
    return ordered[max(1, math.ceil(q * len(ordered))) - 1]


def collect(root: Path) -> Collected:
    """1 つの置き場の状態ファイルを読み、PR と区分の組ごとに数える。読めない PR は数えず `skipped` に足す。"""
    groups: list[Group] = []
    skipped = 0
    for path in sorted(root.glob("*/*/pr-*/cross-review-pr*-state.json")):
        if CARRIED in path.parent.name:
            continue
        repo = f"{path.parent.parent.parent.name}/{path.parent.parent.name}"
        data: dict = {}
        try:
            data = store.read_object(path)
            reason = store.progress_broken(data)
        except store.StateBroken as exc:
            reason = str(exc)
        if reason:
            skipped += 1
            print(f"数えなかった: {path}: {reason}", file=sys.stderr)
            continue
        rows = [r for r in data.get(store.ROUNDS, []) if isinstance(r, dict)]
        sections = bool(data.get(store.REVIEWED))
        pr = int(path.parent.name.removeprefix("pr-"))
        for pool in dict.fromkeys(rounds_decide.pool_of(r) for r in rows):
            mine = [r for r in rows if rounds_decide.pool_of(r) == pool]
            extension = sum(1 for r in mine if rounds_decide.kind_of(r) == rounds_decide.EXTENSION)
            groups.append(Group(repo, pr, pool, sections, len(mine) - extension, extension, str(mine[-1].get("verdict"))))
    return Collected(groups, skipped)


def _p90(values: Sequence[int]) -> str:
    return str(percentile(values, 0.9)) if values else "該当なし"


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description="cross-review のラウンドの実績を数えて、決定 1 の規則に当てる")
    parser.add_argument("roots", nargs="+", type=Path, help="`.ndf/cross-review` の置き場（1 つ以上）")
    args = parser.parse_args(list(argv))
    missing = [p for p in args.roots if not p.is_dir()]
    if missing:
        print("置き場が無い: " + "、".join(str(p) for p in missing), file=sys.stderr)
        return 2
    groups: list[Group] = []
    skipped = 0
    for root in args.roots:
        found = collect(root)
        groups += found.groups
        skipped += found.skipped
    counted = [g for g in groups if g.verdict in COUNTED]
    design = [g for g in counted if g.has_sections]
    code = [g for g in counted if not g.has_sections]
    used = [g.extension for g in counted if g.extension >= 1]
    total = {"設計側": [g.normal + g.extension for g in design], "実装側": [g.normal + g.extension for g in code]}

    ext_move = len(used) >= MIN_SAMPLES
    # 延長を据え置くときは、今の既定の延長枠（契約の値）を通常枠から引く（決定 1: 通常枠 = 総ラウンド数の 90 パーセンタイル − 採る延長枠）
    ext_value = percentile(used, 0.9) if ext_move else int(limits.value(settings.EXTENSION_ROUNDS, "count"))

    def normal_rule(side: str) -> str:
        values = total[side]
        if len(values) < MIN_SAMPLES:
            return f"据え置く（件数 {len(values)} が下限 {MIN_SAMPLES} 未満）"
        return f"動かす → {max(1, percentile(values, 0.9) - ext_value)}"

    print("| 見る値 | 設計側 | 実装側 |")
    print("| --- | --- | --- |")
    print(f"| 件数（収束・責了・最後が上限） | {len(design)} | {len(code)} |")
    print(f"| 延長ラウンドを 1 回以上使った組 | {sum(1 for g in design if g.extension)} | {sum(1 for g in code if g.extension)} |")
    print(f"| 総ラウンド数の 90 パーセンタイル | {_p90(total['設計側'])} | {_p90(total['実装側'])} |")
    print(f"| 通常ラウンド（`design_rounds`・`code_rounds`）の規則 | {normal_rule('設計側')} | {normal_rule('実装側')} |")
    print()
    print("| 見る値 | 両側を合わせた値 |")
    print("| --- | --- |")
    print(f"| 延長を使った組の数 | {len(used)} |")
    print(f"| 延長ラウンド数の 90 パーセンタイル | {_p90(used)} |")
    ext_rule = (
        f"動かす → {ext_value}" if ext_move else f"据え置く → {ext_value}（延長を使った組 {len(used)} が下限 {MIN_SAMPLES} 未満。今の既定）"
    )
    print(f"| 延長ラウンド（`extension_rounds`）の規則 | {ext_rule} |")
    print(f"| 記録が読めず数えなかった PR | {skipped} |")
    print()
    print("注: 設計側・実装側は `reviewed_sections` が空でなければ設計側とみなす代わりの目安（状態ファイルは起動の目的を記録しない）。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
