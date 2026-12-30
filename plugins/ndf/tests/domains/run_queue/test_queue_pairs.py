"""計画に主リポジトリとサブリポジトリの両方があるとき、対になる Issue をそろえて順番と着手を決める（#7229）。外の口は偽物に差し替える。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import git_sandbox
import pytest
from ndf.adapters import git
from ndf.domains.queue import (
    base_span,
    history,
    issue_rows,
    pair_settle,
    pair_world,
    pairs,
    plan,
    settle,
    shape,
    start_forecast,
    start_waits,
    starts,
    status,
)
from ndf.domains.queue import world as world_mod
from ndf.domains.queue.scope import ALL, AUTHORS, INSIDE, NEEDS_REASON
from ndf.domains.run import need_reason, record
from ndf.domains.run.spend import Spend

from ._judge_answer import answer
from .test_queue_plan import FAC, NAMES, NDF, Marked, _quick_rest  # noqa: F401 周の休みを短くする
from .test_queue_verifications import Issues


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def _at(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def fac(number: int) -> str:
    return f"{NAMES[FAC]}#{number}"


def ndf(number: int) -> str:
    return f"{NAMES[NDF]}#{number}"


class Paired(Marked):
    """主リポジトリ FAC とサブリポジトリ NDF の Issue の本文・閉じた時刻・最新のバージョンの時刻を持つ偽の外の口。"""

    def __init__(self, bodies: dict[str, str], concurrency: int = 1, answers: Optional[dict[str, list[dict[str, Any]]]] = None) -> None:
        super().__init__(answers or {}, concurrency)
        self.bodies, self.closed_at, self.version = dict(bodies), {}, _at(30)
        self.version_at: Optional[str] = self.version
        self.sections: dict[str, str] = {}
        self.filed: list[tuple[str, str, str]] = []
        self.subs = {NDF}
        self.is_sub_repository = lambda main: main in self.subs
        self.visibility = {NAMES[FAC]: "PRIVATE", NAMES[NDF]: "PUBLIC"}

    publishable = pair_world.PairOps.publishable

    def _hub(self, main: str) -> Any:
        return SimpleNamespace(repo=NAMES[main], visibilities=lambda repos: {r: self.visibility.get(r, "UNKNOWN") for r in repos})

    def pair_sources(self, main: str) -> list[dict[str, Any]]:
        rows = {int(ref.split("#")[1]): body for ref, body in self.bodies.items() if ref.startswith(f"{NAMES[main]}#")}
        return [{"number": n, "title": f"題 {n}", "body": b} for n, b in rows.items() if f"{NAMES[main]}#{n}" not in self.closed_at]

    def closed_issues(self, main: str, numbers: Any) -> dict[int, dict[str, Any]]:
        self.calls.append(("closed_issues", main, tuple(numbers)))
        return {n: {"title": f"題 {n}", "at": self.closed_at[ref]} for n in numbers if (ref := f"{NAMES[main]}#{n}") in self.closed_at}

    def version_time(self, main: str) -> Optional[str]:
        return self.version_at

    def rewrite(self, main: str, number: int, heading: str, section: str) -> None:
        self.sections[f"{NAMES[main]}#{number}"] = section

    def tick_after(self, main: str, number: int, texts: Any, note: str) -> None:
        self.calls.append(("tick_after", main, number, tuple(texts)))

    def umbrella(self, main: str, title: str, body: str) -> int:
        self.filed.append((main, title, body))
        return 900

    def launch(self, main: str, number: int) -> None:
        self.calls.append(("launch", main, number))

    def launched(self) -> list[tuple[str, int]]:
        return [(c[1], c[2]) for c in self.calls if c[0] == "launch"]


def _state(**over: dict[str, Any]) -> dict[str, Any]:
    """優先の高い主リポジトリ FAC と、サブリポジトリ NDF の計画。"""
    repos = {
        FAC: {**shape.new_entry(), AUTHORS: ALL, "name": NAMES[FAC], "priority": 1, **over.get("fac", {})},
        NDF: {**shape.new_entry(), AUTHORS: ALL, "name": NAMES[NDF], "priority": 2, **over.get("ndf", {})},
    }
    return {**shape.initial(), "repos": repos}


def _blocked(number: int, by: str) -> dict[str, Any]:
    repo, there = by.split("#")
    return {"issue": number, "title": f"題 {number}", "closed": False, "blocked_by": [{"repo": repo, "number": int(there)}]}


def _pair(provider: str, consumer: str, **over: Any) -> dict[str, Any]:
    return {"provider": provider, "consumer": consumer, "paired": True, "early": False, "why": "口を使う", **over}


def _decide(world: Paired, state: dict[str, Any], main: str = FAC, **over: Any) -> list[str]:
    """判断の回答の組の分だけを当てはめる。"""
    return pair_settle.settle_judged(world, state, main, answer(**over), list)


def _begun(state: dict[str, Any], world: Paired) -> list[tuple[str, int]]:
    return [(main, n) for main, n, kind in starts.plan_starts(state, world, False) if kind == starts.START]


def test_主リポジトリの_Issue_が待つサブの_Issue_は_優先の高い主リポジトリの関係の無い_Issue_より先に始まる(tmp_path: Path) -> None:
    world = Paired({fac(1): "", fac(2): "", ndf(10): "", ndf(11): ""})
    state = _state(fac={"queue": [2], "blocked": [1], "unblock": [1], "facts": [_blocked(1, ndf(11))]}, ndf={"queue": [10, 11]})
    pair_settle.observe_pairs(world, state, tmp_path)
    assert _begun(state, world) == [(NDF, 11)]
    world.concurrency = 3
    assert _begun(state, world) == [(NDF, 11), (FAC, 2), (NDF, 10)]


def test_始まる見込みの順は_組の決まりを入れた後の順になる(tmp_path: Path) -> None:
    world = Paired({fac(1): "", fac(2): "", ndf(10): "", ndf(11): ""})
    state = {
        **_state(fac={"queue": [2], "blocked": [1], "unblock": [1], "facts": [_blocked(1, ndf(11))]}, ndf={"queue": [10, 11]}),
        "concurrency": 1,
    }
    pair_settle.observe_pairs(world, state, tmp_path)
    assert start_forecast.start_positions(state, False) == {(NDF, 11): 1, (FAC, 2): 2, (NDF, 10): 3}


def test_使う側より前にある主リポジトリの_Issue_は_口を作る側より先に始まる(tmp_path: Path) -> None:
    world = Paired({fac(1): f"{ndf(11)} を使う", ndf(11): ""}, concurrency=3)
    state = _state(fac={"queue": [5, 1, 6]}, ndf={"queue": [11]})
    pair_settle.observe_pairs(world, state, tmp_path)
    _decide(world, state, pairs=[_pair(ndf(11), fac(1))])
    assert _begun(state, world) == [(FAC, 5), (NDF, 11), (FAC, 6)]  # 使う側の 1 は、口ができるまで始めない


def test_口を作る側が閉じると_バージョンを出す理由になり_自動の_PATCH_を待たせず_使う側がキューの先頭へ出る(tmp_path: Path) -> None:
    world = Paired({fac(1): f"{ndf(11)} を使う", ndf(11): ""}, concurrency=9)
    world.hold_reason = "前のバージョンから間が無い"
    state = _state(fac={"queue": [5, 6, 1]}, ndf={"queue": [11], "release": "patch", shape.RELEASE_HELD: "待たせている"})
    pair_settle.observe_pairs(world, state, tmp_path)
    _decide(world, state, pairs=[_pair(ndf(11), fac(1))])
    world.closed_at[ndf(11)] = _at(0)
    happened = pair_settle.observe_pairs(world, state, tmp_path)
    assert list(happened) == [NDF] and "バージョンを出す理由" in happened[NDF][0] and fac(1) in happened[NDF][0]
    assert state["repos"][FAC]["queue"] == [1, 5, 6]
    entry = state["repos"][NDF]
    found = pairs.with_releases([], entry)
    assert [(f["issue"], f["waiting"][0]["number"]) for f in found] == [(11, 1)]  # 判断の材料の downstream に載る
    plan.read_release_hold(world, NDF, entry)
    assert entry[shape.RELEASE_HELD] is None
    assert pair_settle.observe_pairs(world, state, tmp_path) == {}  # 同じ出来事を繰り返さない


def test_使う側は_口を作る側が閉じてもバージョンが出るまで始まらず_出たら始まる(tmp_path: Path) -> None:
    world = Paired({fac(1): f"{ndf(11)} を使う", ndf(11): ""}, concurrency=9)
    state = _state(fac={"queue": [1]})
    pair_settle.observe_pairs(world, state, tmp_path)
    _decide(world, state, pairs=[_pair(ndf(11), fac(1))])
    waits = lambda: status._waiting_reasons(state["repos"][FAC], 1, [])  # noqa: E731
    assert _begun(state, world) == [] and waits() == [{"kind": "counterpart", "issues": [{"repo": NAMES[NDF], "number": 11}]}]
    world.closed_at[ndf(11)] = _at(0.1)
    pair_settle.observe_pairs(world, state, tmp_path)
    assert _begun(state, world) == [] and waits()[0]["kind"] == "counterpart_version"
    world.version_at = _at(0)
    pair_settle.observe_pairs(world, state, tmp_path)
    assert _begun(state, world) == [(FAC, 1)]


def test_先に作れる形の使う側は_blocked_by_と_after_があっても待たせず_今のとおり動く形で作ることを本文に書く(tmp_path: Path) -> None:
    after = f"## 着手の条件\n\n- after: {ndf(12)}\n"
    world = Paired({fac(1): "", fac(2): after, ndf(11): "", ndf(12): ""}, concurrency=9)
    wait = start_waits.refreshed_waits([{"number": 2, "updated_at": "t", "body": after}], [])
    state = _state(fac={"blocked": [1], "unblock": [1], "facts": [_blocked(1, ndf(11))], "waits": wait})
    pair_settle.observe_pairs(world, state, tmp_path)
    _decide(world, state, pairs=[_pair(ndf(11), fac(1), early=True), _pair(ndf(12), fac(2), early=True)])
    pair_settle.observe_pairs(world, state, tmp_path)
    assert _begun(state, world) == [(FAC, 1)]
    assert ("tick_after", FAC, 2, (f"after: {ndf(12)}",)) in world.calls
    assert "口が無ければ今のとおり動く形" in world.sections[fac(1)] and "今のとおり動く形" not in world.sections[ndf(11)]


def test_着手の条件を外せなくても計画は止まらず_ほかに待つ相手が残る_Issue_は待ったままにする(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """現状固定（#7257）: `_pass_through` の、本文を直せないときと、ほかの blocked by が残るとき。"""
    after = f"## 着手の条件\n\n- after: {ndf(12)}\n- after: {ndf(13)}\n"
    world = Paired({fac(1): "", fac(2): after, ndf(11): "", ndf(12): "", ndf(13): ""}, concurrency=9)
    tried: list[Any] = []

    def broken(*args: Any) -> None:
        tried.append(args[:3])
        raise RuntimeError("書けない")

    monkeypatch.setattr(world, "tick_after", broken)
    fact = _blocked(1, ndf(11))
    fact["blocked_by"].append({"repo": NAMES[NDF], "number": 13})
    wait = start_waits.refreshed_waits([{"number": 2, "updated_at": "t", "body": after}], [])
    state = _state(fac={"blocked": [1], "facts": [fact], "waits": wait})
    pair_settle.observe_pairs(world, state, tmp_path)
    _decide(world, state, pairs=[_pair(ndf(11), fac(1), early=True), _pair(ndf(12), fac(2), early=True)])
    capsys.readouterr()
    pair_settle.observe_pairs(world, state, tmp_path)
    assert tried == [(FAC, 2, [f"after: {ndf(12)}"])] and state["repos"][FAC]["blocked"] == [1]
    assert capsys.readouterr().err == "#2 の、組の相手を待つ着手の条件を外せない: RuntimeError: 書けない\n"


def test_バージョンを持たないリポジトリの口は_閉じれば届いたとみなす(tmp_path: Path) -> None:
    world = Paired({fac(1): "", ndf(11): f"{fac(1)} の画面の値を使う"}, concurrency=9)
    world.version_at = None
    state = _state(ndf={"queue": [11]})
    pair_settle.observe_pairs(world, state, tmp_path)
    _decide(world, state, pairs=[_pair(fac(1), ndf(11))])
    assert _begun(state, world) == []
    world.closed_at[fac(1)] = _at(0)
    pair_settle.observe_pairs(world, state, tmp_path)
    assert _begun(state, world) == [(NDF, 11)]


def test_計画で見つかった_3_つの食い違いが候補になり_判断で順番が直る(tmp_path: Path) -> None:
    """2026-12-26 の例: 表示を消す #2596 が要求の承認へ移る #7077 より先・閉じた #7043 を使う #1968 が後ろ・#7204 が読むファイルを書く #2580 に記載が無い。"""
    bodies = {
        fac(2596): f"設計の承認の表示を消す。要求の承認へは {ndf(7077)} で移る",
        fac(1968): f"NDF の {ndf(7043)} の口を使う",
        fac(2580): "数えたファイルを書く",
        fac(7): "関係の無い Issue",
        ndf(7077): "要求の承認へ移る",
        ndf(7204): f"必要な理由: 要望\n\nfac が数えたファイルを読む（{fac(2580)}）",
        ndf(8): "必要な理由: 要望",
    }
    world = Paired(bodies, concurrency=9)
    world.closed_at[ndf(7043)] = _at(1)
    world.version_at = _at(0.5)
    state = _state(fac={"queue": [2596, 7, 1968, 2580]}, ndf={"queue": [8, 7204, 7077]})
    pair_settle.observe_pairs(world, state, tmp_path)
    shown = pair_settle.to_judge(state, FAC)["pairs"]["candidates"]
    assert sorted(sorted(i.split(" ")[0] for i in c["issues"]) for c in shown) == sorted(
        sorted(p) for p in ([fac(2596), ndf(7077)], [fac(1968), ndf(7043)], [fac(2580), ndf(7204)])
    )
    decided = [_pair(ndf(7077), fac(2596)), _pair(ndf(7043), fac(1968)), _pair(fac(2580), ndf(7204))]
    assert _decide(world, state, pairs=decided) == []
    pair_settle.observe_pairs(world, state, tmp_path)
    assert (state["repos"][FAC]["queue"], state["repos"][NDF]["queue"]) == ([1968, 2580, 2596, 7], [7077, 8, 7204])
    begun = _begun(state, world)
    assert begun[:3] == [(FAC, 1968), (FAC, 2580), (NDF, 7077)] and {(FAC, 2596), (NDF, 7204)}.isdisjoint(begun)
    assert ndf(7204) in world.sections[fac(2580)] and ndf(7204) not in world.sections  # 記載の無い方にだけ書く
    assert need_reason.reason_of(world.sections[ndf(7077)]) == fac(2596)  # サブで流せるよう、必要な理由を残す
    assert "candidates" not in str(pair_settle.to_judge(state, FAC)) or not pair_settle.to_judge(state, FAC)["pairs"]["candidates"]


def test_片方が始まると_残りがキューの前へ寄る(tmp_path: Path) -> None:
    world = Paired({fac(1): f"{ndf(11)} を使う", ndf(11): ""})
    state = _state(fac={"queue": [5, 6, 1]}, ndf={"running": [11]})
    pair_settle.observe_pairs(world, state, tmp_path)
    _decide(world, state, pairs=[_pair(ndf(11), fac(1))])
    assert state["repos"][FAC]["queue"] == [1, 5, 6]


def test_相手の無い_Issue_は_相手を起票して組にするか_必要ない理由を本文に残し_二度見せない(tmp_path: Path) -> None:
    world = Paired({fac(1): "画面が NDF の新しい値を読む", fac(2): "色を変える", fac(3): "文言", ndf(11): "必要な理由: 要望"})
    state = _state(fac={"queue": [1, 2, 3]}, ndf={"queue": [11]})
    pair_settle.observe_pairs(world, state, tmp_path)
    assert pair_settle.to_judge(state, FAC) == {"pairs": {"candidates": [], "unpaired": [1, 2, 3], "repos": [NAMES[NDF]]}}
    new = {"issue": 1, "role": "consumer", "repo": NAMES[NDF], "title": "値を返す", "body": "中身", "why": "値が無い"}
    alone = {"issue": 2, "role": "provider", "repo": None, "title": None, "body": None, "why": "画面の中だけの色"}
    assert _decide(world, state, counterparts=[new, alone]) == []
    (where, title, body), entry = world.filed[0], state["repos"][NDF]
    assert (where, title, need_reason.reason_of(body)) == (NDF, "値を返す", fac(1))
    assert ndf(900) in world.sections[fac(1)] and "画面の中だけの色" in world.sections[fac(2)]
    assert entry["queue"] == [900, 11] and 900 in entry[INSIDE] and pairs.held_consumers(state["repos"][FAC]) == {1}
    assert pair_settle.to_judge(state, FAC) == {}
    lone = {**alone, "issue": 11}
    assert _decide(world, state, NDF, counterparts=[lone]) == [] and "画面の中だけの色" in world.sections[ndf(11)]  # サブの側も同じ


LEAKY = f"{FAC}/app.py と /home/someone/x と who@corp.example と {NAMES[FAC]}#77 と tok-3f9a81c27d の値"
SECRETS = (FAC, "/home/someone", "who@corp.example", "tok-3f9a81c27d", f"{NAMES[FAC]}#77")


def test_公開の相手へ書く_AI_の文は伏せ_相手の番号と必要な理由の行は残す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOME_API_TOKEN", "tok-3f9a81c27d")
    world = Paired({fac(1): "", fac(2): f"{ndf(11)} を使う", ndf(11): "", ndf(12): ""})
    state = _state(fac={"queue": [1, 2]}, ndf={"queue": [11]})
    pair_settle.observe_pairs(world, state, tmp_path)
    new = {"issue": 1, "role": "consumer", "repo": NAMES[NDF], "title": f"題 {LEAKY}", "body": LEAKY, "why": LEAKY}
    assert _decide(world, state, pairs=[_pair(ndf(11), fac(2), why=LEAKY)], counterparts=[new]) == []
    alone = {"issue": 12, "role": "provider", "repo": None, "title": None, "body": None, "why": LEAKY}
    state["repos"][NDF]["queue"].append(12)
    assert _decide(world, state, NDF, counterparts=[alone]) == []
    _where, title, body = world.filed[0]
    for text in (title, body, world.sections[ndf(11)], world.sections[ndf(12)]):
        assert "の値" in text and [s for s in SECRETS if s in text] == []
    assert need_reason.reason_of(body) == fac(1) and need_reason.reason_of(world.sections[ndf(11)]) == fac(2)
    kept = world.sections[fac(1)]  # 非公開の書き先では、秘密とメインディレクトリだけを伏せる
    assert f"{NAMES[FAC]}#77" in kept and FAC + "/" not in kept and "tok-3f9a81c27d" not in kept


def test_書き先の公開範囲を確かめられなければ_何も書かずに次の周でやり直す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = Paired({fac(1): "", fac(2): f"{ndf(11)} を使う", ndf(11): ""})
    state = _state(fac={"queue": [1, 2]}, ndf={"queue": [11]})
    pair_settle.observe_pairs(world, state, tmp_path)

    def down(_main: str) -> Any:
        raise RuntimeError("読めない")

    new = {"issue": 1, "role": "consumer", "repo": NAMES[NDF], "title": "題", "body": "中身", "why": "必要"}
    with monkeypatch.context() as broken:
        broken.setattr(world, "_hub", down)
        assert "読めない" in _decide(world, state, pairs=[_pair(ndf(11), fac(2))], counterparts=[new])[0]
    assert world.filed == [] and world.sections == {}
    pair_settle.observe_pairs(world, state, tmp_path)
    assert ndf(11) in world.sections and pair_settle.to_judge(state, FAC)["pairs"]["unpaired"] == [1]


def test_相手を起票できなければ_理由を残し_次の判断でもう一度見せる(tmp_path: Path) -> None:
    world = Paired({fac(1): "", ndf(11): ""})
    state = _state(fac={"queue": [1]})
    pair_settle.observe_pairs(world, state, tmp_path)
    item = {"issue": 1, "role": "consumer", "repo": "o/else", "title": "題", "body": "中身", "why": "必要"}
    assert "o/else" in _decide(world, state, counterparts=[item])[0]
    assert pair_settle.to_judge(state, FAC)["pairs"]["unpaired"] == [1]


def test_片方だけ済んだ組と日数が状態に出て_決めた日数を超えると使う側をキューへ戻し_履歴に理由を残す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = Paired({fac(1): f"{ndf(11)} を使う", ndf(11): ""})
    world.closed_at[ndf(11)] = _at(2.5)
    world.version_at = _at(1)
    state = _state(fac={"queue": [5]})
    pair_settle.observe_pairs(world, state, tmp_path)
    _decide(world, state, pairs=[_pair(ndf(11), fac(1))])
    pair_settle.observe_pairs(world, state, tmp_path)
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    monkeypatch.setattr(status.places, "resolve", lambda kind, _main: tmp_path / kind)
    item = next(i for i in status.state_result("supervisor", tmp_path, None)["items"] if i["kind"] == "pair")
    assert (item["name"], item["repo"], item["result"], item["days"]) == (f"{ndf(11)} と {fac(1)}", FAC, "half_done", 2)
    assert state["repos"][FAC]["queue"] == [5] and not (tmp_path / history.FOLDER).exists()
    world.closed_at[ndf(11)] = state["pairs"][0]["closed"][ndf(11)] = _at(4)
    for _ in range(2):
        pair_settle.observe_pairs(world, state, tmp_path)
    assert state["repos"][FAC]["queue"] == [1, 5]
    rows = [json.loads(line) for path in (tmp_path / history.FOLDER).glob("*.jsonl") for line in path.read_text().splitlines()]
    assert [(r["kind"], r["name"]) for r in rows] == [("pair", "#1")] and "4 日" in rows[0]["reason"]


def test_待ちが輪になる組は_待たせずに流し_オーガナイザーへ_1_回だけ上げる(tmp_path: Path) -> None:
    after = f"## 着手の条件\n\n- after: {fac(1)}\n"
    world = Paired({fac(1): "", ndf(11): after}, concurrency=9)
    wait = start_waits.refreshed_waits([{"number": 11, "updated_at": "t", "body": after}], [])
    state = _state(fac={"blocked": [1], "unblock": [1], "facts": [_blocked(1, ndf(11))]}, ndf={"waits": wait})
    happened = pair_settle.observe_pairs(world, state, tmp_path)
    assert "輪になる" in happened[FAC][0]
    assert _begun(state, world) == [(FAC, 1)] and ("tick_after", NDF, 11, (f"after: {fac(1)}",)) in world.calls
    assert [(e["kind"], e["name"]) for e in state["events"]] == [("escalated", "#1")]
    rows = issue_rows.held_rows(state["repos"][FAC], {})
    assert rows[0][0] == "escalated" and "輪" in str(rows[0][2])
    assert pair_settle.observe_pairs(world, state, tmp_path) == {} and len(state["events"]) == 1


def test_ほかの_Issue_を通って輪になる組も_待たせない(tmp_path: Path) -> None:
    world = Paired({fac(1): f"{ndf(11)} を使う", ndf(11): "", ndf(12): ""}, concurrency=9)
    facts = [{**_blocked(11, ndf(12))}, _blocked(12, fac(1))]
    state = _state(fac={"queue": [1]}, ndf={"blocked": [11, 12], "facts": facts})
    pair_settle.observe_pairs(world, state, tmp_path)
    _decide(world, state, pairs=[_pair(ndf(11), fac(1))])
    pair_settle.observe_pairs(world, state, tmp_path)
    assert _begun(state, world) == [(FAC, 1)]


def test_待たないことにした_after_の行にはチェックが付き_条件待ちに戻らない(monkeypatch: pytest.MonkeyPatch) -> None:
    body = f"本文\n\n## 着手の条件\n\n- after: {ndf(11)}\n- after: {ndf(12)}\n\n## 進行\n\n途中\n"
    issues = Issues(body)
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_issues", lambda _main: issues)
    world.tick_after(FAC, 123, [f"after: {ndf(11)}"], "理由")
    after = issues.bodies[123]
    rows = start_waits.refreshed_waits([{"number": 123, "updated_at": "t", "body": after}], [])
    assert [c["text"] for c in start_waits.unmet_of(rows[0])] == [f"after: {ndf(12)}"] and after.endswith("## 進行\n\n途中\n")


def test_急ぎの指定と人が決めた並び順は_組があっても変わらない(tmp_path: Path) -> None:
    world = Paired({fac(1): f"{ndf(11)} を使う", fac(2): f"{ndf(12)} を使う", ndf(11): "", ndf(12): ""}, concurrency=1)
    state = _state(fac={"queue": [7, 5, 6, 2, 1], "urgent": [7], "order": [5, 6, 2]}, ndf={"queue": [10, 11, 12], "running": []})
    pair_settle.observe_pairs(world, state, tmp_path)
    _decide(world, state, pairs=[_pair(ndf(11), fac(1)), _pair(ndf(12), fac(2))])
    world.closed_at.update({ndf(11): _at(0), ndf(12): _at(0)})
    pair_settle.observe_pairs(world, state, tmp_path)
    assert state["repos"][FAC]["queue"] == [7, 5, 6, 2, 1]  # 1 は急ぎと人が並べた Issue を追い越さず、2 は動かない
    state["repos"][FAC]["queue"] = [7, 5, 6, 8, 2, 1]
    state["repos"][FAC]["order"] = [5, 6]
    pair_settle.observe_pairs(world, state, tmp_path)
    assert state["repos"][FAC]["queue"] == [7, 5, 6, 2, 1, 8]
    assert _begun(state, world) == [(FAC, 7)]


def test_急ぎの_Issue_は待たれている口を作る側より先に始まり_急ぎの使う側は待たせない(tmp_path: Path) -> None:
    world = Paired({fac(1): f"{ndf(11)} を使う", ndf(11): ""}, concurrency=1)
    state = _state(fac={"queue": [7, 1], "urgent": [7]}, ndf={"queue": [11]})
    pair_settle.observe_pairs(world, state, tmp_path)
    _decide(world, state, pairs=[_pair(ndf(11), fac(1))])
    assert _begun(state, world) == [(FAC, 7)]
    state["repos"][FAC].update(queue=[1], urgent=[1])
    pairs.derive(state)
    assert _begun(state, world) == [(FAC, 1)]


@pytest.mark.parametrize("kinds", ["one", "same"])
def test_リポジトリの種類が_1_つだけの計画では_組を読まず_材料も順も変わらない(tmp_path: Path, kinds: str) -> None:
    world = Paired({fac(1): f"{ndf(11)} を使う", ndf(11): ""}, concurrency=9)
    world.subs = set()
    state = _state(fac={"queue": [5, 1]}, ndf={"queue": [10, 11]})
    if kinds == "one":
        del state["repos"][NDF]
    before = json.loads(json.dumps(state))
    assert pair_settle.observe_pairs(world, state, tmp_path) == {} and world.calls == []
    sided = {m: {k: v for k, v in e.items() if k != shape.PAIR_SIDE} for m, e in state["repos"].items()}
    assert sided == {m: {k: v for k, v in e.items() if k != shape.PAIR_SIDE} for m, e in before["repos"].items()}
    assert pair_settle.to_judge(state, FAC) == {}
    assert _begun(state, world) == [(FAC, 5), (FAC, 1), *([(NDF, 10), (NDF, 11)] if kinds == "same" else [])]


def test_範囲の外の_Issue_の本文と_PR_への参照と_昔に閉じた相手への参照だけのものは_候補にしない(tmp_path: Path) -> None:
    bodies = {fac(1): f"{ndf(50)} と {ndf(40)} の経緯", ndf(11): f"外の人が {fac(1)} を挙げる", ndf(12): f"必要な理由: {fac(1)}"}
    world = Paired(bodies)
    world.closed_at[ndf(40)] = _at(90)  # 50 は PR なので読めない
    state = _state(ndf={NEEDS_REASON: True, INSIDE: [12]})
    pair_settle.observe_pairs(world, state, tmp_path)
    shown = pair_settle.to_judge(state, FAC)["pairs"]["candidates"]
    assert [c["issues"] for c in shown] == [[f"{fac(1)} 題 1", f"{ndf(12)} 題 12"]] and shown[0]["kinds"] == ["reason"]
    world.calls.clear()
    pair_settle.observe_pairs(world, state, tmp_path)
    assert world.calls == []  # 読めなかった番号と閉じた Issue を、周ごとに読み直さない


def test_対でないと決めた候補は_並びも待ちも変えず_二度見せない(tmp_path: Path) -> None:
    world = Paired({fac(1): f"{ndf(11)} の経緯", fac(5): "", ndf(11): ""}, concurrency=9)
    state = _state(fac={"queue": [5, 1]}, ndf={"running": [11]})
    pair_settle.observe_pairs(world, state, tmp_path)
    assert _decide(world, state, pairs=[_pair(ndf(11), fac(1), paired=False), _pair(ndf(99), fac(1))]) != []
    pair_settle.observe_pairs(world, state, tmp_path)
    assert _begun(state, world) == [(FAC, 5), (FAC, 1)] and world.sections == {}
    assert pair_settle.to_judge(state, FAC)["pairs"] == {
        "candidates": [],
        "unpaired": [1],
        "repos": [NAMES[NDF]],
    }  # 相手の無い Issue として 1 回だけ見せる
    _decide(world, state)
    pair_settle.observe_pairs(world, state, tmp_path)
    assert pair_settle.to_judge(state, FAC) == {}


def test_周の中で_候補を判断に渡し_決めた組の口を作る側から始める(tmp_path: Path) -> None:
    first = {FAC: [answer(), answer(queue=[5, 1], pairs=[_pair(ndf(11), fac(1))])], NDF: [answer(), answer(queue=[10, 11])]}
    world = Paired({fac(1): f"{ndf(11)} を使う", fac(5): "", ndf(10): "", ndf(11): ""}, concurrency=2, answers=first)
    world.ranks = {FAC: 1, NDF: 2}
    seen: list[Any] = []
    judge = world.judge
    world.judge = lambda main, materials, prior=None: (seen.append((main, materials.get("pairs"))), judge(main, materials, prior))[1]  # type: ignore[method-assign]
    plan.turn(tmp_path, world, [FAC, NDF])
    assert seen == [(FAC, None), (NDF, None)]
    world.lines = 1200
    state = plan.turn(tmp_path, world)
    assert seen[2][1]["candidates"][0]["issues"] == [f"{fac(1)} 題 1", f"{ndf(11)} 題 11"]
    assert world.launched() == [(FAC, 5), (NDF, 11)] and state["repos"][FAC]["queue"] == [1]


def test_判断の指示は_材料に組があるときだけ_組の分を足す(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    world, prompts = world_mod.World(1), []
    monkeypatch.setattr(world, "_git", lambda main: SimpleNamespace(remote_repo=lambda: "o/r"))

    class Asked:
        def __init__(self, *_args: Any) -> None: ...

        def decide_talk(self, prompt: str, *_rest: Any) -> Any:
            prompts.append(prompt)
            return SimpleNamespace(answer=answer(), spent=Spend(), talk=None)

    monkeypatch.setattr(world_mod, "Outside", Asked)
    world.judge(str(tmp_path), {"issues": []})
    world.judge(str(tmp_path), {"issues": [], "pairs": {"candidates": []}})
    assert "candidates" not in prompts[0] and "`candidates`" in prompts[1]


def test_最新のバージョンの時刻は_タグから読み_タグが無ければ_None(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git_sandbox.sh(tmp_path, "init", "-q")
    git_sandbox.sh(tmp_path, "commit", "-q", "--allow-empty", "-m", "a", identity=True)
    repo = git.Git(tmp_path)
    monkeypatch.setattr(base_span.gather, "fetch_tags", lambda *_: None)
    monkeypatch.setattr(git.Git, "remote", lambda _self: "origin")
    base = base_span.Base(repo, "main", repo.run("rev-parse", "HEAD").strip())
    assert base_span.version_time(base) is None
    git_sandbox.sh(tmp_path, "tag", "v1.0.0")
    assert datetime.fromisoformat(str(base_span.version_time(base)))


def test_settle_は組の回答を持たない前の形の回答も受け取る() -> None:
    old = {k: v for k, v in answer().items() if k not in ("pairs", "counterparts")}
    state, world = _state(), Paired({})
    settled = pair_settle.settle_judged(
        world, state, FAC, old, lambda: settle.settle_answer(world, FAC, state["repos"][FAC], {"answer": old}, [])
    )
    assert settled == []
