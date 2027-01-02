"""版上げの承認（#7037）: このリポジトリの設定が求めるときと、人が要望で求めたときに、`ndf run --release` が PR のマージの前で止まる。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import git_sandbox
import pytest

from ndf.adapters.github_merge import MergeOutcome
from ndf.core import places
from ndf.domains.queue.world import World
from ndf.domains.run import outcome, release_held
from ndf.domains.run import release as run_release

from . import test_run_release

made = test_run_release.made  # 1.2.3 を出した後に #5 が入ったリポジトリと偽の GitHub
OURS = Path(__file__).resolve().parents[5] / ".ndf/project.json"  # このリポジトリの設定


@pytest.mark.skipif(not OURS.is_file(), reason="プラグインだけを写した実行にはリポジトリの設定が無い")
def test_7037_このリポジトリの設定では_版上げが_PR_のマージの前に承認で止まる(made: SimpleNamespace) -> None:
    ours = json.loads(OURS.read_text(encoding="utf-8"))
    assert ours["phase"] == "initial"  # フェーズは承認を求めないので、止めるのは環境の設定である
    approval = {key: ours["branch_strategy"][key] for key in ("release_strategy", "branches", "deploy_environments", "approval", "merge")}
    project = json.loads((made.work / ".ndf/project.json").read_text())
    project["branch_strategy"] |= approval
    test_run_release._write(made.work, ".ndf/project.json", project)
    git_sandbox.sh(made.work, "commit", "-qam", "Merge pull request #6 from o/faster")
    git_sandbox.sh(made.work, "push", "-q", "origin", "main")
    with pytest.raises(run_release.ApprovalWaiting):
        run_release.release("patch", made.work)
    assert made.hub.merges == []
    assert run_release.release("patch", made.work, approve=True)["version"] == "1.2.4"


def test_7037_要望が承認を求めた版上げは_設定が不要でも承認の前にマージせず_次の版上げには残らない(made: SimpleNamespace) -> None:
    World(1).require_release_approval(str(made.work))
    for _ in range(2):  # 回答が無ければ、流し直しても止まり続ける
        with pytest.raises(run_release.ApprovalWaiting):
            run_release.release("patch", made.work)
    pull = made.hub.prs[0]
    made.hub.prs[0] = pull._replace(head_sha="c" * 40)
    with pytest.raises(run_release.ApprovalWaiting) as again:  # 問うた後に先頭が変われば、承認にしない
        run_release.release("patch", made.work, approve=True)
    assert "変わった" in again.value.approval["reask"] and made.hub.merges == []
    assert again.value.approval["route"]["cause"]["kind"] == "person"  # 設定でなく人の求めの待ち（#7649）
    assert run_release.release("patch", made.work, approve=True)["version"] == "1.2.4"
    git_sandbox.sh(made.work, "pull", "-q", "origin", "main")
    git_sandbox.sh(made.work, "commit", "-q", "--allow-empty", "-m", "Merge pull request #7 from o/more")
    git_sandbox.sh(made.work, "push", "-q", "origin", "main")
    run_release.release("minor", made.work)  # 求めは 1 回の版上げで終わる
    assert len(made.hub.merges) == 2


def test_7037_承認の確認より後に届いた求めは_次の版上げに残る(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    merge = made.hub.merge

    def late(*args: Any, **kwargs: Any) -> MergeOutcome:
        World(1).require_release_approval(str(made.work))
        return merge(*args, **kwargs)

    monkeypatch.setattr(made.hub, "merge", late)
    run_release.release("patch", made.work)
    assert (places.resolve("ndf-run", made.work) / run_release.ASKED_FILE).is_file()


@pytest.mark.parametrize("needed", [True, False])
def test_8168_手での移行が必要なバージョンだけ_版上げの承認の材料の先頭に移行が要るの欄が出る(made: SimpleNamespace, needed: bool) -> None:
    made.hub.bodies[5] = "## 利用者向けの変化\n\n- 速くなる\n" + ("\n## 移行の手順\n\n- 設定を消す\n" if needed else "")
    World(1).require_release_approval(str(made.work))
    with pytest.raises(run_release.ApprovalWaiting) as waiting:
        run_release.release("patch", made.work)
    approval = waiting.value.approval
    premise = next(row["text"] for row in approval["brief"] if row["key"] == "premise")
    if needed:
        assert next(iter(approval.items())) == ("migration", "- 設定を消す（#5）")
        assert premise.startswith("移行が要る:\n- 設定を消す（#5）\n")
    else:
        assert "migration" not in approval and "移行が要る" not in premise


@pytest.mark.parametrize("by", ["山田", None], ids=["名前あり", "名前なし"])
def test_8248_版上げを承認した人の名前は_承認を待つ記録と結果に出し_GitHub_へ書かない(
    made: SimpleNamespace, capsys: pytest.CaptureFixture[str], by: str | None
) -> None:
    World(1).require_release_approval(str(made.work))
    with pytest.raises(run_release.ApprovalWaiting):
        run_release.release("patch", made.work)
    assert outcome.conclude([], [], made.work, outcome.ReleaseAsk("patch", True, None, by=by), None) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    shown = f"回答した人: {by or '名前なし'}"
    assert shown in out["summary"] and shown in out["metrics"]["release"]["last_answer"]
    held = release_held.held_record(places.prepare("ndf-run", made.work) / release_held.APPROVAL_FILE)
    assert held["answered_by"] == by
    assert made.hub.prs and "山田" not in repr(vars(made.hub))
    assert "山田" not in git_sandbox.sh(made.work, "log", "--all", "--format=%an %B")
