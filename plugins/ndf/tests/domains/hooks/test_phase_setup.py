"""段階の自動設定（#7756）: 作り始めのリポジトリにだけ `initial` を 1 回書き、知らせと見直しの案内を 1 回渡す。

GitHub は偽の応答に差し替え、git は使い捨てのリポジトリを使う。裏の処理は、起動せずに同じプロセスで動かす。
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import git_sandbox
import pytest
from git_sandbox import sh
from phase_world import SCOPE_403, World

from ndf import identity
from ndf.contracts import limits
from ndf.core import places
from ndf.domains.hooks import phase_watch
from ndf.domains.hooks.guards import settings_missing
from ndf.domains.project import cli as project_cli
from ndf.domains.project import phase_facts as pf
from ndf.domains.project import phase_setup, phase_start
from ndf.domains.project.measure_ci import Gh, GhUnavailable
from ndf.domains.queue import cli as queue_cli
from ndf.domains.run import cli as run_cli
from ndf.domains.run import detach

from ._hooks import advise_text, call_entry, sample

PLAN = phase_start.settle_for_plan  # 共通の fixture が差し替える前の本物
DAY = 86400
DENIED = "#!/bin/sh\nwhile read old new ref; do [ $ref = refs/heads/main ] && echo 'GH006: Protected branch update failed' >&2 && exit 1; done; exit 0\n"
RELEASED = [{"published_at": "2027-02-01T00:00:00Z", "created_at": "2027-02-01T00:00:00Z"}]


class Life(World):
    """会話と計画を始められるリポジトリ。`clock` は hook が見る今の時刻、`pulls` は作った PR の本文、`wanted` は hook が起動を頼んだ裏の処理。"""

    def __init__(self, base: Path) -> None:
        super().__init__(base)
        self.clock, self.pulls, self.wanted = time.time(), [], []
        self.state = identity.load().state_dir

    def say(self, event: str = "UserPromptSubmit", **extra: str) -> str:
        """hook を 1 回動かし、起動を頼まれていれば裏の処理も終わらせる。会話へ渡った段階の文を返す。"""
        self.wanted.clear()
        got = advise_text(call_entry("claude", event, sample("claude", event, self.top, **extra))) or ""
        for main in self.wanted:
            phase_start.settle_in_background(main, self.state, self.clock, self.outside())
        return "\n".join(line for line in got.splitlines() if line.startswith((phase_setup.HEAD, settings_missing.HEAD)))

    def outside(self) -> phase_setup.Hub:
        return phase_setup.Hub(self.hub, "o/r", self.open_pull)

    def start(self) -> str:
        return self.say("SessionStart", source="startup")

    def plan(self) -> list[str]:
        return PLAN(self.top, self.outside())

    def open_pull(self, slug: str, base: str, body: str) -> str:
        self.pulls.append(body)
        self.hub.answers["repos/o/r/pulls"] = [{"state": "open", "html_url": "https://example.com/1"}]
        return "https://example.com/1"

    def remote(self, *args: str) -> str:
        return sh(self.base / "hub.git", *args, strip=True)

    def written(self) -> int:
        """リモートの既定のブランチにある、自動で書いたコミットの数。"""
        if not self.remote("for-each-ref", "refs/heads/main"):
            return 0
        return int(self.remote("rev-list", "--count", f"--grep=^{pf.AUTO_TRAILER}$", "main"))

    def project(self) -> dict:
        return json.loads(self.remote("show", "main:.ndf/project.json"))

    def protect(self) -> None:
        hook = self.base / "hub.git/hooks/pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(DENIED, encoding="utf-8")
        hook.chmod(0o755)


@pytest.fixture
def life(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Life:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    for name in ("NDF_RELAY_ROLE", "NDF_AI_CHILD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    made = Life(tmp_path)
    monkeypatch.setattr(phase_watch, "start_judging", lambda main, env: made.wanted.append(main))
    real = phase_watch.begin_if_due
    monkeypatch.setattr(phase_watch, "begin_if_due", lambda state, main, env, now, starting: real(state, main, env, made.clock, starting))
    monkeypatch.chdir(made.top)
    return made


@pytest.fixture
def fresh(life: Life) -> Life:
    """README だけのコミットを push してある。"""
    life.commit("README.md")
    life.push()
    return life


# --- 書く ---


@pytest.mark.parametrize("start", ["start", "say", "plan"])
def test_a_new_repository_gets_only_the_phase_from_every_start(fresh: Life, start: str) -> None:
    getattr(fresh, start)()
    assert (fresh.written(), fresh.project()) == (1, {"version": 1, "phase": "initial"})
    assert json.loads((fresh.top / ".ndf/project.json").read_text()) == fresh.project()


def test_an_empty_repository_gets_its_first_commit(life: Life) -> None:
    life.start()
    assert (life.written(), life.remote("ls-tree", "-r", "--name-only", "main")) == (1, ".ndf/project.json")


def test_a_repository_without_a_remote_is_written_on_this_machine(life: Life) -> None:
    sh(life.top, "remote", "remove", "origin")
    life.commit("README.md")
    life.start()
    assert '"phase": "initial"' in sh(life.top, "show", "HEAD:.ndf/project.json")


def test_the_unfinished_work_stays_as_it_was(fresh: Life) -> None:
    fresh.put("README.md", text="書きかけ\n")
    fresh.put("staged.txt", "loose.txt")
    sh(fresh.top, "add", "staged.txt")
    before = sh(fresh.top, "status", "--porcelain")
    fresh.start()
    assert (fresh.written(), sh(fresh.top, "status", "--porcelain")) == (1, before)
    assert fresh.remote("show", "--format=", "--name-only", "main") == ".ndf/project.json"


def test_the_other_settings_are_kept(life: Life) -> None:
    life.commit(".ndf/project.json", text='{"version": 1, "test": {"suites": []}}')
    life.push()
    life.start()
    assert life.project() == {"version": 1, "test": {"suites": []}, "phase": "initial"}


def test_the_local_file_stays_when_it_overlaps(fresh: Life) -> None:
    fresh.put(".ndf/project.json", text='{"version": 1}')
    fresh.start()
    assert (fresh.written(), (fresh.top / ".ndf/project.json").read_text()) == (1, '{"version": 1}')
    assert "書きかけと重なる" in fresh.say()


def test_the_package_list_without_permission_is_told_as_unchecked(fresh: Life) -> None:
    fresh.hub.answers["users/o/packages"] = GhUnavailable("403", SCOPE_403)
    fresh.start()
    unchecked = "パッケージの一覧は権限が無く確かめていない"
    assert unchecked in fresh.remote("log", "-1", "--format=%B", "main") and unchecked in fresh.say()


# --- 利用者の push を待つ ---


def _one_commit(life: Life) -> None:
    life.commit("README.md")


def _unrelated(life: Life) -> None:
    sh(life.base, "init", "-q", "-b", "main", "web")
    sh(life.base / "web", "commit", "-q", "--allow-empty", "-m", "web")
    sh(life.base / "web", "push", "-q", str(life.base / "hub.git"), "main")
    life.commit("a.txt")


def _default_ahead(life: Life) -> None:
    life.commit("README.md")
    life.push()
    life.commit("a.txt")
    life.push("main:dev")


def _setting_in_empty(life: Life) -> None:
    life.put(".ndf/project.json", text='{"version": 1}')


@pytest.mark.parametrize("shape", [_one_commit, _unrelated, _default_ahead, _setting_in_empty])
def test_nothing_is_written_while_the_user_has_something_to_push(life: Life, shape) -> None:
    shape(life)
    here, there = sh(life.top, "for-each-ref", "refs/heads"), life.remote("for-each-ref")
    life.start()
    (warning,) = life.plan()
    assert (sh(life.top, "for-each-ref", "refs/heads"), life.remote("for-each-ref")) == (here, there)
    assert "push を待つ" in warning


def test_the_phase_is_written_once_after_the_user_pushes(life: Life) -> None:
    life.commit("README.md")
    life.start()
    asked = len(life.hub.asked)
    life.say()
    assert (life.written(), len(life.hub.asked)) == (0, asked)  # 待つ間は、手元の git だけを見る
    life.push()
    life.say()
    life.say()
    assert life.written() == 1


# --- 書かない ---


def test_a_repository_with_content_is_not_written_and_github_is_not_asked(life: Life) -> None:
    life.commit("README.md", times=11)
    life.push()
    life.start()
    assert (life.plan(), life.written(), life.hub.asked) == ([], 0, [])


@pytest.mark.parametrize("path", ["repos/o/r", "repos/o/r/deployments"])
def test_an_unknown_repository_is_not_written_and_the_plan_tells_why(fresh: Life, path: str) -> None:
    fresh.hub.answers[path] = GhUnavailable("届かない")
    fresh.start()
    (warning,) = fresh.plan()
    assert "段階を自動で書かず" in warning and "届かない" in warning
    assert fresh.written() == 0


def test_the_plan_tells_that_the_time_ran_out_while_reading_github(fresh: Life, monkeypatch: pytest.MonkeyPatch) -> None:
    real, passed = time.monotonic, []
    monkeypatch.setattr(time, "monotonic", lambda: real() + sum(passed))
    late = Gh(fresh.top, "", real() + limits.seconds(phase_start.PLAN_LIMIT))

    def read(path: str) -> object:  # 1 つ目の応答を受け取った所で、待つ上限を過ぎる
        if passed:
            return late.get(path)
        passed.append(limits.seconds(phase_start.PLAN_LIMIT) + 1)
        return fresh.hub(path)

    (warning,) = PLAN(fresh.top, phase_setup.Hub(read, "o/r", fresh.open_pull))
    assert "段階を自動で書かず" in warning and "時間" in warning
    assert fresh.written() == 0


def test_the_plan_tells_that_a_package_definition_kept_the_phase_unwritten(life: Life) -> None:
    life.commit("package.json", text="{}")
    life.push()
    (warning,) = life.plan()
    assert "段階を自動で書かず" in warning and "package.json" in warning
    assert life.written() == 0


@pytest.mark.parametrize("about", [{"fork": True}, {"archived": True}, {"permissions": {"push": False}}])
def test_the_plan_says_nothing_about_a_repository_out_of_scope(fresh: Life, about: dict) -> None:
    fresh.hub.answers["repos/o/r"].update(about)
    assert (fresh.plan(), fresh.written()) == ([], 0)


def test_the_plan_says_nothing_about_a_published_repository(fresh: Life) -> None:
    fresh.hub.answers["repos/o/r/releases"] = RELEASED
    assert (fresh.plan(), fresh.written()) == ([], 0)


@pytest.mark.parametrize("value", ["initial", "early", "production"])
def test_a_decided_phase_is_not_changed(life: Life, value: str) -> None:
    life.commit(".ndf/project.json", text=json.dumps({"version": 1, "phase": value}))
    life.push()
    life.start()
    assert (life.plan(), life.written(), life.project()["phase"]) == ([], 0, value)


def test_a_declined_phase_is_not_written(life: Life) -> None:
    rows = {"phase": {"state": "declined", "reason": "使わない", "ndf_version": None}}
    life.commit(".ndf/upgrades.json", text=json.dumps({"version": 1, "items": rows}))
    life.push()
    life.start()
    assert (life.plan(), life.written()) == ([], 0)


def test_a_reverted_phase_is_not_written_again(fresh: Life) -> None:
    fresh.start()
    sh(fresh.top, "revert", "--no-edit", "HEAD")
    fresh.push()
    fresh.clock += 2 * DAY
    fresh.start()
    fresh.plan()
    assert fresh.written() == 1 and not (fresh.top / ".ndf/project.json").exists()


def test_a_protected_branch_gets_one_pull_request_even_after_it_is_closed(fresh: Life) -> None:
    fresh.protect()
    fresh.start()
    assert "https://example.com/1" in fresh.say()
    for state in ("open", "closed"):
        fresh.hub.answers["repos/o/r/pulls"][0]["state"] = state
        fresh.clock += 2 * DAY
        fresh.start()
        fresh.plan()
    assert (len(fresh.pulls), fresh.written()) == (1, 0)
    assert fresh.pulls[0].splitlines()[-1] == pf.AUTO_TRAILER


def test_a_conversation_and_a_plan_at_once_add_one_commit(fresh: Life, monkeypatch: pytest.MonkeyPatch) -> None:
    both, write = threading.Barrier(2), phase_setup.set_up

    def together(*args):  # どちらも new と判定した後に、一緒に書き始める
        both.wait(30)
        return write(*args)

    monkeypatch.setattr(phase_setup, "set_up", together)
    chat = lambda: phase_start.settle_in_background(fresh.top, fresh.state, fresh.clock, fresh.outside())  # noqa: E731
    starts = [threading.Thread(target=run) for run in (chat, fresh.plan)]
    for start in starts:
        start.start()
    for start in starts:
        start.join(60)
    assert fresh.written() == 1


def test_a_value_pushed_from_another_machine_at_the_last_moment_is_kept(fresh: Life, monkeypatch: pytest.MonkeyPatch) -> None:
    push = phase_setup._Writer._push

    def late(self, *args):
        monkeypatch.setattr(phase_setup._Writer, "_push", push)
        other = fresh.base / "other"
        sh(fresh.base, "clone", "-q", str(fresh.base / "hub.git"), "other")
        (other / ".ndf").mkdir()
        (other / ".ndf/project.json").write_text('{"version": 1, "phase": "early"}')
        sh(other, "add", "-A")
        sh(other, "commit", "-q", "-m", "人が選んだ")
        sh(other, "push", "-q", "origin", "HEAD:main")
        return push(self, *args)

    monkeypatch.setattr(phase_setup._Writer, "_push", late)
    fresh.plan()
    assert (fresh.project()["phase"], fresh.written()) == ("early", 0)


# --- 知らせと記録 ---


def test_the_value_the_reason_and_the_way_to_change_are_told_once(fresh: Life) -> None:
    fresh.start()
    told = fresh.say()
    assert all(word in told for word in ("initial", "コミット 1 個", "段階を変えたい", "revert"))
    assert fresh.say() == ""


def test_the_plan_tells_it_and_the_change_is_recorded_with_the_reason(fresh: Life) -> None:
    (warning,) = fresh.plan()
    assert "initial" in warning
    (row,) = [json.loads(line) for line in places.file_path("settings-changes", fresh.top).read_text().splitlines()]
    assert (row["key"], row["after"], row["by"]) == ("project.phase", "initial", phase_setup.WRITER)
    assert "コミット 1 個" in row["reason"]


@pytest.mark.parametrize("front", [True, False])
def test_a_front_does_not_change_the_result(fresh: Life, monkeypatch: pytest.MonkeyPatch, front: bool) -> None:
    if front:
        monkeypatch.setenv("NDF_RELAY_DIR", str(fresh.base / "front"))
    else:
        monkeypatch.delenv("NDF_RELAY_DIR", raising=False)
    fresh.start()
    assert fresh.written() == 1


def test_a_conversation_started_by_ndf_does_not_begin_it(fresh: Life, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NDF_RELAY_ROLE", "worker")
    fresh.start()
    assert fresh.wanted == []


# --- 待たない ---


def test_the_hooks_only_ask_to_start_and_do_not_judge(fresh: Life, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(phase_start, "settle_in_background", lambda *a: None)
    fresh.start()
    assert (fresh.wanted, fresh.hub.asked, fresh.written()) == ([fresh.top], [], 0)
    fresh.say()
    assert fresh.wanted == []  # 動いている間は重ねて起動しない


def test_the_plan_goes_on_without_writing_after_the_limit(fresh: Life, monkeypatch: pytest.MonkeyPatch) -> None:
    seconds = limits.seconds
    monkeypatch.setattr(limits, "seconds", lambda name: 0 if name == phase_start.PLAN_LIMIT else seconds(name))
    (warning,) = fresh.plan()
    assert "設定が無いときと同じ扱い" in warning and fresh.written() == 0


# --- 案内 settings-missing ---


def test_the_missing_notice_is_silent_while_the_phase_is_being_set(fresh: Life, monkeypatch: pytest.MonkeyPatch) -> None:
    fresh.put(".ndf/worktree.json", text='{"version": 1}')
    monkeypatch.setattr(phase_start, "settle_in_background", lambda *a: None)
    assert fresh.start() == ""


def test_the_missing_notice_does_not_name_the_phase_while_waiting_for_the_push(life: Life) -> None:
    life.commit("README.md", ".ndf/worktree.json", text='{"version": 1}')
    life.start()
    assert "phase（段階）" not in life.say()
    told = life.start()
    assert "branch_strategy" in told and "phase（段階）" not in told


@pytest.mark.parametrize("shape", ["existing", "unknown"])
def test_the_missing_notice_comes_when_the_phase_is_not_set_automatically(life: Life, shape: str) -> None:
    life.commit(".ndf/worktree.json", text='{"version": 1}', times=11 if shape == "existing" else 1)
    life.push()
    life.hub.answers["repos/o/r"] = GhUnavailable("届かない")
    life.start()
    assert "phase（段階）" in life.say()  # 初めての会話では、判定が済むまで待たせる
    assert "phase（段階）" in life.start()


# --- 見直しの案内 ---


def test_a_release_after_the_automatic_phase_is_told_once(fresh: Life) -> None:
    fresh.start()
    fresh.say()
    fresh.clock += DAY + 1
    fresh.start()
    assert fresh.say() == ""
    fresh.hub.answers["repos/o/r/releases"] = RELEASED
    fresh.clock += DAY + 1
    fresh.start()
    told = fresh.say()
    assert "リリース 1 件（2027-02-01 から）" in told and "見直し" in told
    fresh.clock += DAY + 1
    fresh.start()
    assert (fresh.say(), fresh.project()["phase"]) == ("", "initial")


def test_a_phase_chosen_by_a_person_is_not_reviewed(life: Life) -> None:
    life.commit(".ndf/project.json", text='{"version": 1, "phase": "initial"}')
    life.push()
    life.hub.answers["repos/o/r/releases"] = RELEASED
    life.start()
    assert (life.say(), life.hub.asked) == ("", [])


# --- 計画の始め ---


@pytest.mark.parametrize(("reached", "written", "told"), [(True, 1, "initial"), (False, 0, "届かない")])
def test_the_plan_is_warned_from_run_before_anything_else_reads_the_settings(
    fresh: Life, monkeypatch, capsys, reached: bool, written: int, told: str
) -> None:
    if not reached:
        fresh.hub.answers["repos/o/r"] = GhUnavailable("届かない")
    monkeypatch.setattr(phase_start, "settle_for_plan", lambda main: fresh.plan())
    monkeypatch.setattr(run_cli, "_sweep", lambda main: [])
    monkeypatch.setattr(run_cli, "_prune", lambda main: [])
    seen: list[int] = []
    monkeypatch.setattr(run_cli.advance, "run_all", lambda *a, **k: seen.append(fresh.written()) or [])
    run_cli.main(["7"])
    assert seen == [written]
    (warning,) = json.loads(capsys.readouterr().out.splitlines()[-1])["warnings"]
    assert told in warning


@pytest.mark.parametrize(("reached", "written", "told"), [(True, 1, "initial"), (False, 0, "届かない")])
def test_the_plan_is_warned_from_the_supervisor(fresh: Life, monkeypatch, capsys, reached: bool, written: int, told: str) -> None:
    if not reached:
        fresh.hub.answers["repos/o/r"] = GhUnavailable("届かない")
    monkeypatch.setattr(phase_start, "settle_for_plan", lambda main: fresh.plan())
    monkeypatch.setattr(detach, "tmux_missing", lambda env: None)
    monkeypatch.setattr(detach, "start_detached", lambda *a, **k: detach.Launched("起動した", detach.Session("ndf-run-main-1", [])))
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    assert queue_cli.main(["--detach"]) == 0
    assert [told in w for w in json.loads(capsys.readouterr().out.splitlines()[-1])["warnings"]].count(True) == 1
    assert fresh.written() == written


def test_the_command_writes_only_with_setup(fresh: Life, monkeypatch, capsys) -> None:
    monkeypatch.setattr(pf, "Gh", lambda *a: type("G", (), {"get": staticmethod(fresh.hub)}))
    monkeypatch.setattr(phase_setup, "Gh", pf.Gh)
    monkeypatch.setattr(pf.Git, "remote_repo", lambda self, remote=None: "o/r")
    assert project_cli.main(["phase"]) == 0
    assert fresh.written() == 0
    assert project_cli.main(["phase", "--setup"]) == 0
    (item,) = json.loads(capsys.readouterr().out.splitlines()[-1])["items"]
    assert (fresh.written(), item["written"]) == (1, fresh.remote("rev-parse", "main"))
