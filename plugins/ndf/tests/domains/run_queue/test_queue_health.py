"""`ndf supervisor` の健全さの見張り（#7198）: 決まった間隔で測り、しきい値を超えたら自分で直すか、根拠を添えた Issue を 1 件だけ作る。
測りは一時の Git のリポジトリで本物の `git` を使い、起票は偽物の外の口（`World`）で見る。AI は呼ばない。"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest
from ndf import contracts
from ndf.adapters.git import Git, GitError
from ndf.domains.queue import base_span, health, health_git_cleanup, plan, shape, status, watch_health
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import world as world_mod
from ndf.domains.queue.scope import INSIDE
from ndf.domains.run import operation
from ndf.domains.run.issues import GitHubIssues

from .test_queue_filed import _labeled
from .test_queue_plan import MAIN, Fake, _close, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む

ITEM = "git-cleanup"
TITLE = f"{watch_health.TITLE_HEAD}{health.health_items()[ITEM].title}"


# --- 測り（子プロセスの中身） ---------------------------------------------------------


@pytest.fixture(name="clone")
def _clone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """まとまっていないオブジェクトのある clone。ベースブランチの先頭は手元の先頭にする。"""
    place = tmp_path / "clone"
    place.mkdir()
    git_sandbox.sh(place, "init", "-q", "-b", "main")
    _set(place, {})
    monkeypatch.setattr(
        health.debt_run,
        "patrol_base",
        lambda main: base_span.Base(Git(main), "main", git_sandbox.sh(main, "rev-parse", "HEAD", strip=True)),
    )
    return place


def _set(place: Path, items: dict[str, Any], **more: Any) -> None:
    (place / ".ndf").mkdir(exist_ok=True)
    (place / ".ndf/project.json").write_text(json.dumps({"version": 1, "workflow": {"health": {"items": items, **more}}}))
    git_sandbox.sh(place, "add", "-A")
    git_sandbox.sh(place, "commit", "-qm", "設定", identity=True)


def _measure(place: Path) -> dict[str, Any]:
    return dict(health.measure_all(place)["metrics"][health.KEY])


def _row_of(got: dict[str, Any], name: str = ITEM) -> dict[str, Any]:
    return next(row for row in got["rows"] if row["id"] == name)


def _gc_log(place: Path) -> Path:
    return place / ".git" / health_git_cleanup.GC_LOG


def test_しきい値の中なら掃除せずに_まとまっていない量を測る(clone: Path) -> None:
    row = _row_of(_measure(clone))
    assert (row["id"], row["over"], row["fixed"], row["error"]) == (ITEM, False, None, None)
    assert 0 < row["value"] < 1
    assert Git(clone).run("count-objects", "-v").splitlines()[0] != "count: 0"  # 掃除していない


def test_しきい値を超えたら承認を求めずに掃除し_未到達のオブジェクトもまとめて測り直す(clone: Path) -> None:
    (clone / "lost").write_text("未到達")
    git_sandbox.sh(clone, "hash-object", "-w", "lost")
    (clone / "lost").unlink()
    _set(clone, {ITEM: {"target": 0, "threshold": 0.001}})
    row = _row_of(_measure(clone))
    assert row["fixed"]["before"] > 0.001
    assert (row["value"], row["over"]) == (0, False)


def test_自動の掃除が止まっていれば_量が少なくても掃除して再び動くようにする(clone: Path) -> None:
    _gc_log(clone).write_text("fatal: 前の掃除の失敗\n")
    row = _row_of(_measure(clone))
    assert row["fixed"] is not None and not row["over"]
    assert not _gc_log(clone).exists()


def test_掃除に失敗すれば_失敗の理由を持って超えたまま返す(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _gc_log(clone).write_text("fatal: 前の掃除の失敗\n")

    def refuse(asked: health.Asked) -> str:
        raise GitError("空きが無い")

    monkeypatch.setattr(health_git_cleanup, "fix_health", refuse)
    row = _row_of(_measure(clone))
    assert row["over"] and "空きが無い" in row["fixed"]["said"] and "前の掃除の失敗" in row["broken"]


def test_設定で切ったものは測らず_知らない_ID_と件数の上限を返す(clone: Path) -> None:
    _set(clone, {**{name: {"enabled": False} for name in health.health_items()}, "no-such": {}}, max_open=1)
    got = _measure(clone)
    assert (got["rows"], got["unknown"], got["max_open"], got["error"]) == ([], ["no-such"], 1, None)


def test_設定の形が違えば測らずに理由を返す(clone: Path) -> None:
    _set(clone, {ITEM: {"limit": 1}})
    got = _measure(clone)
    assert got["rows"] == [] and "limit" in got["error"]


@pytest.mark.parametrize(
    ("chosen", "want"),
    [({}, (50, 200)), ({"target": 300}, (300, 300)), ({"threshold": 80}, (50, 80)), ({"target": 10}, (10, 200))],
)
def test_目標としきい値は設定で変えられ_ファイルの場所はメインディレクトリから読む(chosen: dict[str, Any], want: tuple[int, int]) -> None:
    asked = health.asked_of(Path("/r"), health.health_items()[ITEM], {**chosen, "file": "a/b.json"})
    assert asked is not None and (asked.target, asked.threshold) == want and asked.file == Path("/r/a/b.json")


def test_定義とモジュールを_1_つずつ置くだけで見るものが増え_1_つが測れなくてもほかは測る(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    extra = health.Item("slow-things", "遅いもの", "遅い", "分", 7, ("## 行うこと",))
    monkeypatch.setattr(health, "health_items", lambda real=health.health_items: {extra.id: extra, ITEM: real()[ITEM]})
    rows = _measure(clone)["rows"]
    assert [(r["id"], r["error"] is None) for r in rows] == [("slow-things", False), (ITEM, True)]  # モジュールをまだ置いていない
    module = type("Slow", (), {"measure_health": staticmethod(lambda asked: health.Reading(12.7, ("ジョブ e2e が 9 分",)))})
    monkeypatch.setitem(__import__("sys").modules, "ndf.domains.queue.health_slow_things", module)
    row = _row_of(_measure(clone), extra.id)
    assert (row["value"], row["bounds"], row["over"], row["evidence"]) == (12.7, [7, 7], True, ["ジョブ e2e が 9 分"])


def _fake_items(monkeypatch: pytest.MonkeyPatch, measured: dict[str, Any]) -> dict[str, health.Asked]:
    """見るものを `measured`（ID → 測った結果。例外なら測りが投げる）だけにする。返す辞書に、測るモジュールへ渡ったものが入る。"""
    items = {name: health.Item(name, name, name, "件", 7, ()) for name in measured}
    monkeypatch.setattr(health, "health_items", lambda: items)
    given: dict[str, health.Asked] = {}

    def measure(name: str, asked: health.Asked) -> Any:
        given[name] = asked
        if isinstance(measured[name], Exception):
            raise measured[name]
        return measured[name]

    for name in measured:
        module = type("Fake", (), {"measure_health": staticmethod(partial(measure, name))})
        monkeypatch.setitem(sys.modules, f"ndf.domains.queue.health_{name}", module)
    return given


def test_測った行と表を見るものの順に並べ_測ったものと知らない_ID_を返す(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """現状固定: 今の実装の出力を期待値にした（#7309）。"""
    split = health.Split((health.Part("p", "先 p", health.Reading(8)),), ({"to": "p"},))
    measured = {"split": split, "broken": RuntimeError("届かない"), "quiet": None, "off": None, "within": health.Reading(1), "recent": None}
    given = _fake_items(monkeypatch, measured)
    _set(clone, {"off": {"enabled": False}, "within": {"target": 3}, "zz": {}, "aa": {}})
    log = [{"at": "2026-10-01T00:00:00+00:00", "value": 2}]
    kept = {"within": {"log": log, "issue": None, "unhelped": None}, "split/p": {"log": [], "issue": 5, "unhelped": None, "base": 4}}
    looked = {"recent": datetime.now(timezone.utc).isoformat()}
    entry = {health.KEY: {**watch_health.EMPTY, health.LOOKED: looked, "items": kept}}
    got = health.measure_all(clone, entry)["metrics"][health.KEY]
    assert [(r["id"], r["error"], r.get("over")) for r in got["rows"]] == [
        ("split/p", None, True),
        ("broken", "RuntimeError: 届かない", None),
        ("within", None, False),
    ]
    assert (got["unknown"], got["max_open"], got["error"]) == (["aa", "zz"], int(health.limits.value(health.POLICY, "count")), None)
    assert (got[health.LOOKED], got[health.TABLES]) == (["split", "broken", "quiet", "within"], {"split": [{"to": "p"}]})
    assert {name: (asked.target, asked.log, asked.tracked) for name, asked in given.items()} == {
        "split": (7, (), {"p": 4}),
        "broken": (7, (), {}),
        "quiet": (7, (), {}),
        "within": (3, log, {}),
    }


@pytest.mark.parametrize(
    ("values", "said"),
    [
        ({"a": 9.0, "b": 8.0, "c": 7.0}, "3 件を測り、a・b がしきい値を超えている"),
        ({"a": 7.0}, "1 件を測り、しきい値を超えたものは無い"),
    ],
)
def test_しきい値を超えたものを_1_文で言う(clone: Path, monkeypatch: pytest.MonkeyPatch, values: dict[str, float], said: str) -> None:
    """現状固定: 今の実装の出力を期待値にした（#7309）。"""
    _fake_items(monkeypatch, {name: health.Reading(value) for name, value in values.items()})
    assert health.measure_all(clone)["summary"] == said


def test_子プロセスのオプションで測り_結果_JSON_を計画が読む(
    clone: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(clone)
    assert queue_cli.main([health.OPTION]) == 0
    (tmp_path / health.OUT).write_text(capsys.readouterr().out)
    assert _row_of(health.measured_result(tmp_path))["error"] is None
    (tmp_path / health.OUT).write_text("")
    (tmp_path / health.ERR).write_text("ImportError: x\n")
    assert "ImportError: x" in health.measured_result(tmp_path)["error"]


# --- 起票（計画の側） -------------------------------------------------------------


def _row(value: float, over: Optional[bool] = None, **more: Any) -> dict[str, Any]:
    """測りの結果の 1 行。既定のしきい値は 200 MB。"""
    base = {
        "id": ITEM,
        "item": ITEM,
        "label": None,
        "bounds": [50, 200],
        "evidence": ["マシン m の clone `r`"],
        "parts": {},
        "broken": None,
        "fixed": None,
        "error": None,
    }
    return {**base, "value": value, "over": value > 200 if over is None else over, **more}


class Watching(Fake):
    """測りの結果 `row` を返し、起票とコメントを覚える外の口。`opened` は見張りの開いている Issue。"""

    def __init__(self, row: dict[str, Any], answers: Optional[list[dict[str, Any]]] = None) -> None:
        super().__init__(answers or [answer()])
        self.row, self.active, self.most = row, False, 3
        self.error: Optional[str] = None
        self.measured = 0
        self.opened: dict[int, str] = {}
        self.filed: list[tuple[str, str, list[str]]] = []
        self.comments: list[tuple[int, str]] = []

    def health_running(self, main: str) -> bool:
        return self.active

    def health_measure(self, main: str) -> None:
        self.measured += 1

    def health_result(self, main: str) -> dict[str, Any]:
        rows, measured = ([], []) if self.error else ([self.row], [self.row["item"]])
        return {"rows": rows, "unknown": [], "max_open": self.most, "error": self.error, health.LOOKED: measured, health.TABLES: {}}

    def health_intervals(self, main: str) -> dict[str, float]:
        return {self.row["item"]: health.health_interval()}

    def titled_all(self, main: str, head: str) -> dict[int, str]:
        return {n: t for n, t in self.opened.items() if t.startswith(head) and n not in self.closed}

    def file_new(self, main: str, title: str, body: str, labels: Sequence[str] = ()) -> int:
        self.filed.append((title, body, list(labels)))
        number = 900 + len(self.filed)
        self.opened[number] = title
        return number

    def comment(self, main: str, number: int, text: str) -> None:
        self.comments.append((number, text))


def _observe(world: Watching, entry: dict[str, Any], value: Optional[float] = None) -> list[str]:
    """間隔がたった後に測りを起動し、終わった結果を反映するまで。"""
    if value is not None:
        world.row = _row(value)
    if entry[health.KEY] is not None:
        entry[health.KEY][health.LOOKED] = {world.row["item"]: (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()}
    assert watch_health.observe_health(world, shape.initial(), MAIN, entry) == []  # type: ignore[arg-type]
    return watch_health.observe_health(world, shape.initial(), MAIN, entry)  # type: ignore[arg-type]


def test_決まった間隔で測り_前の値と並べて残す() -> None:
    world, entry = Watching(_row(10)), shape.new_entry()
    _observe(world, entry)
    watch_health.observe_health(world, shape.initial(), MAIN, entry)  # type: ignore[arg-type]
    assert world.measured == 1  # 間隔がたつまで測らない
    _observe(world, entry, 20)
    kept = entry[health.KEY]
    assert [seen["value"] for seen in kept["items"][ITEM]["log"]] == [10, 20]
    assert "20.0 MB（前の値 10.0 MB・目標 50.0 MB・しきい値 200.0 MB）" in kept["said"]
    assert world.filed == [] and world.comments == []


@pytest.mark.parametrize("case", ["running", "paused", "leaving", "sub"])
def test_測りが動いている間と中断とサブリポジトリでは起動しない(case: str) -> None:
    world, entry = Watching(_row(10)), shape.new_entry()
    entry["leaving"], world.is_sub_repository = case == "leaving", lambda main: case == "sub"
    if case == "running":
        world.active, entry[health.KEY] = True, {**watch_health.EMPTY, "run": {"at": "x"}}
    watch_health.observe_health(world, shape.initial(), MAIN, entry, case == "paused")  # type: ignore[arg-type]
    assert world.measured == 0


def test_測れなければ理由を残し_いつもの間隔を待たずに測り直す() -> None:
    world, entry = Watching(_row(10)), shape.new_entry()
    world.error = "健全さを測れない: 届かない"
    _observe(world, entry)
    assert entry[health.KEY]["error"] == world.error
    entry[health.KEY]["at"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    watch_health.observe_health(world, shape.initial(), MAIN, entry)  # type: ignore[arg-type]
    assert world.measured == 2


@pytest.mark.parametrize("missing", [health.TABLES, health.LOOKED])
def test_前のバージョンの測りの結果が残っていても_周を落とさず測り直す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    world, entry = Watching(_row(10)), shape.new_entry()
    old = {key: value for key, value in world.health_result(MAIN).items() if key != missing}
    (tmp_path / health.OUT).write_text(json.dumps({"metrics": {health.KEY: old}}))
    monkeypatch.setattr(world, "health_result", lambda _main: health.measured_result(tmp_path))
    _observe(world, entry)
    assert entry[health.KEY]["run"] is None and "前のバージョン" in entry[health.KEY]["error"]
    entry[health.KEY]["at"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    watch_health.observe_health(world, shape.initial(), MAIN, entry)  # type: ignore[arg-type]
    assert world.measured == 2


def test_超えたら根拠を添えて_1_件だけ起票し_開いている間は数値を足す() -> None:
    world, entry = Watching(_row(100)), shape.new_entry()
    _observe(world, entry)
    fixed = {"before": 800.0, "said": "自分で直せなかった: GitError: 空きが無い"}
    world.row = _row(764, fixed=fixed)
    assert len(_observe(world, entry)) == 1
    title, body, labels = world.filed[0]
    assert (title, labels) == (TITLE, [operation.LABEL])
    for part in ("764.0 MB", "100.0 MB", "200.0 MB", "マシン m の clone", "空きが無い", operation.HEADING):
        assert part in body
    assert 901 in entry[shape.DISCOVER_RANKS]
    assert _observe(world, entry, 780) == [] and len(world.filed) == 1
    assert [n for n, _ in world.comments] == [901] and "780.0 MB（前の値 764.0 MB" in world.comments[0][1]


def test_自分で直せたら起票しない() -> None:
    world, entry = Watching(_row(1, fixed={"before": 764.0, "said": "git gc で掃除した"})), shape.new_entry()
    assert _observe(world, entry) == [] and world.filed == []
    assert "git gc で掃除した" in entry[health.KEY]["said"]


def test_別のマシンが作った同じ問題の_Issue_が開いていれば_そこへ足す() -> None:
    world, entry = Watching(_row(764)), shape.new_entry()
    world.opened[5] = TITLE
    assert _observe(world, entry) == [] and world.filed == [] and [n for n, _ in world.comments] == [5]


def test_見張りの_Issue_が上限の件数だけ開いていれば起票しない() -> None:
    world, entry = Watching(_row(764)), shape.new_entry()
    world.most, world.opened = 1, {5: f"{watch_health.TITLE_HEAD}別のもの"}
    assert _observe(world, entry) == [] and world.filed == [] and world.comments == []
    assert "上限" in entry[health.KEY]["said"]


@pytest.mark.parametrize(
    ("after", "said", "filed_again"), [(20, "良くなった。目標に届いた", 1), (400, "良くなった。まだ", 2), (760, "良くなっていない", 1)]
)
def test_閉じたら次の間隔で測り直し_良くなったかを_Issue_に残す(after: float, said: str, filed_again: int) -> None:
    world, entry = Watching(_row(764)), shape.new_entry()
    _observe(world, entry)
    world.closed.add(901)
    _observe(world, entry, after)
    assert world.comments == []  # 閉じた直後の値では決めない
    _observe(world, entry, after)
    assert world.comments[0][0] == 901 and said in world.comments[0][1] and "764.0 MB" in world.comments[0][1]
    assert len(world.filed) == filed_again  # 直しが効いてまだ超えていれば続きを起票し、効かなければ繰り返さない


def test_良くならずに閉じた後は_さらに悪くなったときだけ起票し直す() -> None:
    world, entry = Watching(_row(764)), shape.new_entry()
    _observe(world, entry)
    world.closed.add(901)
    for value in (764, 764, 790):
        _observe(world, entry, value)
    assert len(world.filed) == 1
    _observe(world, entry, 900)
    assert len(world.filed) == 2


def test_Issue_を読み書きできなくても値は残り_次の間隔で起票する(monkeypatch: pytest.MonkeyPatch) -> None:
    world, entry = Watching(_row(764)), shape.new_entry()

    def refuse(*_args: Any) -> int:
        raise RuntimeError("届かない")

    monkeypatch.setattr(world, "file_new", refuse)
    assert _observe(world, entry) == [] and "届かない" in entry[health.KEY]["said"]
    monkeypatch.undo()
    assert len(_observe(world, entry)) == 1


def test_計画の周で起票した_Issue_は流してよい範囲に入り_状態に結果の文が出る(tmp_path: Path) -> None:
    world = Watching(_row(764), [answer(), answer(queue=[901]), answer()])
    labels = _labeled(world)
    plan.turn(tmp_path, world, [MAIN])
    state = plan.turn(tmp_path, world)
    entry = state["repos"][MAIN]
    assert labels == {901: {"nd-factory-needs"}} and 901 in entry[INSIDE]
    assert "Issue #901" in status._repo_metrics(MAIN, entry, state)[health.KEY]


class _Hub:
    """作った Issue と担当者を覚える GitHub。"""

    repo = "o/r"

    def __init__(self) -> None:
        self.sent: list[tuple[str, Any]] = []

    def viewer(self) -> Any:
        return type("Viewer", (), {"login": "me", "id": 1, "is_bot": False})()

    def rest(self, method: str, path: str, body: Any = None) -> dict[str, Any]:
        self.sent.append((path, body))
        return {"number": 7, "html_url": "https://example.invalid/7", "assignees": [{"login": "me"}]}


def test_起票した_Issue_に本人が担当者として付く(monkeypatch: pytest.MonkeyPatch) -> None:
    hub, world = _Hub(), world_mod.World(1)
    monkeypatch.setattr(world, "_issues", lambda main: GitHubIssues.of(hub))  # type: ignore[arg-type]
    assert world.file_new(MAIN, "題", "本文", [operation.LABEL]) == 7
    assert [path.rsplit("/", 1)[1] for path, _ in hub.sent] == ["issues", "assignees"]
    assert hub.sent[0][1]["labels"] == [operation.LABEL]


def test_測りを別のプロセスで_1_本だけ起動する(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[Any] = []

    class Proc:
        pid = 1

        def __init__(self, command: list[str], **_more: Any) -> None:
            started.append(command)

        def poll(self) -> None:
            return None

    world = world_mod.World(1)
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    monkeypatch.setattr(world_mod.subprocess, "Popen", Proc)
    world.health_measure(MAIN)
    world.health_measure(MAIN)
    assert len(started) == 1 and started[0][-2:] == [health.TOOL, health.OPTION]
    assert (tmp_path / health.STARTED).exists() and world.health_running(MAIN)


def test_見るものの定義は形を満たし_測るモジュールを持つ() -> None:
    for item in health.health_items().values():
        module = health.importlib.import_module(f"ndf.domains.queue.health_{item.id.replace('-', '_')}")
        assert callable(module.measure_health) and (not item.fixes or callable(module.fix_health))
        assert not item.operation or operation.steps_of("\n".join(item.guide))
    assert contracts.schema_errors({"what": "x"}, health.ITEM_SCHEMA)
