"""stable と dev のチャンネルを持つリポジトリの `ndf run --release`: stable の候補・承認の材料・急ぎの直し（#7451。本物の git と、偽の GitHub）。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import git_sandbox
import pytest

from ndf.adapters import ci, github
from ndf.core import branch_strategy, places
from ndf.domains.release import version_decide
from ndf.domains.run import cli as run_cli
from ndf.domains.run import outcome
from ndf.domains.run import release as run_release
from ndf.domains.run import release_approval
from ndf.domains.run import release_ci

from . import test_run_release
from .test_run_release_commit import _tag_commit

made = test_run_release.made  # 偽の GitHub と、版上げの PR で出してきたリポジトリ

LABEL = "重い不具合"
BRANCH = "release/v2.0.1"


def _ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")


@pytest.fixture
def stable(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """2.0.0 を 30 日前に出した後に、#6 が 9 日前、#7 が 8 日前、#8 が 1 日前に入ったリポジトリ（初期開発のフェーズ）。

    dev の番号のタグ 2.0.1-dev.9 と、前の日付と時刻の形のタグもある。"""
    project = json.loads((made.work / ".ndf/project.json").read_text())
    project["branch_strategy"]["release"] |= {
        "version_store": {"kind": "none"},
        "version_form": "channels",
        "cd": None,
        "stable": {"severe_label": LABEL},
    }
    assert branch_strategy.validate(project["branch_strategy"]) == []
    test_run_release._write(made.work, ".ndf/project.json", project)
    made.releases = []
    real = made.hub.rest

    def rest(method: str, path: str, payload: dict | None = None) -> dict:
        if method == "POST" and path == "/repos/o/r/releases":
            made.releases.append(payload)
            made.hub.released.add(payload["tag_name"])
            return {"html_url": f"https://example.invalid/{payload['tag_name']}"}
        return real(method, path, payload)

    def merge(number: int, days: float, name: str, text: str) -> str:
        (made.work / name).write_text(text, encoding="utf-8")
        return commit(f"Merge pull request #{number} from o/work-{number}", days, number)

    def commit(message: str, days: float, number: int | None = None) -> str:
        monkeypatch.setenv("GIT_COMMITTER_DATE", _ago(days))
        git_sandbox.sh(made.work, "add", "-A")
        git_sandbox.sh(made.work, "commit", "-q", "--allow-empty", "-m", message)
        monkeypatch.delenv("GIT_COMMITTER_DATE")
        git_sandbox.sh(made.work, "push", "-q", "origin", "main")
        sha = git_sandbox.sh(made.work, "rev-parse", "HEAD", strip=True)
        if number is not None:
            made.hub.prs.append(github.Pull(number, "closed", True, "a" * 40, "work", "main", "", "clean", "t", "OWNER", sha))
        return sha

    monkeypatch.setattr(made.hub, "rest", rest)
    made.merge, made.commit = merge, commit
    (made.work / "a.txt").write_text("1\n", encoding="utf-8")
    made.shipped = commit("設定をチャンネルの形にする", 30)
    for tag in ("sample--v2.0.0", "sample--v2026.12.28-1130"):
        git_sandbox.sh(made.origin, "tag", tag, made.shipped)
    made.six, made.seven = merge(6, 9, "b.txt", "6\n"), merge(7, 8, "a.txt", "1\n7\n")
    made.eight = merge(8, 1, "c.txt", "8\n")
    git_sandbox.sh(made.origin, "tag", "sample--v2.0.1-dev.9", made.eight)
    return made


def _severe(made: SimpleNamespace, number: int, fixed: str | None = None) -> None:
    row = {"number": number, "title": "会話が消える", "labels": [LABEL], "html_url": ""}
    shut = {"state": "closed", "state_reason": "completed", "closed_at": fixed}
    made.hub.issues.append({**row, **({"state": "open"} if fixed is None else shut)})


def _asked(made: SimpleNamespace, level: str = "patch", **given: object) -> dict:
    with pytest.raises(run_release.ApprovalWaiting) as asked:
        run_release.release(level, made.work, **given)
    return asked.value.approval


def _refused(made: SimpleNamespace, match: str, **given: object) -> None:
    """承認も求めず、タグも Release も作らずに止まる。"""
    before = git_sandbox.sh(made.origin, "tag")
    with pytest.raises(run_release.ReleaseError, match=match) as stopped:
        run_release.release("patch", made.work, **given)
    assert not isinstance(stopped.value, run_release.ApprovalWaiting)
    assert git_sandbox.sh(made.origin, "tag") == before and made.releases == []


def _hotfix_head(made: SimpleNamespace) -> str:
    """急ぎの直しのブランチの先頭。無ければ空。"""
    if not git_sandbox.sh(made.origin, "branch", "--list", BRANCH, strip=True):
        return ""
    return git_sandbox.sh(made.origin, "rev-parse", BRANCH, strip=True)


# --- 候補 ---


def test_7451_候補は_7_日たった変更だけを含む最も新しいコミットで_初期開発でも承認の前にタグを作らない(stable: SimpleNamespace) -> None:
    approval = _asked(stable)
    assert (approval["head"], approval["version"]) == (stable.seven, "2.0.1")
    assert _tag_commit(stable, "sample--v2.0.1") == "" and stable.releases == []


def test_7451_7_日たっていない変更を含むコミットは_渡しても候補にならない(stable: SimpleNamespace) -> None:
    _refused(stable, "7 日たっていない", commit=stable.eight)


def test_7451_時刻の古いコミットも_先に入った新しい変更を含めば候補にならない(stable: SimpleNamespace) -> None:
    late = stable.merge(9, 20, "d.txt", "9\n")  # 1 日前の #8 の上に、20 日前の時刻のコミット
    _refused(stable, "7 日たっていない", commit=late)


def test_7451_日数は設定で替えられる(stable: SimpleNamespace) -> None:
    project = json.loads((stable.work / ".ndf/project.json").read_text())
    project["branch_strategy"]["release"]["stable"]["days"] = 60
    test_run_release._write(stable.work, ".ndf/project.json", project)
    stable.commit("日数を延ばす", 0)
    _refused(stable, "60 日たっていない")


def test_7451_重い不具合の_Issue_が開いていれば候補が無い(stable: SimpleNamespace) -> None:
    _severe(stable, 50)
    _refused(stable, "直していない重い不具合.*#50")


def test_7451_後で直した重い不具合の直しを含まないコミットは候補にならない(stable: SimpleNamespace) -> None:
    """#7 で直して閉じた不具合なら #7 を選び、#8 で直した不具合なら、#8 が 7 日たつまで候補が無い。"""
    _severe(stable, 50, fixed=_ago(7.9))
    assert _asked(stable)["head"] == stable.seven
    _severe(stable, 51, fixed=_ago(0.9))
    _refused(stable, "直しを含まない.*#51")


def test_7451_必須のチェックが通っていないコミットは候補にならない(stable: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    real = stable.hub.check_runs
    monkeypatch.setattr(
        stable.hub, "check_runs", lambda sha: [{**real(sha)[0], "conclusion": "failure"}] if sha == stable.seven else real(sha)
    )
    assert _asked(stable)["head"] == stable.six
    stable.hub.conclusion = "failure"
    _refused(stable, "必須のチェックが通っていない")


def test_7451_必須のチェックが_1_つも無ければ出さない(stable: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stable.hub, "branch_rules", lambda _: [])
    _refused(stable, "必須のチェックが無い")


# --- 承認と番号 ---


def test_7451_承認の材料に_変更の一覧と重い不具合と上げる幅の案が出る(stable: SimpleNamespace) -> None:
    _severe(stable, 50, fixed=_ago(7.9))
    approval = _asked(stable)
    assert approval["changes"] == ["#6 変更 6", "#7 変更 7"]
    assert approval["route"]["cause"]["key"] == "project.branch_strategy.release.version_form" and approval["route"]["changes"] == []
    assert len(approval["severe_bugs"]) == 1 and "#50 会話が消える" in approval["severe_bugs"][0]
    assert "2.0.0 → 2.0.1（patch）" in approval["bump"] and "minor なら 2.1.0" in approval["bump"]
    assert "PR 1 件" in approval["unreleased"]


def test_7451_承認の後に固定したコミットへタグと_Release_を作る(stable: SimpleNamespace) -> None:
    _asked(stable)
    stable.merge(9, 7.5, "d.txt", "9\n")  # 待つ間に本番ブランチが進んでも、対象は変わらない
    got = run_release.release("patch", stable.work, approve=True)
    assert (got["version"], got["commit"]) == ("2.0.1", stable.seven) == ("2.0.1", _tag_commit(stable, "sample--v2.0.1"))
    assert [r["tag_name"] for r in stable.releases] == ["sample--v2.0.1"]


def test_7451_幅を替えると番号が変わるので_承認を付けても聞き直す(stable: SimpleNamespace) -> None:
    _asked(stable)
    assert _asked(stable, "minor", approve=True)["version"] == "2.1.0"
    assert stable.releases == []


def test_7451_承認を待つ間に重い不具合が見つかれば_承認しても出さない(stable: SimpleNamespace) -> None:
    _asked(stable)
    _severe(stable, 50)
    _refused(stable, "直していない重い不具合", approve=True)


def test_7451_タグを送った後に止まっても_次の実行が同じ番号の続きを出す(stable: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    _asked(stable)
    real = stable.hub.rest

    def broken(method: str, path: str, payload: dict | None = None) -> dict:
        if method == "POST" and path.endswith("/releases"):
            raise RuntimeError("落ちた")
        return real(method, path, payload)

    monkeypatch.setattr(stable.hub, "rest", broken)
    with pytest.raises(RuntimeError, match="落ちた"):
        run_release.release("patch", stable.work, approve=True)
    monkeypatch.setattr(stable.hub, "rest", real)
    assert run_release.release("patch", stable.work)["version"] == "2.0.1"
    assert [r["tag_name"] for r in stable.releases] == ["sample--v2.0.1"]


@pytest.mark.parametrize(
    ("version", "want"),
    [("12.21.0", True), ("12.21.1-dev.5", False), ("2026.12.28-1130", False), ("2026.12.28-0524", False), ("1.0.0+a", False)],
)
def test_7451_接尾辞の無い番号だけを_stable_と読む(version: str, want: bool) -> None:
    assert version_decide.is_stable(version) is want


def test_7451_dev_の番号と日付のタグは前の_stable_に数えない(stable: SimpleNamespace) -> None:
    git_sandbox.sh(stable.origin, "tag", "sample--v9.0.0-dev.1", stable.eight)
    assert run_release.next_versions(stable.work) == {"major": "3.0.0", "minor": "2.1.0", "patch": "2.0.1"}


def test_7451_初めの_stable_は設定の番号で_dev_のタグだけでは_stable_があると読まない(stable: SimpleNamespace) -> None:
    git_sandbox.sh(stable.origin, "tag", "-d", "sample--v2.0.0", "sample--v1.2.3")
    git_sandbox.sh(stable.work, "tag", "-l", "sample--v1.2.3")
    _refused(stable, "first_version")
    project = json.loads((stable.work / ".ndf/project.json").read_text())
    project["branch_strategy"]["release"]["stable"]["first_version"] = "12.21.0"
    test_run_release._write(stable.work, ".ndf/project.json", project)
    stable.commit("初めの番号を書く", 0)
    approval = _asked(stable)
    assert (approval["version"], approval["changes"]) == ("12.21.0", ["#6 変更 6", "#7 変更 7"])


@pytest.mark.parametrize("days", [0.5, 30])
def test_7451_日数のたった変更があるときだけ_出していない変更があると読む(stable: SimpleNamespace, days: float) -> None:
    git_sandbox.sh(stable.origin, "tag", "sample--v2.0.1", stable.eight)
    stable.merge(9, days, "d.txt", "9\n")
    assert run_release.pending(stable.work) is (days == 30)


# --- 急ぎの直し ---


def test_7451_急ぎの直しは_stable_のタグに直しだけを足し_日数を待たずに承認を求める(stable: SimpleNamespace) -> None:
    _severe(stable, 50)  # 開いていても、直しは出せる
    approval = _asked(stable, hotfix=[8])
    head = _hotfix_head(stable)
    assert (approval["head"], approval["version"]) == (head, "2.0.1")
    assert git_sandbox.sh(stable.origin, "rev-parse", f"{BRANCH}^", strip=True) == stable.shipped
    assert git_sandbox.sh(stable.origin, "diff", "--name-only", stable.shipped, head).split() == ["c.txt"]
    assert approval["changes"] == ["#8 変更 8"] and "#50" in approval["severe_bugs"][0]
    assert _tag_commit(stable, "sample--v2.0.1") == "" and stable.releases == []


def test_7451_急ぎの直しは承認の後に出し_ブランチを消す(stable: SimpleNamespace) -> None:
    head = _asked(stable, hotfix=[8])["head"]
    got = run_release.release("patch", stable.work, approve=True)  # 番号を渡し直さなくても、待っている直しを続ける
    assert (got["version"], got["commit"], _tag_commit(stable, "sample--v2.0.1")) == ("2.0.1", head, head)
    assert _hotfix_head(stable) == "" and len(stable.releases) == 1


def test_7451_本物のマージコミットの直しも_その_PR_の変更だけを写す(stable: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    work = stable.work
    git_sandbox.sh(work, "checkout", "-q", "-b", "fix")
    for name in ("x.txt", "y.txt"):
        (work / name).write_text("直し\n", encoding="utf-8")
        git_sandbox.sh(work, "add", "-A")
        git_sandbox.sh(work, "commit", "-q", "-m", name)
    git_sandbox.sh(work, "checkout", "-q", "main")
    git_sandbox.sh(work, "merge", "-q", "--no-ff", "-m", "Merge pull request #9 from o/fix", "fix")
    git_sandbox.sh(work, "push", "-q", "origin", "main")
    sha = git_sandbox.sh(work, "rev-parse", "HEAD", strip=True)
    stable.hub.prs.append(github.Pull(9, "closed", True, "a" * 40, "fix", "main", "", "clean", "t", "OWNER", sha))
    _asked(stable, hotfix=[9])
    changed = git_sandbox.sh(stable.origin, "diff", "--name-only", stable.shipped, BRANCH).split()
    assert changed == ["x.txt", "y.txt"]


@pytest.mark.parametrize("claimed", [False, True])
def test_7451_急ぎの直しのブランチにほかのコミットがあれば_承認しても止まる(stable: SimpleNamespace, claimed: bool) -> None:
    """PR の写しと名乗るメッセージでも、中身が違えば止まる。人が足したブランチは消さない。"""
    _asked(stable, hotfix=[8])
    git_sandbox.sh(stable.work, "fetch", "-q", "origin", BRANCH)
    git_sandbox.sh(stable.work, "checkout", "-q", "--detach", "FETCH_HEAD")
    if claimed:  # NDF が写したコミットを、中身を足して書き換える
        (stable.work / "extra.txt").write_text("こっそり\n", encoding="utf-8")
        git_sandbox.sh(stable.work, "add", "-A")
        git_sandbox.sh(stable.work, "commit", "-q", "--amend", "--no-edit")
    else:
        git_sandbox.sh(stable.work, "commit", "-q", "--allow-empty", "-m", "手で足した")
    git_sandbox.sh(stable.work, "push", "-q", "--force", "origin", f"HEAD:refs/heads/{BRANCH}")
    _refused(stable, "写しでないコミット", approve=True)
    assert _hotfix_head(stable) != ""


def test_7451_タグから始まらないブランチは止まる(stable: SimpleNamespace) -> None:
    git_sandbox.sh(stable.origin, "branch", BRANCH, stable.eight)
    _refused(stable, "写しでないコミット", hotfix=[8])


def test_7451_本番ブランチに入っていない_PR_と_ぶつかる_PR_は出せない(stable: SimpleNamespace) -> None:
    stable.hub.prs.append(github.Pull(10, "open", False, "a" * 40, "work", "main", "", "clean", "t", "OWNER"))
    _refused(stable, "#10 は main に入っていない", hotfix=[10])
    stable.merge(11, 0, "a.txt", "1\n7\n11\n")  # #7 の行の続きを変える
    _refused(stable, "#11 の変更が stable とぶつかって.*a.txt", hotfix=[11])
    assert _hotfix_head(stable) == ""


def test_7451_急ぎの直しも必須のチェックが通らなければ出せない(stable: SimpleNamespace) -> None:
    stable.hub.conclusion = "failure"
    _refused(stable, "必須のチェックが通っていない", hotfix=[8])
    _refused(stable, "必須のチェックが通っていない", hotfix=[8], approve=True)
    stable.hub.conclusion = "success"
    assert _asked(stable, hotfix=[8])["head"] == _hotfix_head(stable)  # 同じブランチの続きから進む


def test_7451_チェックの結果が無ければ_急ぎの直しのブランチで_CI_を起動して待つ(
    stable: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = json.loads((stable.work / ".ndf/project.json").read_text())
    project["branch_strategy"]["release"]["ci"] = {"workflow": "ci.yml"}
    test_run_release._write(stable.work, ".ndf/project.json", project)
    stable.commit("CI を起動する", 0)
    real, started = stable.hub.check_runs, []

    def wait_run(_hub: object, workflow: str, branch: str, head: str, _budget: float) -> release_ci.Waited:
        started.append((workflow, branch))
        return release_ci.Waited(head, "https://example.invalid/run", run_release.time.monotonic(), None)

    monkeypatch.setattr(stable.hub, "check_runs", lambda sha: real(sha) if started else [])
    monkeypatch.setattr(ci, "check_suite_states", lambda *_: {})
    monkeypatch.setattr(release_ci, "wait_run", wait_run)
    _asked(stable, hotfix=[8])
    assert started == [("ci.yml", BRANCH)]


def test_7451_直しの_PR_を足すと_ブランチを作り直して聞き直す(stable: SimpleNamespace) -> None:
    first = _asked(stable, hotfix=[8])["head"]
    approval = _asked(stable, hotfix=[8, 6], approve=True)
    assert approval["head"] == _hotfix_head(stable) != first
    assert approval["changes"] == ["#6 変更 6", "#8 変更 8"]


def test_7451_急ぎの直しの後の候補は_その直しを含むコミットからだけ選ぶ(stable: SimpleNamespace) -> None:
    """#8 を先に stable へ出した後は、#8 を含まない #7 を選ばない（直しが stable から消えない）。出した #8 は次の変更に数えない。"""
    _asked(stable, hotfix=[8])
    run_release.release("patch", stable.work, approve=True)
    with pytest.raises(run_release.ReleaseError, match="急ぎの直しを含まない: #8"):
        run_release.release("patch", stable.work)
    project = json.loads((stable.work / ".ndf/project.json").read_text())
    project["branch_strategy"]["release"]["stable"]["days"] = 1
    test_run_release._write(stable.work, ".ndf/project.json", project)
    stable.commit("日数を縮める", 0)
    approval = _asked(stable)
    assert (approval["head"], approval["version"], approval["changes"]) == (stable.eight, "2.0.2", ["#6 変更 6", "#7 変更 7"])


def test_7451_急ぎの直しを取り下げると_ブランチも消す(stable: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    _asked(stable, hotfix=[8])
    gone: list[tuple[str, str]] = []
    monkeypatch.setattr(stable.hub, "rest", lambda method, path, payload=None: gone.append((method, path)) or {})
    release_approval.withdraw(stable.hub, places.resolve("ndf-run", stable.work), "")
    assert gone == [("DELETE", f"/repos/o/r/git/refs/heads/{BRANCH}")]


def test_7451_チャンネルの無い設定では急ぎの直しを断る(made: SimpleNamespace) -> None:
    with pytest.raises(run_release.ReleaseError, match="--hotfix"):
        run_release.release("patch", made.work, hotfix=[5])
    assert made.hub.created == []


def test_7451_コマンドは急ぎの直しの_PR_を渡し_patch_のほかと_Issue_を断る(
    stable: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(stable.work)
    for name in ("_sweep", "_prune"):
        monkeypatch.setattr(run_cli, name, lambda _: [])
    given: list[object] = []
    monkeypatch.setattr(outcome, "recorded_rows", lambda *_: [])
    monkeypatch.setattr(run_release, "release", lambda *_, hotfix: given.append(hotfix) or {})
    assert run_cli.main(["--release", "patch", "--hotfix", "8", "9"]) == 0
    assert given == [(8, 9)]
    for wrong in (["--release", "minor", "--hotfix", "8"], ["101", "--release", "patch", "--hotfix", "8"], ["--hotfix", "8"]):
        with pytest.raises(SystemExit):
            run_cli.main(wrong)
