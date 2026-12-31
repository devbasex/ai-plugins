"""依存の巡回（#7705）: 間隔ごとに担当を決めて状態に出し、CI で落ちた外部サービスの PR だけを計画へ渡し、人が外した種類を 1 回だけ知らせる。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest
from ndf.adapters.github import Viewer
from ndf.adapters.github_limits import GitHubError
from ndf.core import sub_repository
from ndf.domains.queue import dependency_patrol, dependency_pulls, dependency_record, notices, shape
from ndf.domains.queue.dependency_pulls import Look
from ndf.domains.queue.dependency_world import DependencyOps

from .test_queue_dependency_owner import DEPENDABOT, Hub, ago
from .test_queue_plan import MAIN, Fake, _entry
from .test_queue_waits import _items


def row(owner: str, service: Optional[str] = None, **more: Any) -> dict[str, Any]:
    return {"owner": owner, "service": service, "reason": "理由", "at": ago(1), "last": None, "overdue": False, "uncovered": [], **more}


STATE: dict[str, Any] = {"repos": {}}
OWNERS = {"npm": row("service", "Dependabot"), "python": row("supervisor"), "docker": row("excluded", "Dependabot")}


class Watching(Fake):
    """担当を見る偽の外の口。`found` を順に返し、例外ならそれを投げる。"""

    def __init__(self, *found: Any, on: bool = True) -> None:
        super().__init__([])
        self.found, self.on, self.looks = list(found), on, 0

    def watches_dependencies(self, main: str) -> bool:
        return self.on

    def look_dependencies(self, main: str) -> Look:
        self.looks += 1
        got = self.found.pop(0)
        if isinstance(got, Exception):
            raise got
        return got  # type: ignore[no-any-return]


def _age(entry: dict[str, Any], hours: float) -> None:
    entry["dependencies"]["at"] = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


# --- 計画の周 ---


def test_前に見てから_6_時間たつまでは見ず_落ちた_PR_を重ねずに計画へ足す() -> None:
    failed = [{"pr": 70, "why": "落ちた"}, {"pr": 71, "why": "落ちた"}]
    world, entry = Watching(Look(OWNERS, [], failed), Look(OWNERS, [], failed)), _entry(planned_pulls=[{"pr": 71, "why": "棚卸し"}])
    dependency_patrol.observe_dependencies(world, STATE, MAIN, entry)
    assert [(p["pr"], p["why"]) for p in entry["planned_pulls"]] == [(71, "棚卸し"), (70, "落ちた")]
    _age(entry, 5.9)
    dependency_patrol.observe_dependencies(world, STATE, MAIN, entry)
    assert world.looks == 1
    _age(entry, 6.1)
    dependency_patrol.observe_dependencies(world, STATE, MAIN, entry)
    assert world.looks == 2 and len(entry["planned_pulls"]) == 2


def test_止めたリポジトリでは見ず_中断と計画から外す途中では新しく見ない() -> None:
    world, entry = Watching(on=False), _entry(dependencies={"at": ago(9), "owners": OWNERS, "tell": [], "error": None})
    dependency_patrol.observe_dependencies(Watching(), STATE, MAIN, entry, paused=True)
    dependency_patrol.observe_dependencies(Watching(), STATE, MAIN, {**entry, "leaving": True})
    dependency_patrol.observe_dependencies(world, STATE, MAIN, entry)
    assert (world.looks, entry["dependencies"]) == (0, None)


def test_読めなくても計画を止めず_前の担当と理由を残して次の間隔で見直す() -> None:
    world, entry = Watching(Look(OWNERS, [], []), RuntimeError("届かない"), Look(OWNERS, [], [])), _entry()
    dependency_patrol.observe_dependencies(world, STATE, MAIN, entry)
    _age(entry, 7)
    dependency_patrol.observe_dependencies(world, STATE, MAIN, entry)
    assert entry["dependencies"]["owners"] == OWNERS and "届かない" in entry["dependencies"]["error"]
    _age(entry, 7)
    dependency_patrol.observe_dependencies(world, STATE, MAIN, entry)
    assert entry["dependencies"]["error"] is None


def test_人が外した種類を_1_回だけ知らせる() -> None:
    world, entry = Watching(Look(OWNERS, ["docker"], []), Look(OWNERS, [], [])), _entry()
    state = {**shape.initial(), "repos": {MAIN: entry}}
    for _look in range(2):
        dependency_patrol.observe_dependencies(world, STATE, MAIN, entry)
        notices.notify_people(world, state, None)
        notices.notify_people(world, state, None)
        _age(entry, 7)
    [(kind, text)] = world.notices
    assert kind == "human_work" and "イメージ" in text and "担当が無い" in text


def test_担当と理由と次に見る時刻が状態に出て_どの担当でも_まだ探していないとは出ない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    owners = {**OWNERS, "github-actions": row("service", "Dependabot", uncovered=["/web"]), "gomod": row("unknown")}
    kept = {"at": ago(0), "owners": owners, "tell": [], "error": None}  # 更新の確認の項目が無い、前のバージョンの計画
    got = _items(tmp_path, monkeypatch, dependencies=kept)
    shown = {k["kind"]: k for k in got["metrics"]["repos"][0]["dependencies"]["kinds"]}
    assert {k: v["owner"] for k, v in shown.items()} == {k: v["owner"] for k, v in owners.items()}
    assert all(v["judged"] is None and v["next_at"] > ago(0) for v in shown.values())
    assert "Python はndf supervisor（理由。次に見るのは " in got["summary"] and "まだ探していない" not in got["summary"]
    assert _items(tmp_path, monkeypatch)["metrics"]["repos"][0]["dependencies"] is None


# --- CI で落ちた PR ---


def bot_pull(number: int, ref: str = "dependabot/npm_and_yarn/x", **more: Any) -> dict[str, Any]:
    head = {"ref": ref, "repo": {"full_name": "o/r"}}
    return {
        "number": number,
        "user": {"login": "dependabot[bot]", "type": "Bot"},
        "draft": False,
        "assignees": [],
        "head": head,
        "title": "",
        "body": "",
        **more,
    }


class ChecksHub(Hub):
    """PR ごとのチェックの状態（check run の状態と結論）を持つ GitHub。"""

    def __init__(self, checks: dict[int, list[tuple[str, Optional[str]]]], **more: Any) -> None:
        super().__init__(**more)
        self.checks = checks

    def nodes(self, numbers: Any, node: str, fields: str, batch: str = "") -> dict[int, dict[str, Any]]:
        def one(n: int) -> dict[str, Any]:
            runs = [{"__typename": "CheckRun", "name": f"c{i}", "status": s, "conclusion": c} for i, (s, c) in enumerate(self.checks[n])]
            rollup = {"contexts": {"pageInfo": {"hasNextPage": False}, "nodes": runs}}
            return {"number": n, "title": "", "body": "", "commits": {"nodes": [{"commit": {"statusCheckRollup": rollup}}]}}

        return {n: one(n) for n in numbers}


ME = 7
FAILED, PASSED, RUNNING = ("COMPLETED", "FAILURE"), ("COMPLETED", "SUCCESS"), ("IN_PROGRESS", None)


def test_CI_が失敗で終わった_担当のサービスの_PR_だけを選ぶ() -> None:
    fork = {"head": {"ref": "dependabot/npm_and_yarn/x", "repo": {"full_name": "x/r"}}}
    pulls = [
        bot_pull(1),
        bot_pull(2),  # CI が通った
        bot_pull(3),  # CI の途中
        bot_pull(4, draft=True),
        bot_pull(5, **fork),
        bot_pull(6, ref="dependabot/pip/x"),  # 担当が ndf supervisor の種類
        bot_pull(7, ref="dependabot/docker/x"),  # 人が外した種類でも、サービスが出した PR
        bot_pull(8, user={"login": "outsider", "type": "User"}),
        bot_pull(9, ref="renovate/x", user={"login": "renovate[bot]", "type": "Bot"}),  # 担当でないサービス
    ]
    checks = {n: [PASSED, FAILED] for n in range(1, 10)} | {2: [PASSED], 3: [FAILED, RUNNING]}
    got = dependency_pulls.failed_updates(ChecksHub(checks), pulls, OWNERS, ME)  # type: ignore[arg-type]
    assert [r["pr"] for r in got] == [1, 7] and "Dependabot" in got[0]["why"]


def _picked(*pulls: dict[str, Any], owners: Any = OWNERS, me: Optional[int] = ME) -> list[int]:
    hub = ChecksHub({p["number"]: [FAILED] for p in pulls})
    return [r["pr"] for r in dependency_pulls.failed_updates(hub, pulls, owners, me)]  # type: ignore[arg-type]


def test_ほかの人だけが担当している_PR_は選ばない() -> None:
    held = [[], [{"id": ME}], [{"id": 8}], [{"id": 8}, {"id": ME}]]
    pulls = [bot_pull(n, assignees=a) for n, a in enumerate(held, 1)]
    assert _picked(*pulls) == [1, 2, 4]
    assert _picked(*pulls, me=None) == [1]  # 本人を読めない


@pytest.mark.parametrize("sep", ["/", "-", "_"])
def test_ブランチの区切りの設定によらず_種類ごとの担当を見る(sep: str) -> None:
    names = ("npm_and_yarn", "pip", "docker_compose", "cargo", "github_actions")
    pulls = [bot_pull(n, ref=sep.join(("dependabot", name, "x-5.0.0"))) for n, name in enumerate(names, 1)]
    supervisor = {"python": row("supervisor"), "github-actions": row("supervisor")}
    owners = {k: row("service", "Dependabot") for k in ("npm", "docker", "cargo")} | supervisor
    assert _picked(*pulls, owners=owners) == [1, 3, 4]


def test_種類を読めないブランチは_どれかの種類がそのサービスの担当なら選ぶ() -> None:
    pull = bot_pull(1, ref="dependabot-new_ecosystem-x")
    assert _picked(pull) == [1]
    assert _picked(pull, owners={"npm": row("supervisor")}) == []


# --- 外の口 ---


class Ops(DependencyOps):
    def __init__(self, hub: Any) -> None:
        self.hub = hub

    def _hub(self, main: str) -> Any:
        return self.hub

    def _run_folder(self, main: str) -> Path:
        return Path(main) / ".ndf/run"


class RepoHub(ChecksHub):
    """開いている PR と公開範囲も返す GitHub。`error` があれば PR を読めない。"""

    error: Optional[Exception] = None

    def pages(self, path: str, query: Any = None) -> list[dict[str, Any]]:
        if self.error is not None:
            raise self.error
        return [bot_pull(1), bot_pull(2, assignees=[{"id": 8}])]

    def viewer(self) -> Any:
        return Viewer("me", ME)


OFF = DEPENDABOT[".github/dependabot.yml"] + "  - {package-ecosystem: docker, directory: /, open-pull-requests-limit: 0}\n"


@pytest.fixture
def mains(tmp_path: Path) -> tuple[Path, Path]:
    """同じリモートを持つ 2 つの clone。npm とイメージの依存があり、イメージは人が外している。"""
    git_sandbox.sh(tmp_path, "init", "-q", "--bare", "-b", "main", "origin.git")
    git_sandbox.sh(tmp_path, "clone", "-q", "origin.git", "one")
    one = tmp_path / "one"
    for path, text in {"package.json": "{}", "Dockerfile": "FROM a\n", ".github/dependabot.yml": OFF}.items():
        (one / path).parent.mkdir(exist_ok=True)
        (one / path).write_text(text, encoding="utf-8")
    git_sandbox.sh(one, "checkout", "-q", "-B", "main")
    git_sandbox.sh(one, "add", ".")
    git_sandbox.sh(one, "commit", "-q", "-m", "依存", identity=True)
    git_sandbox.sh(one, "push", "-q", "origin", "main")
    git_sandbox.sh(one, "remote", "set-head", "origin", "main")
    git_sandbox.sh(tmp_path, "clone", "-q", "origin.git", "two")
    return one, tmp_path / "two"


def _now(days: float) -> float:
    """今から `days` 日前を、見本の時計での日数にする。"""
    return days - (datetime.now(timezone.utc) - datetime.fromisoformat(ago(0))).total_seconds() / 86400


def test_担当を共有の記録に残し_外した種類の知らせは_2_つの計画で_1_回だけになる(mains: tuple[Path, Path]) -> None:
    hub = RepoHub({1: [FAILED], 2: [FAILED]}, dependabot=[(_now(1), "npm_and_yarn in /.")])
    first, second = (Ops(hub).look_dependencies(str(main)) for main in mains)
    assert {k: r["owner"] for k, r in first.owners.items()} == {"npm": "service", "docker": "excluded"}
    assert (first.tell, second.tell) == (["docker"], [])
    assert [r["pr"] for r in first.failed] == [1] and first.error is None
    kept = dependency_record.read_dependencies(mains[1])
    assert (kept.owners, kept.told) == (first.owners, ["docker"])


def test_GitHub_を読めない回は_前の担当のままにする(mains: tuple[Path, Path]) -> None:
    hub = RepoHub({1: [PASSED]}, dependabot=[(_now(1), "npm_and_yarn in /.")])
    before = Ops(hub).look_dependencies(str(mains[0])).owners
    hub.error = GitHubError("届かない")
    after = Ops(hub).look_dependencies(str(mains[0]))
    assert {k: (r["owner"], r["last"]) for k, r in after.owners.items()} == {k: (r["owner"], r["last"]) for k, r in before.items()}
    assert "GitHub を読めない" in after.owners["npm"]["reason"] and (after.tell, after.failed) == ([], [])


def test_設定を足さなくても見て_false_を書くか_メインの設定で決まるサブリポジトリなら自分では決めない(
    mains: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    main, ops = mains[0], Ops(None)
    assert ops.watches_dependencies(str(main))
    with monkeypatch.context() as patched:
        patched.setattr(sub_repository, "is_sub_repository", lambda _main, _env: True)
        assert not ops.watches_dependencies(str(main))
    (main / ".ndf").mkdir(exist_ok=True)
    (main / ".ndf/settings.json").write_text(json.dumps({"version": 1, "queue": {"dependencies": False}}), encoding="utf-8")
    assert not ops.watches_dependencies(str(main))


# --- 更新の確認の結果（現状固定。#7828） ---


class Ended(Fake):
    """終わった確認の結果 `got` を返し、次の起動を数える外の口。"""

    def __init__(self, got: dict[str, Any]) -> None:
        super().__init__([])
        self.got, self.starts = got, 0

    def dependency_running(self, main: str) -> bool:
        return False

    def dependency_result(self, main: str) -> dict[str, Any]:
        return self.got

    def dependency_start(self, main: str, asked: Any) -> None:
        self.starts += 1


def _result(**over: Any) -> dict[str, Any]:
    empty = {"kinds": {}, "subs": [], "left": [], "unread": {}, "stop": [], "owners": None, "pulls": [], "filed": []}
    return {**empty, "error": None, "usd": 0, "seconds": None, "tokens": None, "account": None, "models": [], **over}


def _searching() -> dict[str, Any]:
    """担当の判定の後に起動した確認が、まだ終わっていない項目。"""
    last = {"kinds": {"npm": 1}, "subs": [], "left": [], "unread": {}, "error": None}
    search = {
        "began": ago(0),
        "tick": "T",
        "heard_at": ago(0),
        "last": last,
        "states": {},
        "missed": ["acme/ui"],
        "stop": [],
        "fault": None,
    }
    return {"at": "T", "owners": OWNERS, "tell": [], "error": None, "search": search}


def test_担当を決める前と計画から外す途中では_更新の確認の結果を読まず起動もしない() -> None:
    world, kept = Ended(_result()), _searching()
    for entry in (_entry(), _entry(dependencies=kept, leaving=True)):
        assert dependency_patrol.observe_updates(world, shape.initial(), MAIN, entry) == []
    assert world.starts == 0 and kept["search"]["began"] is not None


def test_失敗した確認は_担当と前の結果と見直すサブリポジトリを残し_理由だけを替える(capsys: pytest.CaptureFixture[str]) -> None:
    world, entry = Ended(_result(error="確認が落ちた")), _entry(dependencies=_searching())
    assert dependency_patrol.observe_updates(world, shape.initial(), MAIN, entry, paused=True) == []
    kept, search = entry["dependencies"], entry["dependencies"]["search"]
    assert kept["owners"] == OWNERS and search["missed"] == ["acme/ui"] and search["began"] is None
    assert search["last"] == {"kinds": {"npm": 1}, "subs": [], "left": [], "unread": {}, "error": "確認が落ちた"}
    assert "確認が落ちた" in capsys.readouterr().err and world.starts == 0


def test_脆弱性の直しは_動いているものと重ねずに_キューの先頭へ置く() -> None:
    filed = [{"number": n, "urgent": urgent} for n, urgent in ((5, True), (6, False), (7, True), (8, True))]
    world = Ended(_result(filed=filed, pulls=[{"pr": 70, "why": "落ちた"}, {"pr": 71, "why": "落ちた"}], owners={"npm": row("supervisor")}))
    entry = _entry(dependencies=_searching(), queue=[4, 7], running=[8], planned_pulls=[{"pr": 71, "why": "棚卸し"}])
    [told] = dependency_patrol.observe_updates(world, shape.initial(), MAIN, entry, paused=True)
    assert "#5・#6・#7・#8" in told
    assert (entry["queue"], entry["urgent"]) == ([5, 4, 7], [5, 7, 8])
    assert [p["pr"] for p in entry["planned_pulls"]] == [71, 70]
    assert list(entry["dependencies"]["owners"]) == ["npm"] and entry["dependencies"]["search"]["missed"] == []
