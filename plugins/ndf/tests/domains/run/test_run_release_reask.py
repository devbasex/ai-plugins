"""版上げの承認を取り直す理由（承認の材料の `reask`。#7774）: 取り直すどの場合にも入り、初めてのリクエストには入らない。"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import git_sandbox
import pytest

from ndf.core import places
from ndf.domains.run import release as run_release
from ndf.domains.run import release_approval

from . import test_run_release, test_run_release_commit, test_run_release_stable

made = test_run_release.made  # 1.2.3 を出した後に #5 が入ったリポジトリと偽の GitHub
stable = test_run_release_stable.stable
tagged = test_run_release_commit.tagged


def _ask(repo: SimpleNamespace, **kwargs: Any) -> dict[str, Any]:
    """版上げを流し、承認を求めて止まったときの材料。"""
    with pytest.raises(run_release.ApprovalWaiting) as waiting:
        run_release.release("patch", repo.work, **kwargs)
    return waiting.value.approval


def _first(made: SimpleNamespace) -> dict[str, Any]:
    run_release.ask_approval(places.resolve("ndf-run", made.work))
    return _ask(made)


def _close(made: SimpleNamespace) -> int:
    """最後の版上げの PR を、人が GitHub の上で閉じる。"""
    pull = made.hub.prs[-1]
    made.hub.prs[-1] = pull._replace(state="closed")
    return int(pull.number)


def _stop_after_approval(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """承認を付けて流した版上げが、承認を記録する前の CI の待ちで落ちる。"""
    with monkeypatch.context() as patched, pytest.raises(run_release.ReleaseError):
        patched.setattr(made.hub, "conclusion", "failure")
        run_release.release("patch", made.work, approve=True)


def test_初めてのリクエストには理由が入らない(made: SimpleNamespace) -> None:
    assert "reask" not in _first(made)


def test_出し終えた後の次のバージョンのリクエストには理由が入らない(made: SimpleNamespace) -> None:
    _first(made)
    run_release.release("patch", made.work, approve=True)
    git_sandbox.sh(made.work, "pull", "-q", "origin", "main")
    git_sandbox.sh(made.work, "commit", "-q", "--allow-empty", "-m", "Merge pull request #7 from o/more")
    git_sandbox.sh(made.work, "push", "-q", "origin", "main")
    assert "reask" not in _first(made)


def test_衝突した版上げの_PR_を閉じて作り直すと_前の番号と承認済みだったことと衝突が分かる(
    made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    add = made.hub.add_pr

    def add_real(version: str, merged: bool) -> Any:
        """PR の先頭を、送った版上げのブランチの本物のコミットにする。"""
        add(version, merged)
        made.hub.prs[-1] = made.hub.prs[-1]._replace(head_sha=made.hub._tip(f"release/v{version}"))
        return made.hub.prs[-1]

    monkeypatch.setattr(made.hub, "add_pr", add_real)
    _first(made)
    _stop_after_approval(made, monkeypatch)
    old = _close(made)
    path = git_sandbox.sh(made.work, "diff", "--name-only", "origin/main", made.hub.prs[-1].head_sha).split()[0]
    text = json.loads((made.work / path).read_text())
    (made.work / path).write_text(json.dumps({"added": 1, **text}))  # バージョンの行と同じ所を変える
    git_sandbox.sh(made.work, "commit", "-qam", "Merge pull request #7 from o/clash")
    git_sandbox.sh(made.work, "push", "-q", "origin", "HEAD:main")
    again = _ask(made)
    new = int(again["pr"].rsplit("/", 1)[1])
    assert new != old and f"#{old} から #{new} に作り直した" in again["reask"]
    assert "main と衝突していて" in again["reask"] and path in again["reask"] and "承認済みだった" in again["reask"]


def test_承認の前に閉じた版上げの_PR_を作り直すと_承認されていなかったことが分かる(made: SimpleNamespace) -> None:
    _first(made)
    _close(made)
    reask = _ask(made)["reask"]
    assert "マージされずに閉じられた" in reask and "まだ承認されていなかった" in reask


def test_変更要求で取り下げた版上げの_PR_を作り直すと_変更要求が理由になる(made: SimpleNamespace) -> None:
    folder = places.resolve("ndf-run", made.work)
    pull = _first(made)["pr"]
    for _ in range(2):  # 途中で落ちてやり直しても同じ結果になる
        release_approval.withdraw(made.hub, folder, pull)
    assert "変更要求が付いたので" in _ask(made, approve=True)["reask"]


def test_承認済みの版上げが同じ先頭のまま承認を求め直すと_承認済みだったことと理由が分かる(
    made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = _first(made)["head"]
    _stop_after_approval(made, monkeypatch)
    again = _ask(made)
    assert again["head"] == head
    assert "変わっていない" in again["reask"] and "承認済みだったが、出し終える前に版上げが止まった" in again["reask"]
    assert _ask(made)["reask"] == again["reask"]  # 回答の前に流し直しても、取り直した理由を失わない


def test_回答の前に同じ先頭で流し直しても理由が入る(made: SimpleNamespace) -> None:
    _first(made)
    assert "まだ承認されていなかった" in _ask(made)["reask"]


def test_先頭が変わったときは_何が起きたかを言葉で書く(made: SimpleNamespace) -> None:
    _first(made)
    number = made.hub.prs[-1].number
    made.hub.prs[-1] = made.hub.prs[-1]._replace(head_sha="c" * 40)
    assert f"承認を求めた後に版上げの PR #{number} の中身が更新され" in _ask(made, approve=True)["reask"]


def test_PR_を作らない形も_取り直す理由が入る(tagged: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    assert "reask" not in _ask(tagged)
    assert "変わっていない" in _ask(tagged)["reask"]
    test_run_release_commit._commit(tagged, monkeypatch, "Merge pull request #7 from o/fix", "2027-01-05T01:03:00+00:00")
    release_approval.withdraw(tagged.hub, places.resolve("ndf-run", tagged.work), "")
    assert "変更要求が付いたので" in _ask(tagged)["reask"]


def test_stable_も_取り直す理由が入る(stable: SimpleNamespace) -> None:
    assert "reask" not in _ask(stable)
    assert "変わっていない" in _ask(stable)["reask"]
    assert "出すコミットを" in _ask(stable, hotfix=[8])["reask"]
