"""`ndf queue` の外の口（`world`）: 閉じる Issue には根拠の値を本文に残してから閉じ、起動した `ndf run` が動いている間は
前の回の記録に関わらず流しているとみなす（#5880）。"""

from __future__ import annotations

import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from strategy_fixture import section
from ndf.domains.queue import plan
from ndf.domains.queue import world as world_mod


class Hub:
    repo = "o/r"

    def __init__(self) -> None:
        self.sent: list[tuple[Any, ...]] = []

    def issue_body(self, number: int) -> Any:
        return type("Authored", (), {"body": "元の本文"})()

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> None:
        self.sent.append((method, path, payload))

    def close_issue(self, number: int) -> None:
        self.sent.append(("close", number))


def test_閉じる_Issue_は根拠の値を本文に残してから閉じる(monkeypatch: pytest.MonkeyPatch) -> None:
    hub = Hub()
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: hub)
    world.close("/repo", 5, "fixed_elsewhere", "PR 70 が a.py の同じ関数を直した")
    assert hub.sent == [
        (
            "PATCH",
            "/repos/o/r/issues/5",
            {"body": "元の本文\n\n## ndf queue が閉じた理由（fixed_elsewhere）\n\nPR 70 が a.py の同じ関数を直した"},
        ),
        ("close", 5),
    ]


def test_起動した_ndf_run_が動いている間は前の回の止まりの記録に関わらず流しているとみなす(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    monkeypatch.setattr(
        world_mod.report,
        "progress_rows",
        lambda folder, numbers: [{"name": "#4", "result": "stopped", "step": "check", "reason": "前の回"}],
    )
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    world._procs[("/repo", 4)] = proc
    try:
        assert world.run_states("/repo", [4]) == {4: ("running", None, None)}
    finally:
        proc.kill()
        proc.wait()
    assert world.run_states("/repo", [4]) == {4: ("stopped", "check", "前の回")}


def test_動いている_ndf_run_の記録が決まった時間変わらなければ止まりとして返し_止めるのは_ndf_run_stop_の口(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    limit = world_mod.limits.seconds(world_mod.STALL)
    old = (datetime.now(timezone.utc) - timedelta(seconds=limit + 60)).isoformat(timespec="seconds")
    new = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows = [
        {"name": "#4", "result": "running", "step": "build", "reason": None, "updated_at": old},
        {"name": "#5", "result": "running", "step": "check", "reason": None, "updated_at": new},
        {"name": "#6", "result": "waiting", "step": "approve", "reason": "承認待ち", "updated_at": old},
    ]
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    monkeypatch.setattr(world_mod.report, "progress_rows", lambda folder, numbers: rows)
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    world._procs[("/repo", 4)] = proc  # このプロセスが起動した ndf run が動いていても、記録が進まなければ止まり
    try:
        got = world.run_states("/repo", [4, 5, 6])
    finally:
        proc.kill()
        proc.wait()
    assert got[4][:2] == (plan.STALLED, "build") and "工程 build" in str(got[4][2])
    assert got[5] == ("running", "check", None)
    assert got[6] == ("waiting", "approve", "承認待ち")  # 承認待ちは進まなくても止まりにしない
    stopped: list[Any] = []
    monkeypatch.setattr(world_mod.stop, "stop_issues", lambda folder, numbers, environ: (stopped.append((folder, numbers)) or [], []))
    world.stop("/repo", [4])
    assert stopped == [(tmp_path, [4])]


def test_材料は_Issue_ごとの最後の_ndf_run_の結果と_partial_の残りの条件と_進行を持つ(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub()
    body = "やること\n\n## 進行\n\n実機で確かめた\n\n## 別\n"
    issue = {"number": 5, "title": "t", "labels": [], "body": body, "html_url": "https://github.com/o/r/issues/5"}
    hub.pages = lambda path, params: [issue, {**issue, "number": 6, "body": "x", "html_url": "https://github.com/o/r/issues/6"}]  # type: ignore[attr-defined]
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: hub)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    monkeypatch.setattr(world, "rules", lambda main: world_mod.repo_rules({}, "main"))
    rows = [
        {"name": "#5", "result": "partial", "reason": None, "pr": 70, "unmet": ["実機で確かめる"]},
        {"name": "#6", "result": "partial", "reason": None, "pr": 71, "unmet": ["a", "b"]},
    ]
    monkeypatch.setattr(
        world_mod.report, "progress_rows", lambda folder, numbers=(): [r for r in rows if not numbers or int(r["name"][1:]) in numbers]
    )
    got = world.materials("/repo", {"last": None}, {"reasons": [], "metrics": None}, [])
    assert got["issues"][0]["run"] == {"result": "partial", "pr": 70, "unmet": ["実機で確かめる"]}
    assert got["issues"][0]["progress"] == "実機で確かめた"
    assert got["verifying"] == [
        {"issue": 5, "reason": "実機で確かめる", "progress": "実機で確かめた"},
        {"issue": 6, "reason": "a / b", "progress": None},
    ]
    assert world.run_states("/repo", [6]) == {6: ("partial", None, "a / b")}


def test_順序は_GitHub_の_blocked_by_へ足し_開いた_blocked_by_が残る_Issue_を読む(monkeypatch: pytest.MonkeyPatch) -> None:
    class DepHub(Hub):
        def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
            super().rest(method, path, payload, params)
            return {"id": 9001} if method == "GET" else None

        def pages(self, path: str, query: Any = None) -> list[dict[str, Any]]:
            return [
                {"number": 2, "issue_dependencies_summary": {"blocked_by": 1, "total_blocked_by": 1}},
                {"number": 3, "issue_dependencies_summary": {"blocked_by": 0, "total_blocked_by": 1}},  # 閉じた依存だけ
                {"number": 4},
            ]

    hub = DepHub()
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: hub)
    world.block("/repo", 2, 1)
    assert hub.sent == [("GET", "/repos/o/r/issues/1", None), ("POST", "/repos/o/r/issues/2/dependencies/blocked_by", {"issue_id": 9001})]
    assert world.blocked("/repo") == [2]


def test_利用先が待っている直しがマージ済みで未リリースなら判断の材料に入る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = "https://github.com/o/r/issues/"
    closed = [  # 前のバージョンの後に閉じた Issue（GitHub の検索の結果）
        {"number": 5903, "title": "直した", "issue_dependencies_summary": {"blocked_by": 0, "blocking": 1}},
        {"number": 5904, "title": "誰も待たない", "issue_dependencies_summary": {"blocked_by": 0, "blocking": 0}},
        {"number": 5905, "title": "依存の集計が無い"},
    ]
    blocking = [
        {"number": 576, "title": "実機で確かめる", "state": "open", "html_url": "https://github.com/volareinc/nd-factory/issues/576"},
        {"number": 9, "title": "同じリポジトリ", "state": "open", "html_url": f"{url}9"},
        {"number": 500, "title": "閉じた", "state": "closed", "html_url": "https://github.com/volareinc/nd-factory/issues/500"},
    ]
    asked: list[Any] = []

    class DepHub(Hub):
        def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
            asked.append((path, params))
            return {"items": closed}

        def pages(self, path: str, query: Any = None) -> list[dict[str, Any]]:
            asked.append((path, query))
            return blocking

    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: DepHub())
    monkeypatch.setattr(world, "_since", lambda main: (None, "main", "c9", "v12.2.3", "2026-12-13T09:00:00+09:00"))
    got = world.downstream("/repo")
    assert got == [{
        "issue": 5903, "title": "直した", "since": "v12.2.3",
        "waiting": [{"repo": "volareinc/nd-factory", "number": 576, "title": "実機で確かめる"}],
    }]  # fmt: skip
    assert asked == [
        ("/search/issues", {"q": "repo:o/r is:issue is:closed closed:>2026-12-13T00:00:00Z", "per_page": 100}),
        ("/repos/o/r/issues/5903/dependencies/blocking", {"per_page": 100}),
    ]
    monkeypatch.setattr(world, "downstream", lambda main: got)
    assert _material(world, monkeypatch, tmp_path, world_mod.repo_rules({}, "main"))["downstream"] == got


def _material(world: world_mod.World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, rules: dict[str, Any]) -> dict[str, Any]:
    hub = Hub()
    hub.pages = lambda path, params: []  # type: ignore[attr-defined]
    monkeypatch.setattr(world, "_hub", lambda main: hub)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    monkeypatch.setattr(world, "rules", lambda main: rules)
    monkeypatch.setattr(world_mod.report, "progress_rows", lambda folder, numbers=(): [])
    return world.materials("/repo", {"last": None}, {"reasons": [], "metrics": None}, [])


def test_フェーズが_production_の設定からフェーズと承認の決まりと本番と宛て先と検証のブランチとリリースの形を読み_材料に載せる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    strategy = section("web-develop")  # nd-factory のような Web アプリ: develop から main へ出す
    strategy["branches"] = {**strategy["branches"], "verify": [{"branch": "staging"}]}
    rules = world_mod.repo_rules({"phase": "production", "branch_strategy": strategy}, "develop")
    assert rules["phase"] == "production"
    assert rules["approval"]["production"] is True  # 本番へ入れる前に人の承認が必要
    assert (rules["base"], rules["production"], rules["verify"]) == ("develop", "main", ["staging"])
    assert rules["approval"] == {"production": True, "target": "release_pr", "via": "gate"}
    assert rules["release"] == {"form": "service", "strategy": "merge_base_branch", "versioned": True, "release_pr": True}
    got = _material(world_mod.World(1), monkeypatch, tmp_path, rules)
    assert got["rules"] == rules


def test_設定の無いリポジトリでも決まりと材料が作れ_宛て先のブランチがそのまま本番になる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rules = world_mod.repo_rules({}, "main")
    assert rules == {
        "phase": None,
        "base": "main",
        "production": "main",
        "verify": [],
        "approval": {"production": False, "target": None, "via": None},
        "release": None,
    }
    broken = world_mod.repo_rules({"phase": "early", "branch_strategy": {"kind": 1}}, "main")
    assert broken["approval"]["production"] is True and "壊れている" in broken["error"]  # 壊れた設定でも止めない
    assert _material(world_mod.World(1), monkeypatch, tmp_path, rules)["rules"] == rules


def test_承認の材料は_ndf_run_の記録から読み_人の回答は_approve_か_reject_を付けて_ndf_run_を起動する(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    material = {"what": "本番へのマージ", "pulls": ["https://github.com/o/r/pull/9"]}
    monkeypatch.setattr(
        world_mod.report, "progress_rows", lambda folder, numbers: [{"name": "#4", "result": "waiting", "approval": material}]
    )
    assert world.approval("/repo", 4) == material
    started: list[tuple[str, ...]] = []
    monkeypatch.setattr(world, "_start", lambda main, key, *args: started.append(args))
    world.answer("/repo", 4, True, None)
    world.answer("/repo", 5, False, "文言を直す")
    assert started == [("4", "--approve"), ("5", "--reject", "文言を直す")]


def test_知らせの口が設定されていなければ送らずに偽を返す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".git").mkdir()
    for name in ("SLACK_BOT_TOKEN", "SLACK_CHANNEL_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert world_mod.World(1).notify(str(tmp_path), "question", "#7: どちらの形にするか") is False


def test_知らせの口が設定されていれば_ndf_notify_と同じ_Slack_の口で送る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".git").mkdir()
    for name in ("SLACK_BOT_TOKEN", "SLACK_CHANNEL_ID", "SLACK_USER_MENTION"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".env").write_text("SLACK_BOT_TOKEN=t\nSLACK_CHANNEL_ID=C1\n")
    sent: list[Any] = []
    monkeypatch.setattr(world_mod.notify, "slack_call", lambda method, payload, settings, timeout: sent.append((method, payload)))
    assert world_mod.World(1).notify(str(tmp_path), "failure", "同じ失敗") is True
    assert sent == [("chat.postMessage", {"channel": "C1", "text": f"同じ失敗の繰り返し: 同じ失敗\n{tmp_path}"})]


def test_認証は_gh_の_401_と_claude_のログインの止まりを種類ごとに返し_届かない失敗は切れとみなさない(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = world_mod.World(1)
    failures = iter([world_mod.github.GitHubError("Bad credentials", 401), world_mod.github.GitHubError("届かない", 0, unreached=True)])

    class Failing(Hub):
        def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> None:
            raise next(failures)

    monkeypatch.setattr(world, "_hub", lambda main: Failing())
    monkeypatch.delenv("CLAUDE_CODE_USE_BEDROCK", raising=False)
    monkeypatch.setattr(world_mod.detach, "account_login_problem", lambda environ, cwd, wanted: "ログインしていない")
    got = world.auth("/repo")
    assert set(got) == {"gh", "claude"} and "Bad credentials" in got["gh"]
    assert world.auth("/repo") == {"claude": "ログインしていない"}
