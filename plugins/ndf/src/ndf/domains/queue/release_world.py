"""`ndf supervisor` の外の口（`world.World`）のうち、版上げを起動し、その結果と状態を読む口（`release`・`release_run`。#7229）。`World` が継ぐ。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from ndf.domains.queue import release_run
from ndf.domains.queue.shape import APPROVE_OPTION, by_option
from ndf.domains.run import lock, release, release_approval, release_held, release_hold, release_sync

# バージョンを出す `ndf run --release` を起動したときの、このプロセスの起動の表のキー
RELEASE = 0


class ReleaseOps:
    """版上げの起動と、結果・残り・ロックの読み取り。"""

    def release(self: Any, main: str, level: str, approve: bool = False, by: Optional[str] = None) -> None:
        """版上げを起動する。`approve` なら、人（名前は `by`）が承認した版上げの PR の続きを進める。動いていれば 2 本目を起動しない。"""
        if self.releasing(main):
            return
        folder = self._run_folder(main)
        with release_run.outputs(folder) as (out, err):
            self._start(main, RELEASE, "--release", level, *([APPROVE_OPTION] if approve else []), *by_option(by), out=out, err=err)

    def releasing(self: Any, main: str) -> bool:
        return self._alive(main, RELEASE)

    def hold_for_release(self: Any, main: str) -> None:
        """承認した版上げの PR と衝突する PR のマージを止める（`release_hold`。#7754）。"""
        folder = self._run_folder(main)
        release_hold.hold_approved(folder, release_held.held_record(folder / release_held.APPROVAL_FILE))

    def lift_for_release(self: Any, main: str) -> None:
        """計画が書いた、版上げのためのマージの止めを外す。"""
        release_hold.lift(self._run_folder(main))

    def release_result(self: Any, main: str) -> dict[str, Any]:
        """終わった版上げの結果（`release_run.ended_release`）。"""
        return release_run.ended_release(self._run_folder(main))

    def waiting_release(self: Any, main: str) -> Optional[dict[str, Any]]:
        """手で打った版上げの承認待ち（`release_run.waiting_by_hand`）。版上げの PR が外でマージされたか閉じられていれば None（#6475）。"""
        got = release_run.waiting_by_hand(self._run_folder(main), release_held.APPROVAL_FILE)
        if got is None or self.pull_ended(main, str(got["approval"]["pr"])) is not None:
            return None
        return got

    def asked_release_head(self: Any, main: str) -> Optional[str]:
        """版上げの承認を待つ記録の先頭のコミット（`release_held.asked_head`。#7740）。"""
        return release_held.asked_head(self._run_folder(main))

    def release_left(self: Any, main: str) -> list[str]:
        """出した版上げの残りの工程（`release.remaining`。済んでいれば空。#6384）。"""
        return release.remaining(Path(main))

    def forget_stopped_release(self: Any, main: str) -> None:
        """戻す所で止まった版上げの記録を消す。次の版上げの指示は、新しい版上げになる（`release_sync`。#6822）。"""
        release_sync.forget_unsynced(self._run_folder(main))

    def release_busy(self: Any, main: str) -> bool:
        """版上げのロックを、ほかのマシンか同じマシンの別のプロセスが持っているか（`lock.release_busy`。#6648）。"""
        return lock.release_busy(Path(main))

    def release_pending(self: Any, main: str) -> bool:
        """出していない変更があるか（`release.pending`。#6648）。"""
        return release.pending(Path(main))

    def next_versions(self: Any, main: str) -> dict[str, str]:
        """バージョン種別ごとの、次に出るバージョン。"""
        return release.next_versions(Path(main))

    def require_release_approval(self: Any, main: str) -> None:
        """次の版上げに、設定によらず人の承認を求める（`release.ask_approval`。#7037）。"""
        release.ask_approval(self._run_folder(main))

    def withdraw_release(self: Any, main: str, pull: str) -> None:
        """変更要求の付いた、承認を待つ版上げを取り下げる（`release_approval.withdraw`。#7280）。"""
        release_approval.withdraw(self._hub(main), self._run_folder(main), pull)
