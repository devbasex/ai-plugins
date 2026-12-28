"""版上げ（`ndf run --release`）の部品が共通で使う、1 回のリリースの値（`Run`）と、停止理由を持つ例外。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import git, github
from ndf.core import branch_strategy, places
from ndf.domains.release import names_decide, version_store
from ndf.domains.run import lock, on_github, release_progress, trackers


class ReleaseError(Exception):
    """バージョンを出せなかった。原因を直して同じコマンドを実行し直すと、続きから進む。"""


class ApprovalWaiting(ReleaseError):
    """版上げの PR の本番へのマージの承認を待つ。`approval` は何を承認するかと読む材料、`refused` は渡された承認を受けなかった理由。"""

    def __init__(self, approval: dict[str, Any], refused: Optional[str] = None):
        github_note = approval.get(on_github.KEY)
        where = approval["pr"] or approval.get("commit")  # PR を作らない形は、タグを作るコミットを挙げる
        waits = f"{approval['what']}の承認を待っている: {where}" if github_note is None else github_note["how"]
        super().__init__(waits if refused is None else f"{refused}。{waits}")
        self.approval = approval


@dataclass(frozen=True)
class Run:
    """1 回のリリースで使うもの。`tip` は版上げの PR の元になるブランチの先頭、`source` はその元になるブランチ、`target` は PR の宛て先、`unit` はバージョンを上げるユニット、`held` は版上げのロック（読むだけなら None）。

    元と宛て先はリリース方式（`release_strategy`）が決める（`branch_strategy.route_of`。`merge_base_branch` と `release_branch` は
    base → production、ほかは production → production）。`release_branch` の経路の元は、選んだスプリントを集める本番ブランチだが、
    `ndf run` は Issue の PR を base へ入れるので、base の先頭を元にする（#6009）。"""

    git: git.Git
    hub: github.GitHub
    remote: str
    tip: str
    source: str
    target: str
    strategy: branch_strategy.Strategy
    unit: version_store.Unit
    held: Optional[lock.Held]
    pulls: Optional[tuple[int, ...]] = None  # 含む PR の番号を先に決めた形（`_release_stable`）だけが持つ

    def keep_lock(self) -> None:
        """版上げのロックの期限を延ばす（`extend_lock`）。"""
        extend_lock(self.held)

    @property
    def formats(self) -> names_decide.NameFormats:
        return names_decide.formats_of(self.strategy.section["release"])

    def store(self, root: Path) -> version_store.VersionStore:
        return version_store.load(root, self.strategy, self.hub.repo)


def extend_lock(held: Optional[lock.Held]) -> None:
    """版上げのロック `held` の期限を延ばす（読むだけで None なら何もしない）。一時の失敗なら期限が切れるまでやり直して待つ（`Held.keep`。#7457）。
    別のマシンに取り直されていれば、延ばせなければ、続けずに止まる。"""
    if held is None:
        return
    try:
        kept = held.keep()
    except (lock.LockError, git.GitError) as exc:
        raise ReleaseError(f"版上げのロックを延ばせないので進めない: {exc}") from exc
    if not kept:
        raise ReleaseError("版上げのロックを別のマシンが取り直した（期限が切れていた）。そのマシンが続きを進める")


def at_step(run: Run, step: str, **facts: Any) -> None:
    """版上げのステップが `step` へ進んだことを、`--status` が読む記録に残す。`facts` は分かった `pr`・`version`（`release_progress`）。"""
    release_progress.note_moved(places.resolve("ndf-run", run.git.workdir()), step=step, **facts)


def tracker_of(run: Run) -> trackers.Tracker:
    """Issue の管理先のアダプター（負債の起票・バージョンの確認の Issue・閉じる Issue の読み取り）。"""
    return trackers.open_tracker(Path(run.git.workdir()), lambda: run.hub, run.hub.repo)
