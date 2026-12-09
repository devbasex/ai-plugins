"""外のオーガナイザーの下のレーンが、スプリントの PR の作成とマージの時点で、今の値と重なりの知らせを書く（#4304 の決定 12）。

スプリントの PR を作った時点のオーナーは、工程「Pull Request」のステップ `pr`（種類 work）の終わりである。マージした時点は、
PR のマージの記録として数える結果（`plan.run_merged.merge_recorded`。工程「Pull Request」の `pr-merge` かデプロイの `release` の
`metrics.merge` が `merged`・`already`）で、マージを先送りした結果では今の値を変えない。`progress.run` はステップが終わった
あとにここを呼び、書けなかった理由は結果の警告にする（工程は止めない）。保存先とレーンの名前が環境に無い（計画のステートマシンか人が流す）ときは何もしない。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ndf.adapters.git import GitError
from ndf.progress import lane, run, stages
from ndf.progress.plan import external
from ndf.progress.plan import run_merged

PR_STAGE = "pull-request"


def write_lane_values(
    reader: lane.GitReader,
    environ: Mapping[str, str],
    v: run.View,
    stage: stages.StageDef,
    step: stages.StepDef,
    report: Mapping[str, Any],
) -> list[str]:
    """`step` が結果 `report` で終わった時点のレーンの今の値と、重なりの知らせを書く。書けなかった理由を警告の並びで返す。"""
    root, name = external.organizer_dir(environ), external.organizer_lane(environ)
    created = stage.id == PR_STAGE and step.kind == "work"
    if root is None or not name or not (created or run_merged.merge_recorded({"step": step.id, "report": report})):
        return []
    version = environ.get("NDF_VERSION") or lane.ndf_version()
    if version is None:
        return ["NDF のバージョンが読めず、レーンの今の値を外のオーガナイザーへ書けない"]
    try:
        touches = _pr_files(reader) if created else []
        _put_lane_and_notices(root, name, v.machine_id, touches, version)
        return []
    except (OSError, external.ExchangeError, GitError) as exc:
        return [f"外のオーガナイザーへレーンの今の値を書けなかった（{type(exc).__name__}）: {exc}"]


def _pr_files(reader: lane.GitReader) -> list[str]:
    """スプリントの PR が変えたファイル（基のブランチの追跡参照から今の HEAD まで）。"""
    return sorted(reader.git().changed_files(reader.base().ref, "HEAD"))


def _put_lane_and_notices(root: Path, name: str, machine_id: str, touches: list[str], version: str) -> None:
    """今の値を書き、ほかのレーンと重なれば知らせを書く。辞書順で自分が後になる相手は `after_proposed` へ載せて書き直す。"""
    at = datetime.now(UTC).isoformat(timespec="seconds")
    own = external.lane_values(name, machine_id, touches, [], at)
    external.write_lane(root, external.lane_body(own, version))
    found = external.lane_overlaps(own, external.read_other_lanes(root, name))
    for other, files in found:
        detail = f"レーン {name} と {other} の触る場所が重なった: {', '.join(files)}"
        notice = {"kind": "touches_overlap", "lane": name, "with": [other], "files": files, "detail": detail, "at": at}
        external.write_notice(root, external.notice_body(notice, version))
    after = [other for other, _ in found if other < name]
    if after:
        external.write_lane(root, external.lane_body({**own, "after_proposed": after}, version))
