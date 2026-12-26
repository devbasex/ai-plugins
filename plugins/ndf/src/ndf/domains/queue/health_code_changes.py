"""健全さの見張りの見るもの `code-changes`（#7203）: 境の値以上の PR が変えた（変更が集まる）、コードのファイルの数。"""

from __future__ import annotations

from ndf.domains.queue import hot_code
from ndf.domains.queue.health import Asked, Reading


def measure_health(asked: Asked) -> Reading:
    hot = hot_code.count_hot(asked.main)
    return hot_code.reading_of(asked, hot, hot.pulls, "を変えた PR（本）")
