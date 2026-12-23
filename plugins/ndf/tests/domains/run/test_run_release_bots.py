"""版上げの PR でも、承認を数える bot（`approval.bots`）は PR の宛て先のブランチの設定から読む（#7047）。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import git_sandbox
import pytest

from ndf.domains.run import release as run_release

from . import test_run_release

made = test_run_release.made  # 1.2.3 を出した後に #5 が入ったリポジトリと偽の GitHub

BOT = "github-actions[bot]"


@pytest.fixture
def approved_by_bot(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """版上げの PR の先頭を bot だけが承認し、GitHub の求めるレビューは足りている。"""
    review = {"state": "APPROVED", "user": {"login": BOT}, "commit_id": "a" * 40, "submitted_at": "t"}
    monkeypatch.setattr(made.hub, "reviews", lambda _number: [review])
    monkeypatch.setattr(made.hub, "permission", lambda _login: "none")
    made.hub.decision = "APPROVED"
    return made


def _set_approval(made: SimpleNamespace, approval: dict) -> None:
    path = made.work / ".ndf/project.json"
    project = json.loads(path.read_text())
    project["branch_strategy"]["approval"] = {"target": "release_pr", **approval}
    path.write_text(json.dumps(project))


def test_bot_declared_on_the_target_branch_is_counted(approved_by_bot: SimpleNamespace) -> None:
    made = approved_by_bot
    _set_approval(made, {"via": "review", "bots": [BOT]})
    git_sandbox.sh(made.work, "commit", "-qam", "bot を足す")
    git_sandbox.sh(made.work, "push", "-q", "origin", "main")
    _set_approval(made, {"via": "review"})  # develop の側には無くても、main の設定が決める
    test_run_release._develop_to_main(made, "production")
    assert run_release.release("patch", made.work)["version"] == "1.2.4"


def test_bot_declared_only_on_the_source_branch_is_not_counted(approved_by_bot: SimpleNamespace) -> None:
    made = approved_by_bot
    _set_approval(made, {"via": "review", "bots": [BOT]})
    test_run_release._develop_to_main(made, "production")
    with pytest.raises(run_release.ApprovalWaiting) as waiting:
        run_release.release("patch", made.work)
    assert "bots" not in waiting.value.approval["on_github"] and made.hub.merges == []
