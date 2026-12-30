"""LLM と外部 CLI の起動が重い起動のスロットを取り、返すこと（#3368 の 3368-2 の AD3+ の分）。"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

import pytest

from ndf import process_start, slot_pool
from ndf.adapters import launch_slot
from ndf.testing import slots
from ndf.testing import limits as test_limits

PLENTY_MIB = 10**9


@pytest.fixture
def pool(tmp_path, monkeypatch) -> Path:
    """スロットの保存先と、テスト 1 本分の容量の設定。待ちは短くする。"""
    monkeypatch.delenv(slots.HELD_ENV, raising=False)
    directory = tmp_path / "slots"
    monkeypatch.setenv(slots.SLOTS_DIR_ENV, str(directory))
    (tmp_path / ".ndf").mkdir()
    (tmp_path / ".ndf" / test_limits.RESOURCES_FILE).write_text(
        json.dumps({test_limits.SECTION: {"max_runs": 1, "memory_floor_mib": 1024}}), encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(launch_slot, "wait_policy", lambda: (0.3, 0.05))
    return directory


class FakeClock:
    """眠った分だけ進む偽の時計（実時間を経たせない）。`slept` に眠った秒を順に残す。"""

    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def fill(directory: Path) -> slot_pool.Taken:
    directory.mkdir(parents=True, exist_ok=True)
    taken = slot_pool.take(directory, PLENTY_MIB, test_limits.test_weight_mib(), {"pid": 0})
    assert taken is not None
    return taken


def test_holds_llm_cli_weight_and_gives_it_back(pool):
    with launch_slot.held("claude", read_memory=lambda: PLENTY_MIB):
        assert slot_pool.held_mib(pool) == slot_pool.weight_mib(launch_slot.KIND)
    assert slot_pool.held_mib(pool) == 0


def test_gives_back_on_error(pool):
    with pytest.raises(RuntimeError), launch_slot.held("codex", read_memory=lambda: PLENTY_MIB):
        raise RuntimeError("boom")
    assert slot_pool.held_mib(pool) == 0


def test_inside_a_held_slot_takes_nothing(pool, monkeypatch):
    taken = fill(pool)
    monkeypatch.setenv(slots.HELD_ENV, str(pool / "slot-0"))
    try:
        with launch_slot.held("claude", read_memory=lambda: 0):
            assert slot_pool.held_mib(pool) == test_limits.test_weight_mib()
    finally:
        taken.release()


def test_broken_slot_setting_stops(pool, tmp_path):
    (tmp_path / ".ndf" / test_limits.RESOURCES_FILE).write_text("{", encoding="utf-8")

    with pytest.raises(launch_slot.NoSlot, match="用意できない"), launch_slot.held("claude"):
        pytest.fail("設定が読めないのに起動した")


def test_test_slot_under_a_cli_counts_the_cli_weight_as_its_own(pool, tmp_path):
    lim = test_limits.load_limits(tmp_path)
    options = dict(kind="whole", limits=lim, directory=pool, poll=0.01, read_memory=lambda: PLENTY_MIB)
    with launch_slot.held("claude", read_memory=lambda: PLENTY_MIB) as slot_env:
        assert slot_pool.PARENT_ENV in slot_env
        with slots.gate("pytest .", tmp_path, options=slots.GateOptions(environ=slot_env, **options)) as held:
            assert held.index is not None


def test_a_test_outside_the_cli_waits_for_tests_but_not_for_running_clis(pool, tmp_path):
    # max_runs が 1 でも、検査の工程のテスト（CLI の外）は動いている CLI の分で待たず、ほかのテストだけを待つ（#6374）
    options = dict(kind="whole", limits=test_limits.Limits(1, 1, 0), directory=pool, poll=0.01, read_memory=lambda: PLENTY_MIB)
    with launch_slot.held("claude", read_memory=lambda: PLENTY_MIB) as slot_env:
        with slots.gate("pytest .", tmp_path, options=slots.GateOptions(environ={}, **options)) as held:
            assert held.index is not None
        with slots.gate("pytest .", tmp_path, options=slots.GateOptions(environ=slot_env, **options)):
            with pytest.raises(slots.Stopped), slots.gate("pytest .", tmp_path, options=slots.GateOptions(environ={}, **options)):
                pytest.fail("CLI の外のテストが、ほかのテストを待たずに取った")


def _held_by_a_test(pool, tmp_path):
    """テスト 1 本がスロットの容量のすべてを使う。"""
    options = dict(kind="whole", limits=test_limits.load_limits(tmp_path), directory=pool, read_memory=lambda: PLENTY_MIB)
    return slots.gate("pytest .", tmp_path, options=slots.GateOptions(environ={}, **options))


def test_issue_7737_an_ai_starts_while_a_test_holds_the_whole_capacity(pool, tmp_path):
    with _held_by_a_test(pool, tmp_path):
        with launch_slot.held("claude", read_memory=lambda: PLENTY_MIB, wait=0) as slot_env:
            assert slot_pool.PARENT_ENV in slot_env


def test_issue_7737_an_ai_still_waits_for_the_memory_floor(pool, tmp_path):
    floor = test_limits.load_limits(tmp_path).memory_floor_mib
    with _held_by_a_test(pool, tmp_path):
        with pytest.raises(launch_slot.NoSlot), launch_slot.held("claude", read_memory=lambda: floor - 1, wait=0):
            pytest.fail("使えるメモリが下限を割っているのに起動した")


def test_issue_7737_the_wait_is_readable_only_while_waiting(pool, tmp_path, monkeypatch):
    """待つ間だけ、待っているプロセスの待ち（理由・待ち始めた時刻・スロットを使っている実行）を読める。"""
    pid = os.getpid()
    process = (pid, process_start.recorded_start(pid))
    seen = []
    clock = FakeClock()
    monkeypatch.setattr(launch_slot, "time", clock)
    clock.sleep = lambda seconds: seen.append([launch_slot.launch_wait_of(*process), launch_slot.launch_wait_of(pid, "別のプロセス")])

    with _held_by_a_test(pool, tmp_path), launch_slot.held("claude", read_memory=lambda: PLENTY_MIB if seen else 0):
        assert launch_slot.launch_wait_of(*process) is None

    ((row, other),) = seen
    assert row["reason"] == launch_slot.MEMORY and datetime.fromisoformat(row["since"]).tzinfo is not None
    assert str(tmp_path) in row["holders"]
    assert other is None  # pid が同じでも開始時刻が違えば数えない


def test_gate_rechecks_the_cache_after_taking_the_slot(pool, monkeypatch):
    """スロットを待つ間にバックアップが拒否へ変われば、スロットを返して起動しない。"""
    answers = iter([None, "学習に使う設定へ変わった"])
    monkeypatch.setattr(launch_slot.training_cache, "refusal", lambda agent, env=None: next(answers))
    monkeypatch.setattr(launch_slot.machine, "available_mib", lambda: PLENTY_MIB)
    with pytest.raises(launch_slot.NotLaunched, match="学習に使う"), launch_slot.gate("codex"):
        pytest.fail("拒否へ変わった後に起動した")
    assert slot_pool.held_mib(pool) == 0


# ---------------------------------------------------------------- #4000 の決定 8: 待つ上限を呼び手が決める


def test_issue_4000_waits_the_configured_limit_without_a_limit(pool, monkeypatch):
    """#4000: 上限を省けば今までどおり設定の上限（`launch.wait.llm-cli`）まで、設定の間隔で待つ。"""
    taken = fill(pool)
    clock = FakeClock()
    monkeypatch.setattr(launch_slot, "time", clock)
    lim = test_limits.load_limits(Path.cwd())
    try:
        with pytest.raises(launch_slot.NoSlot, match="空かなかった"):
            launch_slot._wait_for("claude", pool, lim, lambda: PLENTY_MIB)
    finally:
        taken.release()

    assert clock.slept and set(clock.slept) == {0.05} and clock.now >= 0.3


def test_issue_4000_a_zero_limit_gives_up_without_sleeping(pool, monkeypatch):
    """#4000: 上限 0 なら 1 度だけ取りに行き、取れなければ眠らずに `NoSlot`。"""
    taken = fill(pool)
    clock = FakeClock()
    monkeypatch.setattr(launch_slot, "time", clock)
    lim = test_limits.load_limits(Path.cwd())
    try:
        with pytest.raises(launch_slot.NoSlot, match="空かなかった"):
            launch_slot._wait_for("claude", pool, lim, lambda: PLENTY_MIB, limit=0)
    finally:
        taken.release()

    assert clock.slept == []


def test_issue_4000_a_zero_limit_still_takes_a_free_slot(pool, monkeypatch):
    """#4000: 上限 0 でも空きがあればその場で取る。"""
    clock = FakeClock()
    monkeypatch.setattr(launch_slot, "time", clock)
    lim = test_limits.load_limits(Path.cwd())

    taken = launch_slot._wait_for("claude", pool, lim, lambda: PLENTY_MIB, limit=0)

    assert slot_pool.held_mib(pool) == slot_pool.weight_mib(launch_slot.KIND) and clock.slept == []
    taken.release()


def test_issue_4000_held_passes_the_wait_down(pool, monkeypatch):
    """#4000: `held` の `wait` が待つ上限として届く（空きが無ければ眠らずに `NoSlot`）。"""
    taken = fill(pool)
    clock = FakeClock()
    monkeypatch.setattr(launch_slot, "time", clock)
    try:
        with pytest.raises(launch_slot.NoSlot), launch_slot.held("claude", read_memory=lambda: PLENTY_MIB, wait=0):
            pytest.fail("空きが無いのにスロットを持った")
    finally:
        taken.release()

    assert clock.slept == []


def test_issue_4000_a_given_limit_bounds_the_pool_lock_and_the_sleep(pool, monkeypatch):
    """#4000: 呼び手が上限を決めたら、プールの排他を待つ秒と眠る秒も残りの秒に収める（上限 0 なら排他も待たない）。"""
    clock = FakeClock()
    monkeypatch.setattr(launch_slot, "time", clock)
    seen: list[float] = []

    def busy(directory, capacity, weight, owner, *, lock_seconds, **_):
        seen.append(lock_seconds)
        raise launch_slot.Timeout(str(directory))

    monkeypatch.setattr(launch_slot.slot_pool, "take", busy)
    lim = test_limits.load_limits(Path.cwd())

    with pytest.raises(launch_slot.NoSlot):
        launch_slot._wait_for("claude", pool, lim, lambda: PLENTY_MIB, limit=0)
    assert seen == [0.0] and clock.slept == []

    seen.clear()
    with pytest.raises(launch_slot.NoSlot):
        launch_slot._wait_for("claude", pool, lim, lambda: PLENTY_MIB, limit=0.12)
    assert seen[0] == pytest.approx(0.12) and all(s <= 0.12 for s in seen)
    assert clock.now == pytest.approx(0.12)


def test_issue_4000_gate_without_ensure_refuses_a_stale_record(pool, monkeypatch):
    """#4000: `ensure=False` なら記録が無いか期限切れでも確かめ直さず（`training.ensure` を呼ばず）に `NotLaunched`。"""
    from ndf.adapters import training

    monkeypatch.setattr(
        launch_slot.training_cache, "verdict", lambda agent, env=None: launch_slot.training_cache.Verdict("記録が無い", stale=True)
    )
    monkeypatch.setattr(training, "ensure", lambda agent, env=None: pytest.fail("確かめ直した"))
    with pytest.raises(launch_slot.NotLaunched, match="記録が無い"), launch_slot.gate("claude", ensure=False):
        pytest.fail("記録が無いのに起動した")
    assert slot_pool.held_mib(pool) == 0


# ---------------------------------------------------------------- 起動を断る判定（`_refuse_if_needed`）の振る舞いの固定


@pytest.fixture
def refusal_calls(monkeypatch):
    """`verdict`・`refusal`・`training.ensure` の呼び出しを残す偽物。返す値は `answers` のキーで差し替える。"""
    from ndf.adapters import training

    calls: list[tuple[str, str, object]] = []
    answers: dict[str, object] = {"verdict": launch_slot.training_cache.Verdict(None), "refusal": None, "ensure": None}

    def fake(name):
        def call(agent, env=None):
            calls.append((name, agent, env))
            return answers[name]

        return call

    monkeypatch.setattr(launch_slot.training_cache, "verdict", fake("verdict"))
    monkeypatch.setattr(launch_slot.training_cache, "refusal", fake("refusal"))
    monkeypatch.setattr(training, "ensure", fake("ensure"))
    return calls, answers


ENV = {"NDF_TEST_MARK": "1"}


def test_refuse_passes_a_fresh_record_after_reading_the_refusal(refusal_calls):
    """バックアップが新しければ `refusal` を読み、None なら断らない（確かめ直さない）。`env` はそのまま渡る。"""
    calls, _answers = refusal_calls

    assert launch_slot._refuse_if_needed("claude", ENV) is None
    assert calls == [("verdict", "claude", ENV), ("refusal", "claude", ENV)]


def test_refuse_raises_the_refusal_of_a_fresh_record(refusal_calls):
    """新しいバックアップが断れば、その理由の `NotLaunched`（種類は refused で `NoSlot` ではない）を送る。"""
    calls, answers = refusal_calls
    answers["refusal"] = "学習に使う設定"

    with pytest.raises(launch_slot.NotLaunched) as caught:
        launch_slot._refuse_if_needed("codex", None, ensure=False)
    assert not isinstance(caught.value, launch_slot.NoSlot)
    assert caught.value.kind == "refused" and caught.value.detail == "学習に使う設定"
    assert [name for name, _agent, _env in calls] == ["verdict", "refusal"]


def test_refuse_ignores_the_verdict_reason_of_a_fresh_record(refusal_calls):
    """新しいバックアップでは `verdict.why` を使わず、`refusal` の回答で決める。"""
    _calls, answers = refusal_calls
    answers["verdict"] = launch_slot.training_cache.Verdict("verdict の理由")

    assert launch_slot._refuse_if_needed("claude", None) is None


def test_refuse_ensures_a_stale_record_by_default(refusal_calls):
    """`ensure` を省けば、古いバックアップはその場で確かめ直し（`refusal` は読まない）、None なら断らない。"""
    calls, answers = refusal_calls
    answers["verdict"] = launch_slot.training_cache.Verdict("記録が無い", stale=True)

    assert launch_slot._refuse_if_needed("claude", ENV) is None
    assert calls == [("verdict", "claude", ENV), ("ensure", "claude", ENV)]


def test_refuse_raises_what_ensure_answers(refusal_calls):
    """確かめ直した回答が理由なら、`verdict.why` ではなくその理由で `NotLaunched` を送る。"""
    _calls, answers = refusal_calls
    answers["verdict"] = launch_slot.training_cache.Verdict("記録が無い", stale=True)
    answers["ensure"] = "確かめた結果は学習に使う"

    with pytest.raises(launch_slot.NotLaunched) as caught:
        launch_slot._refuse_if_needed("claude", None, ensure=True)
    assert caught.value.detail == "確かめた結果は学習に使う"


def test_refuse_without_ensure_uses_the_verdict_reason_only(refusal_calls):
    """`ensure=False` で古いバックアップなら `verdict.why` だけで決め、`refusal` も `ensure` も呼ばない。"""
    calls, answers = refusal_calls
    answers["verdict"] = launch_slot.training_cache.Verdict("期限切れ", stale=True)

    with pytest.raises(launch_slot.NotLaunched, match="期限切れ"):
        launch_slot._refuse_if_needed("claude", ENV, ensure=False)
    assert calls == [("verdict", "claude", ENV)]

    calls.clear()
    answers["verdict"] = launch_slot.training_cache.Verdict(None, stale=True)
    assert launch_slot._refuse_if_needed("claude", ENV, ensure=False) is None
    assert calls == [("verdict", "claude", ENV)]


def test_gate_checks_before_and_after_taking_the_slot(pool, refusal_calls, monkeypatch):
    """`gate` はスロットを取る前と後に 1 度ずつ判定し、`ensure` を両方へ渡す。"""
    calls, answers = refusal_calls
    answers["verdict"] = launch_slot.training_cache.Verdict(None, stale=True)
    monkeypatch.setattr(launch_slot.machine, "available_mib", lambda: PLENTY_MIB)

    with launch_slot.gate("claude", ensure=False):
        assert slot_pool.held_mib(pool) == slot_pool.weight_mib(launch_slot.KIND)
    assert [name for name, _agent, _env in calls] == ["verdict", "verdict"]
    assert slot_pool.held_mib(pool) == 0


# ---------------------------------------------------------------- `_wait_for` の上限の有無による排他の秒と眠る秒の固定


@pytest.fixture
def busy_pool(pool, monkeypatch):
    """取る判定の排他がいつも待ちきれない偽のプールと偽の時計。`seen` に排他を待つ秒を順に残す。"""
    clock = FakeClock()
    monkeypatch.setattr(launch_slot, "time", clock)
    seen: list[float] = []

    def busy(directory, capacity, weight, owner, *, lock_seconds, **_):
        seen.append(lock_seconds)
        raise launch_slot.Timeout(str(directory))

    monkeypatch.setattr(launch_slot.slot_pool, "take", busy)
    return pool, clock, seen, test_limits.load_limits(Path.cwd())


def test_wait_without_a_limit_keeps_the_full_pool_lock_and_poll(busy_pool):
    """上限を省けば、残りの秒にかかわらず排他は `launch.slot-lock`、眠る秒は間隔のまま（最後の周も削らない）。"""
    pool, clock, seen, lim = busy_pool

    with pytest.raises(launch_slot.NoSlot, match="空かなかった"):
        launch_slot._wait_for("claude", pool, lim, lambda: PLENTY_MIB)

    assert seen and set(seen) == {launch_slot.slot_pool.pool_lock_seconds()}
    assert len(seen) == len(clock.slept) + 1
    assert clock.slept == [0.05] * len(clock.slept)


def test_wait_without_a_limit_does_not_trim_the_last_sleep(pool, monkeypatch):
    """上限を省けば、間隔が残りの秒を越えても間隔どおり眠る（設定の上限 0.12・間隔 0.05 なら 0.05 を 3 回）。"""
    monkeypatch.setattr(launch_slot, "wait_policy", lambda: (0.12, 0.05))
    clock = FakeClock()
    monkeypatch.setattr(launch_slot, "time", clock)
    monkeypatch.setattr(launch_slot.slot_pool, "take", lambda *a, **k: None)
    lim = test_limits.load_limits(Path.cwd())

    with pytest.raises(launch_slot.NoSlot):
        launch_slot._wait_for("claude", pool, lim, lambda: PLENTY_MIB)

    assert clock.slept == pytest.approx([0.05, 0.05, 0.05])


def test_wait_with_a_limit_trims_the_last_sleep_to_what_is_left(pool, monkeypatch):
    """上限を決めれば、眠る秒は間隔と残りの秒の小さい方（上限 0.12・間隔 0.05 なら 0.05・0.05・0.02）。"""
    clock = FakeClock()
    monkeypatch.setattr(launch_slot, "time", clock)
    monkeypatch.setattr(launch_slot.slot_pool, "take", lambda *a, **k: None)
    lim = test_limits.load_limits(Path.cwd())

    with pytest.raises(launch_slot.NoSlot):
        launch_slot._wait_for("claude", pool, lim, lambda: PLENTY_MIB, limit=0.12)

    assert clock.slept == pytest.approx([0.05, 0.05, 0.02])
    assert clock.now == pytest.approx(0.12)


def test_wait_with_a_limit_shrinks_the_pool_lock_each_round(busy_pool):
    """上限を決めれば、排他を待つ秒は周ごとの残りの秒（上限 0.12 なら 0.12・0.07・0.02・0）。"""
    pool, clock, seen, lim = busy_pool

    with pytest.raises(launch_slot.NoSlot):
        launch_slot._wait_for("claude", pool, lim, lambda: PLENTY_MIB, limit=0.12)

    assert seen == pytest.approx([0.12, 0.07, 0.02, 0.0])
    assert clock.slept == pytest.approx([0.05, 0.05, 0.02])


def test_wait_with_a_large_limit_caps_the_pool_lock(busy_pool, monkeypatch):
    """上限が `launch.slot-lock` より長ければ、排他を待つ秒は `launch.slot-lock` で頭打ちになる。"""
    pool, _clock, seen, lim = busy_pool
    monkeypatch.setattr(launch_slot, "wait_policy", lambda: (0.3, 5.0))
    cap = launch_slot.slot_pool.pool_lock_seconds()

    with pytest.raises(launch_slot.NoSlot):
        launch_slot._wait_for("claude", pool, lim, lambda: PLENTY_MIB, limit=cap + 7.0)

    assert seen[0] == cap and all(s <= cap for s in seen)
    assert seen[-1] == pytest.approx(0.0)


def test_wait_skips_taking_while_memory_is_below_the_floor(pool, monkeypatch):
    """使えるメモリが下限を割る間はプールを取りに行かず、上限を決めていれば残りの秒に収めて眠る。"""
    clock = FakeClock()
    monkeypatch.setattr(launch_slot, "time", clock)
    monkeypatch.setattr(launch_slot.slot_pool, "take", lambda *a, **k: pytest.fail("メモリが足りないのに取りに行った"))
    lim = test_limits.load_limits(Path.cwd())

    with pytest.raises(launch_slot.NoSlot, match="使えるメモリ: 0 MiB"):
        launch_slot._wait_for("claude", pool, lim, lambda: 0, limit=0.07)

    assert clock.slept == pytest.approx([0.05, 0.02])


def test_wait_records_only_when_it_waited_at_least_one_poll(pool, monkeypatch):
    """取れたとき、間隔以上待っていれば `launch_slot` を記録し、すぐ取れたなら記録しない。"""
    clock = FakeClock()
    monkeypatch.setattr(launch_slot, "time", clock)
    records: list[dict] = []
    monkeypatch.setattr(launch_slot, "record", lambda event, **fields: records.append({"event": event, **fields}))
    answers = iter([None, None, "taken"])
    monkeypatch.setattr(launch_slot.slot_pool, "take", lambda *a, **k: next(answers))
    lim = test_limits.load_limits(Path.cwd())

    assert launch_slot._wait_for("claude", pool, lim, lambda: PLENTY_MIB, limit=1.0) == "taken"
    assert records == [{"event": "launch_slot", "agent": "claude", "waited_seconds": 0.1}]

    records.clear()
    monkeypatch.setattr(launch_slot.slot_pool, "take", lambda *a, **k: "now")
    assert launch_slot._wait_for("claude", pool, lim, lambda: PLENTY_MIB) == "now"
    assert records == []
