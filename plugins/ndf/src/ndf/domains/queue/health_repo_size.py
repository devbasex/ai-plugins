"""健全さの見張りの見るもの `repo-size`（#7203）: リポジトリの大きさ。

値は、ベースブランチの先頭が追跡するファイルの大きさの合計（MB）。clone の `.git` の大きさはマシンごとに違い、ファイルを消しても減らないので、
値には入れず根拠にだけ載せる。
"""

from __future__ import annotations

from collections import Counter

from ndf.adapters import git_untracked
from ndf.domains.queue import debt_run
from ndf.domains.queue.health import MOST_PARTS, Asked, Reading
from ndf.domains.queue.health_git_cleanup import KIB_PER_MB, object_counts

BYTES_PER_MB = KIB_PER_MB * 1024


def measure_health(asked: Asked) -> Reading:
    """追跡するファイルの合計と、根のすぐ下のディレクトリごとの大きさを測る。"""
    base = debt_run.patrol_base(asked.main)
    sizes = git_untracked.file_sizes(base.git, base.head)
    folders: Counter[str] = Counter()
    for path, size in sizes.items():
        folder, inside, _ = path.partition("/")
        folders[f"`{folder}/`" if inside else "根のファイル"] += size
    packed = int(object_counts(base.git)["size-pack"]) / KIB_PER_MB
    return Reading(
        sum(sizes.values()) / BYTES_PER_MB,
        (f"追跡するファイル {len(sizes):,} 個", f"clone の履歴（パック）の大きさ {packed:,.1f} MB"),
        parts={f"{name} の大きさ（MB）": size / BYTES_PER_MB for name, size in folders.most_common(MOST_PARTS)},
    )
