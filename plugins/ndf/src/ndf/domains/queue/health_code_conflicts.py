"""健全さの見張りの見るもの `code-conflicts`（#7203）: 境の値以上の Issue で衝突した、コードのファイルの数。"""

from __future__ import annotations

from ndf.domains.queue import hot_code
from ndf.domains.queue.health import Asked, Reading


def measure_health(asked: Asked) -> Reading:
    hot = hot_code.count_hot(asked.main)
    return hot_code.reading_of(asked, hot, hot.conflicts, "で衝突した Issue（件）")
