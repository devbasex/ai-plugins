"""工程の中の動きを記録へ映す（#6211）: 子の AI の会話の記録が伸びる・検査の出力か CPU 時間が進む・CI と merge queue の状態が変わる間は、工程が長くても
`ndf supervisor` が止まりとみなさず、ロックも切れない。何も変わらなければ `queue.stall` の秒の後に止まりになる。

時刻は偽の時計で進める（本物の時間を待たない）。`pulse.clock` が経過、`flow.now` が記録の時刻、`lock._utc_now` がロックの時刻。"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf import process_group
from ndf.adapters import claude, github
from ndf.adapters import git as git_adapter
from ndf.contracts import limits
from ndf.domains.queue import run_progress
from ndf.domains.relay import observe
from ndf.domains.run import ai, flow, keeping, lock, outside as outside_mod, prior, pulse, report, steps
from ndf.domains.run.outside import Answer, Outside
from ndf.testing import slots

from .conftest import git
from .test_run import Fake, _with_phase

T0 = datetime(2026, 12, 15, tzinfo=timezone.utc)
# 待つ口が状態を読み直す間隔（子の AI の待ちの `run.pulse` の interval・merge の工程の interval と同じ 30 秒）
TICK = 30


class Clock:
    """偽の時計。`elapsed` は T0 からの秒。"""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.elapsed = 0.0
        monkeypatch.setattr(pulse, "clock", lambda: self.elapsed)
        monkeypatch.setattr(flow, "now", lambda: self.at().isoformat(timespec="seconds"))
        monkeypatch.setattr(lock, "_utc_now", self.at)

    def at(self) -> datetime:
        return T0 + timedelta(seconds=self.elapsed)


class Watched(Fake):
    """build（`ask`）と merge の工程が `minutes` 分かかり、その間 `TICK` 秒ごとに待つ口が読んだ値を `pulse` へ渡す偽物。

    `moving` が真なら値が毎回変わり（子の AI が書き続ける・CI が進む）、偽なら同じ値のまま。`seen` は値を渡すたびの、
    `ndf supervisor` から見た止まりの理由（`run_progress.stalled_reason`）と経過の秒、`expires` はそのときのロックの期限。"""

    def __init__(self, main: Path, clock: Clock, minutes: int, moving: bool, slow: str) -> None:
        super().__init__(main)
        self.clock, self.minutes, self.moving, self.slow = clock, minutes, moving, slow
        self.seen: list[tuple[float, Optional[str]]] = []
        self.expires: list[tuple[datetime, datetime]] = []
        self.watch_lock = False

    def _pass(self, kind: str) -> None:
        self.slow = ""  # 長いのは最初の 1 回だけ
        for tick in range(self.minutes * 60 // TICK):
            self.clock.elapsed += TICK
            pulse.seen((kind, tick if self.moving else 0))
            row = report.progress_rows(self.main / ".ndf/run", [7])[0]
            assert row["result"] == flow.RUNNING
            self.seen.append((self.clock.elapsed, run_progress.stalled_reason(row, self.clock.at())))
            found = lock.read_locks(git_adapter.Git(self.main), "origin").get(7) if self.watch_lock else None
            if found is not None:
                self.expires.append((self.clock.at(), datetime.fromisoformat(found.expires)))

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        if self.slow == "build":
            self._pass("ai")
        return super().ask(prompt, worktree, step, env)

    def merge(self, pr: int, head: str, checks: object, seconds: float, interval: float, method: Optional[str] = None) -> None:
        if self.slow == "merge":
            self._pass("ci")
        super().merge(pr, head, checks, seconds, interval, method)


def _drive(repo: Path, outside: Fake, held: Optional[lock.Held] = None) -> dict[str, Any]:
    """初期開発のフェーズ（prototype のモード）で最後まで流す。"""
    _with_phase(repo, "initial")
    folder = repo / ".ndf/run"
    folder.mkdir(exist_ok=True)
    job = flow.Job.open(7, folder, repo, outside)
    job.held = held
    flow.run(job, steps.choose_mode, steps.ACTIONS)
    return job.data


@pytest.mark.parametrize("slow", ["build", "merge"])
def test_子の_AI_が書き続け_CI_が進む工程は_20_分を超えても止まりにならない(repo: Path, monkeypatch: pytest.MonkeyPatch, slow: str) -> None:
    outside = Watched(repo, Clock(monkeypatch), 70, True, slow)
    assert _drive(repo, outside)["status"] == "done"
    assert outside.seen[-1][0] > limits.seconds(run_progress.STALL)  # 工程は止まりの上限より長い
    assert [at for at, why in outside.seen if why is not None] == []


@pytest.mark.parametrize("slow", ["build", "merge"])
def test_子の_AI_も_CI_の状態も_20_分変わらなければ止まりとして扱う(repo: Path, monkeypatch: pytest.MonkeyPatch, slow: str) -> None:
    outside = Watched(repo, Clock(monkeypatch), 30, False, slow)
    _drive(repo, outside)
    stall = limits.seconds(run_progress.STALL)
    assert [why for at, why in outside.seen if at < stall] == [None] * len([at for at, _ in outside.seen if at < stall])
    late = [why for at, why in outside.seen if at > stall + TICK]
    assert late and all(why is not None and f"工程 {slow}" in why for why in late)


class Checked(Watched):
    """工程 check の最初の検査を、本物の `Outside.command` で `minutes` 分かかる偽の子として流す（`minutes` が None なら終わらない）。

    `TICK` 秒ごとに、`output` なら子の出力が、`cpu` なら子の CPU 時間が進む。`said` はその検査の結果、`stopped` は組を止めた回数。"""

    pid = 2**22 + 1  # 実在しないプロセスの番号

    def __init__(
        self, main: Path, monkeypatch: pytest.MonkeyPatch, minutes: Optional[int], output: bool = False, cpu: bool = False
    ) -> None:
        super().__init__(main, Clock(monkeypatch), 0, False, "check")
        self.ends = float("inf") if minutes is None else minutes * 60
        self.output, self.cpu, self.returncode = output, cpu, 0
        self.said: Optional[str] = None
        self.stopped = 0
        fake = SimpleNamespace(**{**vars(subprocess), "Popen": lambda *args, **kwargs: self})
        monkeypatch.setattr(outside_mod, "subprocess", fake)
        monkeypatch.setattr(process_group, "stop_group", lambda proc: setattr(self, "stopped", self.stopped + 1))
        monkeypatch.setattr(process_group, "tree_cpu_seconds", lambda pid: self.clock.elapsed if self.cpu else 1.0)

    def poll(self) -> Optional[int]:
        return None if self.clock.elapsed < self.ends else 0

    def communicate(self, timeout: float) -> tuple[str, None]:
        row = report.progress_rows(self.main / ".ndf/run", [7])[0]
        self.seen.append((self.clock.elapsed, run_progress.stalled_reason(row, self.clock.at())))
        self.clock.elapsed += timeout
        if self.clock.elapsed >= self.ends:
            return "", None
        raise subprocess.TimeoutExpired("検査", timeout, output=b"." * int(self.clock.elapsed) if self.output else None)

    def command(self, command: str, worktree: Path, seconds: float, env: Optional[dict] = None) -> Optional[str]:
        if self.slow == "check":
            self.slow, self.seconds = "", seconds
            self.said = Outside.command(self, command, worktree, seconds, env)
        return super().command(command, worktree, seconds, env)


@pytest.mark.parametrize("moves", ["output", "cpu"])
def test_検査の出力か_CPU_時間が進む間は_20_分を超えても止まりにならない(repo: Path, monkeypatch: pytest.MonkeyPatch, moves: str) -> None:
    outside = Checked(repo, monkeypatch, 40, **{moves: True})
    assert _drive(repo, outside)["status"] == "done"
    assert outside.said is None and outside.stopped == 0
    assert outside.seen[-1][0] > limits.seconds(run_progress.STALL)
    assert [at for at, why in outside.seen if why is not None] == []


def test_検査の出力も_CPU_時間も_20_分進まなければ止まりとして扱う(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outside = Checked(repo, monkeypatch, 40)
    _drive(repo, outside)
    stall = limits.seconds(run_progress.STALL)
    assert all(why is None for at, why in outside.seen if at < stall)
    late = [why for at, why in outside.seen if at > stall + TICK]
    assert late and all(why is not None and "工程 check" in why for why in late)


def test_CPU_を使い続けて終わらない検査は_検査の上限の秒で止まる(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outside = Checked(repo, monkeypatch, None, cpu=True)
    _drive(repo, outside)
    assert outside.said is not None and outside.stopped == 1
    assert outside.seen[-1][0] < outside.seconds <= outside.seen[-1][0] + TICK  # 上限の秒ちょうどで待つのをやめる


def test_テストのスロットを長く待った検査は_始めた時に動きとして映す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outside, moved = Checked(tmp_path, monkeypatch, 60), []
    monkeypatch.setattr(outside, "communicate", lambda timeout: ("", None))

    @contextmanager
    def waited(*args: Any) -> Iterator[slots.Held]:
        outside.clock.elapsed += 1500  # スロットを待った秒
        yield slots.Held()

    monkeypatch.setattr(slots, "gate", waited)
    with pulse.watch_step(lambda: moved.append(outside.clock.elapsed)):
        assert Outside.command(outside, "検査", tmp_path, 60) is None
    assert moved == [1500]


def test_ロックの期限が_30_分でも_60_分を超える工程の間は切れない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock(monkeypatch)
    g = git_adapter.Git(repo)
    taken = lock.take_lock(g, "origin", 7, "a", T0).lock
    assert taken is not None
    outside = Watched(repo, clock, 70, True, "build")
    outside.watch_lock = True
    data = _drive(repo, outside, lock.Held(g, "origin", taken))
    assert data["status"] == "done"
    assert outside.expires[-1][0] - T0 > timedelta(minutes=60)
    assert all(now < expires for now, expires in outside.expires)  # 工程の間ずっと期限の中


def _frozen_run(repo: Path, monkeypatch: pytest.MonkeyPatch, taken_over: bool) -> tuple[dict[str, Any], Fake, list[str]]:
    """工程 pr が `git push` を打つ直前に、ロックの期限を超えて凍って戻る実行を流す（コンテナの一時停止・PC のスリープ。#7019）。

    `taken_over` なら、凍っている間に別のマシン b がその clone からロックを取り直す。記録・偽物・打った `git push`（ロックの ref を除く）を返す。"""
    clock, taker = Clock(monkeypatch), None
    if taken_over:
        git(repo.parent, "clone", "-q", str(repo.parent / "origin.git"), str(repo.parent / "b"))
        taker = git_adapter.Git(repo.parent / "b")
    pushes: list[str] = []
    spawn = subprocess.run

    def watched(argv: Any, *args: Any, **kwargs: Any) -> Any:
        if list(argv[:2]) == ["git", "push"] and not any(lock.PREFIX in a for a in argv):
            pushes.append(" ".join(argv))
        return spawn(argv, *args, **kwargs)

    monkeypatch.setattr(git_adapter.subprocess, "run", watched)
    g = git_adapter.Git(repo)
    mine = lock.take_lock(g, "origin", 7, "a").lock
    assert mine is not None
    outside, push = Fake(repo), prior.push

    def frozen(job: flow.Job, tree: git_adapter.Git) -> bool:
        assert job.data["step"] == "pr"
        monkeypatch.setattr(prior, "push", push)  # 凍るのは 1 回だけ
        clock.elapsed += limits.seconds(lock.LIMIT) + 1
        if taker is not None:
            assert lock.take_lock(taker, "origin", 7, "b").lock is not None
        return push(job, tree)

    monkeypatch.setattr(prior, "push", frozen)
    return _drive(repo, outside, lock.Held(g, "origin", mine)), outside, pushes


def test_長く凍って戻った工程は_別のマシンが取り直していれば_push_せずに理由を残して止まる(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data, outside, pushes = _frozen_run(repo, monkeypatch, taken_over=True)
    assert data["status"] == "stopped" and "別のマシンが取り直した" in data["reason"]
    assert data["step"] == "pr" and "merge" not in outside.calls
    assert pushes == []
    assert lock.read_locks(git_adapter.Git(repo), "origin")[7].machine == "b"


def test_長く凍って戻った工程は_取り直されていなければ_ロックを延ばしてから_push_して進む(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    order: list[str] = []
    keep = lock.Held.keep

    def kept(self: lock.Held, *args: Any) -> bool:
        lapsed = self.lapsed()
        done = keep(self, *args)
        order.extend(["期限の後に延ばした"] if lapsed and not self.lapsed() else [])
        return done

    monkeypatch.setattr(lock.Held, "keep", kept)
    start = git_adapter._launch

    def launched(spawn: Any, args: list[str], *rest: Any, **options: Any) -> Any:
        done = start(spawn, args, *rest, **options)
        order.extend(["push"] if args[0] == "push" and not any(lock.PREFIX in a for a in args) else [])
        return done

    monkeypatch.setattr(git_adapter, "_launch", launched)
    data, _, pushes = _frozen_run(repo, monkeypatch, taken_over=False)
    assert data["status"] == "done" and pushes
    assert order[:2] == ["期限の後に延ばした", "push"]


def test_ロックを失った失敗を工程が受け流しても_後の書き込みと次の工程を進めない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock(monkeypatch)
    g = git_adapter.Git(repo)
    mine = lock.take_lock(g, "origin", 7, "a").lock
    assert mine is not None
    job = flow.Job(7, repo / ".ndf/run", repo, Fake(repo), {"step": "build"}, lock.Held(g, "origin", mine))
    keeping.recheck_lock(job)
    assert job.held is not None and job.held.lock == mine  # 期限の中では、保存先へ確かめに行かない
    clock.elapsed = limits.seconds(lock.LIMIT) + 1
    assert lock.take_lock(g, "origin", 7, "b").lock is not None
    for check in (keeping.recheck_lock, keeping.recheck_lock, keeping.keep_lock):
        with pytest.raises(flow.Failed, match="別のマシンが取り直した"):
            check(job)


def test_子の_AI_の会話の記録が伸びたら動きとして映し_秒の上限より短い間は書かない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock(monkeypatch)
    work, config = tmp_path / "work", tmp_path / "config"
    work.mkdir()
    moved: list[float] = []
    with pulse.watch_step(lambda: moved.append(clock.elapsed)):
        beat = ai._talk_beat({"CLAUDE_CONFIG_DIR": str(config)}, work)
        assert beat is not None
        talk = observe.transcripts_dir({"CLAUDE_CONFIG_DIR": str(config)}, work.resolve()) / "s.jsonl"
        talk.parent.mkdir(parents=True)
        beat.call()  # 比べる元
        for second in (10, 70, 80, 200):
            clock.elapsed = second
            with talk.open("a") as out:
                out.write("{}\n")
            beat.call()
        clock.elapsed = 400
        beat.call()  # 伸びていない
    assert limits.seconds(pulse.LIMIT) == 60
    assert moved == [70, 200]  # 10 秒と 80 秒の伸びは、前に映してから 60 秒経っていないので書かない（次の伸びでまとめて映す）
    assert ai._talk_beat({}, work) is None  # 工程の外（`ndf supervisor` の判断など）では読まない


def test_子の回答を待つ間は決まった秒ごとに打ち_期限を超えたら止める(monkeypatch: pytest.MonkeyPatch) -> None:
    beats: list[int] = []

    class Proc:
        def __init__(self, waits: int) -> None:
            self.waits, self.returncode, self.sent = waits, 0, []

        def communicate(self, sent: Optional[str] = None, timeout: float = 0) -> tuple[str, str]:
            self.sent.append(sent)
            if self.waits:
                self.waits -= 1
                raise subprocess.TimeoutExpired("claude", timeout)
            return '{"type": "result", "subtype": "success", "is_error": false, "result": "{}", "total_cost_usd": 0}', ""

    monkeypatch.setattr(claude, "_stop", lambda proc: None)
    proc = Proc(3)
    got = claude._read_answer(proc, "q", 600, claude.Beat(30, lambda: beats.append(1)))  # type: ignore[arg-type]
    assert got.ok and len(beats) == 3 and proc.sent == ["q", None, None, None]  # 質問は 1 回だけ送る
    late = claude._read_answer(Proc(1), "q", 600)  # type: ignore[arg-type]  # 打つ処理が無ければ、期限で止める
    assert late.failure is claude.Failure.TIMEOUT


def test_merge_queue_の位置か状態が変わると動きとして映す(monkeypatch: pytest.MonkeyPatch) -> None:
    from ndf.domains.run import outside as outside_mod

    clock = Clock(monkeypatch)
    places = iter([(3, "QUEUED"), (3, "QUEUED"), (2, "QUEUED"), (1, "AWAITING_CHECKS"), (1, "AWAITING_CHECKS")])
    reads = iter([False] * 6 + [True])
    hub = SimpleNamespace(
        pull=lambda pr: SimpleNamespace(number=pr, merged=next(reads), head_sha="h"),
        in_merge_queue=lambda pr: True,
        merge_queue_place=lambda pr: next(places, (1, "AWAITING_CHECKS")),
    )
    out = Outside(Path("."), "o/r", "Read")
    monkeypatch.setattr(out, "_hub", lambda: hub)
    monkeypatch.setattr(outside_mod.time, "sleep", lambda s: setattr(clock, "elapsed", clock.elapsed + 100))
    moved: list[float] = []
    with pulse.watch_step(lambda: moved.append(clock.elapsed)):
        out.merge(70, "h", [], 5400, 100, "merge")
    assert moved == [200, 300]  # 3 → 2 と 2 → 1 の変化。同じ位置と状態のままの読み直しは数えない


class QueuedHub(github.GitHub):
    """PR がキューに入ったままと応答する GitHub。PR の読み取りは `merged` の順に応答し、`sent` に送った照会を順に残す。"""

    def __init__(self, merged: list[bool]) -> None:
        super().__init__("o/r", github.client(auth="t"))
        self.merged = iter(merged)
        self.sent: list[str] = []

    def repository(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        self.sent.append("queue")
        entry = {"enqueuedAt": "t", "position": 1, "state": "QUEUED"}
        return {"pullRequest": {"id": "PR", "isInMergeQueue": True, "merged": False, "mergeQueueEntry": entry}}

    def pull(self, number: int, timeout: Optional[float] = None) -> Any:
        self.sent.append("pull")
        return SimpleNamespace(number=number, merged=next(self.merged))


def test_merge_queue_の待ちが続く_1_周の照会はキューと_PR_の_2_件(monkeypatch: pytest.MonkeyPatch) -> None:
    from ndf.domains.run import outside as outside_mod

    hub = QueuedHub([False, True])
    rounds: list[list[str]] = []
    # `time` の側を差し替えると、ほかのスレッドの sleep まで数える
    monkeypatch.setattr(outside_mod, "time", SimpleNamespace(monotonic=lambda: 0.0, sleep=lambda _s: rounds.append(list(hub.sent))))
    Outside(Path("."), "o/r", "Read")._await_queue(hub, 70, 5400, 30)
    assert rounds == [["queue", "pull"]]


def test_キューを読んだ直後にマージされても_外れたとせずに待ちを終える() -> None:
    hub = QueuedHub([True])
    Outside(Path("."), "o/r", "Read")._await_queue(hub, 70, 5400, 30)
    assert hub.sent == ["queue", "pull"]


class TalkingClaude:
    """会話の記録の扱いを本物の claude に合わせた偽物（#6262）。`--no-session-persistence` なら記録を書かず、`--session-id` なら
    設定のディレクトリの下のその会話の記録へ書く。`minutes` 分の間 `TICK` 秒ごとに、`moving` なら 1 歩ずつ書き、待つ側の処理
    （`beat`）を打つ。`seen` は打つたびの、`ndf supervisor` から見た止まりの理由と経過の秒。
    `no_talk` が真なら、設定のディレクトリの `projects` が壊れた子と同じく記録を書けず、作業場所のファイルを書く（#6383）。"""

    def __init__(self, clock: Clock, minutes: int, moving: bool, row: dict[str, Any], no_talk: bool = False) -> None:
        self.clock, self.minutes, self.moving, self.row, self.no_talk = clock, minutes, moving, row, no_talk
        self.seen: list[tuple[float, Optional[str]]] = []
        self.argv: list[str] = []
        self.talk: Optional[Path] = None

    def __call__(self, argv: Any, prompt: str, timeout: float, cwd: Path, options: claude.LaunchOptions) -> claude.ClaudeReply:
        self.argv = list(argv)
        env = {k: v for k, v in (options.env or {}).items() if v is not None}
        if "--session-id" in argv and "--no-session-persistence" not in argv and not self.no_talk:
            self.talk = observe.transcript_path(env, cwd.resolve(), argv[argv.index("--session-id") + 1])
            self.talk.parent.mkdir(parents=True, exist_ok=True)
        assert options.beat is not None
        options.beat.call()
        for _ in range(self.minutes * 60 // TICK):
            self.clock.elapsed += TICK
            written = self.talk if not self.no_talk else cwd / "made.py"
            if written is not None and self.moving:
                with written.open("a") as out:
                    out.write('{"type": "assistant"}\n')
            options.beat.call()
            self.seen.append((self.clock.elapsed, run_progress.stalled_reason(self.row, self.clock.at())))
        answer = {"summary": "s", "pr_title": "t", "blocked": None, "unmet": [], "unmet_code": False, "approval_material": None}
        return claude.ClaudeReply(True, answer, "{}", 0.0, launched=True)


def _call_watched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, minutes: int, moving: bool, no_talk: bool = False) -> TalkingClaude:
    """工程 build の見張りの中で、`ndf run` が子の AI を起動する口（`call_ai`）を通して偽の claude を `minutes` 分動かす。

    作業場所は git の worktree にする（`ndf run` の作業場所と同じ）。"""
    from ndf.domains.run import account
    from ndf.domains.run.outside import ANSWER_SCHEMA

    clock = Clock(monkeypatch)
    work, config = tmp_path / "work", tmp_path / "config"
    work.mkdir()
    subprocess.run(["git", "init", "-q", str(work)], check=True)
    row: dict[str, Any] = {"result": flow.RUNNING, "step": "build", "updated_at": clock.at().isoformat()}
    child = TalkingClaude(clock, minutes, moving, row, no_talk)
    monkeypatch.setattr(account, "pick_account", lambda *a, **k: None)
    monkeypatch.setattr(claude, "call_claude", child)
    with pulse.watch_step(lambda: row.update(updated_at=clock.at().isoformat())):
        ai.call_ai("q", work, 5400, ANSWER_SCHEMA, ai.Launch(None, "Read", env={"CLAUDE_CONFIG_DIR": str(config)}))
    return child


def test_会話を残さない起動の子も_書き続ける間は_20_分を超えても止まりにならず_終われば記録を消す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    child = _call_watched(tmp_path, monkeypatch, 70, True)
    assert "--no-session-persistence" not in child.argv and child.talk is not None  # 見張りの中では会話の記録を残させる
    assert child.seen[-1][0] > limits.seconds(run_progress.STALL)
    assert [at for at, why in child.seen if why is not None] == []
    assert not child.talk.exists()  # 子が終わったら消す


def test_会話の記録を残させた子が固まれば_queue_stall_の秒で止まりになる(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    child = _call_watched(tmp_path, monkeypatch, 30, False)
    stall = limits.seconds(run_progress.STALL)
    assert all(why is None for at, why in child.seen if at < stall)
    late = [why for at, why in child.seen if at >= stall]
    assert late and all(why is not None and "工程 build" in why for why in late)


def test_会話の記録を書けない子も_作業場所のファイルを書き続ける間は_20_分を超えても止まりにならない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    child = _call_watched(tmp_path, monkeypatch, 70, True, no_talk=True)
    assert child.talk is None  # 記録は一度も現れない（設定のディレクトリの projects が壊れた子。#6383）
    assert child.seen[-1][0] > limits.seconds(run_progress.STALL)
    assert [at for at, why in child.seen if why is not None] == []


def test_会話の記録を書けない子が作業場所も変えなければ_queue_stall_の秒で止まりになる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    child = _call_watched(tmp_path, monkeypatch, 30, False, no_talk=True)
    late = [why for at, why in child.seen if at >= limits.seconds(run_progress.STALL)]
    assert late and all(why is not None and "工程 build" in why for why in late)


def test_見張りの外の子は今までどおり会話を残さずに起動する(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from ndf.domains.run import account
    from ndf.domains.run.outside import ANSWER_SCHEMA

    argvs: list[list[str]] = []
    answer = {"summary": "s", "pr_title": "t", "blocked": None, "unmet": [], "unmet_code": False, "approval_material": None}
    monkeypatch.setattr(account, "pick_account", lambda *a, **k: None)
    monkeypatch.setattr(
        claude, "call_claude", lambda argv, *a, **k: argvs.append(list(argv)) or claude.ClaudeReply(True, answer, "{}", 0.0)
    )
    ai.call_ai("q", tmp_path, 60, ANSWER_SCHEMA, ai.Launch(None, "Read"))
    assert "--no-session-persistence" in argvs[0] and "--session-id" not in argvs[0]


def test_替え先で実行し直した子の会話の記録も_終われば消す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """#6474: 実行し直しは新しい会話の ID（`retry_session_id`）で記録を作る。見張りが終われば 1 回目と実行し直しの両方を消す。"""
    from ndf.domains.run import account
    from ndf.domains.run.outside import ANSWER_SCHEMA

    work, config = tmp_path / "work", tmp_path / "config"
    work.mkdir()
    talks: list[Path] = []

    def retried(argv: Any, prompt: str, timeout: float, cwd: Path, options: claude.LaunchOptions) -> claude.ClaudeReply:
        env = {k: v for k, v in (options.env or {}).items() if v is not None}
        first = argv[argv.index("--session-id") + 1]
        for sid in (first, claude.retry_session_id(first)):
            talks.append(observe.transcript_path(env, cwd.resolve(), sid))
            talks[-1].parent.mkdir(parents=True, exist_ok=True)
            talks[-1].write_text('{"type": "assistant"}\n')
        answer = {"summary": "s", "pr_title": "t", "blocked": None, "unmet": [], "unmet_code": False, "approval_material": None}
        return claude.ClaudeReply(True, answer, "{}", 0.0, launched=True)

    monkeypatch.setattr(account, "pick_account", lambda *a, **k: None)
    monkeypatch.setattr(claude, "call_claude", retried)
    with pulse.watch_step(lambda: None):
        ai.call_ai("q", work, 5400, ANSWER_SCHEMA, ai.Launch(None, "Read", env={"CLAUDE_CONFIG_DIR": str(config)}))
    assert len(talks) == 2 and not any(t.exists() for t in talks)
