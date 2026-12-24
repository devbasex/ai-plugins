"""GitHub の一時的な失敗（5xx）でも、`ndf run --release` が続きからバージョンを出す（#6622。偽の GitHub）。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import git_sandbox
import pytest

from ndf.adapters import github
from ndf.adapters.github_merge import MergeOutcome
from ndf.domains.run import release as run_release

from . import test_run_release

made = test_run_release.made  # 1.2.3 を出した後のリポジトリと偽の GitHub
UNAVAILABLE = github.GitHubError("Service Unavailable", 503)


def _flaky(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, name: str, failures: int, after: bool = False) -> list[float]:
    """偽の GitHub の `name` を、始めの `failures` 回だけ 503 で落とす（`after` なら行った後で応答だけを落とす）。待った秒を返す（実際には待たない）。"""
    waits: list[float] = []
    monkeypatch.setattr(run_release.time, "sleep", waits.append)
    real, left = getattr(made.hub, name), [failures]

    def flaky(*args: Any, **kwargs: Any) -> Any:
        if left[0] > 0 and not after:
            left[0] -= 1
            raise UNAVAILABLE
        got = real(*args, **kwargs)
        if left[0] > 0:
            left[0] -= 1
            raise UNAVAILABLE
        return got

    monkeypatch.setattr(made.hub, name, flaky)
    return waits


def test_issue_6622_版上げの途中の読み取りが_5xx_で落ちても_間を置いてやり直し続きからバージョンを出す(
    made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    waits = _flaky(made, monkeypatch, "pull", 2)  # 2026-12-20 の版上げは GET /pulls/<番号> の 503 で落ちた
    assert run_release.release("patch", made.work)["release"].endswith("sample--v1.2.4")
    interval = run_release.limits.value(run_release.transient.LIMIT, "interval")
    assert waits == [interval, interval]
    # 2 回目の 503 は偽の GitHub がマージの要求を受けて PR を読む所で返り、マージはされていないので送り直す
    assert [(p.head_ref, p.merged) for p in made.hub.prs] == [("release/v1.2.4", True)]


@pytest.mark.parametrize("name", ["rest", "merge"])
def test_issue_6622_書き込みの後に_5xx_が返っても_PR_とリリースを二重に作らない(
    made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """PR の作成（`rest` の POST /pulls）かマージの応答だけが失われても、GitHub を読み直して続きから進む。"""
    real_merge = made.hub.merge

    def merge_with_tag(number: int, *args: Any, **kwargs: Any) -> MergeOutcome:  # CD は Release と一緒にタグも作る
        got = real_merge(number, *args, **kwargs)
        git_sandbox.sh(made.origin, "tag", f"sample--v{made.hub.pull(number).head_ref.removeprefix('release/v')}", "main")
        return got

    monkeypatch.setattr(made.hub, "merge", merge_with_tag)
    real_rest = made.hub.rest
    waits = _flaky(made, monkeypatch, name, 1, after=True)
    if name == "rest":  # 落とすのは PR の作成の応答だけ（読み取りは落とさない）
        lost = made.hub.rest
        monkeypatch.setattr(
            made.hub, "rest", lambda method, path, *rest: (lost if path.endswith("/pulls") else real_rest)(method, path, *rest)
        )
    got = run_release.release("patch", made.work)
    assert (got["version"], len(waits)) == ("1.2.4", 1)
    assert [(p.head_ref, p.merged) for p in made.hub.prs] == [("release/v1.2.4", True)]
    assert made.hub.released == {"sample--v1.2.3", "sample--v1.2.4"}
    assert made.hub.merges == [9]


@pytest.mark.parametrize("stop", ["approval", "unprocessable"])
def test_issue_6622_承認の待ちと_5xx_でない失敗はやり直さずに返る(
    made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, stop: str
) -> None:
    waits: list[float] = []
    monkeypatch.setattr(run_release.time, "sleep", waits.append)
    if stop == "approval":
        test_run_release._develop_to_main(made, "production")
        with pytest.raises(run_release.ApprovalWaiting):
            run_release.release("patch", made.work)
    else:
        monkeypatch.setattr(made.hub, "pull", lambda _number: (_ for _ in ()).throw(github.GitHubError("Unprocessable", 422)))
        with pytest.raises(github.GitHubError, match="Unprocessable"):
            run_release.release("patch", made.work)
    assert (waits, made.hub.merges, len(made.hub.created)) == ([], [], 1)


def test_issue_6622_回数を使い切った_5xx_は最後の失敗を上げる(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = int(run_release.limits.value(run_release.transient.LIMIT, "attempts"))
    waits = _flaky(made, monkeypatch, "pull", attempts)
    with pytest.raises(github.GitHubError) as failed:
        run_release.release("patch", made.work)
    assert failed.value.status == 503 and len(waits) == attempts - 1
    assert [(p.head_ref, p.merged) for p in made.hub.prs] == [("release/v1.2.4", False)]  # PR は 1 本のまま、マージしていない
