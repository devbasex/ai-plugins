"""`ndf.domains.run.release`: 本番ブランチを戻す所で止まった版上げの実行し直しは、そのリリースの残りだけを行い、次を始めない（#6822）。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import git_sandbox
import pytest

from ndf.adapters import github
from ndf.adapters.github_merge import MergeOutcome
from ndf.core import places
from ndf.domains.run import check_waits, outcome, release_sync
from ndf.domains.run import release as run_release

from .test_run_release import _approved, _bumps, _develop_to_main, _merge_into_develop, _unversioned, made  # noqa: F401 fixture も持ち込む


def _stopped_at_sync(made: SimpleNamespace) -> None:  # noqa: F811
    """1.2.4 を出した後、戻す PR（#10）のマージを断られて止まり、その後に develop へ #7 が入った。"""
    made.hub.refusal = lambda: None
    with pytest.raises(run_release.ReleaseError, match="main を develop へ戻せない.*/pull/10"):
        _approved(made)
    made.hub.refusal = None
    _merge_into_develop(made, 7)


@pytest.mark.parametrize("merged", [True, False], ids=["sync_merged", "sync_open"])
def test_6822_retyping_a_release_stopped_at_the_sync_completes_it_without_a_new_version(
    made: SimpleNamespace,  # noqa: F811
    merged: bool,
) -> None:
    """戻す PR がマージ済みでも、まだ開いていても、実行し直しは 1.2.4 の完了を返す。その次に打つと 1.2.5 を出す。"""
    _develop_to_main(made)
    _stopped_at_sync(made)
    if merged:
        made.hub.merged_by_hand(10)
    out, note = outcome._release(outcome.ReleaseAsk("patch", False, None), made.work, [])
    assert out["version"] == "1.2.4" and out["pr"].endswith("/pull/9")
    assert release_sync.NEXT in note
    assert made.hub.pull(10).merged and len(_bumps(made)) == 1
    git_sandbox.sh(made.origin, "merge-base", "--is-ancestor", "main", "develop")
    assert _approved(made)["version"] == "1.2.5"


def test_6822_a_release_typed_after_the_stop_was_cleared_starts_a_new_version(made: SimpleNamespace) -> None:  # noqa: F811
    """`ndf supervisor` が失敗と一緒に記録を消した後に打つと、新しいバージョンを出す。"""
    _develop_to_main(made)
    _stopped_at_sync(made)
    made.hub.merged_by_hand(10)
    release_sync.forget_unsynced(places.resolve("ndf-run", made.work))
    assert _approved(made)["version"] == "1.2.5"


def test_6822_the_github_release_left_by_the_stop_is_awaited_before_completing(
    made: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GitHub Release がまだ無ければ、CD が作るのを待ってから完了を返す。"""
    _develop_to_main(made)
    _stopped_at_sync(made)
    made.hub.merged_by_hand(10)
    made.hub.released.discard("sample--v1.2.4")
    monkeypatch.setattr(run_release.time, "sleep", lambda _: made.hub.released.add("sample--v1.2.4"))  # 待つ間に CD が作る
    assert _approved(made)["release"] == "https://example.invalid/sample--v1.2.4"
    assert len(_bumps(made)) == 1


def test_6822_a_deploy_left_by_the_stop_is_confirmed_before_completing(made: SimpleNamespace) -> None:  # noqa: F811
    """デプロイが通るまでは完了にせず、何度実行し直しても次のバージョンを始めない。"""
    _unversioned(made)
    _develop_to_main(made)
    _stopped_at_sync(made)
    made.hub.merged_by_hand(10)
    made.hub.deployed["conclusion"] = "failure"
    for _ in range(2):
        with pytest.raises(run_release.ReleaseError, match="デプロイを確かめられない"):
            _approved(made)
    made.hub.deployed["conclusion"] = "success"
    assert _approved(made)["version"] == "0.0.1"
    assert len(_bumps(made)) == 1


def test_6822_an_issue_not_in_the_completed_version_is_not_recorded_as_released(made: SimpleNamespace) -> None:  # noqa: F811
    """実行し直しに新しい Issue を添えても、終えたバージョンに入っていない Issue は、出したと記録しない。"""
    _develop_to_main(made)
    _stopped_at_sync(made)
    made.hub.merged_by_hand(10)
    late = git_sandbox.sh(made.work, "rev-parse", "HEAD", strip=True)  # 1.2.4 の後に develop へ入った #7
    made.hub.prs.append(made.hub.pull(10)._replace(number=70, merge_sha=late))
    saved: list[dict[str, Any]] = []
    job = SimpleNamespace(number=7, name="#7", data={"pr": 70}, save=lambda **kw: saved.append(kw))
    out, note = outcome._release(outcome.ReleaseAsk("patch", False, None), made.work, [job])
    assert (out["version"], out["left_out"], saved) == ("1.2.4", ["#7"], [])
    assert release_sync.NEXT in note


def test_6822_a_stop_before_the_sync_pull_exists_is_resumed(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """戻す PR を作れずに止まっても、実行し直しは次のバージョンを始めずに戻して終える。"""
    _develop_to_main(made)
    real = made.hub.rest

    def refuse(method: str, path: str, payload: dict | None = None) -> dict:
        if method == "POST" and (payload or {}).get("head") == "main":
            raise github.GitHubError("Forbidden", 403)
        return real(method, path, payload)

    monkeypatch.setattr(made.hub, "rest", refuse)
    with pytest.raises(github.GitHubError, match="Forbidden"):
        _approved(made)
    monkeypatch.setattr(made.hub, "rest", real)
    _merge_into_develop(made, 7)
    assert _approved(made)["version"] == "1.2.4"
    assert len(_bumps(made)) == 1


def _expected_check(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, appears: bool) -> list[Any]:  # noqa: F811
    """戻す PR のマージが「expected」で断られ、先頭に必須の `test` が無い。`appears` なら 2 回目の待ちの後に現れて通る。
    時計は待った秒だけ進む。返すのは待つたびに写した、`ndf supervisor --status` が読む待ち。"""
    shown: list[Any] = []
    clock, listed = [0.0], [True]
    real_merge, real_runs = made.hub.merge, made.hub.check_runs

    def merge(number: int, expect_head: str, method: str | None = None) -> MergeOutcome:
        if made.hub.pull(number).head_ref == "main" and len(shown) < 2:
            listed[0] = False
            made.hub.merges.append(number)
            why = 'Required status check "test" is expected.'
            return MergeOutcome(False, "not_ci", why, expect_head, expected=("test",))
        return real_merge(number, expect_head, method)

    def check_runs(sha: str) -> list[dict]:
        rows = real_runs(sha)
        return rows if listed[0] else [{**row, "name": "deploy"} for row in rows]  # 一覧のほかのチェックは終わっている

    def sleep(seconds: float) -> None:
        clock[0] += seconds
        shown.append(check_waits.checks_waiting(places.resolve("ndf-run", made.work), check_waits.RELEASE))
        listed[0] = appears and len(shown) >= 2

    monkeypatch.setattr(made.hub, "merge", merge)
    monkeypatch.setattr(made.hub, "check_runs", check_runs)
    monkeypatch.setattr("ndf.adapters.ci.check_suite_states", lambda *_: {})
    monkeypatch.setattr(run_release.time, "sleep", sleep)
    monkeypatch.setattr(run_release.time, "monotonic", lambda: clock[0])
    return shown


def test_6822_sync_refused_for_an_expected_check_waits_until_it_appears_and_passes(
    made: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """まだ登録されていない必須のチェックで断られたら、現れて通ってから同じ PR を送り直す。待つ間の理由を残す。"""
    _develop_to_main(made)
    shown = _expected_check(made, monkeypatch, appears=True)
    assert _approved(made)["version"] == "1.2.4"
    assert made.hub.merges[-2:] == [10, 10]
    assert "まだ登録されていない" in shown[0]["reason"]


def test_6822_an_expected_check_that_never_appears_stops_at_the_ci_wait_limit(
    made: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """現れないままなら、CI を待つ時間の上限まで待って、最後の断りを示して止まる。"""
    _develop_to_main(made)
    _expected_check(made, monkeypatch, appears=False)
    with pytest.raises(run_release.ReleaseError, match="main を develop へ戻せない.*is expected"):
        _approved(made)
    assert made.hub.merges.count(10) == 1
    assert run_release.time.monotonic() == run_release.limits.seconds("test-run.ci-wait")


def test_6822_the_sync_waits_for_an_unregistered_check_before_the_merge_is_sent(
    made: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """マージを送る前に読んだ一覧で、ほかのチェックが終わっていて必須の `test` が無くても、失敗にせず現れるのを待つ。"""
    _develop_to_main(made)
    real, waits = made.hub.check_runs, []
    monkeypatch.setattr("ndf.adapters.ci.check_suite_states", lambda *_: {})
    monkeypatch.setattr(
        made.hub,
        "check_runs",
        lambda sha: [{**r, "name": r["name"] if waits or sha != made.hub._tip("main") else "deploy"} for r in real(sha)],
    )
    monkeypatch.setattr(run_release.time, "sleep", waits.append)
    assert _approved(made)["version"] == "1.2.4"
    assert len(waits) == 1


def test_6822_an_expected_check_on_the_bump_pull_still_stops(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """戻す PR でなければ、まだ登録されていない必須のチェックを待たず、今までどおり止まる。"""
    why = 'Required status check "test" is expected.'
    monkeypatch.setattr(made.hub, "merge", lambda *_, **__: MergeOutcome(False, "not_ci", why, "a" * 40, expected=("test",)))
    with pytest.raises(run_release.ReleaseError, match="is expected"):
        run_release.release("patch", made.work)
