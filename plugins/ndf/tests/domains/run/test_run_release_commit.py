"""版番号のファイルを持たない日付と時刻の trunk では、`ndf run --release` が版上げの PR を作らず、確かめたコミットの承認から
タグと GitHub Release を作る（#6982。本物の git と、偽の GitHub）。"""

from __future__ import annotations

import functools
import json
from pathlib import Path
from types import SimpleNamespace

import git_sandbox
import pytest

from ndf.adapters import ci
from ndf.contracts import exit_codes
from ndf.core import places
from ndf.domains.queue import release_run
from ndf.domains.run import cli as run_cli
from ndf.domains.run import outcome, release_held
from ndf.domains.run import release as run_release
from ndf.domains.run import release_approval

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
    """PR を作らず、先頭のコミットを固定して承認を求める。材料に前の Release からの変更・対象のコミット・クラウド検証環境の結果が出る。承認の前にはタグも Release も作らない。"""
    pinned = git_sandbox.sh(tagged.origin, "rev-parse", "main", strip=True)
    with pytest.raises(run_release.ApprovalWaiting) as asked:
        run_release.release("patch", tagged.work)
    approval = asked.value.approval
    assert tagged.hub.created == [] and tagged.hub.merges == []
    assert (approval["version"], approval["head"]) == (VERSION, pinned)
    # この形では書けない（規則 R13）人のマージとレビューの承認を勧めない（#7649）
    assert {c["key"] for c in approval["route"]["changes"]}.isdisjoint(
        {"project.branch_strategy.approval.via", "project.branch_strategy.merge.actor"}
    )
    assert approval["commit"] == f"https://github.com/o/r/commit/{pinned}"
    assert approval["pulls"] == ["https://github.com/o/r/pull/5", "https://github.com/o/r/pull/6"]
    assert approval["deploys_checked"] and approval["risks"]  # クラウド検証環境で確かめた結果（無ければ無いと書いた行）
    assert _tag_commit(tagged) == "" and tagged.releases == []
    folder = places.resolve("ndf-run", tagged.work)
    assert release_run.waiting_by_hand(folder, release_held.APPROVAL_FILE) == {"level": "patch", "approval": approval}


def test_6982_approval_tags_the_pinned_commit_and_makes_the_release(tagged: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """承認の後に、固定したコミットへタグと GitHub Release を作る。待つ間に main が進んでも対象は変わらず、聞き直さない。"""
    pinned = git_sandbox.sh(tagged.origin, "rev-parse", "main", strip=True)
    with pytest.raises(run_release.ApprovalWaiting):
        run_release.release("patch", tagged.work)
    _commit(tagged, monkeypatch, "Merge pull request #7 from o/more", "2027-01-06T00:00:00+00:00")
    got = run_release.release("patch", tagged.work, approve=True)
    assert got == {"version": VERSION, "pr": "", "release": f"https://example.invalid/{TAG}", "commit": pinned}
    assert _tag_commit(tagged) == pinned
    (made,) = tagged.releases
    assert made["tag_name"] == TAG and "速くなる（#5）" in made["body"] and "（#7）" not in made["body"]
    assert tagged.hub.created == []
    assert release_run.waiting_by_hand(places.resolve("ndf-run", tagged.work), release_held.APPROVAL_FILE) is None


def test_7037_要望が承認を求めれば_PR_を作らない形も_設定が不要でも承認の前にタグを作らない(tagged: SimpleNamespace) -> None:
    project = json.loads((tagged.work / ".ndf/project.json").read_text())
    test_run_release._write(tagged.work, ".ndf/project.json", {**project, "phase": "initial"})
    git_sandbox.sh(tagged.work, "commit", "-qam", "Merge pull request #7 from o/phase")
    git_sandbox.sh(tagged.work, "push", "-q", "origin", "main")
    folder = places.resolve("ndf-run", tagged.work)
    run_release.ask_approval(folder)
    with pytest.raises(run_release.ApprovalWaiting):
        run_release.release("patch", tagged.work)
    assert tagged.releases == [] and git_sandbox.sh(tagged.origin, "tag", "--list", "sample--v2*", strip=True) == ""
    run_release.release("patch", tagged.work, approve=True)
    assert len(tagged.releases) == 1 and not (folder / run_release.ASKED_FILE).exists()


def test_6982_failed_required_check_does_not_ask(tagged: SimpleNamespace) -> None:
    tagged.hub.conclusion = "failure"
    with pytest.raises(run_release.ReleaseError, match="必須のチェックがすべて通ったものが無い.*test") as stopped:
        run_release.release("patch", tagged.work)
    assert not isinstance(stopped.value, run_release.ApprovalWaiting)
    assert release_run.waiting_by_hand(places.resolve("ndf-run", tagged.work), release_held.APPROVAL_FILE) is None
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
    # 新しいコミットが無いまま同じコマンドを実行し直しても、2 つ目の Release を作らず、出すものが無いと言って止まる（#7020）
    with pytest.raises(run_release.ReleaseError, match="出すものが無い"):
        run_release.release("patch", tagged.work)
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


def _checks(tagged: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, passed: set[str]) -> None:
    """`passed` のコミットだけに、通った必須のチェックがある（ほかのコミットではチェックが 1 つも動いていない）。"""
    real = test_run_release.Hub(tagged.origin).check_runs
    monkeypatch.setattr(tagged.hub, "check_runs", lambda sha: real(sha) if sha in passed else [])
    monkeypatch.setattr(ci, "check_suite_states", lambda *_: {})


@pytest.fixture
def ahead(tagged: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """#6 の後に #7 と #8 が入り、必須のチェックが #6 のコミット（`checked`）だけで通ったリポジトリ。"""
    tagged.checked = git_sandbox.sh(tagged.origin, "rev-parse", "main", strip=True)
    tagged.unchecked = _commit(tagged, monkeypatch, "Merge pull request #7 from o/more", "2027-01-06T00:00:00+00:00")
    tagged.head = _commit(tagged, monkeypatch, "Merge pull request #8 from o/most", "2027-01-07T00:00:00+00:00")
    _checks(tagged, monkeypatch, {tagged.checked})
    return tagged


def _asked(made: SimpleNamespace, **given: object) -> dict:
    with pytest.raises(run_release.ApprovalWaiting) as asked:
        run_release.release("patch", made.work, **given)
    return asked.value.approval


def test_7020_picks_the_newest_commit_with_passed_checks(ahead: SimpleNamespace) -> None:
    """先頭にチェックの結果が無くても、通った最も新しいコミットを選び、材料に先頭との差を出す。承認の後はそのコミットを出す。"""
    approval = _asked(ahead)
    assert (approval["head"], approval["version"]) == (ahead.checked, VERSION)
    assert approval["pulls"] == ["https://github.com/o/r/pull/5", "https://github.com/o/r/pull/6"]
    assert ahead.head[:12] in approval["unreleased"] and "PR 2 件（コミット 2 件）" in approval["unreleased"]
    run_release.release("patch", ahead.work, approve=True)
    assert _tag_commit(ahead) == ahead.checked


def test_7020_nothing_passed_after_the_last_release_stops(ahead: SimpleNamespace) -> None:
    """前の Release の後に、チェックの通ったコミットが無ければ、前の Release を挙げて止まる。"""
    _asked(ahead)
    run_release.release("patch", ahead.work, approve=True)
    with pytest.raises(run_release.ReleaseError, match=f"前の Release（{TAG}）より新しい.*2 件見たが"):
        run_release.release("patch", ahead.work)
    assert len(ahead.releases) == 1


def test_7020_given_commit_is_released_instead_of_the_newest(ahead: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """渡したコミットを、より新しい通ったコミットがあっても選ぶ。承認を待つコミットと違うコミットを渡せば、承認を付けても聞き直す。"""
    _checks(ahead, monkeypatch, {ahead.checked, ahead.head})
    assert _asked(ahead)["head"] == ahead.head
    approval = _asked(ahead, approve=True, commit=ahead.checked[:12])
    assert approval["head"] == ahead.checked and ahead.releases == []
    run_release.release("patch", ahead.work, approve=True)
    assert _tag_commit(ahead) == ahead.checked


def test_7280_取り下げると_固定したコミットを捨てて_直しを含む先頭の承認を求める(
    tagged: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    _asked(tagged)
    fixed = _commit(tagged, monkeypatch, "Merge pull request #7 from o/fix", "2027-01-05T01:03:00+00:00")
    release_approval.withdraw(tagged.hub, places.resolve("ndf-run", tagged.work), "")
    assert _asked(tagged, approve=True)["head"] == fixed and tagged.releases == []


def test_7020_given_commit_without_passed_checks_stops(ahead: SimpleNamespace) -> None:
    with pytest.raises(run_release.ReleaseError, match=f"{ahead.unchecked[:12]} の必須のチェックが通っていない: test"):
        run_release.release("patch", ahead.work, commit=ahead.unchecked)
    assert ahead.releases == []


def test_7020_given_commit_outside_the_production_branch_stops(ahead: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """main に無いコミットと、マージした PR の側のコミットは、チェックが通っていても出さない。"""
    git_sandbox.sh(ahead.work, "checkout", "-q", "-b", "side", ahead.checked)
    git_sandbox.sh(ahead.work, "commit", "-q", "--allow-empty", "-m", "PR の側")
    side = git_sandbox.sh(ahead.work, "rev-parse", "HEAD", strip=True)
    _checks(ahead, monkeypatch, {ahead.checked, side})
    for merged in (False, True):
        if merged:
            git_sandbox.sh(ahead.work, "checkout", "-q", "main")
            git_sandbox.sh(ahead.work, "merge", "-q", "--no-ff", "-m", "Merge pull request #9 from o/side", "side")
            git_sandbox.sh(ahead.work, "push", "-q", "origin", "main")
        for commit in (side, "0" * 40):
            with pytest.raises(run_release.ReleaseError, match="main に含まれない"):
                run_release.release("patch", ahead.work, commit=commit)
    assert _asked(ahead)["head"] == ahead.checked  # 選ぶときも PR の側のコミットは候補にしない


def test_7020_commit_older_than_the_last_release_stops(ahead: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    _asked(ahead)
    run_release.release("patch", ahead.work, approve=True)
    older = git_sandbox.sh(ahead.origin, "rev-parse", f"{ahead.checked}^", strip=True)
    with pytest.raises(run_release.ReleaseError, match="より古い"):
        run_release.release("patch", ahead.work, commit=older)


def test_7020_older_commit_does_not_skip_the_approval_the_head_requires(tagged: SimpleNamespace) -> None:
    """承認が不要な設定だった頃のコミット（#5）を渡しても、先頭の設定が承認を求めるなら承認を待つ。"""
    older = git_sandbox.sh(tagged.origin, "rev-parse", "main^", strip=True)
    assert _asked(tagged, commit=older)["head"] == older
    assert tagged.releases == []


def test_7020_lost_answer_of_the_release_continues_the_same_commit(tagged: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """Release を作った応答だけが失われて止まっても、次の実行は出した Release を返す（出すものが無いと止まらず、2 つ目も作らない）。"""
    real = tagged.hub.rest

    def lost(method: str, path: str, payload: dict | None = None) -> dict:
        got = real(method, path, payload)
        if method == "POST" and path.endswith("/releases"):
            raise RuntimeError("応答が失われた")
        return got

    _asked(tagged)
    monkeypatch.setattr(tagged.hub, "rest", lost)
    with pytest.raises(RuntimeError, match="応答が失われた"):
        run_release.release("patch", tagged.work, approve=True)
    assert run_release.release("patch", tagged.work)["version"] == VERSION
    assert len(tagged.releases) == 1


def test_7020_commit_is_refused_when_the_release_makes_a_bump_pull(made: SimpleNamespace) -> None:
    with pytest.raises(run_release.ReleaseError, match="--commit"):
        run_release.release("patch", made.work, commit="main")
    assert made.hub.created == []


def test_7133_承認を求めると_欠けの名前がバージョンの_incomplete_で終わり_計画は承認待ちと読む(
    tagged: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """結果は形の検査を通り、承認の材料・続け方・出すコミットへのリンクを持つ。承認の行は含む PR を承認の対象として挙げない。"""
    monkeypatch.chdir(tagged.work)
    monkeypatch.setenv("NDF_ASK_SCREEN", "1")
    monkeypatch.setattr(run_cli, "_sweep", lambda _: [])
    monkeypatch.setattr(run_cli, "_prune", lambda _: [])
    pinned = git_sandbox.sh(tagged.origin, "rev-parse", "main", strip=True)
    commit = f"https://github.com/o/r/commit/{pinned}"
    code = run_cli.main(["--release", "patch"])
    line = capsys.readouterr().out.strip().splitlines()[-1]
    out = json.loads(line)
    assert (code, out["cause"]["kind"]) == (exit_codes.code_of("incomplete"), "incomplete")
    assert [(g["kind"], g["name"]) for g in out["gaps"]] == [("release", VERSION)]
    assert "--release patch --approve" in out["cause"]["detail"]
    release = out["metrics"]["release"]
    assert (release["approval"]["version"], release["approval"]["commit"]) == (VERSION, commit)
    assert VERSION in release["ask"]["approval_line"] and "版上げの PR" not in release["ask"]["approval_line"]
    assert [link["url"] for link in release["ask"]["links"]] == [commit, f"{commit}/checks"]
    folder = places.prepare("ndf-run", tagged.work)
    (folder / release_run.OUT).write_text(line + "\n", encoding="utf-8")
    assert release_run.ended_release(folder) == {"state": "waiting", "approval": release["approval"]}


def test_7020_cli_passes_the_commit_and_requires_release(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(run_cli.places, "main_dir", lambda _: tmp_path)
    monkeypatch.setattr(run_cli, "_sweep", lambda _: [])
    monkeypatch.setattr(run_cli, "_prune", lambda _: [])
    given: list[tuple] = []
    monkeypatch.setattr(outcome, "recorded_rows", lambda *_: [])
    monkeypatch.setattr(run_release, "release", lambda level, _main, _rows, approve, commit: given.append((level, approve, commit)) or {})
    assert run_cli.main(["--release", "patch", "--commit", "abc1234"]) == 0
    assert given == [("patch", False, "abc1234")]
    with pytest.raises(SystemExit):
        run_cli.main(["101", "--commit", "abc1234"])


def _running_head(ahead: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, listed: bool, ends: str | None) -> list[float]:
    """先頭のコミットの `test` を、`#6` が通った後も動いているものにする（`listed` が偽なら、check suite だけがあってチェックはまだ現れない）。
    最初の待ちで `ends` の結論になる（None なら終わらない）。時計は待った秒だけ進む。待った秒の並びを返す。"""
    real = test_run_release.Hub(ahead.origin).check_runs
    slept: list[float] = []

    def runs(sha: str) -> list[dict]:
        if sha != ahead.head:
            return real(sha) if sha == ahead.checked else []
        if slept and ends is not None:
            return [{**real(sha)[0], "conclusion": ends}]
        return [{**real(sha)[0], "status": "in_progress", "conclusion": None, "completed_at": None}] if listed else []

    monkeypatch.setattr(ahead.hub, "check_runs", runs)
    monkeypatch.setattr(ci, "check_suite_states", lambda _hub, sha: {1: "queued"} if sha == ahead.head else {})
    monkeypatch.setattr(ci, "Watch", functools.partial(ci.Watch, clock=lambda: sum(slept), sleep=slept.append))
    return slept


@pytest.mark.parametrize("listed", [True, False])
def test_7020_waits_for_the_running_checks_of_the_newest_commit(
    ahead: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, listed: bool
) -> None:
    """マージの直後でチェックが動いているか、まだ現れていない先頭は、終わるのを待って選ぶ（通った古いコミットへ進まない）。"""
    slept = _running_head(ahead, monkeypatch, listed, "success")
    assert _asked(ahead)["head"] == ahead.head
    assert slept


@pytest.mark.parametrize("ends", ["failure", None])
def test_7020_falls_back_after_the_running_checks_do_not_pass(
    ahead: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, ends: str | None
) -> None:
    """待ったチェックが落ちたか、上限まで終わらなければ、通った古いコミットを選ぶ。"""
    slept = _running_head(ahead, monkeypatch, True, ends)
    assert _asked(ahead)["head"] == ahead.checked
    assert ends is not None or sum(slept) == run_release.limits.seconds("test-run.ci-wait")


def test_7020_given_commit_waits_for_its_running_checks(ahead: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    _running_head(ahead, monkeypatch, True, "success")
    assert _asked(ahead, commit=ahead.head)["head"] == ahead.head


def _jobs(ahead: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, folder: Path) -> list[outcome.flow.Job]:
    """#6・#8 の PR をマージした Issue #106・#108。"""
    merges = {6: ahead.checked, 8: ahead.head}
    monkeypatch.setattr(ahead.hub, "pull", lambda number: SimpleNamespace(merge_sha=merges[number]))
    monkeypatch.setattr(outcome, "recorded_rows", lambda *_: [])
    monkeypatch.setattr(outcome.flow, "keep", lambda _: None)
    monkeypatch.setattr(outcome.flow.record, "write_event", lambda _: None)
    done = {"status": outcome.flow.DONE}
    return [
        outcome.flow.Job(100 + pr, folder, ahead.work, SimpleNamespace(), {**outcome.flow.first_record(100 + pr), **done, "pr": pr})
        for pr in merges
    ]


@pytest.mark.parametrize("readable", [True, False])
def test_7020_only_issues_in_the_released_commit_are_recorded_as_released(
    ahead: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], readable: bool
) -> None:
    """出したコミットにマージが含まれない Issue と、含まれるかを確かめられない Issue は、リリース済みと記録せず、結果で知らせる。"""
    monkeypatch.setattr(run_release.release_route, "needs_approval", lambda _: False)  # 承認が不要なリポジトリ
    jobs = _jobs(ahead, monkeypatch, tmp_path)
    if not readable:
        monkeypatch.setattr(ahead.hub, "pull", lambda _: (_ for _ in ()).throw(RuntimeError("読めない")))
    assert outcome.conclude(jobs, [], ahead.work, outcome.ReleaseAsk("patch", False, None), None) == 0
    out = json.loads(capsys.readouterr().out)
    left = ["#108"] if readable else ["#106", "#108"]
    assert _tag_commit(ahead) == ahead.checked == out["metrics"]["release"]["commit"]
    assert out["metrics"]["release"]["left_out"] == left
    assert [f"#{j.number}" for j in jobs if not j.data.get("released")] == left
    assert left[-1] in out["summary"] and left[-1] in out["warnings"][0]
