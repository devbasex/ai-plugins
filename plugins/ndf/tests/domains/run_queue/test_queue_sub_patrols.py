"""メインリポジトリの設定 `queue.sub_patrols` から、サブリポジトリの巡回の種類・頻度を決める（#7256）。

リポジトリは一時の git で作り、設定は本物の `.ndf/settings.json` から読む。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest
from ndf.contracts import limits, result
from ndf.core.settings import SettingsError
from ndf.domains.queue import filed, shape, sub_patrols
from ndf.domains.queue.scope import INSIDE, SCOPE
from ndf.domains.queue.sub_patrols import DEBT, DEPENDENCIES, DISCOVER, DOCS, HEALTH, KINDS, OFF, PROPOSALS, SAME_AS_MAIN, STOCKTAKE, Patrol
from ndf.domains.run import need_reason
from ndf.domains.settings import write

from .test_queue_plan import MAIN
from .test_queue_sub_reason import LABEL, Sub

TOOL = "example/tool"
WEEK = 604800
# Vision への提案は、トグルが On のリポジトリだけが動かす（#7961）
SWITCHED = {"NDF_FEATURE_VISION_PROPOSALS": "true"}


class Places:
    """bare のリポジトリと clone を作る場所。"""

    def __init__(self, root: Path) -> None:
        self.root = root

    def repo(self, name: str, queue: Optional[Mapping[str, Any]] = None, project: Optional[Mapping[str, Any]] = None) -> Path:
        """共有の設定 `queue` と `.ndf/project.json` を push したリポジトリの clone。"""
        seed = self.root / f"{name}-seed"
        (seed / ".ndf").mkdir(parents=True)
        (seed / ".ndf/settings.json").write_text(json.dumps({"version": 1, "queue": queue or {}}), encoding="utf-8")
        if project is not None:
            (seed / ".ndf/project.json").write_text(json.dumps({"version": 1, **project}), encoding="utf-8")
        git_sandbox.sh(seed, "init", "-q", "-b", "main")
        git_sandbox.sh(seed, "add", "-A")
        git_sandbox.sh(seed, "commit", "-q", "-m", "最初", identity=True)
        git_sandbox.sh(self.root, "clone", "-q", "--bare", str(seed), f"{name}.git")
        return self.clone(name, name)

    def clone(self, name: str, to: str) -> Path:
        git_sandbox.sh(self.root, "clone", "-q", str(self.root / f"{name}.git"), to)
        return self.root / to


@pytest.fixture
def places(tmp_path: Path) -> Places:
    return Places(tmp_path)


def _all(mains: list[Path], sub: Path, name: str = TOOL) -> dict[str, Optional[Patrol]]:
    return {kind: sub_patrols.patrol_for(mains, name, sub, kind, SWITCHED) for kind in KINDS}


def _running(found: Mapping[str, Optional[Patrol]]) -> list[str]:
    return [kind for kind, patrol in found.items() if patrol is not None and patrol.runs]


@pytest.mark.parametrize("kind", KINDS)
def test_1_つだけ選んだ種類だけが動き_頻度はサブリポジトリの既定になる(places: Places, kind: str) -> None:
    main, sub = (
        places.repo("main", {"sub_patrols": {TOOL: {kind: {}}}}),
        places.repo("sub", {"debt_days": 5, "discover_interval_seconds": 99}),
    )
    found = _all([main], sub)
    assert _running(found) == [kind]
    initial = limits.policy("queue.debt-patrol").phases or {}
    assert found[kind] is not None
    assert found[kind].chosen and not found[kind].same_as_main
    pulls, audit = initial["production"]["count"], initial["production"]["audit_days"]
    expected: dict[str, dict[str, float]] = {
        DISCOVER: {"interval_seconds": 99},  # 待っている Issue の数では始めない
        DEBT: {"merged_pulls": pulls, "days": 5, "audit_days": audit},
        HEALTH: {"interval_seconds": limits.value("queue.health", "interval")},
        STOCKTAKE: {"interval_seconds": WEEK},
        DOCS: {"changed_lines": limits.value("queue.doc-patrol", "changed")},
        DEPENDENCIES: {"interval_seconds": limits.value("queue.dependency-owner", "interval")},
        PROPOSALS: {"interval_seconds": 2 * WEEK},
    }
    assert found[kind].frequency == expected[kind]


def test_書いた頻度はそのサブリポジトリだけに効き_書いていない値は既定に従う(places: Places) -> None:
    written = {TOOL: {DEBT: {"merged_pulls": 7}, DOCS: {"changed_lines": 10}}, "example/lib": {DEBT: {"days": 30}}}
    main, sub = places.repo("main", {"sub_patrols": written}), places.repo("sub", {"debt_days": 5})
    tool, lib = _all([main], sub), _all([main], sub, "Example/Lib")  # 大文字と小文字は区別しない
    assert tool[DEBT] is not None and lib[DEBT] is not None and tool[DOCS] is not None
    assert (tool[DEBT].frequency["merged_pulls"], tool[DEBT].frequency["days"]) == (7, 5)
    assert lib[DEBT].frequency["days"] == 30 and lib[DEBT].frequency["merged_pulls"] != 7
    assert tool[DOCS].frequency == {"changed_lines": 10}


def test_メインと同じなら_メインの頻度としきい値に従う(places: Places) -> None:
    queue = {"sub_patrols": {TOOL: SAME_AS_MAIN}, "discover_interval_seconds": 50, "discover_below": 9, "debt_days": 4}
    main = places.repo("main", queue, {"workflow": {"doc_patrol": {"catalog": "c.json", "changed_lines": 12}}})
    sub = places.repo("sub", {"discover_interval_seconds": 1, "debt_days": 1})
    found = _all([main], sub)
    assert _running(found) == list(KINDS) and all(p is not None and p.same_as_main for p in found.values())
    assert found[DISCOVER] is not None and found[DEBT] is not None and found[DOCS] is not None
    assert (found[DISCOVER].frequency["interval_seconds"], found[DISCOVER].frequency["below"]) == (50, 9)
    assert (found[DEBT].frequency["days"], found[DOCS].frequency["changed_lines"]) == (4, 12)


def test_メインが文書を巡回していなければ_メインと同じサブリポジトリも巡回しない(places: Places) -> None:
    main = places.repo("main", {"sub_patrols": {TOOL: SAME_AS_MAIN}})
    sub = places.repo("sub", project={"workflow": {"doc_patrol": {"catalog": "c.json"}}})
    assert _all([main], sub)[DOCS] == OFF


def test_書いていないサブリポジトリは_棚卸しと文書の巡回だけが今までどおり動く(places: Places) -> None:
    main, sub = places.repo("main", {"sub_patrols": {"example/lib": {DISCOVER: {}}}}), places.repo("sub")
    found = _all([main], sub)
    assert _running(found) == [STOCKTAKE, DOCS]
    assert not any(p is not None and p.chosen for p in found.values())


def test_バージョンを持つサブリポジトリの棚卸しは_間隔を書かなければリリースごとのまま(places: Places) -> None:
    sub = places.repo("sub")
    main = places.repo("main", {"sub_patrols": {TOOL: {STOCKTAKE: {}}, "example/lib": {STOCKTAKE: {"interval_seconds": 60}}}})
    project = json.loads((Path(__file__).parents[5] / ".ndf/project.json").read_text(encoding="utf-8"))
    (sub / ".ndf/project.json").write_text(json.dumps(project), encoding="utf-8")  # バージョンを持つ、このリポジトリの設定
    assert sub_patrols.patrol_for([main], TOOL, sub, STOCKTAKE, {}) == Patrol(True, True)
    assert sub_patrols.patrol_for([main], "example/lib", sub, STOCKTAKE, {}) == Patrol(True, True, frequency={"interval_seconds": 60})


def test_2_つのメインが選んだ種類は短い方の頻度になり_0_は短いとみなさない(places: Places) -> None:
    sub = places.repo("sub")
    one = places.repo("one", {"sub_patrols": {TOOL: {DISCOVER: {"interval_seconds": 500}, DEBT: {"merged_pulls": 0, "days": 9}}}})
    two = places.repo(
        "two", {"sub_patrols": {TOOL: {DISCOVER: {"interval_seconds": 300}, DEBT: {"merged_pulls": 8, "days": 14}, HEALTH: {}}}}
    )
    both, only = _all([one, two], sub), _all([one], sub)
    assert both[DISCOVER] == Patrol(True, True, frequency={"interval_seconds": 300})
    assert both[DEBT] is not None and (both[DEBT].frequency["merged_pulls"], both[DEBT].frequency["days"]) == (8, 9)
    assert HEALTH in _running(both) and only[HEALTH] == OFF  # 選んでいないメインだけの計画では動かない


def test_設定で決めないリポジトリは_None_になり今の動きのまま(places: Places) -> None:
    main, sub, plain = places.repo("main", {"sub_patrols": {TOOL: {}}}), places.repo("sub"), places.repo("plain")
    assert sub_patrols.patrol_for([plain], TOOL, sub, DISCOVER, {}) is None  # 設定を持つメインが無い
    other = places.repo("other", {"sub_patrols": {}})
    assert sub_patrols.patrol_for([main], "example/other", other, DISCOVER, {}) is None  # 自分もメイン
    assert sub_patrols.patrol_for([main], TOOL, other, DISCOVER, {}) == OFF  # 書かれていればサブリポジトリ


def test_同じ設定を持つ別の_clone_でも同じ種類と頻度になる(places: Places) -> None:
    main, sub = places.repo("main", {"sub_patrols": {TOOL: {DISCOVER: {"interval_seconds": 500}, STOCKTAKE: {}}}}), places.repo("sub")
    assert _all([places.clone("main", "main-2")], places.clone("sub", "sub-2")) == _all([main], sub)


@pytest.mark.parametrize(
    ("value", "where"),
    [
        ({TOOL: {"discovery": {}}}, ("example/tool", "discovery")),
        ({TOOL: {DISCOVER: {"interval_seconds": -1}}}, ("example/tool/discover/interval_seconds", "-1")),
        ({TOOL: {DEBT: {"days": "7"}}}, ("example/tool/debt/days", "'7'")),
        ({TOOL: {DEBT: {"changed_lines": 7}}}, ("example/tool/debt", "changed_lines")),
        ({TOOL: {DEPENDENCIES: {"interval_seconds": 60}}}, ("example/tool/dependencies", "interval_seconds")),
        ({TOOL: {DOCS: {"changed_lines": 0}}}, ("example/tool/docs/changed_lines", "0")),
        ({TOOL: "same"}, ("example/tool", SAME_AS_MAIN)),
        ({"tool": {}}, ("tool",)),
    ],
)
def test_誤った種類や頻度の値は_どこが誤りかを示して断る(places: Places, value: Any, where: tuple[str, ...]) -> None:
    main, sub = places.repo("main", {"sub_patrols": value}), places.repo("sub")
    with pytest.raises(SettingsError) as caught:
        sub_patrols.patrol_for([main], TOOL, sub, DISCOVER, {})
    assert all(part in str(caught.value) for part in (".ndf/settings.json", sub_patrols.KEY, *where))
    refused = write.set_value(places.repo("empty"), sub_patrols.KEY, json.dumps(value), "repo")  # 書くときも断る
    assert refused["status"] != result.OK and all(part in json.dumps(refused, ensure_ascii=False) for part in where)


# --- 起票した Issue を範囲へ入れる ---


@pytest.mark.parametrize(
    ("found", "inside"),
    [(Patrol(True, chosen=True), [77]), (Patrol(True), []), (OFF, []), (None, [])],
)
def test_選んだ種類の巡回の起票だけが_必要な理由つきで範囲へ入る(found: Optional[Patrol], inside: list[int]) -> None:
    world, asked = Sub(), []

    def sub_patrol(others: list[str], main: str, name: str, kind: str) -> Optional[Patrol]:
        asked.append((others, main, name, kind))
        return found

    world.sub_patrol = sub_patrol  # type: ignore[attr-defined]
    world.give_patrol_reason = lambda _main, number, kind: need_reason.give_wished(world, number, sub_patrols.LABELS[kind])  # type: ignore[attr-defined]
    world.add(77)
    state = shape.initial()
    state["repos"]["/main"], state["repos"]["/gone"] = shape.new_entry(), {**shape.new_entry(), "leaving": True}
    entry = state["repos"][MAIN] = {**shape.new_entry(), SCOPE: LABEL, "name": TOOL}
    filed.note_filed(entry, [77], patrol=DISCOVER)
    filed.put_filed(world, state, MAIN, entry)  # type: ignore[arg-type]
    assert asked == [(["/main"], MAIN, TOOL, DISCOVER)]
    assert entry[INSIDE] == inside == world.in_scope(MAIN, LABEL).numbers  # 次の読み直しでも、理由が無いとして外れない
    assert filed.FILED_BY not in entry
