"""健全さの見張りの見るもの `large-files`（#7203）: 境の値（MB）以上の、追跡しているファイルの数。

手で書いたファイルがこの大きさになることはまれなので、生成物かどうかは分けずに数え、外すかは起票した Issue で決める。
"""

from __future__ import annotations

from ndf.adapters import git_untracked
from ndf.domains.queue import debt_run
from ndf.domains.queue.health import Asked, Reading, named_lines
from ndf.domains.queue.health_repo_size import BYTES_PER_MB


def measure_health(asked: Asked) -> Reading:
    """ベースブランチの先頭が追跡するファイルから数える。"""
    base = debt_run.patrol_base(asked.main)
    sizes = {path: size / BYTES_PER_MB for path, size in git_untracked.file_sizes(base.git, base.head).items()}
    large = sorted((p for p, size in sizes.items() if size >= asked.least), key=lambda p: (-sizes[p], p))
    return Reading(len(large), named_lines([f"`{p}`: {sizes[p]:,.1f} MB" for p in large]))
