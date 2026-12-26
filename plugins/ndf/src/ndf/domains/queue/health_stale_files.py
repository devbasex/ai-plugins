"""健全さの見張りの見るもの `stale-files`（#7203）: 役目の終わったファイルの候補の数。

候補は、境の値（日数）の間どの PR も変えておらず、名前（拡張子を除く）がどのファイルの中にも出てこない、追跡しているファイルである。
作り終えたモックや、使い終えた資料が当たる。候補なので消さず、消すかは起票した Issue で決める。次のものは数えない。

- コード（表 `languages` の `code` が真のもの）: テストのように、名前を書かなくても道具が見つけて動かす
- 名前か、上のディレクトリの名前が `.` で始まるものと、拡張子の無いもの: 道具が決まった名前で読む設定や、`LICENSE` など
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import PurePosixPath

from ndf.adapters import git_untracked
from ndf.domains.queue import debt_run, doc_split_world
from ndf.domains.queue.health import Asked, Reading, named_lines
from ndf.testing.related import code_language


def _can_be_stale(path: str) -> bool:
    file = PurePosixPath(path)
    return bool(file.suffix) and not any(part.startswith(".") for part in file.parts) and code_language(path) is None


def measure_health(asked: Asked) -> Reading:
    """ベースブランチの先頭のファイルから候補を数える。"""
    base = debt_run.patrol_base(asked.main)
    changed = doc_split_world.pull_counts(base.git, base.head, timedelta(days=asked.least).total_seconds())
    old = [p for p in git_untracked.tracked_files(base.git, base.head) if p not in changed and _can_be_stale(p)]
    # 名前の前後が区切りの無い日本語でも見つかるように、語に分けずに全文から探す
    text = base.git.run_bytes("grep", "-h", "-I", "-e", "", base.head) if old else b""
    stale = [p for p in old if PurePosixPath(p).stem.encode() not in text]
    scope = f"{asked.least:g} 日の間変わっていないファイル {len(old)} 個のうち、名前がどのファイルにも出てこないもの"
    return Reading(len(stale), (scope, *named_lines([f"`{p}`" for p in stale])))
