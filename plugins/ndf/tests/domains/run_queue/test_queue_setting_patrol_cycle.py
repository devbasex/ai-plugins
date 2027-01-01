"""計画の周の側の設定の見回り（`setting_patrol`。#7953）: いつ調べるか・結果の反映・`--status` の文と知らせ。調べの子のプロセスは偽にする。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import pytest
from ndf import identity
from ndf.domains.queue import events, setting_patrol, setting_patrol_issue, setting_patrol_world
from ndf.domains.queue.shape import new_entry
from ndf.domains.queue.sub_patrols import Patrol
from ndf.domains.run import record

MAIN, KEY = "/work/r", setting_patrol.KEY


class World:
    """計画の外の口の偽物。`told` は始めた調べに渡したもの、`filed` は作った Issue の題。"""

    def __init__(self) -> None:
        self.told: list[dict[str, Any]] = []
        self.filed: list[str] = []
        self.opened: list[int] = []
        self.running, self.settled = False, False
        self.setup: Optional[str] = None
        self.result: dict[str, Any] = {}
        self.broken: Optional[Exception] = None
        self.sub: Any = False
        self.withdrawn: list[str] = []

    def sub_patrol(self, _others: list[str], _main: str, _name: str, _kind: str) -> Optional[Patrol]:
        """サブリポジトリかの決まり（「メインと同じ」）。`sub` に例外を置けば、決められない周になる。"""
        if isinstance(self.sub, Exception):
            raise self.sub
        return Patrol(True, same_as_main=True) if self.sub else None

    def settings_withdraw(self, _main: str, idents: list[str], _reason: str) -> list[str]:
        gone = [] if self.settled else idents
        self.withdrawn += gone
        return gone

    def settings_running(self, _main: str) -> bool:
        return self.running

    def settings_start(self, _main: str, told: dict[str, Any]) -> None:
        if self.broken is not None:
            raise self.broken
        self.told.append(told)
        self.running = True

    def settings_result(self, _main: str) -> dict[str, Any]:
        return self.result

    def settings_setup(self, _main: str) -> Optional[str]:
        return self.setup

    def settings_settled(self, _main: str, _ident: str) -> bool:
        return self.settled

    def settings_issues(self, _main: str) -> list[int]:
        return self.opened

    def umbrella(self, _main: str, title: str, _body: str) -> int:
        self.filed.append(title)
        self.opened.append(900)
        return 900

    def finish(self, **got: Any) -> None:
        """調べが終わり、次の周で結果を読めるようにする。"""
        empty = {
            "setup": None,
            "setup_reason": None,
            "rows": [],
            "notices": {},
            "sent": {},
            "asks": [],
            "issue": None,
            "left": [],
            "found": None,
        }
        self.running, self.result = False, {"error": None, "troubles": [], "at": self.told[-1]["at"], **empty, **got}


def _entry(**kept: Any) -> dict[str, Any]:
    return {**new_entry(), KEY: kept or None}


def _observe(world: World, entry: dict[str, Any], paused: bool = False, state: Optional[dict[str, Any]] = None) -> list[str]:
    plan: dict[str, Any] = {"repos": {}} if state is None else state
    plan["repos"][MAIN] = entry
    return setting_patrol.observe_settings(world, plan, MAIN, entry, paused)  # type: ignore[arg-type]


def _ago(**span: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(**span)).isoformat(timespec="seconds")


def _looked(at: str, **more: Any) -> dict[str, Any]:
    return _entry(at=at, version=identity.version_of(identity.ROOT), **more)


def _counts(repo: int, personal: int) -> dict[str, dict[str, int]]:
    one = {"total": 200, "decided": 10, "not_needed": 1}
    return {"repo": {**one, "undecided": repo}, "personal": {**one, "undecided": personal}}


DRAFT = {"title": "NDF の設定を決める: 任せる範囲", "body": "本文", "keys": ["queue.debt_days"], "items": ["mvv"]}


# --- いつ調べるか ---


@pytest.mark.parametrize(
    ("entry", "told"),
    [
        (_entry(), [True]),
        (_looked(_ago(hours=23)), []),
        (_looked(_ago(hours=25)), [True]),
        (_entry(at=_ago(hours=1), version="0.0.1"), [False]),
    ],
    ids=["始めて", "1 日たっていない", "1 日たった", "バージョンが上がった"],
)
def test_前の調べから_1_日たつか_NDF_のバージョンが上がったら調べる(entry: dict[str, Any], told: list[bool]) -> None:
    world = World()
    for _ in range(2):  # 調べの途中の周は、待たずに終わり、2 本目を始めない
        assert _observe(world, entry) == []
    assert [one["periodic"] for one in world.told] == told


@pytest.mark.parametrize("paused", [True, False])
def test_計画が中断している間と_計画から外す途中は調べない(paused: bool) -> None:
    world, entry = World(), {**_entry(), "leaving": not paused}
    _observe(world, entry, paused)
    assert world.told == []


def test_行うかの質問に回答したら_1_日を待たずに調べる() -> None:
    world, entry = World(), _looked(_ago(hours=1), asks=[{"id": "a", "question": "setup", "text": "行うか"}])
    _observe(world, entry)
    assert world.told == []
    world.settled = True
    _observe(world, entry)
    assert [one["periodic"] for one in world.told] == [False]


def test_行わないの後に人が行うと記録したら_1_回だけすぐに調べる() -> None:
    world, entry = World(), _looked(_ago(hours=1), setup="no", setup_read="no")
    world.setup = "no"
    _observe(world, entry)
    assert world.told == []
    world.setup = "yes"
    _observe(world, entry)
    world.finish(setup="no")  # ベースブランチには、まだ入っていない
    for _ in range(2):
        _observe(world, entry)
    assert len(world.told) == 1


# --- サブリポジトリ（#8019） ---

SETUP_ASK = {"id": "a", "question": "setup", "text": "行うか"}


def test_サブリポジトリの回答を待つ質問は_次の周で取り下げ_回答済みのものは残す() -> None:
    world, entry = World(), _looked(_ago(hours=1), asks=[SETUP_ASK])
    world.sub, world.settled = True, True  # 回答済み
    _observe(world, entry, paused=True)
    assert (world.withdrawn, entry[KEY]["asks"]) == ([], [SETUP_ASK])
    world.settled = False
    _observe(world, entry)
    assert (world.withdrawn, entry[KEY]["asks"], world.told) == (["a"], [], [])
    assert setting_patrol.settings_notices(MAIN, entry) == []


@pytest.mark.parametrize("read", [True, False], ids=["clone したディレクトリの記録", "前の調べの結果"])
def test_記録に行うがあるサブリポジトリでは_質問を取り下げず_Issue_も作る(read: bool) -> None:
    world, entry = World(), _looked(_ago(hours=25), asks=[SETUP_ASK], setup=None if read else "yes")
    world.sub, world.setup = True, "yes" if read else None
    _observe(world, entry)
    world.finish(setup="yes", asks=[SETUP_ASK], issue=DRAFT)
    assert len(_observe(world, entry)) == 1
    assert (world.withdrawn, entry[KEY]["asks"], world.filed) == ([], [SETUP_ASK], [DRAFT["title"]])


def test_調べの間にサブリポジトリになったら_出した質問を取り下げ_Issue_を作らない() -> None:
    world, entry = World(), _entry()
    _observe(world, entry)
    world.sub = True
    world.finish(asks=[SETUP_ASK], issue=DRAFT)
    assert _observe(world, entry) == []
    assert (world.withdrawn, entry[KEY]["asks"], world.filed) == (["a"], [], [])


def test_サブリポジトリで見つけたことは_計画の知らせに_中身が変わるまで_1_回だけ出す() -> None:
    world, entry = World(), _entry()
    world.sub = True
    state: dict[str, Any] = {"repos": {}}
    told = []
    for what in ("古いキー", "古いキー", "値の誤り"):
        _observe(world, entry, state=state)
        assert world.told[-1]["sub"] is True
        world.finish(found=[{"what": what, "where": ".ndf/settings.json"}])
        assert _observe(world, entry, state=state) == []
        told.append([(e["kind"], e["repo"], e["reason"].split("（")[0]) for e in events.events_of(state)])
        state[events.EVENTS] = []  # 古い事象が計画から消えても、繰り返さない
        entry[KEY]["at"] = _ago(hours=25)
    line = "直すか起票するかを決める: "
    assert told == [[("out_of_scope", MAIN, f"{line}古いキー")], [], [("out_of_scope", MAIN, f"{line}値の誤り")]]
    assert setting_patrol.settings_notices(MAIN, entry) == [] and "サブリポジトリなので" in entry[KEY]["said"]


def test_サブリポジトリかを決められない周は何もせず_次の周で決め直す() -> None:
    world, entry = World(), _looked(_ago(hours=25), asks=[SETUP_ASK])
    world.sub, before = OSError("設定を読めない"), dict(entry[KEY])
    assert _observe(world, entry) == []
    assert (world.told, world.withdrawn, entry[KEY]) == ([], [], before)
    world.sub = False
    _observe(world, entry)
    assert [one["sub"] for one in world.told] == [False]


# --- 失敗 ---


def test_調べに失敗しても計画は止めず_理由を残して次の間隔で調べ直す() -> None:
    world, entry = World(), _entry()
    _observe(world, entry)
    world.finish(error="GitHub につながらない")
    for _ in range(2):
        assert _observe(world, entry) == []
    shown = setting_patrol.settings_status(entry)
    assert shown is not None and "GitHub につながらない" in setting_patrol.patrol_text(shown)
    assert len(world.told) == 1
    entry[KEY]["at"] = _ago(hours=25)
    _observe(world, entry)
    assert len(world.told) == 2


def test_調べを始められなくても計画は止めず_理由を残す() -> None:
    world, entry = World(), _entry()
    world.broken = OSError("空きが無い")
    assert _observe(world, entry) == []
    assert "空きが無い" in entry[KEY]["error"]


# --- Issue ---


def test_調べの結果の_Issue_を_1_件作り_開いている間は重ねて作らない() -> None:
    world, entry = World(), _entry()
    _observe(world, entry)
    world.finish(issue=DRAFT)
    (said,) = _observe(world, entry)
    assert "#900" in said and world.filed == [DRAFT["title"]]
    entry[KEY]["at"] = _ago(hours=25)
    _observe(world, entry)
    assert world.told[-1]["issue"] == {"number": 900, "keys": DRAFT["keys"], "items": DRAFT["items"], "open": True}
    world.finish(issue=DRAFT)
    assert _observe(world, entry) == [] and len(world.filed) == 1


def test_置き換える前の題の対応の_Issue_が開いている間は_設定の_Issue_を作らない() -> None:
    class Ops(setting_patrol_world.SettingPatrolOps):
        def titled_all(self, _main: str, head: str) -> list[int]:
            return [5] if head == setting_patrol_issue.OLD_TITLE_HEAD else []

    world, entry = World(), _entry()
    world.opened = Ops().settings_issues(MAIN)
    _observe(world, entry)
    assert world.told[0]["others"] is True
    world.finish(issue=DRAFT)
    assert _observe(world, entry) == [] and world.filed == []


# --- `--status` と知らせ ---


def test_数の移り変わりを_リポジトリと_PC_と個人に分けて出す() -> None:
    rows = [
        {"at": _ago(days=1), "periodic": True, "counts": _counts(68, 15)},
        {"at": record.now(), "periodic": True, "counts": _counts(30, 15)},
    ]
    shown = setting_patrol.settings_status(_looked(record.now(), rows=rows))
    assert shown is not None and shown["rows"] == rows
    assert {part: (one["undecided"], one["change"]) for part, one in shown["counts"].items()} == {"repo": (30, -38), "personal": (15, 0)}
    text = setting_patrol.patrol_text(shown)
    assert "リポジトリは決めた 10・まだ決めていない 30（前の回から -38）" in text and "PC と個人は" in text
    assert setting_patrol.settings_status(_entry()) is None


def test_減っていない知らせと回答を待つ質問は_数か理由が変わるまで同じキーで出す() -> None:
    notice = {"repo": {"left": 30, "reasons": ["回答待ち"]}}
    asks = [{"id": "a", "question": "autonomy", "text": "どこまで任せますか"}]
    entry = _looked(record.now(), notices=notice, sent=notice, asks=asks)
    keys = [key for key, _name, _text in setting_patrol.settings_notices(MAIN, entry)]
    assert len(set(keys)) == 2 and keys == [key for key, *_ in setting_patrol.settings_notices(MAIN, entry)]
    entry[KEY]["sent"] = {"repo": {"left": 29, "reasons": ["回答待ち"]}}
    assert len(set(keys) & {key for key, *_ in setting_patrol.settings_notices(MAIN, entry)}) == 1
    shown = setting_patrol.settings_status(entry)
    assert shown is not None and "30 個が、前の定期の調べから減っていない（回答待ち）" in setting_patrol.patrol_text(shown)


def test_行わないと断った理由を出す() -> None:
    world, entry = World(), _entry()
    _observe(world, entry)
    world.finish(setup="no", setup_reason="試作なので後にする")
    _observe(world, entry)
    shown = setting_patrol.settings_status(entry)
    text = setting_patrol.patrol_text(shown or {})
    assert "試作なので後にする" in text and "ndf settings setup yes" in text
