"""健全さの見張りの見るもの `git-cleanup`（#7198）: clone の Git の掃除。

値は、まとまっていない（パックに入っていない）オブジェクトの量（MB）。自動の掃除が失敗して `gc.log` を残すと、Git は次からの自動の掃除を
見送るので、量がしきい値の中でも直す。直すのは `git gc` で、未到達のオブジェクトも 1 つのパックにまとめる（`gc.cruftPacks`。まとめないと、
新しい未到達のオブジェクトがばらばらのまま残り、量が減らない）。Git の既定の期限より新しいものは消さない。
"""

from __future__ import annotations

from ndf.adapters.git import Git
from ndf.core import places
from ndf.domains.queue.health import Asked, Reading
from ndf.domains.run import lock

# 自動の掃除が失敗した理由を Git が書くファイル（共通ディレクトリの中）
GC_LOG = "gc.log"
KIB_PER_MB = 1024


def object_counts(git: Git) -> dict[str, str]:
    """`git count-objects -v` の項目 → 値（大きさは KiB）。"""
    return dict(line.split(": ", 1) for line in git.run("count-objects", "-v").splitlines())


def measure_health(asked: Asked) -> Reading:
    """まとまっていないオブジェクトの量と、自動の掃除が止まっているかを測る。"""
    git = Git(asked.main)
    counts = object_counts(git)
    log = places.common_dir(asked.main) / GC_LOG
    failed = log.read_text(encoding="utf-8", errors="replace").strip() if log.is_file() else ""
    evidence = [
        f"マシン {lock.machine()} の clone `{asked.main.name}`",
        f"まとまっていないオブジェクト {counts['count']} 個・パック {counts['packs']} 個",
    ]
    if not failed:
        return Reading(int(counts["size"]) / KIB_PER_MB, tuple(evidence))
    reason = f"自動の掃除が止まっている（{GC_LOG}: {failed.splitlines()[0]}）"
    return Reading(int(counts["size"]) / KIB_PER_MB, (*evidence, reason), reason)


def fix_health(asked: Asked) -> str:
    """`git gc` で掃除する。成功すれば Git が `gc.log` も消す。"""
    Git(asked.main).run("-c", "gc.cruftPacks=true", "gc", "--quiet")
    return "git gc で掃除した"
