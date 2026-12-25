"""運用の Issue（ラベル `ndf: operation`）の受け渡し（#7175）: 順番が来たら `ndf run` を起動せずにオーガナイザーへ渡し、人が回答するまで
ほかの Issue を流し続け、後回し・済みのコマンドで計画を動かす。"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Optional

import jsonschema
import pytest
from ndf import contracts
from ndf.core import places
from ndf.domains.ask import store, verify
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import events, operation_commands, operations, plan, runner, shape, starts, status, verifications, wait
from ndf.domains.queue import world as queue_world
from ndf.domains.relay import queue_window
from ndf.domains.run import operation, record, start_conditions

from .test_queue_cli import _last, repo  # noqa: F401 fixture を持ち込む
from .test_queue_plan import Fake as PlanFake
from .test_queue_plan import MAIN, _quick_rest, answer  # noqa: F401 周の休みを短くする
from .test_queue_verifications import Issues

BODY = """## 手順

- [x] AI: 掲載の文を作る
  - 結果: 作った
- [ ] 人: 登録の画面で送信する
  - 理由: 本人の認証が必要
- [ ] 人: 届いたメールのリンクを開く
  - 理由: 本人の受信箱にしか届かない
- [ ] AI: 掲載されたことを確かめる

## 受け入れ条件

- [ ] 一覧に載っている
"""
ALL_DONE = BODY.replace("- [ ]", "- [x]")


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


class Tracker(Issues):
    """運用の Issue 123 の管理先の偽物。"""

    def __init__(self, body: str = BODY) -> None:
        super().__init__(body)
        self.labels: list[str] = [operation.LABEL]

    def is_operation(self, number: int) -> bool:
        return operation.LABEL in self.labels

    def add_label(self, number: int, name: str) -> None:
        self.labels.append(name)

    def close_with_note(self, number: int, note: str) -> None:
        self.closed.append(number)


class Fake(PlanFake):
    """運用の Issue の本文 `marked` を持つ外の口。"""

    def __init__(self, answers: list[dict[str, Any]], concurrency: int = 2) -> None:
        super().__init__(answers, concurrency)
        self.marked: dict[int, str] = {}
        self.operations = lambda main: [operations.brief(n, f"題 {n}", b) for n, b in self.marked.items() if n not in self.closed]

    def operation(self, main: str, number: int) -> dict[str, Any]:
        return operations.brief(number, f"題 {number}", self.marked[number])

    def lock_operation(self, main: str, number: int) -> bool:
        return True  # ロックの取り合いは `test_queue_operation_locks` が確かめる


class Answering(Fake):
    """検証リクエストの回答で、管理先の偽物の本文を変える外の口。"""

    def __init__(self, answers: list[dict[str, Any]], tracker: Tracker, concurrency: int = 0) -> None:
        super().__init__(answers, concurrency)
        self.tracker = tracker
        self.marked = tracker.bodies

    def apply_verification(self, main: str, question: dict[str, Any]) -> dict[str, Any]:
        return verifications.change_issue(question, self.tracker)


def _undeclared(got: dict[str, Any]) -> list[str]:
    """結果の行のうち、結果のスキーマに無いキー・語と、形の合わない `operation`。"""
    shape_of = contracts.load_json("schemas/io/supervisor.result.schema.json")["properties"]["items"]["items"]["properties"]
    wrong = [k for i in got["items"] for k in i if k not in shape_of]
    wrong += [i["result"] for i in got["items"] if i["result"] not in shape_of["result"]["enum"]]
    checker = jsonschema.Draft202012Validator(shape_of["operation"])
    return wrong + [e.message for i in got["items"] if "operation" in i for e in checker.iter_errors(i["operation"])]


def _launched(world: Fake) -> list[int]:
    return [c[1] for c in world.calls if c[0] == "launch"]


def _next_turn(folder: Path, world: Fake, main: str = MAIN, **judged: Any) -> dict[str, Any]:
    """休んでいる周へ要望を送って判断を 1 回進め、周の後の計画を返す。"""
    world.answers.append(answer(**{"queue": [], **judged}))
    done: list[dict[str, Any]] = []
    resting = threading.Thread(target=lambda: done.append(plan.turn(folder, world)))
    resting.start()
    assert plan.send_message(folder, {"kind": "request", "repo": main, "text": "続ける"}) is not None
    resting.join(60)
    return done[0]


def _events(state: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [e for e in events.events_of(state) if e["kind"] == kind]


def _request(main: Path, number: int = 123, session: Optional[str] = None) -> str:
    """手順 2・3 を 1 件にまとめた検証リクエストを出し、ID を返す。"""
    given = {
        "kind": "verification",
        "title": "掲載を申し込む",
        "target": {"ref": f"#{number}", "title": "掲載", "version": "無し"},
        "purpose": "p",
        "why_you": "本人の認証が必要",
        "cost": "5 分",
        "preparation": "無し",
        "steps": [{"open": "登録の画面", "do": "送信する", "expect": "受け付けた画面が出る"}],
        "rollback": "不要",
        "operation_steps": [2, 3],
    }
    return store.keep_question(places.prepare("ndf-ask", main), verify.stored(given), main, session)["id"]


def _reply(main: Path, ident: str, option: str, note: Optional[str] = None, step: Optional[int] = None) -> None:
    store.settle(places.prepare("ndf-ask", main), ident, store.ANSWERED, {"option": option, "note": note, "by": "オーナー", "step": step})


def test_順番が来ると_ndf_run_を起動せずに渡し_待ちの結果に番号と題と次の手順が入る(tmp_path: Path) -> None:
    world = Fake([answer(queue=[5, 6])], concurrency=1)
    world.marked = {5: BODY}
    state = plan.turn(tmp_path, world, [MAIN])
    entry = state["repos"][MAIN]
    assert (_launched(world), entry["running"], entry["queue"]) == ([6], [6], [])  # スロットは 6 が使う
    assert shape.handed_issues(entry) == [5]
    seen = wait.wait_events(tmp_path, 0, lambda: True)
    got = wait.wait_result("supervisor", seen)
    assert seen.why == wait.EVENT
    (item,) = [i for i in got["items"] if i["result"] == "handed"]
    assert (item["name"], item["title"], item["operation"]["together"]) == ("#5", "題 5", [2, 3])  # 続けて行う人の手順をまとめる
    assert item["operation"]["step"] == {"number": 2, "who": "human", "text": "登録の画面で送信する", "why": "本人の認証が必要"}
    assert _undeclared(got) == []


def test_何時間も回答が無くても渡したまま残り_止まりに数えず_ほかの_Issue_は同じ数だけ流れ続ける(tmp_path: Path) -> None:
    world = Fake([answer(queue=[5, 6, 7, 8])], concurrency=1)
    world.marked = {5: BODY}
    plan.turn(tmp_path, world, [MAIN])
    for done in (6, 7):
        world.states[done] = ("done", None, None)
        world.answers.append(answer(queue=[7, 8] if done == 6 else [8]))
        state = plan.turn(tmp_path, world)
    entry = state["repos"][MAIN]
    assert (_launched(world), entry["running"]) == ([6, 7, 8], [8])
    assert (shape.handed_issues(entry), entry["stuck"]) == ([5], [])
    assert len(_events(state, events.HANDED)) == 1  # 渡したことを繰り返し知らせない


def _state(queue: list[int], marked: dict[int, str], limit: int = 1, **changed: Any) -> dict[str, Any]:
    world = Fake([])
    world.marked = marked
    entry = {**shape.new_entry(), "authors": "all", "queue": queue, shape.OPERATIONS: world.operations(MAIN), **changed}
    return {**shape.initial(), operations.HAND_LIMIT: limit, "repos": {MAIN: entry}}


def _starts(state: dict[str, Any], concurrency: int) -> list[tuple[int, str]]:
    return [(n, kind) for _main, n, kind in starts.plan_starts(state, Fake([], concurrency), False)]


def test_同時に渡す数は設定の数を超えず_リポジトリをまたいで数える() -> None:
    marked = {5: BODY, 6: BODY, 7: BODY}
    assert _starts(_state([5, 6, 7], marked), 0) == [(5, operations.HAND)]
    assert _starts(_state([5, 6, 7], marked, limit=2), 0) == [(5, operations.HAND), (6, operations.HAND)]
    state = _state([5, 6, 7], marked, limit=2)
    state["repos"]["/repo/b"] = {**shape.new_entry(), "authors": "all", shape.HANDED: [{"issue": 1, "answer": None}]}
    assert _starts(state, 0) == [(5, operations.HAND)]


def test_順番は前の_Issue_が始まるまで来ず_始められない_Issue_は飛ばす() -> None:
    marked = {5: BODY}
    assert _starts(_state([4, 5], marked), 0) == []  # 前の 4 が空きスロットを待つ
    assert _starts(_state([4, 5], marked), 1) == [(4, plan.START), (5, operations.HAND)]
    assert _starts(_state([4, 5], marked, blocked=[4]), 0) == [(5, operations.HAND)]


def test_開いている_PR_が上限でも渡し_中断の間は渡さない() -> None:
    pulls = {"limit": 1, "pulls": [{"pr": 9, "issue": 1}], "skipped": []}
    state = _state([5], {5: BODY}, open_pulls=pulls)
    assert _starts(state, 0) == [(5, operations.HAND)]
    assert starts.plan_starts(state, Fake([]), True) == []


def test_着手の条件が揃うまで渡さず_揃うと判断を待たずに渡す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[5])], concurrency=1)
    world.marked = {5: BODY}
    world.waiting[5] = {"updated_at": "t1", "body": "## 着手の条件\n\n- after: o/x#3\n"}
    entry = plan.turn(tmp_path, world, [MAIN])["repos"][MAIN]
    assert (shape.handed_issues(entry), [w["issue"] for w in entry[shape.WAITS]]) == ([], [5])
    world.closed_refs.add(("o/x", 3))
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert (shape.handed_issues(entry), _launched(world)) == ([5], [])


def test_後でにするとキューの最後へ戻り_時刻が過ぎるか人が頼むまで渡し直さず_失敗にも止まりにも数えない(tmp_path: Path) -> None:
    state = _state([6], {5: BODY}, **{shape.HANDED: [{"issue": 5, "answer": None}]})
    entry = state["repos"][MAIN]
    plan._absorb(
        state, {"kind": operations.MESSAGE, "repo": MAIN, "issue": 5, "what": operations.LATER, "until": "2999-01-01T00:00:00+00:00"}
    )
    assert (entry["queue"], shape.handed_issues(entry), entry["stuck"], entry[shape.REPEATED]) == ([6, 5], [], [], [])
    entry["queue"] = [5]
    assert _starts(state, 0) == []
    assert {"kind": "postponed"} in status._waiting_reasons(entry, 5, [])
    plan._absorb(state, {"kind": "request", "repo": MAIN, "text": "#5 を流す"})
    assert _starts(state, 0) == [(5, operations.HAND)]
    operations.postpone(entry, 5, "2000-01-01T00:00:00+00:00")
    world = Fake([])
    world.marked = {5: BODY}
    operations.observe_operations(world, state, MAIN, entry)  # type: ignore[arg-type]
    assert _starts(state, 0) == [(5, operations.HAND)]


def test_渡している_Issue_は判断が流す_閉じる_まとめると回答しても動かさない(tmp_path: Path) -> None:
    close = [{"issue": 5, "why": "done", "evidence": "x"}]
    merge = [{"issues": [5, 6], "title": "まとめ", "body": "b", "evidence": "e"}]
    world = Fake([answer(queue=[5])], concurrency=0)
    world.marked = {5: BODY}
    plan.turn(tmp_path, world, [MAIN])
    entry = _next_turn(tmp_path, world, queue=[5, 6], close=close, merge=merge)["repos"][MAIN]
    assert (shape.handed_issues(entry), entry["queue"]) == ([5], [6])
    assert not [c for c in world.calls if c[0] in ("close", "umbrella")]


def test_ラベルが外れたらキューの先頭へ戻し_閉じたら渡すのをやめる() -> None:
    rows = [{"issue": n, "answer": None} for n in (5, 7)]
    state = _state(
        [6], {5: BODY, 7: BODY}, **{shape.HANDED: rows, shape.FACTS: [{"issue": 7, "closed": True, "title": "題", "blocked_by": []}]}
    )
    entry = state["repos"][MAIN]
    operations.observe_operations(Fake([]), state, MAIN, entry)  # type: ignore[arg-type]
    assert (entry["queue"], shape.handed_issues(entry)) == ([5, 6], [])


def test_回答すると手順が済みになって待ちが戻り_次の手順から続けられ_後でならキューへ戻る(repo: Path) -> None:  # noqa: F811
    folder, tracker = places.prepare("ndf-queue", repo), Tracker()
    world = Answering([answer(queue=[123])], tracker)
    state = plan.turn(folder, world, [str(repo)])
    after = events.last_number(state)
    _reply(repo, _request(repo), "期待どおり")
    _next_turn(folder, world, str(repo))
    seen = wait.wait_events(folder, after, lambda: True)
    (found,) = [e for e in seen.found if e["kind"] == events.OPERATION_ANSWERED]
    assert (seen.why, found["title"], found["operation"]["step"]["number"], found["operation"]["step"]["who"]) == (
        wait.EVENT,
        "題 123",
        4,
        "ai",
    )
    assert [s.done for s in operation.steps_of(tracker.bodies[123])] == [True, True, True, False]
    _reply(repo, _request(repo), "期待と違う", "送信できない", 1)
    _next_turn(folder, world, str(repo))
    assert tracker.filed == []  # 作業のリクエストでは不具合を起票しない
    _reply(repo, _request(repo), "できない", verify.later_note("明日する"))
    entry = _next_turn(folder, world, str(repo))["repos"][str(repo)]
    assert (entry["queue"], shape.handed_issues(entry), entry["stuck"]) == ([123], [], [])


def test_状態に次の手順と行う人と待っているリクエストが出て_回答が届くまで残る(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:  # noqa: F811
    folder = places.prepare("ndf-queue", repo)
    with capsys.disabled():
        world = Answering([answer(queue=[123])], Tracker())
        plan.turn(folder, world, [str(repo)])
        ident = _request(repo)
        _next_turn(folder, world, str(repo))
    assert queue_cli.main(["--status"]) == 0
    got = _last(capsys)
    items = {i["name"]: i for i in got["items"]}
    assert (items["#123"]["result"], items["#123"]["asks"], items["#123"]["operation"]["step"]["who"]) == ("handed", [ident], "human")
    assert "登録の画面で送信する" in items["#123"]["reason"]
    assert (items[ident]["kind"], items[ident]["result"]) == ("verification", "asking")
    assert _undeclared(got) == []


def test_セッションが替わっても_新しい窓口が渡したままの_Issue_を知り_前の会話が出したリクエストの回答を受け取る(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder = places.prepare("ndf-queue", repo)
    world = Answering([answer(queue=[123])], Tracker())
    plan.turn(folder, world, [str(repo)])
    ident = _request(repo, session="old")
    monkeypatch.setattr(queue_cli.queue_window, "session_of", lambda env: "new")
    (told, *_rest) = queue_cli._claim_window(folder, repo)
    assert "#123" in told and "登録の画面で送信する" in told
    _reply(repo, ident, "期待どおり")
    _next_turn(folder, world, str(repo))
    window = queue_window.read_window(folder)
    assert window is not None and window["session"] == "new"
    seen = wait.wait_events(folder, window["after"], lambda: True)
    assert events.OPERATION_ANSWERED in [e["kind"] for e in seen.found]


def _command(repo: Path, tracker: Tracker, *argv: str, entry: Any = None) -> dict[str, Any]:  # noqa: F811
    args = queue_cli._parser().parse_args(list(argv))
    assert operation_commands.arg_problem(args) is None
    return operation_commands.operate(args, operation_commands.Desk("supervisor", places.prepare("ndf-queue", repo), repo, entry, tracker))  # type: ignore[arg-type]


def test_済みは受け入れ条件か手順が残れば閉じず_揃えば閉じてリクエストを取り下げる(repo: Path) -> None:  # noqa: F811
    tracker = Tracker(ALL_DONE.replace("- [x] 一覧", "- [ ] 一覧"))
    got = _command(repo, tracker, "--done", "123")
    assert (got["status"], tracker.closed) == ("stopped", []) and "一覧に載っている" in got["summary"]
    ident = _request(repo)
    tracker = Tracker(ALL_DONE)
    assert (_command(repo, tracker, "--done", "123")["status"], tracker.closed) == ("ok", [123])
    question = store.question_of(places.prepare("ndf-ask", repo), ident)
    assert question is not None and question["state"] == store.RETRACTED


def test_済みで閉じると_after_で待つ_Issue_が流れる(tmp_path: Path) -> None:
    world = Fake([answer(queue=[5, 6])], concurrency=1)
    world.marked = {5: BODY}
    world.waiting[6] = {"updated_at": "t1", "body": "## 着手の条件\n\n- after: #5\n"}
    state = plan.turn(tmp_path, world, [MAIN])
    assert _launched(world) == []
    plan._absorb(state, {"kind": operations.MESSAGE, "repo": MAIN, "issue": 5, "what": operations.DONE})
    assert shape.handed_issues(state["repos"][MAIN]) == []
    world.closed.add(5)
    world.closed_refs.add((None, 5))
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert (_launched(world), shape.handed_issues(entry)) == ([6], [])


def test_手順を済みにすると結果の行が付き_次の手順を返す(repo: Path) -> None:  # noqa: F811
    tracker = Tracker()
    got = _command(repo, tracker, "--step-done", "123", "--steps", "2 3", "--result", "送信した")
    assert got["status"] == "ok" and "掲載されたことを確かめる" in got["summary"]
    assert tracker.bodies[123].count("結果: 送信した") == 2
    before = tracker.bodies[123]
    assert _command(repo, tracker, "--step-done", "123", "--steps", "9", "--result", "x")["status"] == "stopped"
    assert tracker.bodies[123] == before


def test_後回しは渡している_Issue_だけ受け_本文に残る着手の条件があれば条件待ちにする(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tracker = Tracker(BODY + "\n## 着手の条件\n\n- after: #200\n")
    assert _command(repo, tracker, "--later", "123", entry=shape.new_entry())["status"] == "stopped"
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(runner, "live_runner", lambda folder: {"pid": 1})
    monkeypatch.setattr(runner, "send_or_wait", lambda folder, message: sent.append(message) or "w")
    entry = {**shape.new_entry(), shape.HANDED: [{"issue": 123, "answer": None}]}
    assert _command(repo, tracker, "--later", "123", entry=entry)["status"] == "ok"
    assert [(m["issue"], m["what"]) for m in sent] == [(123, operations.LATER)]
    assert start_conditions.LABEL in tracker.labels


def test_運用の_Issue_でなければ操作を断る(repo: Path) -> None:  # noqa: F811
    tracker = Tracker()
    tracker.labels.clear()
    assert (_command(repo, tracker, "--done", "123")["status"], tracker.closed) == ("stopped", [])


def test_外の口は_開いている一覧のラベルから運用の_Issue_を選び_今の本文で次の手順を読む(monkeypatch: pytest.MonkeyPatch) -> None:
    def _row(number: int, *labels: str) -> dict[str, Any]:
        return {
            "number": number,
            "title": f"題 {number}",
            "html_url": f"https://x/issues/{number}",
            "body": BODY,
            "labels": [{"name": n} for n in labels],
        }

    rows = [_row(5, operation.LABEL), _row(6, "bug"), {**_row(7, operation.LABEL), "html_url": "https://x/pull/7"}]
    world = queue_world.World(1)
    monkeypatch.setattr(world, "_open_rows", lambda main, issues: rows)
    tracker = Tracker(ALL_DONE)
    monkeypatch.setattr(world, "_issues", lambda main: tracker)
    assert [(r["issue"], r["step"]["number"]) for r in world.operations(MAIN)] == [(5, 2)]
    tracker.bodies[5] = ALL_DONE.replace("- [x] AI: 掲載された", "- [ ] AI: 掲載された")
    got = world.operation(MAIN, 5)
    assert (got["title"], got["step"]["number"]) == ("題 5", 4)
    monkeypatch.setattr(operation, "HANDS_OVER", False)
    assert world.operations(MAIN) == []
