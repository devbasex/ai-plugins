"""版番号のファイルを持たない日付と時刻の trunk では、`ndf run --release` が版上げの PR を作らず、確かめたコミットの承認から
タグと GitHub Release を作る（#6982。本物の git と、偽の GitHub）。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import git_sandbox
import pytest

from ndf.core import places
from ndf.domains.queue import release_run
from ndf.domains.run import release as run_release

from . import test_run_release

made = test_run_release.made  # 1.2.3 を出した後に #5 が入ったリポジトリと偽の GitHub

VERSION, TAG = "2027.01.05-0903", "sample--v2027.01.05-0903"


@pytest.fixture
def tagged(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """版番号のファイルを持たない日付と時刻の trunk（運用中）にし、2027-01-05 00:03 UTC のコミットで #6 を入れる。
    偽の GitHub は、Release を作る POST を受けて、その Release を返すようにする。"""
    project = json.loads((made.work / ".ndf/project.json").read_text())
    project["branch_strategy"]["release"] |= {"version_store": {"kind": "none"}, "version_form": "datetime"}
    test_run_release._write(made.work, ".ndf/project.json", {**project, "phase": "production"})
    _commit(made, monkeypatch, "Merge pull request #6 from o/faster", "2027-01-05T00:03:00+00:00")
    made.releases = []
    real = made.hub.rest

    def rest(method: str, path: str, payload: dict | None = None) -> dict:
        if method == "POST" and path == "/repos/o/r/releases":
            made.releases.append(payload)
            made.hub.released.add(payload["tag_name"])
            return {"html_url": f"https://example.invalid/{payload['tag_name']}"}
        return real(method, path, payload)

    monkeypatch.setattr(made.hub, "rest", rest)
    return made


def _commit(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, message: str, committed: str) -> str:
    """`committed`（UTC）の時刻のコミットを main へ送り、その SHA を返す。"""
    monkeypatch.setenv("GIT_COMMITTER_DATE", committed)
    git_sandbox.sh(made.work, "commit", "-qa", "--allow-empty", "-m", message)
    monkeypatch.delenv("GIT_COMMITTER_DATE")
    git_sandbox.sh(made.work, "push", "-q", "origin", "main")
    return git_sandbox.sh(made.work, "rev-parse", "HEAD", strip=True)


def _tag_commit(made: SimpleNamespace, tag: str = TAG) -> str:
    """origin のタグ `tag` のコミット。タグが無ければ空。"""
    if not git_sandbox.sh(made.origin, "tag", "--list", tag, strip=True):
        return ""
    return git_sandbox.sh(made.origin, "rev-parse", f"refs/tags/{tag}^{{commit}}", strip=True)


def test_6982_pins_the_commit_and_asks_without_a_pull(tagged: SimpleNamespace) -> None:
    """PR を作らず、先頭のコミットを固定して承認を求める。材料に前の Release からの変更・対象のコミット・検証環境の結果が出る。承認の前にはタグも Release も作らない。"""
    pinned = git_sandbox.sh(tagged.origin, "rev-parse", "main", strip=True)
    with pytest.raises(run_release.ApprovalWaiting) as asked:
        run_release.release("patch", tagged.work)
    approval = asked.value.approval
    assert tagged.hub.created == [] and tagged.hub.merges == []
    assert (approval["version"], approval["head"]) == (VERSION, pinned)
    assert approval["commit"] == f"https://github.com/o/r/commit/{pinned}"
    assert approval["pulls"] == ["https://github.com/o/r/pull/5", "https://github.com/o/r/pull/6"]
    assert approval["deploys_checked"] and approval["risks"]  # 検証環境で確かめた結果（無ければ無いと書いた行）
    assert _tag_commit(tagged) == "" and tagged.releases == []
    folder = places.resolve("ndf-run", tagged.work)
    assert release_run.waiting_by_hand(folder, run_release.APPROVAL_FILE) == {"level": "patch", "approval": approval}


def test_6982_approval_tags_the_pinned_commit_and_makes_the_release(tagged: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """承認の後に、固定したコミットへタグと GitHub Release を作る。待つ間に main が進んでも対象は変わらず、聞き直さない。"""
    pinned = git_sandbox.sh(tagged.origin, "rev-parse", "main", strip=True)
    with pytest.raises(run_release.ApprovalWaiting):
        run_release.release("patch", tagged.work)
    _commit(tagged, monkeypatch, "Merge pull request #7 from o/more", "2027-01-06T00:00:00+00:00")
    got = run_release.release("patch", tagged.work, approve=True)
    assert got == {"version": VERSION, "pr": "", "release": f"https://example.invalid/{TAG}"}
    assert _tag_commit(tagged) == pinned
    (made,) = tagged.releases
    assert made["tag_name"] == TAG and "速くなる（#5）" in made["body"] and "（#7）" not in made["body"]
    assert tagged.hub.created == []
    assert release_run.waiting_by_hand(places.resolve("ndf-run", tagged.work), run_release.APPROVAL_FILE) is None


def test_6982_failed_required_check_does_not_ask(tagged: SimpleNamespace) -> None:
    tagged.hub.conclusion = "failure"
    with pytest.raises(run_release.ReleaseError, match="CI が通らない") as stopped:
        run_release.release("patch", tagged.work)
    assert not isinstance(stopped.value, run_release.ApprovalWaiting)
    assert release_run.waiting_by_hand(places.resolve("ndf-run", tagged.work), run_release.APPROVAL_FILE) is None
    assert _tag_commit(tagged) == "" and tagged.releases == []


def test_6982_existing_tag_of_the_same_version_is_not_overwritten(tagged: SimpleNamespace) -> None:
    other = git_sandbox.sh(tagged.origin, "rev-parse", "main^", strip=True)
    git_sandbox.sh(tagged.origin, "tag", TAG, other)
    with pytest.raises(run_release.ReleaseError, match="上書きせずに止める"):
        run_release.release("patch", tagged.work, approve=True)
    assert _tag_commit(tagged) == other and tagged.releases == []


def test_6982_initial_phase_makes_the_release_without_asking(tagged: SimpleNamespace) -> None:
    """承認が不要なフェーズでは、チェックが通ればそのままタグと Release を作る（承認を求める所はフェーズが決める）。"""
    project = json.loads((tagged.work / ".ndf/project.json").read_text())
    test_run_release._write(tagged.work, ".ndf/project.json", {**project, "phase": "initial"})
    git_sandbox.sh(tagged.work, "commit", "-qam", "初期開発へ戻す")
    git_sandbox.sh(tagged.work, "push", "-q", "origin", "main")
    got = run_release.release("patch", tagged.work)
    assert got["release"].startswith("https://example.invalid/sample--v") and len(tagged.releases) == 1
    assert _tag_commit(tagged, f"sample--v{got['version']}") == git_sandbox.sh(tagged.origin, "rev-parse", "main", strip=True)
    # 新しい変更が無いまま同じコマンドを実行し直しても、2 つ目の Release を作らずに出した Release を返す
    assert run_release.release("patch", tagged.work) == got
    assert len(tagged.releases) == 1


@pytest.mark.parametrize("phase", ["initial", "production"])
@pytest.mark.parametrize("key,value", [("merge", {"actor": "human"}), ("approval", {"via": "review"})])
def test_6982_human_merge_or_review_approval_stops_without_tagging(
    tagged: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, phase: str, key: str, value: dict
) -> None:
    """人のマージかレビューでの承認を設定したリポジトリでは、フェーズによらず、承認の経路を経ずにタグも Release も作らない。
    設定の規則（R13）を通らない設定がコミットに残っていても、版上げは止まる。"""
    from ndf.core import branch_strategy

    project = json.loads((tagged.work / ".ndf/project.json").read_text())
    project["branch_strategy"][key] |= value
    test_run_release._write(tagged.work, ".ndf/project.json", {**project, "phase": phase})
    git_sandbox.sh(tagged.work, "commit", "-qam", "人の承認の経路にする")
    git_sandbox.sh(tagged.work, "push", "-q", "origin", "main")
    monkeypatch.setattr(branch_strategy, "validate", lambda section: [])  # 実行時の止め方だけを確かめる
    with pytest.raises(run_release.ReleaseError, match="承認の経路を守る") as stopped:
        run_release.release("patch", tagged.work, approve=True)
    assert not isinstance(stopped.value, run_release.ApprovalWaiting)
    assert _tag_commit(tagged) == "" and tagged.releases == []
