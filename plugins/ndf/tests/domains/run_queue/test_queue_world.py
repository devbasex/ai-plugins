"""`ndf supervisor` の外の口（`world`）: 閉じる Issue には根拠の値を本文に残してから閉じ、起動した `ndf run` が動いている間は
前の回の記録に関わらず流しているとみなす（#5880）。"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from relay_children import put_usage, register
from strategy_fixture import section
from ndf.adapters import github
from ndf.contracts import facts
from ndf.domains.queue import account_state, account_usage, judge_materials, ndf_bug, run_progress, settle, shape
from ndf.domains.queue import scope as scope_mod
from ndf.domains.queue import world as world_mod
from ndf.domains.run import halt, leftover

from .test_queue_plan import FAULT, answer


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


# Issue の一覧の 1 件の作成者
BY = {"user": {"login": "w", "id": 1}, "author_association": "MEMBER"}


def test_閉じる_Issue_は根拠の値を本文に残してから閉じる(monkeypatch: pytest.MonkeyPatch) -> None:
    hub = Hub()
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: hub)
    world.close("/repo", 5, "fixed_elsewhere", "PR 70 が a.py の同じ関数を直した")
    assert hub.sent == [
        (
            "PATCH",
            "/repos/o/r/issues/5",
            {"body": "元の本文\n\n## ndf supervisor が閉じた理由（fixed_elsewhere）\n\nPR 70 が a.py の同じ関数を直した"},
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
    limit = world_mod.limits.seconds(run_progress.STALL)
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
    assert got[4][:2] == (shape.STALLED, "build") and "工程 build" in str(got[4][2])
    assert got[5] == ("running", "check", None)
    assert got[6] == ("waiting", "approve", "承認待ち")  # 承認待ちは進まなくても止まりにしない
    world._procs.clear()  # 計画の外で起動した ndf run（計画が起動したものは `test_止めた後も残る計画が起動した_ndf_run_は組ごと終わらせる`）
    stopped: list[Any] = []
    items = [halt.stop_item(4, halt.REQUESTED, "確かめられない"), halt.stop_item(5, halt.USER_STOP, halt.REASON)]
    monkeypatch.setattr(world_mod.stop, "stop_issues", lambda folder, numbers, environ: (stopped.append((folder, numbers)) or items, []))
    assert world.stop("/repo", [4, 5]) == [4]  # 止まりを確かめられなかった Issue だけを返す
    assert stopped == [(tmp_path, [4, 5])]


@pytest.mark.parametrize("result", [halt.REQUESTED, halt.NOT_RUNNING])
def test_止めた後も残る計画が起動した_ndf_run_は組ごと終わらせ_止まったものとして返す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, result: str
) -> None:
    """記録が前のプロセスのままなら `--stop` は動いていないと読む（`not_running`）。どちらも計画が起動したプロセスは固まっている（#6424）。"""
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    world._procs[("/repo", 1023)] = proc
    monkeypatch.setattr(
        world_mod.stop, "stop_issues", lambda folder, numbers, environ: ([halt.stop_item(1023, result, "固まっている")], [])
    )
    try:
        assert world.stop("/repo", [1023]) == []
        assert proc.poll() is not None
    finally:
        proc.kill()
        proc.wait()


def test_進まない_ndf_run_に止める求めを書いてから決まった秒を過ぎたら緊急停止へ切り替える(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    halt.request(tmp_path, 4)  # 前の周で止める求めを書いたが、工程の境目に来ない
    old = {**json.loads((tmp_path / halt.FOLDER / "4.json").read_text())}
    old["since"] = old["at"] = time.time() - world_mod.limits.seconds(world_mod.STOP_NOW) - 1
    (tmp_path / halt.FOLDER / "4.json").write_text(json.dumps(old))
    halt.request(tmp_path, 5)  # 今の周で初めて求める
    calls: list[tuple[str, list[int], Any]] = []
    now_items = [halt.stop_item(4, halt.USER_STOP, halt.STALL_NOW_REASON)]
    monkeypatch.setattr(
        world_mod.stop, "stop_now", lambda folder, numbers, environ, reason: (calls.append(("now", numbers, reason)), (now_items, []))[1]
    )
    monkeypatch.setattr(
        world_mod.stop, "stop_issues", lambda folder, numbers, environ: (calls.append(("stop", numbers, None)), ([], []))[1]
    )
    assert world.stop("/repo", [4, 5]) == []
    assert calls == [("now", [4], halt.STALL_NOW_REASON), ("stop", [5], None)]


def test_状態の項目に緊急停止の理由と止めた工程が出る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from ndf.domains.queue import status
    from ndf.domains.run import stops

    folder = tmp_path / "run"
    monkeypatch.setattr(status.places, "resolve", lambda name, main: folder)
    stops.write(
        folder, [4], stops.emergency_note("merge", {"command": "ndf supervisor --pause", "pid": 1, "session": None}), halt.PAUSE_NOW_REASON
    )
    stops.write(folder, [5], stops.no_change_note(), stops.NO_CHANGE)
    got = status.emergency_stops("/repo", {"running": [4, 5], "stuck": []})
    assert got == {"#4": f"{halt.PAUSE_NOW_REASON}（止めた工程: merge）"}


def test_計画のプロセスを起動し直しても_起動した_ndf_run_が動いていれば_同じ_Issue_の_2_本目を起動しない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[tuple[str, ...]] = []

    def command(*args: str) -> list[str]:
        started.append(args)
        return [sys.executable, "-c", "import time; time.sleep(60)"]

    monkeypatch.setattr(world_mod.child_command, "ndf_command", command)
    monkeypatch.setattr(world_mod.World, "_run_folder", lambda self, _main: tmp_path / "run")
    first = world_mod.World(1)
    first.launch(str(tmp_path), 7)
    again = world_mod.World(1)  # 起動の結果を記録する前に落ち、起動のステップを流し直した計画のプロセス
    try:
        again.launch(str(tmp_path), 7)
        again.answer(str(tmp_path), 7, True, None)
        assert started == [("run", "7")]
    finally:
        first._procs[(str(tmp_path), 7)].kill()
        first._procs[(str(tmp_path), 7)].wait(30)
    again.launch(str(tmp_path), 7)  # 1 本目が終われば続きを起動する
    try:
        assert started == [("run", "7"), ("run", "7")]
    finally:
        again._procs[(str(tmp_path), 7)].kill()
        again._procs[(str(tmp_path), 7)].wait(30)


def test_材料は_Issue_ごとの最後の_ndf_run_の結果と_partial_の残りの条件と_進行を持つ(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub()
    body = "やること\n\n## 進行\n\n実機で確かめた\n\n## 別\n"
    issue = {"number": 5, "title": "t", "labels": [], "body": body, "html_url": "https://github.com/o/r/issues/5", **BY}
    hub.pages = lambda path, params: [issue, {**issue, "number": 6, "body": "x", "html_url": "https://github.com/o/r/issues/6"}]  # type: ignore[attr-defined]
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: hub)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    monkeypatch.setattr(world, "rules", lambda main: judge_materials.repo_rules({}, "main"))
    rows = [
        {"name": "#5", "result": "partial", "reason": None, "pr": 70, "unmet": ["human: 実機で確かめる"]},
        {"name": "#6", "result": "partial", "reason": None, "pr": 71, "unmet": ["human: a", "human: b"]},
    ]
    monkeypatch.setattr(
        world_mod.report, "progress_rows", lambda folder, numbers=(): [r for r in rows if not numbers or int(r["name"][1:]) in numbers]
    )
    got = world.materials("/repo", {"last": None}, {"reasons": [], "metrics": None}, [])
    assert got["issues"][0]["run"] == {"result": "partial", "pr": 70, "unmet": ["human: 実機で確かめる"]}
    assert got["issues"][0]["progress"] == "実機で確かめた"
    assert got["verifying"] == [
        {"issue": 5, "reason": "human: 実機で確かめる", "progress": "実機で確かめた"},
        {"issue": 6, "reason": "human: a / human: b", "progress": None},
    ]
    assert world.run_states("/repo", [6]) == {6: ("partial", None, "human: a / human: b")}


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
    hub.aliased = lambda selections: {n: None for n in selections}  # type: ignore[attr-defined]
    assert world.blocked("/repo") == [2]  # 相手を読めなければ待つ
    hub.sent.clear()
    assert world.unblock("/repo", 2, 1, None) == "o/r"
    assert hub.sent == [("GET", "/repos/o/r/issues/1", None), ("DELETE", "/repos/o/r/issues/2/dependencies/blocked_by/9001", None)]


# 設計の PR だけがマージされ、承認を待つ相手の残り（#6779）
DESIGN = "decide: 設計の承認: https://github.com/o/r/pull/70"


@pytest.mark.parametrize(
    "row, body, blockers, blocked",
    [
        ({}, "x", ["o/r#1"], []),  # マージ済みで確かめだけが残る
        ({}, "x\n\n## 進行\n\n確かめた\n", ["o/r#1"], []),  # 確かめが済み、閉じるのを待つ
        ({}, "x\n\n## 着手の条件\n\n- after: #9\n", ["o/r#1"], [2]),  # 着手の条件が揃い、確かめを流す（#6154）
        ({"unmet_code": True, "unmet": ["after: #9", "human: 実機で確かめる"]}, "x", ["o/r#1"], [2]),  # 残りにコードの作業がある
        ({"unmet": ["未実装", "human: 実機で確かめる"]}, "x", ["o/r#1"], [2]),  # 条件の形で書かれていない未実装の行が残る（#6312）
        ({"result": "running"}, "x", ["o/r#1"], [2]),
        ({}, "x", ["o/r#1", "o/r#3"], [2]),  # ほかの相手が残る
        ({}, "x", ["o/other#1"], [2]),  # 番号が同じ別のリポジトリの Issue
        ({"unmet": [DESIGN]}, "x", ["o/r#1"], [2]),  # 回答の無い設計の承認が残る（#6779）
        ({"unmet": [DESIGN, "未実装の作り"]}, "x", ["o/r#1"], [2]),  # 設計の承認と、承認の後に作る行が残る（#6779）
        ({"unmet": ["decide: 方針を A か B から選ぶ"]}, "x", ["o/r#1"], [2]),  # 回答の無い方針の選択が残る（#6779）
        ({"unmet": [DESIGN, "human: 実機で確かめる"]}, f"x\n\n## 受け入れ条件\n\n- [x] {DESIGN}（承認者・2026-12-21）\n", ["o/r#1"], []),
    ],
)
def test_blocked_by_の相手がマージ済みで確かめだけ残る_Issue_なら待たない(
    monkeypatch: pytest.MonkeyPatch, row: dict[str, Any], body: str, blockers: list[str], blocked: list[int]
) -> None:
    hub = Hub()
    waiting = {"number": 2, "body": "y", "labels": [], "issue_dependencies_summary": {"blocked_by": len(blockers)}}
    opened = [{"number": 1, "body": body, "labels": []}, waiting, {"number": 3, "body": "z", "labels": []}]
    hub.pages = lambda path, params: opened  # type: ignore[attr-defined]
    pairs = [b.split("#") for b in blockers]
    nodes = [{"number": int(n), "state": "OPEN", "html_url": f"https://github.com/{repo}/issues/{n}"} for repo, n in pairs]
    hub.aliased = lambda selections: {"2": {"title": "t", "state": "OPEN", "blockedBy": {"nodes": nodes}}}  # type: ignore[attr-defined]
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: hub)
    merged = {"name": "#1", "result": "partial", "pr": 70, "unmet": ["human: 実機で確かめる"], **row}
    monkeypatch.setattr(world, "_rows", lambda main, numbers: [merged] if 1 in numbers else [])
    assert world.blocked("/repo") == blocked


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
    assert _material(world, monkeypatch, tmp_path, judge_materials.repo_rules({}, "main"))["downstream"] == got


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
    rules = judge_materials.repo_rules({"phase": "production", "branch_strategy": strategy}, "develop")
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
    rules = judge_materials.repo_rules({}, "main")
    assert rules == {
        "phase": None,
        "base": "main",
        "production": "main",
        "verify": [],
        "approval": {"production": True, "target": None, "via": None},  # フェーズが無ければ運用中と同じに扱う（#6012）
        "release": None,
        "accountability": [],  # 説明責任のある所の設定が無い（#6304）
    }
    assert judge_materials.repo_rules({"phase": "prod"}, "main") == rules  # 選択肢の外の値も、無いときと同じ
    assert judge_materials.repo_rules({"phase": "initial"}, "main")["approval"]["production"] is False
    broken = judge_materials.repo_rules({"phase": "early", "branch_strategy": {"kind": 1}}, "main")
    assert broken["approval"]["production"] is True and "壊れている" in broken["error"]  # 壊れた設定でも止めない
    assert _material(world_mod.World(1), monkeypatch, tmp_path, rules)["rules"] == rules


def _marked(kind: str, *envs: dict[str, Any]) -> dict[str, Any]:
    """本番ブランチの環境 `envs`（承認の明示の設定など）を足したブランチ戦略の設定。"""
    strategy = section(kind)
    strategy["deploy_environments"] = [{"name": f"e{i}", "role": "production", "channel": "production", **e} for i, e in enumerate(envs)]
    return strategy


@pytest.mark.parametrize(
    ("phase", "strategy", "asks"),
    [
        ("initial", section("web-develop"), True),
        ("initial", section("mobile"), True),
        ("initial", _marked("web-develop", {"approval": False}), True),  # 矛盾は問う側に倒す
        ("initial", {"kind": 1}, True),  # 読めない設定も問う
        ("initial", section("plugin"), False),
        ("production", section("plugin"), True),
        ("initial", _marked("plugin", {"approval": True}), True),
        ("production", _marked("plugin", {"approval": False}), False),
        ("production", _marked("plugin", {"approval": False}, {}), True),  # 書いていない環境があればフェーズで決める
        ("initial", _marked("plugin", {"approval": False}, {"approval": True}), True),
    ],
)
def test_本番へ入れる承認の要否は_明示の設定を先に見て_無いときだけフェーズで決める(
    phase: str, strategy: dict[str, Any], asks: bool
) -> None:
    rules = judge_materials.repo_rules({"phase": phase, "branch_strategy": strategy}, "main")
    assert rules["approval"]["production"] is asks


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
    monkeypatch.setattr(world, "_start", lambda main, key, *args, **_kw: started.append(args))
    world.answer("/repo", 4, True, None)
    world.answer("/repo", 5, False, "文言を直す")
    world.answer("/repo", 6, True, None, "山田")
    assert started == [("4", "--approve"), ("5", "--reject", "文言を直す"), ("6", "--approve", "--by=山田")]


def test_6983_Issue_の_ndf_run_の標準エラーは_番号ごとのファイルに前の回の分へ足して残す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    monkeypatch.setattr(world, "_alive", lambda main, key: True)  # スロットを渡す手順は見ない

    def started(main: str, key: int, *args: str, err: Any = None, **_kw: Any) -> None:
        err.write(f"{key} の回の標準エラー\n".encode())

    monkeypatch.setattr(world, "_start", started)
    world.launch("/repo", 4)
    world.launch("/repo", 4)  # 落ちた実行を流し直しても、前の回の理由は消えない
    assert (tmp_path / "queue-run-4.err").read_text(encoding="utf-8") == "4 の回の標準エラー\n" * 2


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
    monkeypatch.setattr(account_state.login, "account_login_problem", lambda environ, cwd, wanted: "ログインしていない")
    got = world.auth("/repo")
    assert set(got) == {"gh", "claude"} and "Bad credentials" in got["gh"]
    assert world.auth("/repo") == {"claude": "ログインしていない"}


def test_アカウントの使用率は登録簿の取得の記録から上限と見込みの量が入らないこととリセットの時刻を読む(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in (*facts.ids("env", child="account-drop"), "NDF_ACCOUNTS_DIR", "NDF_CLAUDE_ACCOUNT", "NDF_RELAY_SESSION", "NDF_RELAY_PIN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("CLAUDE_CODE_USE_BEDROCK", raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    assert world_mod.World(1).usage() == []  # 登録簿にアカウントが無ければ絞らない
    register(tmp_path, "work1", "work2", "work3")
    put_usage(tmp_path, "work1", 100)  # 1 時間後に解ける 5 時間の窓が上限
    put_usage(tmp_path, "work2", 95)  # 上限とみなす値（98%）の手前だが、ndf run の呼び出しの見込みの量が残りに入らない
    put_usage(tmp_path, "work3", 10)
    rows = {r["name"]: r for r in world_mod.World(1).usage()}
    assert (rows["work1"]["limited"], rows["work2"]["limited"], rows["work3"]["limited"]) == (True, False, False)
    assert (rows["work2"]["near"], rows["work3"]["near"]) == (True, False)
    assert rows["work1"][account_usage.RESETS] is not None and rows["work2"][account_usage.RESETS] is None


TITLE = "ndf run: 検査が工程の外のファイルで落ちる"


class NdfHub(Hub):
    """NDF のリポジトリの偽物。`same` があれば開いた Issue の一覧に入れる。"""

    repo = ndf_bug.NDF_REPO

    def viewer(self) -> github.Viewer:
        return github.Viewer("me", 42)

    def __init__(self, same: Any = None) -> None:
        super().__init__()
        self.same = same

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        self.sent.append((method, path, payload))
        if method == "POST" and path.endswith("/issues"):
            return {"number": 5990, "id": 77}
        return None

    def pages(self, path: str, params: Any = None) -> list[dict[str, Any]]:
        assert path == f"/repos/{self.repo}/issues" and params["state"] == "open"
        url = f"https://github.com/{self.repo}"
        other = {"title": "ほかの題", "number": 1, "body": None, "html_url": f"{url}/issues/1", "user": BY["user"]}
        pull = {"title": TITLE, "number": 2, "body": ndf_bug.cause_line(FAULT), "html_url": f"{url}/pull/2"}
        return [other, pull, *([] if self.same is None else [{"user": {"id": 42}, **self.same, "html_url": f"{url}/issues/5990"}])]


def _report(monkeypatch: pytest.MonkeyPatch, ndf: NdfHub, main: str) -> tuple[Hub, int]:
    source = Hub()
    source.repo = "o/fac"
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda m: source)
    monkeypatch.setattr(world, "_ndf_hub", lambda: ndf)
    got = world.report_ndf(main, 12, FAULT, TITLE, "検査が落ちた")
    return source, got


def test_NDF_の不具合は起票元のラベルつきで_NDF_のリポジトリへ起票し_止まった_Issue_の_blocked_by_に足す(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ndf = NdfHub()
    source, got = _report(monkeypatch, ndf, "/repo/fac")
    assert got == 5990
    created = [s for s in ndf.sent if s[0] == "POST" and s[1].endswith("/issues")]
    assert len(created) == 1 and created[0][1] == f"/repos/{ndf_bug.NDF_REPO}/issues"
    payload = created[0][2]
    assert payload["labels"] == ["ndf: from o/fac"]
    assert ndf_bug.cause_line(FAULT) in payload["body"].splitlines()
    assert payload["body"].startswith("起票元: o/fac（o/fac#12")  # 材料に載る先頭の 300 字の中
    assert source.sent == [("POST", "/repos/o/fac/issues/12/dependencies/blocked_by", {"issue_id": 77})]


@pytest.mark.parametrize(
    "found", [{"title": TITLE, "body": None}, {"title": "別の題", "body": f"起票元: o/b\n{ndf_bug.cause_line(FAULT)}\n\n本文"}]
)
def test_同じ題か同じ原因の_NDF_の不具合の_2_回目は新しく起票せず本文に追記する(
    monkeypatch: pytest.MonkeyPatch, found: dict[str, Any]
) -> None:
    ndf = NdfHub({**found, "number": 5990, "id": 77})
    source, got = _report(monkeypatch, ndf, "/repo/fac")
    assert got == 5990
    assert not [s for s in ndf.sent if s[0] == "POST" and s[1].endswith("/issues")]  # 起票しない
    patch = [s for s in ndf.sent if s[0] == "PATCH"]
    assert patch[0][1] == f"/repos/{ndf_bug.NDF_REPO}/issues/5990"
    assert patch[0][2]["body"].startswith("元の本文\n\n## 再発") and "検査が落ちた" in patch[0][2]["body"]
    assert source.sent == [("POST", "/repos/o/fac/issues/12/dependencies/blocked_by", {"issue_id": 77})]


def test_ほかの人が作成した同じ題の_NDF_の不具合には追記せず新しく起票する(monkeypatch: pytest.MonkeyPatch) -> None:
    ndf = NdfHub({"title": TITLE, "body": None, "number": 5000, "id": 70, **BY})
    _source, got = _report(monkeypatch, ndf, "/repo/fac")
    assert got == 5990 and not [s for s in ndf.sent if s[0] == "PATCH"]


def test_起票の本文に利用先の環境の値が載らない(monkeypatch: pytest.MonkeyPatch) -> None:
    main = "/home/someone/work/fac"
    secret = "s3cr3t-token-value"
    monkeypatch.setenv("HOME", "/home/someone")
    monkeypatch.setenv("USER", "someone")
    monkeypatch.setenv("NDF_TEST_SECRET", secret)
    monkeypatch.setattr(ndf_bug.socket, "gethostname", lambda: "box-17")
    text = f"{main}/app.py で落ちた。/home/someone/.cache を読む。box-17 の someone が {secret} で入った。連絡先 a.b@example.co.jp"
    ndf = NdfHub()
    source = Hub()
    source.repo = "o/fac"
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda m: source)
    monkeypatch.setattr(world, "_ndf_hub", lambda: ndf)
    world.report_ndf(main, 12, FAULT, "題", text)
    body = next(s[2]["body"] for s in ndf.sent if s[0] == "POST")
    for value in (main, "/home/someone", "box-17", "someone", secret, "a.b@example.co.jp"):
        assert value not in body
    assert "app.py で落ちた" in body  # 環境の値でない文は残る


def test_材料に起票元のラベルのある_Issue_と_開いた_blocked_by_の数と_マイルストーンが載る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub()
    base = {"title": "t", "body": "x", "created_at": "2026-12-14T00:00:00Z", **BY}
    issues = [
        {**base, "number": 5, "labels": [{"name": "ndf: from o/fac"}], "html_url": "https://github.com/o/r/issues/5"},
        {
            **base,
            "number": 6,
            "labels": [],
            "milestone": {"title": "03 今"},
            "html_url": "https://github.com/o/r/issues/6",
            "issue_dependencies_summary": {"blocked_by": 1},
        },
        {**base, "number": 7, "labels": [], "html_url": "https://github.com/o/r/issues/7", "issue_dependencies_summary": {"blocked_by": 0}},
    ]
    hub.pages = lambda path, params: issues  # type: ignore[attr-defined]
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: hub)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    monkeypatch.setattr(world, "rules", lambda main: judge_materials.repo_rules({}, "main"))
    monkeypatch.setattr(world_mod.report, "progress_rows", lambda folder, numbers=(): [])
    got = world.materials("/repo", {"last": None}, {"reasons": [], "metrics": None}, [])
    assert got["foreign"] == [{"issue": 5, "from": "o/fac", "at": "2026-12-14T00:00:00Z"}]
    assert {i["number"]: i["blocked_by"] for i in got["issues"]} == {5: 0, 6: 1, 7: 0}
    assert {i["number"]: i["milestone"] for i in got["issues"]} == {5: None, 6: "03 今", 7: None}


# 人にしかできない確かめの残り
LEFT = "human: 実機で動く"
# マージの後に実機で確かめる残り。環境の名前に空白と括弧があり、条件の形としては読めない（#6687 の起点の #6675）
CHECK_LEFT = "check: ai-plugins の ndf supervisor（実機）: 続きを流さない"


@pytest.mark.parametrize(
    "code, body, unmet, waiting",
    [
        (False, "## 受け入れ条件\n\n- [x] 実機で動く\n", [LEFT], [{"issue": 5, "reason": LEFT, "progress": None}]),
        (True, "## 受け入れ条件\n\n- [ ] 実機で動く\n", ["選ぶ口が未実装"], []),
        (True, "## 受け入れ条件\n\n- [ ] 実機で動く\n", [CHECK_LEFT], [{"issue": 5, "reason": CHECK_LEFT, "progress": None}]),
        (False, "## 受け入れ条件\n\n- [ ] 実機で動く\n- [ ] 一覧にも出す\n", [LEFT], []),
        (False, "## 受け入れ条件\n\n- [ ] 実機で動く\n", ["選ぶ口が未実装", LEFT], []),
    ],
    ids=[
        "残りが確かめだけ",
        "残りがコードの作業",
        "check_の行だけならコードの作業ありの回答でも確かめ待ち",
        "条件が書き換えられた",
        "未実装の行と人の確かめが混ざる",
    ],
)
def test_流し直せる_partial_は確かめ待ちに入れない(code: bool, body: str, unmet: list[str], waiting: list[Any]) -> None:
    issue = {"number": 5, "title": "t", "labels": [], "body": body, "html_url": "https://github.com/o/r/issues/5", **BY}
    conditions = leftover.conditions_hash("## 受け入れ条件\n\n- [ ] 実機で動く\n")
    row = {"name": "#5", "result": "partial", "pr": 70, "unmet": unmet, "unmet_code": code, "conditions": conditions}
    assert judge_materials.open_issues([issue], [row])[1] == waiting


@pytest.mark.parametrize("since, shown", [(None, True), ("2026-12-20T00:00:00Z", True), ("2026-12-22T00:00:00Z", False)])
def test_流し直せる_partial_の材料は_残りを持ち_前の判断の後に終わったときだけ本文の先頭を付ける(since: str | None, shown: bool) -> None:
    # 現状固定（#7499）: 構造を直す前の出力をそのまま期待値にした
    body = "## 受け入れ条件\n\n- [ ] 実機で動く\n"
    issue = {"number": 5, "title": "t", "labels": [], "body": body, "html_url": "https://github.com/o/r/issues/5", "updated_at": "2026-12-19T00:00:00Z", **BY}  # fmt: skip
    row = {"name": "#5", "result": "partial", "pr": 70, "unmet": ["未実装"], "unmet_code": True, "conditions": None, "updated_at": "2026-12-21T00:00:00Z"}  # fmt: skip
    (item,), verifying, _foreign = judge_materials.open_issues([issue], [row], since=since)
    assert item["run"] == {"result": "partial", "pr": 70, "unmet": ["未実装"], "unmet_code": True}
    assert (item["body"] is not None) is shown and verifying == []
    ((bare,), _verifying, _foreign) = judge_materials.open_issues([issue], [{"name": "#5", "result": "merged", "pr": 71}])
    assert bare["run"] == {"result": "merged", "pr": 71}


@pytest.mark.parametrize(
    "code, unmet, verifying",
    [
        (True, ["選ぶ口が未実装", LEFT], []),
        (False, [LEFT], [{"issue": 5, "reason": LEFT, "progress": None}]),
        (True, [CHECK_LEFT], [{"issue": 5, "reason": CHECK_LEFT, "progress": None}]),
    ],
    ids=["残りがコードの作業", "残りが確かめだけ", "マージ後に_check_の行だけが残る"],
)
def test_partial_の直後の判断の材料は_作り直した確かめ待ちだけを持ち_コードの残る_Issue_を本文の先頭付きで流せる候補に載せる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: bool, unmet: list[str], verifying: list[Any]
) -> None:
    """マージの直後の判断では、計画の確かめ待ちは observe が置いた古い値のまま（#6557）。"""
    body = "## 受け入れ条件\n\n- [ ] 実機で動く\n"
    issue = {"number": 5, "title": "t", "labels": [], "body": body, "html_url": "https://github.com/o/r/issues/5", "updated_at": "2026-12-19T22:00:00Z", **BY}  # fmt: skip
    hub = Hub()
    hub.pages = lambda path, params: [issue]  # type: ignore[attr-defined]
    hub.issue_body = lambda number: type("Authored", (), {"body": body})()  # type: ignore[method-assign]
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: hub)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    monkeypatch.setattr(world, "rules", lambda main: judge_materials.repo_rules({}, "main"))
    monkeypatch.setattr(world, "_base", lambda main: type("Base", (), {"branch": "main"})())
    monkeypatch.setattr(world_mod.base_span, "pulls_merged_after", lambda hub, branch, at: [])
    left = verifying == []  # 残りにコードの作業があり、続きを流す
    row = {"name": "#5", "result": "partial", "reason": None, "pr": 70, "unmet": unmet, "unmet_code": code,
           "conditions": leftover.conditions_hash(body), "updated_at": "2026-12-19T22:34:00Z"}  # fmt: skip
    monkeypatch.setattr(world_mod.report, "progress_rows", lambda folder, numbers=(): [row])
    entry = {
        **shape.new_entry(),
        scope_mod.AUTHORS: scope_mod.ALL,  # 範囲でも作成者でも絞らない
        "last": {"at": "2026-12-19T22:30:00Z"},
        shape.STOCKTAKE_AT: datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "verifying": [{"issue": 5, "reason": " / ".join(unmet)}],  # observe が partial を読んで置いた値
    }
    got = world.materials("/repo", entry, {"reasons": ["キューが空いた"], "metrics": None}, [])
    assert got["verifying"] == verifying
    assert "verifying" not in got["plan"]
    assert [(i["number"], i["body"]) for i in got["issues"]] == [(5, body if left else None)]  # 確かめ待ちは本文が変わったときだけ
    assert got["held"]["count"] == 0
    assert world.code_left("/repo", [5]) == (
        {5: 2} if left else {}
    )  # 続き（continues）にするのは残りの件数のある Issue だけ（#6608・#6687）


def test_同じ_Issue_の同じ工程の止まりへ判断が補足を_2_回書いても_本文の追記は_1_件のまま(monkeypatch: pytest.MonkeyPatch) -> None:
    class Body(Hub):
        """本文を書き換える GitHub。"""

        def __init__(self) -> None:
            super().__init__()
            self.body = "元の本文\n\n## 着手の条件\n\n- human: 確かめる\n"

        def issue_body(self, number: int) -> Any:
            return type("Authored", (), {"body": self.body})()

        def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> None:
            super().rest(method, path, payload, params)
            self.body = payload["body"]

    hub = Body()
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda m: hub)
    for text in ("1 回目の補足", "2 回目の補足"):
        entry = {**shape.new_entry(), "stuck": [{"issue": 5, "state": "stopped", "step": "pr", "reason": "commit の hook が断った"}]}
        assert settle.settle_answer(world, "/repo", entry, {"answer": answer(append=[{"issue": 5, "text": text}])}, []) == []
    assert hub.body.count("## ndf supervisor の追記") == 1 and "1 回目の補足" not in hub.body
    assert hub.body.startswith("元の本文\n\n## 着手の条件\n\n- human: 確かめる\n")
    assert hub.body.endswith("## ndf supervisor の追記（工程 pr の止まり）\n\n2 回目の補足\n")


# --- プロジェクトの指針（#6489。レフェリーの判断の AI にも、指針の判断の基準を届ける） ----------------------------------


def _judge_prompt(main: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    from types import SimpleNamespace

    seen: list[str] = []

    class Seen:
        def __init__(self, *args: Any) -> None:
            pass

        def decide_talk(self, prompt: str, *args: Any) -> Any:
            seen.append(prompt)
            return SimpleNamespace(answer={}, spent=None, talk=None)

    world = world_mod.World(1)
    monkeypatch.setattr(world_mod, "Outside", Seen)
    monkeypatch.setattr(world, "_git", lambda main: SimpleNamespace(remote_repo=lambda: "o/r"))
    world.judge(str(main), {"repo": "o/r"})
    return seen[0]


def test_issue_6489_メインディレクトリに指針があれば_判断の指示に指針の本文が入る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from ndf.domains.run import skill_files

    path = tmp_path / skill_files.policy_file()
    path.parent.mkdir(parents=True)
    path.write_text("# 指針\n\n- 対応する言語は日本語だけ\n", encoding="utf-8")
    prompt = _judge_prompt(tmp_path, monkeypatch)
    assert skill_files.POLICY_RULE.format(path=path) in prompt and "- 対応する言語は日本語だけ\n" in prompt
    assert prompt.index("対応する言語は日本語だけ") < prompt.index("# 材料")


@pytest.mark.parametrize(("written", "told"), [({}, False), ({"judge_out_of_scope": False}, False), ({"judge_out_of_scope": True}, True)])
def test_issue_7568_レフェリーの指示に範囲外の決まりを入れるのは_設定で選んだときだけ(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, written: dict[str, Any], told: bool
) -> None:
    from ndf.domains.hooks import out_of_scope

    (tmp_path / ".ndf").mkdir()
    (tmp_path / ".ndf/settings.json").write_text(json.dumps({"version": 1, "queue": written}), encoding="utf-8")
    prompt = _judge_prompt(tmp_path, monkeypatch)
    assert prompt.endswith(out_of_scope.referee_section()) is told
    assert (out_of_scope.rule_text() in prompt) is told


def test_issue_6489_指針が無ければ_判断の指示に何も足さない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    prompt = _judge_prompt(tmp_path, monkeypatch)
    assert "{policy}" not in prompt and "このプロジェクトの指針" not in prompt
    assert "自分で決める。流している Issue（`running`）は止めない・queue に入れない。\n\n返すもの: " in prompt


def test_issue_6489_大きすぎる指針は_判断の指示でも上限で切って知らせる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ndf.domains.run import skill_files

    path = tmp_path / skill_files.policy_file()
    path.parent.mkdir(parents=True)
    path.write_text("あ" * (skill_files.POLICY_LIMIT + 1), encoding="utf-8")
    prompt = _judge_prompt(tmp_path, monkeypatch)
    assert "あ" * (skill_files.POLICY_LIMIT + 1) not in prompt and "あ" * skill_files.POLICY_LIMIT in prompt
    assert skill_files.POLICY_CUT.format(limit=skill_files.POLICY_LIMIT, path=path) in prompt
    assert f"指針 {path} が上限" in capsys.readouterr().err


def test_条件待ちの一覧は_ラベル_ndf_running_のある_Issue_を流していると読む(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`ndf run` が章を書く前の Issue を、人の作業待ちと知らせないため（#6804）。"""
    hub = Hub()
    url = "https://github.com/o/r/issues/"
    rows = [
        {
            "number": 5,
            "updated_at": "t",
            "body": "",
            "labels": [{"name": "ndf: waiting"}, {"name": "ndf: running (m1)"}],
            "html_url": f"{url}5",
        },
        {"number": 6, "updated_at": "t", "body": "", "labels": [{"name": "ndf: waiting"}], "html_url": f"{url}6"},
    ]
    hub.pages = lambda path, params: rows  # type: ignore[attr-defined]
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: hub)
    assert [(r["number"], r["running"]) for r in world.waiting_rows(str(tmp_path))] == [(5, True), (6, False)]
