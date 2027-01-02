"""計画の記録が壊れても、人が決めたことをファイルから引き継いで `ndf supervisor --rebuild` で作り直せる（#8065）。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from broken_records import break_body, break_head, files_in, held_by_other
from carried_records import run_supervisor
from ndf.core import durable, durable_locks, places
from ndf.core.json_files import write_json
from ndf.domains.queue import holds, plan, plan_decisions, runner, shape
from ndf.domains.run import lock, record

from .test_queue_cli import repo  # noqa: F401 fixture を持ち込む
from .test_queue_holds import HOLD
from .test_queue_plan import Fake, _close, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む

STOP = {"until": None, "evidence": "まだ出さない"}
# 計画の項目の仕分け（引き継ぐ・文だけを出すものは `plan_decisions` が持つ）。計画の項目を足したら、失うと困るかを決めてどれかに入れる
STATE_CARRIED, STATE_TOLD, STATE_LOSABLE = {"repos"}, {"wishes"}, {"cycle", "events", "idle", "judgments", "notified", "usd", "pairs"}
STATE_READ_AGAIN = {"usage", "outage", "newer_version", shape.DECISIONS_FAULT}
ENTRY_READ_AGAIN = set(
    # 設定・ほかのファイルから読み直す
    "scope assignee assignee_unread authors filtered filter_fault needs_reason priority tracker gone_keys policy_order theme_mix "
    "person_holds sub_patrols setting_patrol discover_run discover_last doc_patrol_run doc_patrol ab_stops comparisons "
    # GitHub・Redmine・git・マシンから読み直す
    "name version in_scope outside_why foreign facts facts_at blocked locked parents waits acceptance admission unapproved owned_elsewhere "
    "owners_unread old_plans open_pulls operations themes base_red main_behind disk checks_busy auth ci_waiting slot_wanted release_held proposals "
    "dependencies "
    # 1 周目からの判断と ndf run が選び直す
    "queue running again continues verifying unblock stuck approvals asks planned_pulls release release_ask release_run release_told "
    "pair_side pair_waits pair_releases pair_checked unjudged stocktake_run stocktake_held stocktake_pending verify_cycle rebuilt resumed_first".split()
)
ENTRY_LOSABLE = set(
    # 流す順が変わる
    "order order_head urgent instructed asked_first person_placed mixed debts stopping_bugs split_places postponed discover_ranks discover_ranks_at "
    "theme_links theme_files theme_clashes "
    # 回数と止まりの扱いを数え直す
    "failures repeated retried lost_runs referee_tries escalated remade patrol cut release_retry people "
    # 時刻・知らせ・測った値
    "last noticed talk_calls stocktake_at stocktake_last stocktake_since health ci_time doc_split base_loose theme_told release_mismatch "
    "release_withdrawn handed operation_answers".split()
)


@pytest.fixture
def queue(repo: Path) -> Path:  # noqa: F811
    return places.prepare("ndf-queue", repo)


def _decided(entry: dict[str, Any]) -> None:
    """人が決めたことを計画のリポジトリへ入れる。"""
    entry[shape.HOLDS] = [{"issue": 5, "repo": "o/x", "number": 3, "until": holds.CLOSES}]
    entry[shape.RELEASE_STOP], entry[shape.NAMED] = STOP, [7]


def _planned(queue: Path, main: Path, monkeypatch: pytest.MonkeyPatch, change: Any = _decided) -> Path:
    """人が決めたことのある計画の周を 1 つ流して閉じ、人が決めたことのファイルを返す。"""
    real = plan.queue_guard

    def decide(state: dict[str, Any]) -> dict[str, Any]:
        change(state["repos"][str(main)])
        return real(state)

    with monkeypatch.context() as patch:
        patch.setattr(plan, "queue_guard", decide)
        plan.turn(queue, Fake([answer(queue=[1, 7])], concurrency=0), [str(main)])
    record.stop_dbos()
    return queue / plan_decisions.FILE


def _again(path: Path, **change: Any) -> None:
    """ファイルの中身の一部を替える。"""
    path.write_text(json.dumps({**json.loads(path.read_text()), **change}), encoding="utf-8")


def test_人が決めたことが変わると次の書き出しでファイルが新しくなり_変わらなければ書かない(
    tmp_path: Path,
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    main, path = str(repo), tmp_path / plan_decisions.FILE
    plan.turn(tmp_path, Fake([answer(queue=[5, 1])], concurrency=0), [main])
    first = path.stat().st_mtime_ns
    assert json.loads(path.read_text())["repos"][main][shape.HOLDS] == []
    plan.turn(tmp_path, Fake([answer()], concurrency=0, lines=1200))
    assert path.stat().st_mtime_ns == first  # 判断は回ったが、決めたことは同じ
    last = plan.last_cycle(tmp_path)
    assert last is not None
    with durable.records_reader(record.database_url(tmp_path)) as client:
        client.send(last.workflow_id, {"kind": "request", "repo": main, "text": "#5 は待たせる", "at": record.now()}, plan.TOPIC)
    plan.turn(tmp_path, Fake([answer(hold=HOLD)], concurrency=0))
    got = json.loads(path.read_text())
    assert [(h["issue"], h["number"]) for h in got["repos"][main][shape.HOLDS]] == [(5, 3)] and got["wishes"] == []


def test_周がまだ扱っていない要望もファイルに残り_外している途中のリポジトリは残らない(tmp_path: Path) -> None:
    wish = {"kind": "request", "repo": "/a", "text": "#9 を先に", "at": "t"}
    state = {**shape.initial(), "repos": {"/a": shape.new_entry(), "/b": {**shape.new_entry(), "leaving": True}}, "wishes": [wish]}
    assert plan_decisions.save_decisions(tmp_path, state) is None
    got = json.loads((tmp_path / plan_decisions.FILE).read_text())
    assert (list(got["repos"]), got["wishes"]) == (["/a"], [wish])


def test_書く途中で落ちても前の中身が読め_どちらのファイルも所有者だけが読める(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, path = {**shape.initial(), "repos": {"/a": shape.new_entry()}}, tmp_path / plan_decisions.FILE
    old = os.umask(0)
    try:
        plan_decisions.save_decisions(tmp_path, state)
        before = path.read_bytes()
        state["repos"]["/a"][shape.NAMED] = [7]

        def die(*_args: Any) -> None:
            raise KeyboardInterrupt

        with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
            patch.setattr(os, "replace", die)
            plan_decisions.save_decisions(tmp_path, state)
    finally:
        os.umask(old)
    assert path.read_bytes() == before
    assert {p.name: oct(p.stat().st_mode & 0o777) for p in tmp_path.iterdir()} == {path.name: "0o600", f"{path.name}.tmp": "0o600"}
    assert plan_decisions.save_decisions(tmp_path, state) is None  # 書きかけが残っていても、次に書ける
    assert plan_decisions.read_kept(path)["repos"]["/a"][shape.NAMED] == [7]


def test_ファイルを書けなくても周は終わり_理由が_status_に出て_書けるようになると消える(
    queue: Path,
    repo: Path,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    (queue / f"{plan_decisions.FILE}.tmp").mkdir()  # 一時の名前へ書けない
    with capsys.disabled():
        assert plan.turn(queue, Fake([answer()], concurrency=0), [str(repo)])["cycle"] == 1
    got = run_supervisor(capsys, "--status")
    assert plan_decisions.FILE in got["metrics"][shape.DECISIONS_FAULT] and got["metrics"][shape.DECISIONS_FAULT] in got["summary"]
    (queue / f"{plan_decisions.FILE}.tmp").rmdir()
    with capsys.disabled():
        plan.turn(queue, Fake([answer()], concurrency=0, lines=1200))
    assert run_supervisor(capsys, "--status")["metrics"][shape.DECISIONS_FAULT] is None


def test_計画の項目はどれも_引き継ぐ_文だけ出す_読み直す_失ってよい_のどれか_1_つに分けてある() -> None:
    for keys, groups in (
        (shape.initial(), (STATE_CARRIED, STATE_TOLD, STATE_LOSABLE, STATE_READ_AGAIN)),
        (
            shape.new_entry(),
            ({*plan_decisions.CARRIED, "leaving"}, set(plan_decisions.TOLD_ONLY), ENTRY_READ_AGAIN, ENTRY_LOSABLE),
        ),
    ):
        sorted_keys = [key for group in groups for key in group]
        assert sorted(sorted_keys) == sorted(keys), "計画の項目を足したら、失うと困るかを決めて仕分ける（plan_decisions の冒頭）"


@pytest.mark.parametrize("breaks", [break_head, break_body, lambda q: (q / record.FILE).unlink()], ids=["先頭", "中身", "DB だけが無い"])
def test_計画の記録を失うと_rebuild_を打つまで何度打っても記録を作らず同じ文で止まる(
    queue: Path,
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    breaks: Any,
) -> None:
    with capsys.disabled():
        _planned(queue, repo, monkeypatch)
    breaks(queue)
    with capsys.disabled(), pytest.raises(durable_locks.RebuildNeeded) as stopped:
        plan.turn(queue, Fake([]), [str(repo)])  # 1 日 1 回の検査も通る
    told = {str(stopped.value)}
    for argv in ((), ("--status",), ("--wait",), ("--ask", "#1 を先に"), (), ("--export", str(repo / "out"))):
        got = run_supervisor(capsys, *argv)
        assert got["cause"]["kind"] == "store_broken"
        told.add(got["summary"])
        assert not (queue / record.FILE).exists()
    assert len(told) == 1
    [text] = told
    for part in (
        "リポジトリ 1 件、待たせている Issue 1 件、「まだ出さない」の回答 1 件、名指しした Issue 1 件",
        "に書いた",
        "失うもの: 並び順",
    ):
        assert part in text
    assert (
        "直前に送った要望と回答は、ファイルに入っていないことがある" in text
        and "もう一度送る" in text
        and "ndf supervisor --rebuild" in text
    )
    assert all(str(moved) in text for moved in (queue / "broken").glob("*.sqlite"))
    assert run_supervisor(capsys, "--stop")["status"] == "ok"  # 止めてから打てるよう、止める操作は通す


def test_rebuild_は_1_回で作り直せるようにし_退避したファイルを残して_引き継がなかった要望と回答の文を出す(
    queue: Path,
    repo: Path,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with capsys.disabled():
        path = _planned(queue, repo, monkeypatch)
    row, gone = json.loads(path.read_text())["repos"][str(repo)], str(tmp_path / "gone")
    asked = {**row, "answers": [{"issue": 8, "approved": False, "reason": "色を直す"}], "release_answer": "minor"}
    _again(path, repos={str(repo): asked, gone: row}, wishes=[{"kind": "request", "repo": str(repo), "text": "#9 を先に", "at": "t"}])
    break_head(queue)
    run_supervisor(capsys, "--status")
    [moved] = (queue / "broken").glob("*.sqlite")
    kept = moved.read_bytes()

    got = run_supervisor(capsys, "--rebuild")
    assert got["status"] == "ok" and run_supervisor(capsys, "--rebuild") == got  # もう一度打っても同じ
    assert moved.read_bytes() == kept and str(moved) in got["summary"] and not (queue / record.FILE).exists()
    assert got["metrics"]["rebuild"]["carried"] == {"repos": 1, "holds": 1, "release_stop": 1, "named": 1}
    assert got["metrics"]["rebuild"]["gone_repos"] == [gone] and gone in got["summary"]
    for text in ("#9 を先に", "#8 への回答: 却下（色を直す）", "minor を出す"):
        assert text in got["summary"]

    world = Fresh([answer()], concurrency=0)
    with capsys.disabled():
        state = plan.turn(queue, world, [str(repo)])
    entry = state["repos"][str(repo)]
    assert list(state["repos"]) == [str(repo)]  # ディレクトリの無いリポジトリは入れない
    assert (state["wishes"], entry["answers"], entry["release_answer"], entry["release_run"]) == ([], [], None, None)
    assert [c for c in world.calls if c[0] not in ("judge", "hold_states")] == []  # 起動も承認も版上げもしない
    assert (queue / record.FILE).exists() and not (queue / "rebuild.json").exists()
    assert run_supervisor(capsys, "--status")["status"] == "ok"


class Fresh(Fake):
    """作り直した後の外の口。途中だった Issue と、待つ相手の状態を返す。"""

    def unfinished(self, main: str, named: Any) -> tuple[list[int], list[int]]:
        return [], [n for n in named if n not in self.closed]

    def hold_states(self, main: str, refs: Any) -> dict[Any, Any]:
        self.calls.append(("hold_states", tuple(refs)))
        return {}


def test_作り直すと_人が決めたことが引き継がれ_AI_が流すと決めても_待たせた_Issue_と止めたバージョンは流れない(
    queue: Path,
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with capsys.disabled():
        _planned(queue, repo, monkeypatch)
    break_head(queue)
    run_supervisor(capsys, "--status")
    run_supervisor(capsys, "--rebuild")
    world = Fresh([answer(queue=[5, 6], release="patch")], concurrency=3)
    with capsys.disabled():
        entry = plan.turn(queue, world)["repos"][str(repo)]  # リポジトリを渡さなくても、一覧から回る
    assert [c for c in world.calls if c[0] in ("launch", "release")] == [("launch", 6), ("launch", 7)]
    assert ([h["issue"] for h in entry[shape.HOLDS]], entry[shape.RELEASE_STOP], entry[shape.NAMED]) == ([5], STOP, [7])


def test_rebuild_の後_最初の書き込みの前に落ちても_次に打つと引き継がれて始まる(
    queue: Path,
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with capsys.disabled():
        _planned(queue, repo, monkeypatch)
    break_head(queue)
    run_supervisor(capsys, "--status")
    run_supervisor(capsys, "--rebuild")
    with capsys.disabled():
        with monkeypatch.context() as patch, pytest.raises(ZeroDivisionError):
            patch.setattr(durable, "start", lambda *_args: 1 / 0)  # DB はできたが、計画はまだ書いていない
            plan.turn(queue, Fresh([]))
        record.stop_dbos()
        entry = plan.turn(queue, Fresh([answer()], concurrency=0))["repos"][str(repo)]
    assert [h["issue"] for h in entry[shape.HOLDS]] == [5]


def test_計画の記録を使うプロセスが動いていれば_rebuild_は何も変えずに断る(
    queue: Path,
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with capsys.disabled():
        _planned(queue, repo, monkeypatch)
    break_head(queue)
    run_supervisor(capsys, "--status")
    before = files_in(queue)
    with held_by_other(queue) as pid:
        got = run_supervisor(capsys, "--rebuild")
    assert got["cause"]["kind"] == "store_in_use" and str(pid) in got["summary"] and "tmux -L ndf-run-main-1 attach" in got["summary"]
    assert files_in(queue) == before
    other = {"pid": os.getppid(), "pid_start": None, "host": "other", "machine": f"{lock.machine()}-other", "attach": None}
    write_json(queue / runner.RUNNER, other)
    before = files_in(queue)
    got = run_supervisor(capsys, "--rebuild")
    assert got["cause"]["kind"] == "store_in_use" and "ndf supervisor（pid" in got["summary"]
    assert files_in(queue) == before


def test_壊れていなければ_rebuild_は作り直す必要が無いと出し_何も変えない(
    queue: Path,
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with capsys.disabled():
        _planned(queue, repo, monkeypatch)
    before = files_in(queue)
    got = run_supervisor(capsys, "--rebuild")
    assert "作り直す必要が無い" in got["summary"]
    assert {k: v for k, v in files_in(queue).items() if not k.endswith(("-shm", "-wal"))} == before


@pytest.mark.parametrize(
    "text", ["{", '{"at": "2027-01-02T00:00:00+00:00"}', '{"at": "2027-01-02T00:00:00+00:00", "repos": {"/a": {}}, "wishes": []}']
)
def test_人が決めたことのファイルを読めなければ_rebuild_は何も変えずに断り_除けて打つと引き継ぐもの無しで作り直せる(
    queue: Path,
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    text: str,
) -> None:
    with capsys.disabled():
        path = _planned(queue, repo, monkeypatch)
    break_head(queue)
    path.write_text(text, encoding="utf-8")
    assert str(path) in run_supervisor(capsys, "--status")["summary"]
    before = files_in(queue)
    got = run_supervisor(capsys, "--rebuild")
    assert got["status"] == "stopped" and str(path) in got["summary"] and "何も変えていない" in got["summary"]
    assert files_in(queue) == before
    path.rename(path.with_suffix(".old"))
    assert run_supervisor(capsys, "--rebuild")["metrics"]["rebuild"]["carried"]["repos"] == 0
    with capsys.disabled():
        entry = plan.turn(queue, Fresh([answer()], concurrency=0), [str(repo)])["repos"][str(repo)]
    assert entry[shape.HOLDS] == []


def test_PostgreSQL_の_URL_では_目印もファイルも作らない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(record, "database_url", lambda _folder: "postgresql://u@localhost/db")
    state = {**shape.initial(), "repos": {"/a": shape.new_entry()}}
    assert plan_decisions.save_decisions(tmp_path, state) is None
    with pytest.raises(ZeroDivisionError), plan_decisions.guard_plan(tmp_path):
        raise ZeroDivisionError
    plan_decisions.restore_plan(tmp_path, state)
    plan_decisions.finish_rebuild(tmp_path)
    assert list(tmp_path.iterdir()) == [] and state["repos"]["/a"] == shape.new_entry()
