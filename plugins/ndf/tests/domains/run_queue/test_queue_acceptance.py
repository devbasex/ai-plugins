"""`ndf supervisor --status` の受け入れテストの行（#7246）: 行の項目と ID・入れる行と外す行・待っているもの。
GitHub と AI は偽物に差し替え、計画の周の読み取りから `--status` の結果までを通す。"""

from __future__ import annotations

import io
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.contracts import result
from ndf.domains.ask import verify
from ndf.domains.queue import acceptance, arrival, plan, shape, start_waits, status, verifications, verify_plan
from ndf.domains.run import human_guide, release_checks

from .test_queue_plan import MAIN, _close, _quick_rest  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_verify import RESTART, _body
from .test_queue_verify_cycle import Verifying

GUIDE = human_guide.Guide(
    "https://example.com/list",
    "絞り込みを押す",
    "件数が減る",
    "特定の OS の実機",
    "Safari",
    "iPhone",
    "docs/app/test-procedure/list.md#件数を見る",
)
STEPS = {"open_at": GUIDE.open_at, "do": GUIDE.do, "good": GUIDE.good}
LIST = human_guide.with_guide("human: 件数を見る", GUIDE)
GATE = "count: `repo:o/x is:pr is:merged head:release/v1.1.0` >= 1"
NAME = "o/x"


class Accepting(Verifying):
    """`built` の Issue の作りが済み、`late` の行の Issue の変更がまだ届いていない外の口。"""

    def __init__(self, built: Sequence[int] = (), late: Optional[Mapping[int, str]] = None) -> None:
        super().__init__(enabled=False)
        self.built, self.late = set(built), dict(late or {})

    def built_issues(self, main: str, numbers: Sequence[int], fresh: Sequence[int] = ()) -> set[int]:
        return self.built & set(numbers)

    def arrivals(self, main: str, rows: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, str]]:
        return {verify_plan.line_key(r): arrival.held_until(self.late[r["issue"]], "今は 1.0.0") for r in rows if r["issue"] in self.late}


def _tests(world: Accepting, bodies: Mapping[int, str]) -> list[dict[str, Any]]:
    """本文 `bodies` の Issue が条件待ちにある計画を 1 周読んだ後の、受け入れテストの行。"""
    waits = start_waits.refreshed_waits([{"number": n, "updated_at": "t", "body": b} for n, b in bodies.items()], [])
    refs = [(b["repo"], b["number"]) for w in waits for b in start_waits.bugs_of(w)]
    queries = [c["query"] for w in waits for c in w["awaiting"] if c["kind"] == "count"]
    start_waits.mark_reads(waits, *world.condition_states(MAIN, refs, queries), "t")
    entry = {**shape.new_entry(), "name": NAME, shape.WAITS: waits, shape.FACTS: world.issue_facts(MAIN, list(bodies))}
    acceptance.observe_acceptance(world, MAIN, entry)  # type: ignore[arg-type]
    return acceptance.tests_of(MAIN, entry)


def _checks(*rows: str) -> str:
    """バージョンの確認のまとめの本文。"""
    return f"{release_checks.MARK}\n{_body(*rows)}"


def _waits(rows: Sequence[Mapping[str, Any]]) -> dict[str, Optional[str]]:
    return {r["text"]: r["wait"] and r["wait"]["waiting_for"] for r in rows}


# --- 行の項目と ID ---


def test_どの行も_ID_とリポジトリと_Issue_の番号と題と_URL_と確認することと行える場所と_OS_と手順書の場所を持ち_手順の無い行は無いと分かる() -> (
    None
):
    guided, plain = _tests(Accepting([5]), {5: _body(LIST, "human: 起動を見る")})
    place = {"repo": MAIN, "repo_name": NAME, "issue": 5, "origin_issue": 5, "url": "https://github.com/o/x/issues/5", "title": "題 5"}
    assert {k: v for k, v in guided.items() if k != "id"} == {
        **place,
        "text": "件数を見る",
        "place": "特定の OS の実機",
        "os": "iPhone",
        "detail": "Safari",
        "steps": STEPS,
        "procedure": {"path": "docs/app/test-procedure/list.md", "heading": "件数を見る"},
        "wait": None,
    }
    assert {k: v for k, v in plain.items() if k != "id"} == {
        **place,
        "text": "起動を見る",
        "place": None,
        "os": None,
        "detail": None,
        "steps": None,
        "procedure": None,
        "wait": None,
    }
    assert guided["id"] and plain["id"] and guided["id"] != plain["id"]


def test_手順があっても_OS_か手順書の場所を書いていない行は_それが無いと分かる() -> None:
    old = human_guide.with_guide("human: 件数を見る", GUIDE._replace(os=None, detail="iOS", procedure=None))
    (row,) = _tests(Accepting([5]), {5: _body(old)})
    assert (row["steps"], row["os"], row["detail"], row["procedure"]) == (STEPS, None, "iOS", None)


def test_行は数と長さによらず全部出る() -> None:
    texts = [f"{n} 番目を見る。{'長い文' * 1000}" for n in range(300)]
    assert [r["text"] for r in _tests(Accepting([5]), {5: _body(*(f"human: {t}" for t in texts))})] == texts


def _id(row: str, number: int = 5) -> str:
    (found,) = _tests(Accepting([number]), {number: _body(row)})
    return str(found["id"])


def test_手順を直しても行の_ID_は変わらず_文か_Issue_を変えると変わる() -> None:
    fixed = human_guide.with_guide(
        "human: 件数を見る", GUIDE._replace(do="並べ替えを押す", place="PC のブラウザー", detail=None, os=None, procedure=None)
    )
    assert _id(LIST) == _id(fixed) == _id("human: 件数を見る")
    assert len({_id(LIST), _id("human: 合計を見る"), _id(LIST, 6)}) == 3


def test_手順だけが違う行は別の_ID_を持ち_先の行が済んでも変わらない() -> None:
    other = human_guide.with_guide("human: 件数を見る", GUIDE._replace(place="スマートフォン", detail=None, os=None))
    first, second = _tests(Accepting([5]), {5: _body(LIST, other)})
    (left,) = _tests(Accepting([5]), {5: _body(f"[x] {LIST}（期待どおり: 大浜）", other)})
    assert first["id"] != second["id"] == left["id"]


def test_判断の前でリポジトリの名前が計画に無くても_URL_が決まる(monkeypatch: pytest.MonkeyPatch) -> None:
    world = Accepting([5])
    monkeypatch.setattr(world, "repo_name", lambda main: NAME, raising=False)
    waits = start_waits.refreshed_waits([{"number": 5, "updated_at": "t", "body": _body(LIST)}], [])
    entry = {**shape.new_entry(), shape.WAITS: waits}
    acceptance.observe_acceptance(world, MAIN, entry)  # type: ignore[arg-type]
    (row,) = acceptance.tests_of(MAIN, entry)
    assert (row["url"], row["id"]) == ("https://github.com/o/x/issues/5", _id(LIST))


# --- 入れる行と外す行 ---


@pytest.mark.parametrize(
    "rows",
    [
        ("human: アカウントを作る",),
        ("human: アカウントを作る", "[x] decide: 設計の承認: https://github.com/o/x/pull/9（承認する: 大浜）"),
        ("human: アカウントを作る", "[x] decide: 設計の承認: https://github.com/o/x/pull/9（変更要求: 大浜）"),
    ],
    ids=["マージした PR が無い", "設計だけがマージされた", "設計を直す"],
)
def test_作りが済んでいない_Issue_の行は出ない(rows: Sequence[str]) -> None:
    merged = [5] if len(rows) > 1 else []  # 設計の PR も Issue を指す
    assert _tests(Accepting(merged), {5: _body(*rows)}) == []


def test_作りが済んだ_Issue_と確認の_Issue_の行が出る() -> None:
    bodies = {5: _body("human: 五"), 6: _checks("human: 六"), 7: _body("human: 七", RESTART), 8: _body("human: 八")}
    assert [r["text"] for r in _tests(Accepting([5]), bodies)] == ["五", "六", "七"]


def test_PR_を読めない周は_前に読んだ作りの済んだ_Issue_の行を残す(monkeypatch: pytest.MonkeyPatch) -> None:
    world = Accepting([5])
    waits = start_waits.refreshed_waits([{"number": 5, "updated_at": "t", "body": _body("human: 五")}], [])
    entry = {**shape.new_entry(), "name": NAME, shape.WAITS: waits}
    acceptance.observe_acceptance(world, MAIN, entry)  # type: ignore[arg-type]

    def fail(main: str, numbers: Any) -> set[int]:
        raise OSError("GitHub を読めない")

    monkeypatch.setattr(world, "built_issues", fail)
    acceptance.observe_acceptance(world, MAIN, entry)  # type: ignore[arg-type]
    assert [r["text"] for r in acceptance.tests_of(MAIN, entry)] == ["五"]


@pytest.mark.parametrize(("name", "built"), [("built_issues", []), ("repo_name", [5])])
def test_初めての周で読めなければ_それまでに読めた作りの済んだ_Issue_だけを残す(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], name: str, built: list[int]
) -> None:
    # 現状固定（#7324）: 前の値が無いとき。リポジトリの名前だけを読めなければ、先に読めた番号は残る
    world = Accepting([5])

    def fail(*_args: Any) -> Any:
        raise OSError("GitHub を読めない")

    monkeypatch.setattr(world, name, fail, raising=False)
    waits = start_waits.refreshed_waits([{"number": 5, "updated_at": "t", "body": _body("human: 五")}], [])
    entry = {**shape.new_entry(), shape.WAITS: waits}
    acceptance.observe_acceptance(world, MAIN, entry)  # type: ignore[arg-type]
    assert (entry[shape.ACCEPTANCE]["built"], entry["name"]) == (built, None)
    assert "の作りが済んだ Issue を読めない: OSError: GitHub を読めない" in capsys.readouterr().err


def test_計画から外れるリポジトリの受け入れテストは読まない() -> None:
    entry = {**shape.new_entry(), "leaving": True}
    acceptance.observe_acceptance(Accepting([5]), MAIN, entry)  # type: ignore[arg-type]
    assert entry[shape.ACCEPTANCE] is None


class Tracker:
    """本文を持ち、不具合を 900 番で起票する管理先。"""

    def __init__(self, body: str) -> None:
        self.text = body

    def link(self, number: int) -> str:
        return f"https://github.com/{NAME}/issues/{number}"

    def body(self, number: int) -> str:
        return self.text

    def file(self, title: str, text: str, after: str) -> str:
        return self.link(900)

    def put_in_body(self, number: int, heading: str, section: str) -> None:
        self.text += f"\n{section}"

    def is_closed(self, number: int) -> bool:
        return False


def _refused(body: str, condition: str) -> str:
    """検証リクエスト `condition` に「期待と違う」と回答した後の、Issue 5 の本文。"""
    request = verify.stored(
        {
            "kind": "verification",
            "title": "件数が減ること",
            "target": {"ref": "#5", "title": "一覧", "version": "1.1.0"},
            "purpose": "p",
            "why_you": "w",
            "cost": "無し",
            "preparation": "無し",
            "steps": [{"open": "一覧", "do": "絞り込みを押す", "expect": "件数が減る"}],
            "rollback": "不要",
            "condition": condition,
        }
    )
    answer = {"option": verify.DIFFERENT, "note": "減らない", "by": "大浜", "step": 1, "at": "2026-12-26T00:00:00+00:00"}
    tracker = Tracker(body)
    question = {"id": "q1", "repo": MAIN, **request, "answer": answer, "asked_at": "2026-12-25T00:00:00+00:00"}
    verifications.change_issue(question, tracker)  # type: ignore[arg-type]
    return tracker.text


@pytest.mark.parametrize(
    "condition", [LIST, "件数を見る", LIST.replace("押す", "選ぶ")], ids=["行の文", "human: を省いた文", "直す前の手順"]
)
def test_だめで起票した不具合が開いている行だけが外れ_閉じるともう一度出る(condition: str) -> None:
    world, bodies = Accepting([5]), {5: _refused(_body(LIST, "human: 起動を見る"), condition)}
    assert [r["text"] for r in _tests(world, bodies)] == ["起動を見る"]
    world.closed_refs = {(None, 900)}
    assert [r["text"] for r in _tests(world, bodies)] == ["件数を見る", "起動を見る"]


# --- 待っているもの ---


@pytest.mark.parametrize(
    ("row", "waiting_for"),
    [
        (RESTART, "ai_check"),
        ("after: #9", "ai_check"),
        ("count: `is:open` >= 3", "ai_check"),
        ("decide: 色を選ぶ", None),
        (f"[x] {RESTART}", None),
    ],
)
def test_AI_の確認の行が残る_Issue_の行だけが_AI_の確認を待つ(row: str, waiting_for: Optional[str]) -> None:
    rows = _tests(Accepting([5, 6]), {5: _body("human: 五", row), 6: _body("human: 六")})
    assert _waits(rows) == {"五": waiting_for, "六": None}
    if waiting_for is not None:
        assert row in rows[0]["wait"]["note"]


def test_待っているものはリリース_届くこと_AI_の確認の順に_最初に当たる_1_つだけが説明と一緒に付く() -> None:
    bodies = {n: _body(f"human: {n}", RESTART) for n in (5, 6, 7)}
    rows = _tests(Accepting(late={5: arrival.RELEASE, 6: arrival.ARRIVAL}), bodies)
    assert _waits(rows) == {"5": "release", "6": "arrival", "7": "ai_check"}
    assert [r["wait"]["note"] for r in rows[:2]] == ["今は 1.0.0"] * 2 and RESTART in rows[2]["wait"]["note"]


def test_まとめた確認の_Issue_では_AI_の確認が残る元の_Issue_の行だけが待つ() -> None:
    body = _checks(GATE, "human: 三（#3・PR #13）", "human: 四（#4・PR #14）", f"{RESTART}（#3・PR #13）")
    world = Accepting()
    world.counts = {GATE.split("`")[1]: 1}  # 版上げの PR がマージされた
    rows = _tests(world, {50: body})
    assert _waits(rows) == {"三": "ai_check", "四": None}
    assert [(r["issue"], r["origin_issue"]) for r in rows] == [(50, 3), (50, 4)]


def test_まとめた_Issue_全体に掛かる_count_が残る間は_どの行も_AI_の確認を待つ() -> None:
    body = _checks(GATE, "human: 三（#3・PR #13）", "human: 四（#4・PR #14）")
    assert _waits(_tests(Accepting(), {50: body})) == {"三": "ai_check", "四": "ai_check"}
    assert set(_waits(_tests(Accepting(late={50: arrival.RELEASE}), {50: body})).values()) == {"release"}


# --- ndf supervisor --status ---


def test_計画の周の後の_status_に行が出て_前からある項目の形は変わらない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    world = Accepting([101])
    world.waiting = {101: {"updated_at": "t", "body": _body(LIST)}}
    plan.turn(tmp_path, world, [MAIN])
    monkeypatch.setattr(status.places, "resolve", lambda kind, _main: tmp_path / kind)  # `MAIN` は git のリポジトリでない
    got = status.state_result("supervisor", tmp_path, None)
    (row,) = got["metrics"]["acceptance_tests"]
    assert (row["issue"], row["title"], row["text"], row["steps"], row["wait"]) == (101, "題 101", "件数を見る", STEPS, None)
    result.emit(got, stream=io.StringIO())  # 結果のスキーマに合わなければ、conftest の確かめが落とす

    monkeypatch.setattr(acceptance, "tests_of", lambda main, entry: [])  # 受け入れテストの行が無いとき
    plain = status.state_result("supervisor", tmp_path, None)
    (item,) = [i for i in got["items"] if i["name"] == "#101"]
    assert set(item) == {"kind", "name", "repo", "result", "reason", "title", "human_rows"} and item["result"] == "human_work"
    without = {**got, "metrics": {**got["metrics"], "acceptance_tests": []}}
    assert json.dumps(plain, sort_keys=True) == json.dumps(without, sort_keys=True) and got["metrics"]["status_version"] == 1
