"""`ndf supervisor` の外の口のうち、デフォルトブランチから測る値と材料に載せる計画の現状固定テスト（#5957）。git は本物、GitHub は偽物を使う。"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import judge_materials
from ndf.domains.queue import world as world_mod

AT = "2026-12-13T09:00:00+09:00"


def _git(cwd: Path, *args: str) -> str:
    who = ("-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null")
    return subprocess.run(["git", *who, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _commit(repo: Path, name: str, text: str, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("GIT_COMMITTER_DATE", AT)
    (repo / name).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", name)
    return _git(repo, "rev-parse", "HEAD")


class Hub:
    repo = "o/r"

    def __init__(self) -> None:
        self.asked: list[str] = []
        self.conclusion = "failure"

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        if path == "/repos/o/r/actions/runs":  # 先頭のコミットの実行と起動のイベント
            runs = [
                {"check_suite_id": 10, "event": "push"},
                {"check_suite_id": 20, "event": "schedule"},
                {"check_suite_id": 30, "event": "push"},
            ]
            return {"workflow_runs": runs}
        self.asked.append(params["q"])
        return {"items": [{"number": 7, "title": "入った", "body": "本文"}]}

    def pages(self, path: str, params: Any = None) -> list[Any]:
        return []

    def check_runs(self, head: str) -> list[dict[str, Any]]:
        run = {"status": "completed", "conclusion": self.conclusion, "completed_at": AT, "started_at": AT}
        names = [("test", 10), ("stale", 20), ("lint", 30)]  # 必須で push・必須で定期実行・必須でない
        return [{**run, "name": name, "id": suite, "check_suite": {"id": suite}} for name, suite in names]

    def branch_rules(self, branch: str) -> list[dict[str, Any]]:
        checks = [{"context": "test"}, {"context": "stale"}]
        return [{"type": "required_status_checks", "parameters": {"required_status_checks": checks}}]


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, str, str]:
    """リモートのデフォルトブランチが手元より 1 コミット進んだリポジトリ・最初のコミット・リモートの先頭。"""
    writer = tmp_path / "writer"
    writer.mkdir()
    _git(writer, "init", "-b", "main")
    first = _commit(writer, "a.py", "1\n2\n", monkeypatch)
    main = tmp_path / "main"
    _git(tmp_path, "clone", str(writer), str(main))
    head = _commit(writer, "a.py", "1\n3\n4\n", monkeypatch)  # 追加 2 行・削除 1 行
    return main, first, head


def _world(monkeypatch: pytest.MonkeyPatch) -> tuple[world_mod.World, Hub]:
    world, hub = world_mod.World(1), Hub()
    monkeypatch.setattr(world, "_hub", lambda main: hub)
    return world, hub


def test_測る値は取得し直したデフォルトブランチの先頭までの増減の和とマージした_PR_の数(
    repo: tuple[Path, str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    main, first, head = repo
    world, hub = _world(monkeypatch)
    assert tuple(world.measure(str(main), None))[:3] == (head, 0, 0) and hub.asked == []  # 初めての判断では測らない
    _git(main.parent / "writer", "tag", "demo--v1.2.3", head)  # CD がリモートにだけ付けたタグ
    assert tuple(world.measure(str(main), {"commit": first, "at": AT})) == (head, 3, 1, "demo--v1.2.3")
    assert hub.asked == ["repo:o/r is:pr is:merged base:main merged:>2026-12-13T00:00:00Z"]


def test_バージョンを出す範囲は最後のタグから_タグが無ければ最初のコミットから測る(
    repo: tuple[Path, str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    main, first, _head = repo
    world, _hub = _world(monkeypatch)
    pulls = [{"number": 7, "title": "入った"}]
    assert world.release_scope(str(main)) == {"since": first, "lines": 3, "pulls": pulls}
    _git(main, "tag", "v1", first)
    assert world.release_scope(str(main)) == {"since": "v1", "lines": 3, "pulls": pulls}


@pytest.mark.parametrize(
    ("queue", "hours", "labels", "blocking", "held"),
    [
        ({}, 1, [], 0, True),
        ({}, 3, [], 0, False),  # 既定の 2 時間を過ぎた
        ({"patch_interval_hours": 0}, 1, [], 0, False),  # 0 なら待たない（#7830）
        ({}, 1, ["ndf: from o/consumer"], 0, False),  # 利用先が起票した直し
        ({}, 1, ["ndf: from o/r"], 0, True),  # 自分のリポジトリが起票した直しは利用先を待たせない
        ({}, 1, [], 1, False),  # 利用先の Issue が blocked by で待つ直し
    ],
)
def test_自動の_PATCH_は前のバージョンから間隔の内は待たせ_利用先が待っている直しがあれば待たせない(
    repo: tuple[Path, str, str],
    monkeypatch: pytest.MonkeyPatch,
    queue: dict[str, int],
    hours: int,
    labels: list[str],
    blocking: int,
    held: bool,
) -> None:
    main, _first, _head = repo
    settings_file = main / ".ndf" / "release.json"
    settings_file.parent.mkdir(exist_ok=True)
    settings_file.write_text(json.dumps({"version": 1, "queue": queue}), encoding="utf-8")
    writer = main.parent / "writer"
    (writer / "b.py").write_text("1\n")
    monkeypatch.setenv("GIT_COMMITTER_DATE", (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat())
    _git(writer, "add", "-A")
    _git(writer, "commit", "-m", "v2")
    _git(writer, "tag", "v2")  # CD がリモートにだけ付けたタグ
    world, hub = _world(monkeypatch)
    issue = {"number": 7, "title": "直した", "labels": [{"name": n} for n in labels], "issue_dependencies_summary": {"blocking": blocking}}
    waiting = {"number": 1, "title": "待つ", "state": "open", "html_url": "https://github.com/o/consumer/issues/1"}
    monkeypatch.setattr(hub, "rest", lambda *_a, **_k: {"items": [issue]})
    monkeypatch.setattr(hub, "pages", lambda *_a, **_k: [waiting])
    reason = world.release_hold(str(main))
    assert (reason is not None) is held
    assert reason is None or "v2" in reason


def test_デフォルトブランチの先頭の_CI_が落ちていれば_止める必須のチェックと止めない定期実行と必須でないチェックを分けて返し_通れば_None(
    repo: tuple[Path, str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    main, _first, head = repo
    world, hub = _world(monkeypatch)
    assert world.base_ci(str(main)) == {"branch": "main", "commit": head, "failed": ["test"], "loose": ["lint", "stale"]}
    hub.conclusion = "success"
    assert world.base_ci(str(main)) is None


def test_先頭のコミットに検査の実行が無ければ_落ちているとも終わっていないとも読まない(
    repo: tuple[Path, str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """main への push で検査を流さないリポジトリ（#6819）で、マージを止めたまま待ち続けない。"""
    main, _first, _head = repo
    world, hub = _world(monkeypatch)
    monkeypatch.setattr(hub, "check_runs", lambda head: [])
    assert world.base_ci(str(main)) is None and world.base_settled(str(main))


def test_材料には前に判断した後に入った_PR_と計画の決まった項目が載り_利用先の読み取りが失敗しても続ける(
    repo: tuple[Path, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    main, first, _head = repo
    world, _hub = _world(monkeypatch)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    monkeypatch.setattr(world, "rules", lambda main: judge_materials.repo_rules({}, "main"))
    rows = [{"name": "#4", "result": "running", "pr": None}, {"name": "#5", "result": "done", "pr": 1}]
    monkeypatch.setattr(world_mod.report, "progress_rows", lambda folder, numbers=(): rows)

    def broken(main: str) -> Any:
        raise RuntimeError("届かない")

    monkeypatch.setattr(world, "downstream", broken)
    entry = {"last": {"commit": first, "at": AT}, "queue": [4], "named": [4], "leaving": False}
    got = world.materials(str(main), entry, {"reasons": ["r"], "metrics": {"m": 1}}, [{"text": "先に"}])
    assert got["merged_pulls"] == [{"number": 7, "title": "入った", "body": "本文"}]
    assert got["downstream"] == {"error": "RuntimeError: 届かない"}
    assert got["unreleased"] == {"since": first, "lines": 3, "pulls": [{"number": 7, "title": "入った"}]}
    assert (got["runs"], got["wishes"]) == ([rows[0]], ["先に"])
    assert list(got["plan"]) == [
        "priority",
        "scope",
        "authors",
        "assignee",
        "assignee_unread",
        "filtered",
        "needs_reason",
        "in_scope",
        "outside_why",
        "named",
        "queue",
        "order",
        "running",
        "stuck",
        "asks",
        "release",
        "release_held",
        "release_answer",
        "release_ask",
        "release_run",
        "release_stop",
        "repeated",
        "approvals",
        "answers",
        "locked",
        "owned_elsewhere",
        "blocked",
        "unblock",
        "waits",
        "holds",
        "escalated",
        "stocktake_pending",
        "facts",
        "debts",
        "stopping_bugs",
    ]
    assert got["plan"]["queue"] == got["plan"]["named"] == [4] and got["plan"]["running"] is None


def test_ndf_run_が記録を残さずに終われば止まりとする(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world, _hub = _world(monkeypatch)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    monkeypatch.setattr(world_mod.report, "progress_rows", lambda folder, numbers: [])
    assert world.run_states("/repo", []) == {}
    assert world.run_states("/repo", [4]) == {4: ("stopped", None, "ndf run が記録を残さずに終わった")}


def test_メインディレクトリの設定が壊れていれば_初期開発でも本番へ入れる前に問う(
    repo: tuple[Path, str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    main, _first, _head = repo
    world, _hub = _world(monkeypatch)
    monkeypatch.setattr(world_mod.destination, "project_at", lambda main, at: {"phase": "initial"})
    assert world.rules(str(main))["approval"]["production"] is False
    (main / ".ndf").mkdir(exist_ok=True)
    (main / ".ndf/project.json").write_text(json.dumps({"phase": "initial", "branch_strategy": {"kind": 1}}))
    rules = world.rules(str(main))
    assert rules["approval"]["production"] is True and "壊れている" in rules["error"]


def test_宛て先の設定が有るのに読めなければ_既定に倒さず本番へ入れる前に問う(
    repo: tuple[Path, str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    main, _first, _head = repo
    world, _hub = _world(monkeypatch)

    def unreadable(main: Path, at: str) -> dict:
        raise world_mod.Failed(f"`{at}` の .ndf/project.json を読めない")

    monkeypatch.setattr(world_mod.destination, "project_at", unreadable)
    rules = world.rules(str(main))
    assert rules["approval"]["production"] is True and "読めない" in rules["error"]


def test_閉じた_Issue_だけを開き直す(monkeypatch: pytest.MonkeyPatch) -> None:
    world, hub = _world(monkeypatch)
    sent: list[Any] = []
    states = {1: "closed", 2: "open"}
    monkeypatch.setattr(
        hub,
        "rest",
        lambda method, path, payload=None, params=None: (
            sent.append((method, path, payload)) or {"state": states[int(path.rsplit("/", 1)[1])]}
        ),
    )
    assert world.reopen("/repo", 1) is True and ("PATCH", "/repos/o/r/issues/1", {"state": "open"}) in sent
    sent.clear()
    assert world.reopen("/repo", 2) is False and [m for m, *_ in sent] == ["GET"]
