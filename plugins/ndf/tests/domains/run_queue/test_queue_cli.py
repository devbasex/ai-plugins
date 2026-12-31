"""`ndf supervisor` のコマンド: 状態を JSON で読み、要望を回っている計画へ届け、中断を求めると状態が中断済みになる（#5880）。"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psutil
import pytest
from ndf import identity, process_start
from ndf.core import places
from ndf.core.json_files import write_json
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import pause, plan, priority, status, wait
from ndf.domains.run import detach, halt, lock, record

from ._resting import resting
from .test_queue_plan import Fake, answer


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=main, check=True)
    monkeypatch.chdir(main)
    return main


def _last(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_要望は休んでいる計画へ届いて次の判断で反映され_中断を求めると状態が中断済みになる(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert queue_cli.main(["--status"]) == 0
    first = _last(capsys)
    assert (first["status"], first["metrics"]["state"], first["items"]) == ("ok", "running", [])
    folder = places.prepare("ndf-queue", repo)
    world = Fake([answer(queue=[1]), answer(queue=[3, 1])], concurrency=0)  # 流すスロットが無いので、要望が来るまで休む
    with capsys.disabled():  # DBOS のログの出力先が、テストの後に閉じる capsys のストリームを掴まない
        plan.turn(folder, world, [str(repo)])
    world.calls.clear()
    done: list[dict[str, Any]] = []
    resting = threading.Thread(target=lambda: done.append(plan.turn(folder, world)))
    resting.start()
    monkeypatch.setattr(queue_cli.record, "stop_dbos", lambda: None)  # 同じプロセスで回している計画の DB を閉じない
    assert queue_cli.main(["--ask", "#3 を先に"]) == 0
    assert _last(capsys)["status"] == "ok"
    resting.join(60)
    assert world.calls == [("judge", ("出来事: 人の要望: #3 を先に",))]
    assert done[0]["repos"][str(repo)]["queue"] == [3, 1]
    record.stop_dbos()
    assert queue_cli.main(["--pause", "--within", "60"]) == 0
    assert queue_cli.main(["--status"]) == 0
    state = _last(capsys)
    assert state["metrics"]["state"] == "paused"  # 流している ndf run が無いので、すぐに中断済み
    assert [(i["name"], i["result"]) for i in state["items"]] == [("#3", "queued"), ("#1", "queued")]
    assert state["metrics"]["judgments"][-1]["reasons"] == ["出来事: 人の要望: #3 を先に"]  # 判断と根拠が記録から読める


def test_minor_の版上げの質問が状態に出て_ask_で回答するとそのバージョン種別で版上げを起動する(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = places.prepare("ndf-queue", repo)
    answers = [answer(queue=[1, 2], release="minor"), answer(queue=[2], release="minor", release_answered=True), answer()]
    world = Fake(answers, concurrency=1)
    with capsys.disabled():
        plan.turn(folder, world, [str(repo)])
    record.stop_dbos()
    assert queue_cli.main(["--status"]) == 0
    state = _last(capsys)
    asking = [i for i in state["items"] if i["result"] == "asking"]
    assert [(i["kind"], i["name"], i["lines"], i["pulls"]) for i in asking] == [
        ("release", "minor", 1500, [{"number": 70, "title": "直した"}])
    ]
    assert [(i["name"], i["result"]) for i in state["items"] if i["kind"] == "issue"] == [("#1", "running"), ("#2", "queued")]
    done: list[dict[str, Any]] = []
    resting = threading.Thread(target=lambda: done.append(plan.turn(folder, world)))
    resting.start()  # 1 を流していて 2 を流すスロットが無いので、要望が来るまで休む
    monkeypatch.setattr(queue_cli.record, "stop_dbos", lambda: None)
    assert queue_cli.main(["--ask", "12.3.0 で出す"]) == 0
    resting.join(60)
    entry = done[0]["repos"][str(repo)]
    assert (entry["release"], entry["release_ask"]) == (None, None)  # 回答を受けて質問を外し、流している 1 を待たずに起動した
    assert [c for c in world.calls if c[0] in ("launch", "release")] == [("launch", 1), ("release", "minor")]


def test_状態に次のバージョンの見込みが出る(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = places.prepare("ndf-queue", repo)
    world = Fake([answer(queue=[1], release="minor", evidence="前のバージョンから 1500 行")], concurrency=1)
    with capsys.disabled():
        plan.turn(folder, world, [str(repo)])
    record.stop_dbos()
    assert queue_cli.main(["--status"]) == 0
    outlook = _last(capsys)["metrics"]["repos"][0]["next_release"]
    assert (outlook["state"], outlook["level"]) == ("asking", "minor")
    assert "minor でバージョン 12.3.0 を出すか" in outlook["reason"]


def test_承認待ちの_Issue_は状態の_asking_に承認の材料を添えて出る(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from .test_queue_plan import MATERIAL, WAITING

    folder = places.prepare("ndf-queue", repo)
    world = Fake([answer(queue=[1])], concurrency=1)
    with capsys.disabled():
        plan.turn(folder, world, [str(repo)])
        world.states[1] = WAITING
    monkeypatch.setattr(queue_cli.record, "stop_dbos", lambda: None)  # 同じプロセスで回している計画の DB を閉じない
    with resting(folder, world, str(repo)):
        _wait(lambda: (found := plan.last_cycle(folder)) and found.data and found.data["repos"][str(repo)]["approvals"])
        assert queue_cli.main(["--status"]) == 0
    asking = [i for i in _last(capsys)["items"] if i["result"] == "asking"]
    assert [(i["name"], {k: v for k, v in i["approval"].items() if k != "links"}) for i in asking] == [("#1", MATERIAL)]
    assert [link["url"] for link in asking[0]["approval"]["links"] if link["kind"] in ("pr", "issue")] == [
        MATERIAL["pulls"][0],
        MATERIAL["pulls"][0].replace("/pull/9", "/issues/1"),
    ]  # 承認の行は PR と Issue へのリンクを持つ（#6487）


def test_kill_9_で落ちた計画のプロセスの記録は_起動し直しを止めない(repo: Path) -> None:
    folder = places.prepare("ndf-queue", repo)
    dead = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    write_json(
        folder / queue_cli.runner.RUNNER,
        {"pid": dead.pid, "pid_start": process_start.recorded_start(dead.pid), "host": socket.gethostname()},
    )
    assert queue_cli.runner.live_runner(folder) is not None  # 動いている間は別のプロセスとして断る
    os.kill(dead.pid, signal.SIGKILL)
    dead.wait()
    assert queue_cli.runner.live_runner(folder) is None  # 落ちた後に残った記録では断らず、同じコマンドで DBOS の記録から続く


def _old_container_runner(folder: Path, monkeypatch: pytest.MonkeyPatch, machine: str) -> None:
    """作り直す前のコンテナ（ホスト名だけが違う）の `ndf supervisor` が、`runner.json` を消す前にコンテナごと終わった跡を残す。"""
    monkeypatch.setenv(lock.MACHINE_ENV, "machine-a")
    write_json(
        folder / queue_cli.runner.RUNNER,
        {"pid": os.getppid(), "pid_start": None, "host": f"{socket.gethostname()}-old", "machine": machine, "attach": None},
    )


def test_作り直す前のコンテナの記録が残っていても_ndf_queue_は計画を回し始める(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = places.prepare("ndf-queue", repo)
    _old_container_runner(folder, monkeypatch, "machine-a")
    _short_limit(monkeypatch)  # 前のコンテナへ足しに行く退行では、起動の待ちを短く切って落とす
    turned: list[int] = []
    # 中継の会話から始めても、計画が起動する子の環境に親の会話の記録の保存先と起動の ID を残さない（#7709）
    monkeypatch.setenv("NDF_RELAY_DIR", str(repo))
    monkeypatch.setenv("NDF_RELAY_LAUNCH", "a" * 32)

    def turn(_folder: Path, _world: object, _repos: object = None) -> dict[str, Any]:
        turned.append(json.loads((folder / queue_cli.runner.RUNNER).read_text())["pid"])
        assert not {"NDF_RELAY_DIR", "NDF_RELAY_LAUNCH"} & set(os.environ)
        return {queue_cli.NEWER_VERSION: {"from": "1", "to": "2", "entrypoint": "/nonexistent/ndf"}}  # 1 周で計画を終える

    monkeypatch.setattr(plan, "turn", turn)
    queue_cli.main([])
    assert turned == [os.getpid()]  # 前のコンテナの記録へ足しに行かず、このプロセスが回し手になって周を回した


def test_作り直す前のコンテナの記録だけが残っていれば_ndf_queue_wait_は待たずに戻る(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = places.prepare("ndf-queue", repo)
    _old_container_runner(folder, monkeypatch, "machine-a")
    monkeypatch.setattr(wait.limits, "seconds", lambda _name: 0.1)  # 待ち続ける退行では、上限で timeout として返って落ちる
    assert queue_cli.main(["--wait"]) == 0
    assert _last(capsys)["metrics"]["woke_by"] == "gone"


def test_別のマシンの計画の記録は_生死を確かめられないので回し手とみなす(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = places.prepare("ndf-queue", repo)
    _old_container_runner(folder, monkeypatch, "machine-b")
    assert queue_cli.runner.live_runner(folder) is not None


def test_detach_は_tmux_の中の繰り返しで_ndf_queue_を同じ引数で動かす(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """落ちた後の起動し直しは、ndf run と同じ繰り返し（test_run_detach.py）が確かめる。ここでは queue の引数が渡ることだけを見る。"""
    started: list[list[str]] = []

    class FakeTmux:
        def has(self, name: str) -> bool:
            return False

        def start(self, name: str, main: Path, command: list[str], env: object) -> Any:
            started.append(command)
            assert env == {"NDF_RELAY_SESSION": "s1", "KEEP": "1"}  # 中継の記録の保存先と起動の ID は渡さない（#7709）
            return SimpleNamespace(ok=True)

    monkeypatch.setattr(detach, "server", lambda environ, name: FakeTmux())
    monkeypatch.setattr(identity, "entrypoint", lambda _root: Path("/bin/ndf"))
    main, folder = tmp_path / "repo", tmp_path / "rec"
    main.mkdir()
    environ = {"NDF_RELAY_DIR": "/relay", "NDF_RELAY_LAUNCH": "a" * 32, "NDF_RELAY_SESSION": "s1", "KEEP": "1"}
    got = detach.start_detached(["--concurrency", "2"], [], main, folder, environ, sub="queue")
    assert got.session is not None
    mark = str(folder / detach.FOLDER / f"{got.session.name}.json")
    [command] = started
    assert command[3:] == [got.session.name, mark, "/bin/ndf", "", "queue", "--concurrency", "2", "--detached", mark]


def _empty_records(folder: Path) -> None:
    """起動中の記録の DB（ファイルはあるが表が無い）を作る。"""
    with closing(sqlite3.connect(folder / record.FILE)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")


def _short_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    real = queue_cli.limits.seconds
    monkeypatch.setattr(queue_cli.limits, "seconds", lambda name: 0.1 if name == queue_cli.runner.START_LIMIT else real(name))
    monkeypatch.setattr(plan.time, "sleep", lambda _s: None)


@pytest.mark.parametrize(("starting", "why"), [(True, "まだ起動中"), (False, "回っている計画が無い")])
@pytest.mark.parametrize("argv", [["--ask", "#3 を先に"], ["--leave"], ["--pause"]])
def test_表の無い記録の_DB_でも例外にならず_起動中かどうかの理由を返す(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], argv: list[str], starting: bool, why: str
) -> None:
    folder = places.prepare("ndf-queue", repo)
    _empty_records(folder)
    _short_limit(monkeypatch)
    monkeypatch.setattr(queue_cli.runner, "live_runner", lambda _folder: {"pid": 1, "host": "h"} if starting else None)
    queue_cli.main(argv)
    got = _last(capsys)
    assert got["status"] == ("ok" if argv == ["--pause"] else "stopped")  # 中断の求めはファイルに残って届く
    assert why in json.dumps(got, ensure_ascii=False)
    assert queue_cli.main(["--status"]) == 0


def test_起動中の計画へ別のリポジトリを足すと_最初の周ができるまで待って届く(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = places.prepare("ndf-queue", repo)
    _empty_records(folder)
    monkeypatch.setattr(queue_cli.runner, "live_runner", lambda _folder: {"pid": 1, "host": "h"})
    found = iter([None, None, "queue-cycle-1"])  # send_message の待ちを 2 回使い切った後に周ができる
    monkeypatch.setattr(plan, "send_message", lambda _folder, _message: next(found))
    assert queue_cli.main([]) == 0
    assert _last(capsys)["metrics"]["sent_to"] == "queue-cycle-1"


def _wait(check: Any) -> None:
    end = time.monotonic() + 30
    while not check():
        assert time.monotonic() < end, "待ちの上限を超えた"
        time.sleep(0.1)


# 偽の外の口で `ndf supervisor` を動かす、tmux の中の ndf。最初の判断で 1・2 を流し、中断の求めが来たら 1 は中断で止まる
_PAUSED_NDF = """#!{python}
import sys
from pathlib import Path
sys.path[:0] = {path!r}
from ndf.domains.queue import cli, world
from ndf.domains.run import halt
from tests.domains.run_queue.test_queue_plan import Fake, answer
log = Path({log!r})
class Logged(Fake):
    def launch(self, main, number):
        with log.open("a") as out:
            print(number, file=out)
    def judge(self, *args):
        with log.open("a") as out:
            print("judge", file=out)
        return super().judge(*args)
    def hold(self, main, numbers, overdue):
        log.with_name("held").touch()
    def run_states(self, main, numbers):
        stopped = log.with_name("stopped").exists()
        return {{n: ("stopped_by_user", "run", halt.PAUSE_REASON) if stopped else ("running", None, None) for n in numbers}}
world.World = lambda *_args: Logged([answer(queue=[1, 2, 3])], concurrency=int(sys.argv[sys.argv.index("--concurrency") + 1]))
sys.exit(cli.main(sys.argv[2:]))
"""


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux が無い")
def test_中断してコンテナを作り直した後の_resume_detach_で_休みの間隔を待たずに続きと空いたスロットの_Issue_を流す(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sockets = tempfile.mkdtemp(prefix="ndfq", dir="/tmp")  # `TMPDIR` が長くても、tmux のソケットのパスの長さの上限に収める
    monkeypatch.setenv("TMUX_TMPDIR", sockets)
    monkeypatch.delenv("TMUX", raising=False)
    exe, log = tmp_path / "paused-ndf", tmp_path / "log"
    exe.write_text(_PAUSED_NDF.format(python=sys.executable, path=[str(Path(__file__).parents[3]), *sys.path], log=str(log)))
    exe.chmod(0o755)
    monkeypatch.setattr(identity, "entrypoint", lambda _root: exe)
    folder = places.prepare("ndf-queue", repo)
    names: list[str] = []

    def start(*argv: str) -> None:
        assert queue_cli.main([*argv, "--detach"]) == 0
        names.append(_last(capsys)["items"][0]["name"])

    def resting(cycle: str) -> bool:
        """`cycle` の休み（`queue.rest` の間隔は本物の値）に入ったか。"""
        found = plan.last_cycle(folder)
        return found is not None and found.workflow_id == cycle and found.status in plan.durable.WAITING and bool(found.data)

    try:
        start("--concurrency", "2")
        _wait(lambda: resting(f"{plan.PREFIX}2"))
        assert queue_cli.main(["--pause"]) == 0
        capsys.readouterr()
        _wait((tmp_path / "held").exists)  # 中断のメッセージを読み終えて、もう一度休みに入る
        time.sleep(1)
        detach.server(os.environ, names[0]).kill(names[0])
        _wait(lambda: queue_cli.runner.live_runner(folder) is None)
        _old_container_runner(folder, monkeypatch, "machine-a")  # ホスト名が変わり、マシンの名前と記録の DB は残る（#6140）
        (tmp_path / "stopped").touch()  # 計画が読まないうちに、中断で 1・2 が止まった
        start("--resume", "--concurrency", "3")
        _wait(lambda: len(log.read_text().split()) >= 6)
        assert log.read_text().split()[:6] == ["judge", "1", "2", "1", "2", "3"]  # 判断（人への質問）を挟まずに流す
    finally:
        for name in names:
            detach.server(os.environ, name).kill(name)
        shutil.rmtree(sockets, ignore_errors=True)


def _db_holders(db: Path) -> list[int]:
    """記録の DB（WAL を含む）を開いている、このテストのほかのプロセスの番号。"""
    names = {str(db), f"{db}-wal", f"{db}-shm"}
    found = []
    for proc in psutil.process_iter(["pid"]):
        try:
            if proc.pid != os.getpid() and any(f.path in names for f in proc.open_files()):
                found.append(proc.pid)
        except psutil.Error:  # 読めない・終わったプロセスは数えない
            continue
    return found


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux が無い")
def test_stop_は_detach_の計画のプロセスと繰り返しを残さず_記録の_DB_を開くプロセスも無く_次の_detach_で続きから回る(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sockets = tempfile.mkdtemp(prefix="ndfq", dir="/tmp")  # `TMPDIR` が長くても、tmux のソケットのパスの長さの上限に収める
    monkeypatch.setenv("TMUX_TMPDIR", sockets)
    monkeypatch.delenv("TMUX", raising=False)
    exe, log = tmp_path / "paused-ndf", tmp_path / "log"
    exe.write_text(_PAUSED_NDF.format(python=sys.executable, path=[str(Path(__file__).parents[3]), *sys.path], log=str(log)))
    exe.chmod(0o755)
    monkeypatch.setattr(identity, "entrypoint", lambda _root: exe)
    folder = places.prepare("ndf-queue", repo)
    names: list[str] = []

    def start() -> None:
        assert queue_cli.main(["--concurrency", "2", "--detach"]) == 0
        names.append(_last(capsys)["items"][0]["name"])

    def resting(cycle: str) -> bool:
        found = plan.last_cycle(folder)
        return found is not None and found.workflow_id == cycle and found.status in plan.durable.WAITING and bool(found.data)

    try:
        start()
        _wait(lambda: resting(f"{plan.PREFIX}2"))
        row = queue_cli.runner.live_runner(folder)
        assert _db_holders(folder / record.FILE) == [row["pid"]]  # 回している間はスーパーバイザーが DB を開いている
        assert queue_cli.main(["--stop", "--within", "30"]) == 0
        got = _last(capsys)
        assert (got["status"], got["metrics"]["runner"], got["metrics"]["loops"]) == ("ok", None, [])
        assert process_start.still_running(row["pid"], row["pid_start"]) is False  # 終わった（回収前の終わったプロセスを含む）
        assert not detach.server(os.environ, names[0]).has(names[0])  # 繰り返しも残らない
        assert _db_holders(folder / record.FILE) == []
        assert not (folder / queue_cli.runner.RUNNER).exists() and not (folder / queue_cli.pause.PAUSE).exists()
        (tmp_path / "stopped").touch()  # 中断で 1・2 が止まった
        start()  # --resume 無しで続きから回る
        _wait(lambda: len(log.read_text().split()) >= 5)
        assert log.read_text().split()[:5] == ["judge", "1", "2", "1", "2"]  # 判断し直さずに、止めた 1・2 の続きを流す
    finally:
        for name in names:
            detach.server(os.environ, name).kill(name)
        shutil.rmtree(sockets, ignore_errors=True)


def test_stop_は_within_の秒を過ぎると_止まっていない_ndf_run_を工程の境目を待たずに緊急停止する(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    places.prepare("ndf-queue", repo)
    ended = plan.Cycle("queue-cycle-1", "SUCCESS", 1, {"repos": {str(repo): {"running": [7]}}})
    monkeypatch.setattr(plan, "last_cycle", lambda _folder: ended)
    stopped: list[tuple[list[int], str]] = []
    monkeypatch.setattr(pause.run_stop, "stop_now", lambda _folder, numbers, _env, reason: (stopped.append((numbers, reason)), ([], []))[1])
    monkeypatch.setattr(status, "stopping_runs", lambda _main, entry: 0 if stopped else len(entry["running"]))
    assert queue_cli.main(["--stop", "--within", "0"]) == 0
    got = _last(capsys)
    assert (got["status"], got["metrics"]["forced"], stopped) == ("ok", True, [([7], halt.PAUSE_NOW_REASON)])
    assert halt.read(places.resolve("ndf-run", repo), 7)["reason"] == halt.PAUSE_REASON  # 再開で続きを起動する止まりとして残る


def test_状態に確かめ待ちの_Issue_と残りの条件が出る(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder = places.prepare("ndf-queue", repo)
    world = Fake([answer(queue=[1]), answer(close=[{"issue": 1, "why": "done", "evidence": "実装がある"}])], concurrency=1)
    with capsys.disabled():
        plan.turn(folder, world, [str(repo)])
        world.states[1] = ("partial", "merge", "実機で確かめる")
        plan.turn(folder, world)
    record.stop_dbos()
    assert queue_cli.main(["--status"]) == 0
    items = _last(capsys)["items"]
    assert [(i["name"], i["result"], i["reason"]) for i in items] == [("#1", "verifying", "実機で確かめる")]


def test_gh_の認証が切れると新しい_ndf_run_を始めず_状態に理由と_attach_のコマンドが出る(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = places.prepare("ndf-queue", repo)
    world = Fake([answer(queue=[1, 2])], concurrency=1)
    with capsys.disabled():
        plan.turn(folder, world, [str(repo)])
    world.calls.clear()
    world.expired = {"gh": "GitHub の認証が切れている。gh auth login する"}
    world.states[1] = ("done", None, None)  # スロットが空いても 2 は流さない
    resting = threading.Thread(target=lambda: plan.turn(folder, world))
    resting.start()
    end = time.monotonic() + 30
    while (got := plan.last_cycle(folder)) is None or not got.data or not got.data["repos"][str(repo)]["auth"]:
        assert time.monotonic() < end, "待ちの上限を超えた"
        time.sleep(0.05)
    marker = folder / detach.FOLDER / "ndf-run-main-1.json"  # `ndf supervisor --detach` が中で打つ `--detached` のマーカー
    monkeypatch.setattr(queue_cli.record, "stop_dbos", lambda: None)
    alive = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        runner = {"pid": alive.pid, "pid_start": process_start.recorded_start(alive.pid), "host": socket.gethostname()}
        write_json(folder / queue_cli.runner.RUNNER, {**runner, "attach": queue_cli._attach_command(queue_cli._parser().parse_args(
            ["--detached", str(marker)]
        ))})  # fmt: skip
        assert queue_cli.main(["--status"]) == 0
    finally:
        alive.kill()
        world.expired = {}  # 認証を直すと、次の読み直し（ここでは再開のメッセージで早める）で 2 を流す
        plan.send_message(folder, {"kind": "resume"})
        resting.join(60)
    auth = [i for i in _last(capsys)["items"] if i["kind"] == "auth"]
    assert [(i["name"], i["result"], i["reason"], i["attach"]) for i in auth] == [
        ("gh", "auth_stopped", "GitHub の認証が切れている。gh auth login する", "tmux -L ndf-run-main-1 attach -t =ndf-run-main-1")
    ]
    assert world.calls == [("launch", 2)]


def test_別のリポジトリで打つと回っている計画へ足し_状態にリポジトリごとの優先とキューが出る(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = places.prepare("ndf-queue", repo)
    world = Fake([answer(queue=[1]), answer(queue=[11, 12])], concurrency=1)
    with capsys.disabled():
        plan.turn(folder, world, [str(repo)])
    done: list[dict[str, Any]] = []
    resting = threading.Thread(target=lambda: done.append(plan.turn(folder, world)))
    resting.start()  # 1 を流していてスロットが無いので休む
    other = tmp_path / "other"
    other.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=other, check=True)
    monkeypatch.chdir(other)
    monkeypatch.setattr(queue_cli.record, "stop_dbos", lambda: None)
    monkeypatch.setattr(queue_cli.runner, "live_runner", lambda _folder: {"pid": 1, "host": "h"})  # 別のプロセスが回している
    real_prepare = places.prepare  # 状態の保存先はマシンに 1 つ（ほかの保存先は打った所のリポジトリのもの）
    monkeypatch.setattr(places, "prepare", lambda name, cwd, env=None: folder if name == "ndf-queue" else real_prepare(name, cwd, env))
    assert queue_cli.main(["--priority", "1"]) == 0
    assert _last(capsys)["status"] == "ok"
    resting.join(60)
    assert done[0]["repos"][str(other)]["priority"] == 1  # 回っている計画が読み直して使う
    record.stop_dbos()
    assert queue_cli.main(["--status"]) == 0
    repos = {r["repo"]: (r["priority"], r["queue"], r["running"]) for r in _last(capsys)["metrics"]["repos"]}
    assert repos == {str(repo): (None, [], [1]), str(other): (1, [11, 12], [])}


def test_優先は別の値を渡すと変わり_tmux_の中の起動し直しでは戻らない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = places.prepare("ndf-queue", repo)
    monkeypatch.setattr(queue_cli, "_serve", lambda *_args: 0)
    for argv in (["--priority", "2"], ["--priority", "1"], ["--priority", "2", "--detached", "m.json"], []):
        assert queue_cli.main(argv) == 0
    assert priority.rank_of(str(repo), os.environ) == 1
    assert not (folder / priority.OLD_FILE).exists()


@pytest.mark.parametrize(
    "argv",
    [
        ["--priority", "0"],
        ["--priority", "1", "--status"],
        ["--priority", "1", "--leave"],
        ["--concurrency", "0"],
        ["--concurrency", "2", "--status"],
    ],
)
def test_優先と上限は_1_以上で_計画へ加えるときだけ受け取る(repo: Path, argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        queue_cli.main(argv)


@pytest.mark.parametrize(
    ("argv", "why"),
    [
        (["--within", "60"], "--within は --pause か --stop と一緒に渡す"),
        (["--after", "3"], "--after は --wait と一緒に渡す"),
        (["--days", "3"], "--days は --report と一緒に渡す"),
        (["--skip", "3"], "--skip は --take-ready と一緒に渡す"),
        (["--all-assignees"], "--all-assignees は --pulls か --settle-pulls と一緒に渡す"),
        (["--repo", "owner/name"], "--repo は --export と一緒に渡す"),
        (["--report", "--days", "0"], "--days は 1 以上の整数を渡す"),
        # 2 つ以上当たれば、先に確かめる方の理由だけを出す
        (["--after", "3", "--priority", "0"], "--after は --wait と一緒に渡す"),
        (["--priority", "0", "--status"], "--priority は 1 以上の整数を渡す"),
        (["--priority", "0"], "--priority は 1 以上の整数を渡す"),
        (["--concurrency", "0"], "--concurrency は 1 以上の整数を渡す"),
        *(
            (["--priority", "1", *one], "--concurrency・--priority・--scope はリポジトリを計画へ加えるとき")
            for one in (["--status"], ["--wait"], ["--ask", "x"], ["--pause"], ["--stop"], ["--leave"])
        ),
        *(
            (["--scope", "all", *one], "--concurrency・--priority・--scope はリポジトリを計画へ加えるとき")
            for one in (["--report"], ["--take-ready"], ["--pulls"], ["--settle-pulls", "x.json"], ["--order", "3"], ["--later", "3"])
        ),
        (["--concurrency", "2", "--status"], "--concurrency・--priority・--scope はリポジトリを計画へ加えるとき"),
        (["--scope", "all", "--status"], "--concurrency・--priority・--scope はリポジトリを計画へ加えるとき"),
    ],
)
def test_一緒に渡せない引数と範囲の外の値は_理由を出して断る(
    argv: list[str], why: str, repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as caught:
        queue_cli.main(argv)
    assert caught.value.code == 2 and why in capsys.readouterr().err
