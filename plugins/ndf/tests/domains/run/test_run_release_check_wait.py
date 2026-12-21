"""`ndf.domains.run.release`: 本番ブランチを戻す PR が、待機か実行中の必須のチェックで断られたら待って送り直す（#6822）。"""

from __future__ import annotations

from types import SimpleNamespace

import git_sandbox
import pytest

from ndf.adapters.github_merge import MergeOutcome
from ndf.core import places
from ndf.domains.run import check_waits
from ndf.domains.run import release as run_release

from .test_run_release import _approved, _develop_to_main, made  # noqa: F401 fixture も持ち込む


@pytest.mark.parametrize("why", ['Required status check "test" is queued.', 'Required status check "test" has failed.'])
def test_6822_sync_refused_for_a_queued_required_check_waits_and_is_sent_again(
    made: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    why: str,
) -> None:
    """戻す PR の先頭（main の先頭）の push の `test` が待機で断られたら、終わるのを待って送り直す。待つ間は理由を残す。
    ほかの理由（落ちたチェック）なら、今までどおり PR を示して止まる。"""
    _develop_to_main(made)
    # 戻す PR のマージを送るまでは main の push の `test` が見えず（マージの前の CI の待ちは通る）、送った後に待機で見える
    queued, shown, real_merge, real_runs = [None], [], made.hub.merge, made.hub.check_runs
    pending = ("test",) if "queued" in why else ()

    def merge(number: int, expect_head: str, method: str | None = None) -> MergeOutcome:
        if made.hub.pull(number).head_ref == "main" and queued[0] is not False:
            queued[0] = True
            made.hub.merges.append(number)
            return MergeOutcome(False, "not_ci", why, expect_head, pending=pending)
        return real_merge(number, expect_head, method)

    def check_runs(sha: str) -> list[dict]:
        push = {"id": 2, "name": "test", "status": "queued", "conclusion": None, "started_at": "2026-12-12T00:00:00Z", "completed_at": None}
        return real_runs(sha) + ([push] if queued[0] and sha == made.hub._tip("main") else [])

    def sleep(_: float) -> None:  # 待つ間に `ndf supervisor --status` が読む理由を写し、push の `test` を終わらせる
        shown.append(check_waits.checks_waiting(places.resolve("ndf-run", made.work), check_waits.RELEASE))
        queued[0] = False

    monkeypatch.setattr(made.hub, "merge", merge)
    monkeypatch.setattr(made.hub, "check_runs", check_runs)
    monkeypatch.setattr(run_release.time, "sleep", sleep)
    if not pending:
        with pytest.raises(run_release.ReleaseError, match="main を develop へ戻せない.*/pull/10.*has failed"):
            _approved(made)
        assert shown == []
        return
    assert _approved(made)["version"] == "1.2.4"
    git_sandbox.sh(made.origin, "merge-base", "--is-ancestor", "main", "develop")
    assert made.hub.merges[-2:] == [10, 10]  # 断られた後に、同じ PR を送り直した
    assert shown and shown[0] is not None and "test" in shown[0]["reason"]
    assert check_waits.checks_waiting(places.resolve("ndf-run", made.work), check_waits.RELEASE) is None
