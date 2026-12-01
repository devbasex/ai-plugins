"""`ndf records close-release` と、その判定（`close_verdict`・`after_close`）のテスト（#4735 の Task 17）。

GitHub と git は差し替え、閉じる・確かめ直す・開き直す・表を整理する順と、中断の後の打ち直しを確かめる。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Callable

import pytest
from filelock import FileLock

from ndf.adapters.github import Authored, GitHubError
from ndf.contracts import result
from ndf.domains.records import cli as records_cli
from ndf.domains.records import close_decide as cd
from ndf.domains.records import close_release, requirements_cmd
from ndf.domains.release import acceptance_record_decide as ard
from ndf.domains.release import record_decide
from ndf.progress.flow import CloseRule

VERSION, PR = "1.2.4", 21
RELEASED_AT = "2026-11-10T00:00:00Z"
NOW, OLD = "111111111111", "000000000000"
REQUIRED = CloseRule(True, None)


def _conditions(require: bool = False, verification: CloseRule = REQUIRED, retro: CloseRule = REQUIRED) -> dict[str, cd.Condition]:
    return cd.conditions_of({"release_verification": verification, "retrospective_line": retro}, require)


def _view(*rows: tuple[int, str, str], release: bool = True) -> dict[str, Any]:
    """バージョン番号を持つ代表と、#7・#8 の確認対象のハッシュ値が `NOW` の `records` の出力。"""
    rep = {"version": VERSION, "release": 40, "included": [PR]} if release else None
    checks = (
        [{"version": VERSION, "issues": [{"number": n, "result": r, "evidence": "e", "target": t} for n, r, t in rows]}] if rows else []
    )
    targets = [{"issue": n, "target": NOW, "changed": False} for n in (7, 8)]
    return {"release": rep, "releases": [rep] if rep else [], "targets": None, "verifications": checks, "acceptance_targets": targets}


@pytest.mark.parametrize(
    ("view", "conditions", "stage", "retro", "decided"),
    [
        # 本番の記録・テストの合格・最終工程の記録がそろえば閉じる
        (_view((7, "passed", NOW)), _conditions(), cd.VERIFY, False, cd.CLOSE),
        (_view((7, "passed", NOW)), _conditions(), cd.RETRO, True, cd.CLOSE),
        # デプロイはテストの記録が無くても閉じる。リリース後テストは記録そのものを求める（設定で外せば求めない）
        (_view(), _conditions(), cd.DEPLOY, False, cd.CLOSE),
        (_view(), _conditions(), cd.VERIFY, False, cd.KEEP),
        (_view(), _conditions(verification=CloseRule(False, "監視で確かめる")), cd.VERIFY, False, cd.CLOSE),
        # 「振り返り:」の行が無いか古ければ閉じない。設定で外せば求めない
        (_view((7, "passed", NOW)), _conditions(), cd.RETRO, False, cd.KEEP),
        (_view((7, "passed", NOW)), _conditions(retro=CloseRule(False, "週次の会")), cd.RETRO, False, cd.CLOSE),
        # リリース記録が無い（開発版にしか届いていない）・不合格がある
        (_view((7, "passed", NOW), release=False), _conditions(), cd.DEPLOY, False, cd.KEEP),
        (_view((7, "failed", NOW)), _conditions(), cd.RETRO, True, cd.KEEP),
    ],
)
def test_close_verdict_adds_the_final_stage_to_the_record_verdict(
    view: dict, conditions: dict, stage: str, retro: bool, decided: str
) -> None:
    assert cd.close_verdict(7, view, conditions, stage, retro).decided == decided


def test_close_verdict_names_the_missing_retrospective_line() -> None:
    got = cd.close_verdict(7, _view((7, "passed", NOW)), _conditions(), cd.RETRO, False)
    assert got.reason == cd.NO_RETRO and got.verified is True


ENTRY = cd.ClosedEntry(7, NOW, "2026-11-20T00:00:00Z")


@pytest.mark.parametrize(
    ("entry", "targeted", "closable", "state", "closed_at", "act"),
    [
        (ENTRY, True, True, "CLOSED", ENTRY.closed_at, cd.STAY),
        # 確認対象のハッシュ値が変わっても、新しいハッシュ値で閉じてよければ閉じたまま
        (ENTRY._replace(target=OLD), True, True, "CLOSED", ENTRY.closed_at, cd.STAY),
        (ENTRY, False, True, "CLOSED", ENTRY.closed_at, cd.REOPEN),
        (ENTRY, True, False, "CLOSED", ENTRY.closed_at, cd.REOPEN),
        # 後で誰かが開いたか閉じ直したら触らない
        (ENTRY, False, False, "CLOSED", "2026-11-21T00:00:00Z", cd.REPORT),
        (ENTRY, False, False, "OPEN", "", cd.REPORT),
    ],
)
def test_after_close_reopens_only_what_this_command_closed(
    entry: cd.ClosedEntry, targeted: bool, closable: bool, state: str, closed_at: str, act: str
) -> None:
    assert cd.after_close(entry, targeted, closable, state, closed_at) == act


def _map(targets: dict[int, str] | None = None) -> ard.AcceptanceMap:
    run = ard.RunEntry(PR, "h" * 40, "b" * 40, "2026-11-01T00:00:00Z", (7, 8), "", "standard", ())
    return ard.AcceptanceMap("c" * 40, 40, "r" * 40, (run,), targets or {7: NOW, 8: NOW}, VERSION, None)


def _check(*rows: tuple[int, str, str]) -> str:
    payload = {"version": VERSION, "issues": [{"number": n, "result": r, "evidence": "e", "target": t} for n, r, t in rows]}
    return record_decide.render_verification(payload)


class _Hub:
    """記録の PR の読み出し・Issue の状態の照会・閉じる・開く・本文の読み書きを数える GitHub。"""

    repo = "o/r"

    def __init__(self, *record: str) -> None:
        release = record_decide.render_record(record_decide.Record(VERSION, 40, (PR,)))
        self.record = [Authored("octocat", "OWNER", release, created_at=RELEASED_AT)] + [Authored("octocat", "OWNER", b) for b in record]
        self.issues: dict[int, dict[str, Any]] = {n: {"state": "OPEN", "closedAt": None, "body": "報告の本文"} for n in (7, 8)}
        self.calls: list[tuple[str, Any]] = []
        self.times: dict[str, str] = {}
        self.fail: set[tuple[str, Any]] = set()
        self.after_close: Callable[[], None] = lambda: None
        self.clock = 0

    def _maybe_fail(self, call: tuple[str, Any]) -> None:
        self.calls.append(call)
        if call in self.fail:
            self.fail.discard(call)
            raise GitHubError("一時的な失敗")

    def comments(self, number: int) -> list[Authored]:
        self._maybe_fail(("comments", number))
        return list(self.record) if number == PR else []

    def trusts(self, authored: Authored) -> bool:
        return authored.author == "octocat"

    trusts_strict = trusts

    def nodes(self, numbers: Any, node: str, fields: str, batch: str = "") -> dict[int, dict]:
        self.calls.append(("nodes", tuple(numbers)))
        return {n: dict(self.issues[n]) if n in self.issues else {} for n in numbers}

    def issue_body(self, number: int) -> Authored:
        self._maybe_fail(("read", number))
        return Authored("octocat", "OWNER", self.issues[number]["body"] if number in self.issues else "Refs #7")

    def visibilities(self, repos: Any) -> dict[str, str]:
        return {r: "PRIVATE" for r in repos}

    def comment(self, comment_id: int) -> Any:
        self.calls.append(("comment", str(comment_id)))
        return {"created_at": self.times[str(comment_id)]}

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        parts = path.split("/")
        if method == "PATCH" and "state" in payload:
            n = int(parts[5])
            self._maybe_fail((payload["state"], n))
            if payload["state"] == "open":
                self.issues[n].update(state="OPEN", closedAt=None)
                return {}
            self.clock += 1
            at = f"2026-11-20T00:00:0{self.clock}Z"
            self.issues[n].update(state="CLOSED", closedAt=at)
            self.after_close()
            return {"closed_at": at}
        if method == "PATCH":
            self.calls.append(("write", int(parts[5])))
            self.issues[int(parts[5])]["body"] = payload["body"]
            return {}
        if method == "POST" and path.endswith("/comments"):
            self.calls.append(("post", int(parts[5])))
            return {"html_url": "https://c", "id": 1}
        return {"visibility": "private", "private": True}

    def count(self, kind: str) -> int:
        return sum(1 for c in self.calls if c[0] == kind)


class _FakeGit:
    """git を起動しない `Git` の代わり。メインディレクトリと作業場所の根は渡した場所、リポジトリは o/r。"""

    def __init__(self, cwd: Any) -> None:
        self.cwd = Path(cwd)

    def toplevel(self) -> Path:
        return self.cwd

    def common_dir(self) -> Path:
        return self.cwd / ".git"

    def main_and_remote(self) -> tuple[Path, str]:
        return self.cwd, "origin"

    def remote_repo(self, remote: str | None = None) -> str:
        return "o/r"


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, last_result) -> Callable[..., dict]:
    # 保存先（状態ファイルと本文のロック）は `places` が本物の git で求めるので、作業場所をリポジトリにする
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for module in (records_cli, close_release):
        monkeypatch.setattr(module, "Git", _FakeGit)
    state: dict[str, Any] = {"hub": _Hub(ard.render_acceptance(_map(), PR), _check((7, "passed", NOW), (8, "passed", NOW)))}
    monkeypatch.setattr(requirements_cmd, "hub_of", lambda repo: state["hub"])

    def go(stage: str = cd.VERIFY, *more: str) -> dict:
        records_cli.main(["--cwd", str(tmp_path), "close-release", "--pr", str(PR), "--version", VERSION, "--stage", stage, *more])
        got = last_result(capsys.readouterr().out)
        assert result.errors(got) == []
        return got

    go.state = state  # type: ignore[attr-defined]
    go.path = close_release.state_path(tmp_path, PR, VERSION, None)  # type: ignore[attr-defined]
    return go


def _results(got: dict) -> dict[int, str]:
    return {i["issue"]: i["result"] for i in got["items"]}


def test_close_release_closes_rechecks_prunes_and_removes_the_state(run) -> None:
    hub = run.state["hub"]
    got = run()
    assert got["status"] == "ok" and _results(got) == {7: "closed", 8: "closed"}
    assert all(hub.issues[n]["state"] == "CLOSED" for n in (7, 8)) and not run.path.exists()
    # 記録の読み出し 2 回・状態の照会 2 回。閉じる Issue ごとに更新とコメントが 1 回、表の整理で本文を 1 回ずつ読む
    assert (hub.count("comments"), hub.count("nodes"), hub.count("closed"), hub.count("post"), hub.count("read")) == (2, 2, 2, 2, 2)


def test_close_release_reopens_what_a_correction_drops_after_a_failed_recheck(run) -> None:
    hub = run.state["hub"]
    # 閉じた後に訂正が入り、#8 が対象から外れ、#7 は新しいハッシュ値でも合格がある。最初の読み直しは失敗する
    fixed = _map({7: OLD})
    hub.fail.add(("comments", PR))

    def correct() -> None:
        if hub.count("closed") == 2:
            hub.record += [
                Authored("octocat", "OWNER", ard.render_acceptance(fixed, PR, "直した")),
                Authored("octocat", "OWNER", _check((7, "passed", OLD))),
            ]
            hub.fail.add(("comments", PR))

    hub.fail.clear()
    hub.after_close = correct
    got = run()
    assert got["cause"]["kind"] == "incomplete" and run.path.exists()
    assert [e.issue for e in close_release.read_closed(run.path)] == [7, 8]
    # 打ち直しは最新の記録で確かめ直し、対象から外れた #8 を開き直し、#7 は閉じたまま
    again = run()
    assert again["status"] == "ok" and _results(again) == {7: "closed", 8: "reopened"}
    assert hub.issues[8]["state"] == "OPEN" and hub.issues[7]["state"] == "CLOSED" and not run.path.exists()


def test_close_release_prunes_closed_issues_on_the_rerun_after_a_failed_prune(run) -> None:
    hub = run.state["hub"]
    hub.fail.add(("read", 7))
    got = run()
    assert got["cause"]["kind"] == "incomplete" and [g["kind"] for g in got["gaps"]] == ["prune"]
    # 閉じた Issue は開き直さない。打ち直しで閉じている Issue の表が整理される
    assert hub.issues[7]["state"] == "CLOSED" and run.path.exists()
    hub.calls.clear()
    assert run()["status"] == "ok" and ("read", 7) in hub.calls and hub.count("closed") == 0 and hub.count("open") == 0


def test_close_release_leaves_an_issue_a_person_reopened_after_a_failed_recheck(run) -> None:
    hub = run.state["hub"]

    def fail_recheck() -> None:
        if hub.count("closed") == 2:
            hub.fail.add(("comments", PR))

    hub.after_close = fail_recheck
    assert run()["cause"]["kind"] == "incomplete"
    assert [e.issue for e in close_release.read_closed(run.path)] == [7, 8]
    # 止まった後に人が #7 を開き直す。打ち直しは #7 を閉じ直さずに報告する
    hub.issues[7].update(state="OPEN", closedAt="")
    hub.after_close = lambda: None
    hub.calls.clear()
    again = run()
    assert again["status"] == "ok" and _results(again) == {7: "not_closed", 8: "closed"}
    assert hub.issues[7]["state"] == "OPEN" and hub.count("closed") == 0 and hub.count("open") == 0


def test_close_release_does_not_reopen_an_issue_it_did_not_close(run) -> None:
    hub = run.state["hub"]
    # 人が先に閉じた #8 は、閉じる条件を満たさなくても開き直さずに報告する
    hub.record[-1] = Authored("octocat", "OWNER", _check((7, "passed", NOW), (8, "failed", NOW)))
    hub.issues[8].update(state="CLOSED", closedAt="2026-11-01T00:00:00Z")
    got = run()
    assert _results(got) == {7: "closed", 8: "already_closed"} and "閉じる条件を満たさない" in got["items"][1]["reason"]
    assert hub.issues[8]["state"] == "CLOSED" and hub.count("open") == 0


def test_close_release_without_an_acceptance_map_writes_nothing_and_returns_the_reading(run, tmp_path: Path, last_result, capsys) -> None:
    hub = _Hub(_check((7, "passed", NOW)))
    run.state["hub"] = hub
    got = run()
    assert got["status"] == "stopped" and got["cause"]["kind"] == "not_applicable"
    assert got["outputs"]["released_at"] == RELEASED_AT and got["outputs"]["bodies"][0]["number"] == PR
    assert hub.count("comments") == 1 and hub.count("nodes") == 0 and not run.path.exists()
    # 保存したこの出力を close-check --records が受ける
    saved = tmp_path / "records.json"
    saved.write_text(json.dumps(got), encoding="utf-8")
    records_cli.main(["--cwd", str(tmp_path), "close-check", "7", "--records", str(saved)])
    assert last_result(capsys.readouterr().out)["status"] == "ok"


def test_close_release_stops_while_another_run_holds_the_state(run) -> None:
    run.path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(run.path) + ".lock", timeout=0):
        got = run()
    assert got["cause"]["kind"] == "store_in_use" and run.state["hub"].count("closed") == 0


def test_close_release_needs_a_retrospective_comment_after_the_last_release_record(run) -> None:
    hub = run.state["hub"]
    line = "振り返り: https://github.com/o/r/issues/{}#issuecomment-{}"
    hub.issues[7]["body"] = "本文\n\n" + line.format(7, 100) + "\n"
    hub.issues[8]["body"] = "本文\n\n" + line.format(8, 200) + "\n" + line.format(8, 100) + "\n"
    hub.times = {"100": "2026-11-09T00:00:00Z", "200": "2026-11-11T00:00:00Z"}
    got = run(cd.RETRO)
    assert _results(got) == {7: "not_closed", 8: "closed"} and got["items"][0]["reason"] == cd.NO_RETRO
    # 同じコメントの投稿時刻は 1 回だけ照会する
    assert sorted(c[1] for c in hub.calls if c[0] == "comment") == ["100", "200"]
