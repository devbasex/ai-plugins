"""棚卸しの AI が返した見積の段階を、記録（estimates.json）へ書く（#8166）。

AI は段階と根拠だけを返し、要約値はスクリプトが添える。形・尺度・実害の目安の帯の確かめは `ndf issues rank --scores` と同じ（`model.parse_estimate`）で、
合わない見積は書かずに理由を返す。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any, NamedTuple

from ndf.domains.backlog import model, state


class Kept(NamedTuple):
    """記録へ書いた番号と、書かなかった理由。"""

    numbers: list[int]
    refused: list[str]


def read_estimates(sd: Path) -> dict[str, Any]:
    """見積の記録（番号の文字列 → 見積）。"""
    return dict(state.read(sd, "backlog-estimates", {}))


def keep_estimates(
    sd: Path, given: Iterable[Mapping[str, Any]], digests: Mapping[int, str], cfg: model.Config, shown: Callable[[int], str]
) -> Kept:
    """AI の見積 `given` のうち、`digests`（段階を求めた番号 → AI に渡した時点の要約値）にあるものを記録へ書く。"""
    kept: dict[str, Any] = {}
    refused: list[str] = []
    for raw in given:
        number = raw["number"]
        if number not in digests:
            refused.append(f"{shown(number)} には見積を求めていない")
            continue
        row = {**raw, "digest": digests[number]}
        try:
            model.parse_estimate(row, cfg, given=True, shown=shown)
        except model.EstimateError as exc:
            refused.append(str(exc))
            continue
        kept[str(number)] = row
    if kept:
        state.write(sd, "backlog-estimates", {**read_estimates(sd), **kept})
    return Kept(sorted(map(int, kept)), refused)
