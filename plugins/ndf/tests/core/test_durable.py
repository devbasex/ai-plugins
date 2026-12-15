"""DBOS の殻を通した耐久のワークフローと、キーの名前・アプリのバージョン
（docs/specifications/ndf-rebuild.md の決定 81・84）。
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager

import pytest

from ndf.core import durable
from ndf.core.durable_locks import StoreBusy, StoreStopped

performed: list[int] = []


class StoreUnreachable(StoreStopped):
    """つながらなかった例外の作り物。"""

    kind = "store_unreachable"


@durable.step
def perform(act: int) -> int:
    performed.append(act)
    return act * 10


@durable.workflow
def flow(start: list[int]) -> list[int]:
    assert durable.current_id() is not None
    return [*start, *(perform(act) for act in (1, 2, 3))]


@pytest.fixture
def launched(tmp_path):
    root = tmp_path / "state"
    performed.clear()
    with durable.session(root, "test-key"):
        yield root
    durable.release_store(root)


def test_run_name_is_a_valid_dbos_app_name_and_stable():
    name = durable.run_name("plan-7/run-1")
    assert name == durable.run_name("plan-7/run-1") != durable.run_name("plan-7/run-2")
    assert name.startswith(durable.RUN_PREFIX)
    assert 3 <= len(name) <= 256
    assert all(c.islower() or c.isdigit() or c in "-_" for c in name)


def test_run_url_points_at_the_key_file(tmp_path):
    assert durable.run_url(tmp_path, "k") == f"sqlite:///{tmp_path / 'dbos' / (durable.run_name('k') + '.sqlite')}"


def test_workflow_runs_loop_and_rerun_returns_recorded_result(launched):
    assert durable.current_id() is None
    assert durable.start(flow, "wf-1", []) == [10, 20, 30]
    assert performed == [1, 2, 3]
    assert durable.status("wf-1") == "SUCCESS"
    assert durable.status("wf-missing") is None

    # 同じ ID は流し直さず、記録した結果を返す
    assert durable.start(flow, "wf-1", []) == [10, 20, 30]
    assert durable.result("wf-1") == [10, 20, 30]
    assert performed == [1, 2, 3]


def test_launch_names_executor_and_application_after_the_key(tmp_path):
    root = tmp_path / "state"
    with durable.session(root, "named-key"):
        durable.start(flow, "wf-named", [])
    durable.release_store(root)

    name = durable.run_name("named-key")
    retired = root / "dbos" / "retired" / f"{name}.sqlite"
    records = durable.workflows(f"sqlite:///{retired}")
    assert [(r.run_name, r.workflow_id, r.status) for r in records] == [(name, "wf-named", "SUCCESS")]


def test_session_records_the_revision_in_the_app_version(tmp_path):
    root = tmp_path / "state"
    with durable.session(root, "revised-key", revision=2):
        durable.start(flow, "wf-revised", [])
    durable.release_store(root)

    retired = root / "dbos" / "retired" / f"{durable.run_name('revised-key')}.sqlite"
    (record,) = durable.workflows(f"sqlite:///{retired}")
    assert record.app_version == durable.app_version("revised-key", 2) != durable.app_version("revised-key")


@pytest.fixture
def ordered(monkeypatch):
    """`session` の中の段取り（ロック・片付け・DBOS の起動と終了・退避）を差し替え、呼ばれた順を記録する。"""
    order: list[str] = []

    @contextmanager
    def lock(_root, _key, _url=None, wait=True):
        order.append("lock")
        try:
            yield _root
        finally:
            order.append("unlock")

    monkeypatch.setattr(durable, "run_lock", lock)
    monkeypatch.setattr(durable, "sweep", lambda _root: order.append("sweep"))
    monkeypatch.setattr(durable, "launch", lambda _url, _key, _revision=0: order.append("launch"))
    monkeypatch.setattr(durable, "shutdown", lambda: order.append("shutdown"))
    monkeypatch.setattr(durable, "retire", lambda _root, _key: order.append("retire"))
    return order


def test_session_calls_before_after_the_lock_and_before_dbos_starts(tmp_path, ordered):
    # #4575 の決定 2: 直接打った `run` は、実行のキーのロックを取った後、DBOS を起動する前に指示を書く
    root = tmp_path / "state"
    with durable.session(root, "k", before=lambda: ordered.append("before")):
        ordered.append("body")
    durable.release_store(root)
    assert ordered == ["lock", "before", "sweep", "launch", "body", "shutdown", "retire", "unlock"]


def test_session_does_not_start_dbos_when_before_fails(tmp_path, ordered):
    root = tmp_path / "state"

    def fail() -> None:
        raise RuntimeError("書けない")

    with pytest.raises(RuntimeError, match="書けない"):
        with durable.session(root, "k", before=fail):
            ordered.append("body")
    durable.release_store(root)
    assert ordered == ["lock", "unlock"]


# --- 止まりの種類を指定したリトライ・失敗の読み・fork（#5550 の決定 3・4） ----------------------------------


def _busy(text: str = "書き込みが 30 秒を超えて待った") -> StoreBusy:
    return StoreBusy(text)


calls: dict[str, int] = {}
# 何回目まで失敗させるか（ステップの名前 → 回数）。テストごとに空から始める
fail_until: dict[str, int] = {}
# 投げる例外を作る関数（ステップの名前 → 関数）
raising: dict[str, Callable[[], BaseException]] = {}


# リトライするステップの中で見た、今の DBOS の span（OpenTelemetry）
spans: list[object] = []


def _count(name: str) -> None:
    calls[name] = calls.get(name, 0) + 1
    ctx = durable._dbos_runtime.get_local_dbos_context()
    spans.append(None if ctx is None else ctx.get_current_dbos_span())
    if calls[name] <= fail_until.get(name, 0):
        raise raising.get(name, _busy)()


@durable.step
def plain_before() -> str:
    _count("plain_before")
    return "before"


@durable.retrying_step("store_busy")
def busy_once() -> str:
    _count("busy_once")
    return "busy_once"


@durable.workflow
def busy_flow() -> list[str]:
    return [plain_before(), busy_once()]


@durable.workflow
def fails_after_steps() -> str:
    plain_before()
    raise ValueError("ステップの外の例外")


@durable.workflow
def fails_without_steps() -> str:
    raise ValueError("ステップの前の例外")


@pytest.fixture
def counted(launched):
    calls.clear()
    fail_until.clear()
    raising.clear()
    yield launched
    calls.clear()
    fail_until.clear()
    raising.clear()


@pytest.fixture
def fork_now(counted, monkeypatch):
    """`durable.fork` が DBOS の内部キューへ入れた実行を、このスレッドだけが取り出して流す。

    DBOS のキューの見回り（裏のスレッド）の取り出しは何も返さないようにし、見回りの間隔（既定 1 秒）も結果待ちのポーリングも
    待たない。記録の写しと流し直しは本物の DBOS と SQLite のまま。取り出した実行の結果を待ってから返すので、`fork` の
    結果待ちは 1 回目の読みで終わる。
    """
    import sys
    import threading
    import uuid

    # DBOS を読むのは殻だけなので、殻が読んだ DBOS のモジュールから引く
    execute_dequeued_workflow = sys.modules["dbos._core"].execute_dequeued_workflow
    params = durable._dbos_runtime.GlobalParams
    dbos = durable._dbos_runtime._get_dbos_instance()
    queue = dbos._registry.get_internal_queue()
    real_fork = durable.DBOS.fork_workflow
    real_claim = dbos._sys_db.start_queued_workflows
    here = threading.get_ident()

    def claim_only_here(*args, **kwargs):
        return real_claim(*args, **kwargs) if threading.get_ident() == here else ([], None)

    def fork_and_run(workflow_id, start_step, **kwargs):
        handle = real_fork(workflow_id, start_step, **kwargs)
        # キューの見回りと同じく、取り出しごとに owner_xid を作り、取り出しと実行に同じ値を渡す
        owner_xid = str(uuid.uuid4())
        claimed, _ = dbos._sys_db.start_queued_workflows(queue, params.executor_id, params.app_version, None, owner_xid=owner_xid)
        assert claimed == [handle.get_workflow_id()]
        execute_dequeued_workflow(dbos, dbos._sys_db.get_workflow_status(claimed[0]), owner_xid).get_result()
        return handle

    monkeypatch.setattr(dbos._sys_db, "start_queued_workflows", claim_only_here)
    monkeypatch.setattr(durable.DBOS, "fork_workflow", staticmethod(fork_and_run))
    return counted


def test_retrying_step_retries_its_kind_and_the_run_succeeds(counted):
    fail_until["busy_once"] = 1
    assert durable.start(busy_flow, "wf-busy-once") == ["before", "busy_once"]
    assert durable.status("wf-busy-once") == "SUCCESS"
    assert calls == {"plain_before": 1, "busy_once": 2}
    assert durable.failure("wf-busy-once") is None


@pytest.mark.parametrize(
    "make", [lambda: StoreUnreachable("つながらない"), lambda: ValueError("種類を持たない")], ids=["other-kind", "no-kind"]
)
def test_retrying_step_does_not_retry_other_exceptions(counted, make):
    fail_until["busy_once"] = 1
    raising["busy_once"] = make
    with pytest.raises(type(make())):
        durable.start(busy_flow, "wf-other")
    assert calls["busy_once"] == 1
    assert durable.status("wf-other") == "ERROR"
    found = durable.failure("wf-other")
    assert found is not None and found.retried is False and found.step == "busy_once"
    assert found.error_type == type(make()).__name__
    assert found.kind == getattr(make(), "kind", None)


def test_failure_reads_the_exceeded_step_and_fork_reruns_only_it(fork_now):
    attempts = int(durable._retry_values("store_busy")["attempts"])
    fail_until["busy_once"] = attempts
    with pytest.raises(Exception):
        durable.start(busy_flow, "wf-exceeded")
    assert calls == {"plain_before": 1, "busy_once": attempts}
    assert durable.status("wf-exceeded") == "ERROR"

    found = durable.failure("wf-exceeded")
    assert found == durable.Failure(
        workflow_id="wf-exceeded", function_id=found.function_id, step="busy_once", error_type="StoreBusy", kind="store_busy", retried=True
    )
    assert found.function_id is not None and found.function_id > 1

    # 混雑が解けた後、失敗したステップから流し直す。前のステップは流れず（I3）、元の記録は ERROR のまま（I1）
    assert durable.fork("wf-exceeded", found.function_id, "wf-exceeded-2") == ["before", "busy_once"]
    assert calls == {"plain_before": 1, "busy_once": attempts + 1}
    assert durable.status("wf-exceeded") == "ERROR"
    assert durable.status("wf-exceeded-2") == "SUCCESS"


def test_fork_from_the_first_step_reruns_everything(fork_now):
    fail_until["busy_once"] = 99
    with pytest.raises(Exception):
        durable.start(busy_flow, "wf-all")
    fail_until.clear()
    calls.clear()
    assert durable.fork("wf-all", 1, "wf-all-2") == ["before", "busy_once"]
    assert calls == {"plain_before": 1, "busy_once": 1}


def test_exceeded_retry_history_keeps_only_type_and_kind(counted):
    body = "利用者の回答の本文 user@example.com"
    attempts = int(durable._retry_values("store_busy")["attempts"])
    fail_until["busy_once"] = attempts
    raising["busy_once"] = lambda: _busy(f"書き込みが待った {calls['busy_once']} 回目 {body}")
    with pytest.raises(Exception):
        durable.start(busy_flow, "wf-history")

    steps = durable.DBOS.list_workflow_steps("wf-history", load_output=True)
    for recorded in (steps[-1]["error"], durable.DBOS.get_workflow_status("wf-history").error):
        assert type(recorded).__name__ == "DBOSMaxStepRetriesExceeded"
        assert [(type(e), e.type_name, e.kind) for e in recorded.errors] == [
            (durable.retry_parts.RetriedError, "StoreBusy", "store_busy")
        ] * attempts
        assert body not in repr(recorded.errors) and "回目" not in repr(recorded.errors)
    found = durable.failure("wf-history")
    assert found is not None and (found.error_type, found.kind, found.retried) == ("StoreBusy", "store_busy", True)


class Wrapped(Exception):
    """上限を超えた例外を属性に持って投げ直す例外。"""

    def __init__(self, inner: object) -> None:
        super().__init__("包んで投げ直した")
        self.inner = inner


@durable.workflow
def wraps_in_result() -> dict:
    try:
        busy_once()
    except Exception as exc:  # noqa: BLE001 上限を超えた例外を結果の辞書へ入れる
        return {"failed": [exc]}
    return {}


@durable.workflow
def wraps_in_key() -> dict:
    try:
        busy_once()
    except Exception as exc:  # noqa: BLE001 上限を超えた例外を結果の辞書のキーと集合の要素へ入れる
        return {exc: "キー", "set": {exc}}
    return {}


@durable.workflow
def wraps_in_exception() -> None:
    try:
        busy_once()
    except Exception as exc:  # noqa: BLE001 上限を超えた例外を別の例外の属性へ入れて投げ直す
        raise Wrapped(exc) from None


@pytest.mark.parametrize(
    ("flow", "nested"),
    [
        (wraps_in_result, lambda status: [status.output["failed"][0]]),
        (wraps_in_exception, lambda status: [status.error.inner]),
        # 1 回の実行の結果で、辞書のキーと集合の要素の両方を確かめる
        (wraps_in_key, lambda status: [next(k for k in status.output if k != "set"), next(iter(status.output["set"]))]),
    ],
    ids=["in-result", "in-exception", "in-dict-key-and-set"],
)
def test_nested_exceeded_retry_history_keeps_only_type_and_kind(counted, flow, nested):
    body = "利用者の回答の本文 user@example.com"
    attempts = int(durable._retry_values("store_busy")["attempts"])
    fail_until["busy_once"] = attempts
    raising["busy_once"] = lambda: _busy(f"書き込みが待った {body}")
    wid = f"wf-nested-{flow.__name__}"
    try:
        durable.start(flow, wid)
    except Wrapped:
        pass

    for recorded in nested(durable.DBOS.get_workflow_status(wid)):
        assert type(recorded).__name__ == "DBOSMaxStepRetriesExceeded"
        assert [(type(e), e.type_name, e.kind) for e in recorded.errors] == [
            (durable.retry_parts.RetriedError, "StoreBusy", "store_busy")
        ] * attempts
        assert body not in repr(recorded.errors)


class DBOSMaxStepRetriesExceeded(Exception):
    """DBOS が上限を超えたときに記録する例外と同じ名前と `errors` を持つ作り物（テストは DBOS を import しない）。"""

    def __init__(self, errors: list[Exception]) -> None:
        super().__init__("exceeded")
        self.errors = errors


def test_serializer_masks_the_kept_type_name_and_kind(monkeypatch):
    secret = "type-name-secret-0123"
    monkeypatch.setenv("NDF_TEST_DYNAMIC_TOKEN", secret)
    dynamic = type(f"Err_{secret}", (Exception,), {"kind": f"kind-{secret}"})
    serializer = durable._serializer()
    recorded = serializer.deserialize(serializer.serialize({"failed": DBOSMaxStepRetriesExceeded([dynamic("本文")])}))
    (kept,) = recorded["failed"].errors
    assert isinstance(kept, durable.retry_parts.RetriedError)
    assert secret not in kept.type_name and secret not in str(kept.kind)
    assert kept.type_name.startswith("Err_") and str(kept.kind).startswith("kind-")

    # 前の記録から読み直した、伏せ字を通っていない RetriedError を、辞書のキーと集合の要素に入れて書き直す
    old = DBOSMaxStepRetriesExceeded([durable.retry_parts.RetriedError(f"Err_{secret}", f"kind-{secret}")])
    again = serializer.deserialize(serializer.serialize({old: "キー", "set": {old}}))
    for exceeded in (next(k for k in again if k != "set"), next(iter(again["set"]))):
        (kept,) = exceeded.errors
        assert secret not in kept.type_name and secret not in str(kept.kind)


def test_error_summary_reads_the_kind_only_when_all_retried_errors_agree():
    mixed = DBOSMaxStepRetriesExceeded([_busy(), StoreUnreachable("x")])
    assert durable.retry_parts.error_summary(mixed) == ("StoreUnreachable", None, True)
    same = DBOSMaxStepRetriesExceeded([_busy(), _busy()])
    assert durable.retry_parts.error_summary(same) == ("StoreBusy", "store_busy", True)
    assert durable.retry_parts.error_summary(None) == ("unknown", None, False)


def test_failure_outside_a_step_points_after_the_last_step(counted):
    with pytest.raises(ValueError):
        durable.start(fails_after_steps, "wf-outside")
    found = durable.failure("wf-outside")
    assert found is not None
    assert (found.function_id, found.step, found.error_type, found.kind, found.retried) == (2, "", "ValueError", None, False)


def test_failure_without_steps_reads_once_and_has_no_start(counted, monkeypatch):
    with pytest.raises(ValueError):
        durable.start(fails_without_steps, "wf-nosteps")
    seen: list[dict] = []
    original = durable.DBOS.list_workflow_steps

    def counting(workflow_id, **kwargs):
        seen.append(kwargs)
        return original(workflow_id, **kwargs)

    monkeypatch.setattr(durable.DBOS, "list_workflow_steps", counting)
    found = durable.failure("wf-nosteps")
    assert found is not None and found.function_id is None and found.step == ""
    assert found.error_type == "ValueError"
    assert len(seen) == 1


def test_failure_is_none_for_runs_that_did_not_fail(counted):
    durable.start(busy_flow, "wf-ok")
    assert durable.failure("wf-ok") is None
    assert durable.failure("wf-missing") is None


@pytest.mark.parametrize("rows", [1, 2, 3, 4, 5, 7, 8, 9, 15, 16, 17, 100])
def test_last_offset_finds_the_last_row(rows):
    asked: list[int] = []

    def has(offset: int) -> bool:
        asked.append(offset)
        return offset < rows

    assert durable.retry_parts.last_offset(has) == rows - 1
    assert len(asked) <= 2 * rows.bit_length() + 2


def test_retrying_names_lists_only_retrying_steps():
    assert "busy_once" in durable.retrying_names("store_busy")
    assert "plain_before" not in durable.retrying_names("store_busy")
    assert {"busy_once", "plain_before"} <= durable.step_names()


def test_retry_values_come_from_the_store_busy_limits():
    real = durable._retry_values.__wrapped__  # conftest が間隔を 0 秒へ差し替えた元
    assert real("store_busy") == {"attempts": 3, "interval": 30, "factor": 2}
    assert durable._retry_values("store_busy") == {"attempts": 3, "interval": 0, "factor": 2}


def test_apply_passes_the_retry_values_to_dbos(monkeypatch):
    durable._load()
    seen: dict = {}

    def fake_step(**kwargs):
        seen.update(kwargs)
        return lambda fn: fn

    monkeypatch.setattr(durable.DBOS, "step", fake_step)
    monkeypatch.setattr(durable, "_retry_values", lambda kind: {"attempts": 5, "interval": 7, "factor": 3})

    def late() -> None: ...

    durable.retrying_step("store_busy")(late)
    assert {k: seen[k] for k in ("retries_allowed", "max_attempts", "interval_seconds", "backoff_rate")} == {
        "retries_allowed": True,
        "max_attempts": 5,
        "interval_seconds": 7,
        "backoff_rate": 3,
    }
    assert seen["should_retry"](_busy()) is True
    assert seen["should_retry"](StoreUnreachable("x")) is False
    assert seen["should_retry"](ValueError("x")) is False
    assert late.__qualname__ in durable.retrying_names("store_busy")


late_steps: list[Callable[[], str]] = []


@durable.workflow
def late_flow() -> str:
    return late_steps[0]()


def test_step_decorated_after_dbos_loaded_retries_the_same(counted):
    assert durable._loaded

    def late_busy() -> str:
        _count("late_busy")
        return "late"

    late_steps[:] = [durable.retrying_step("store_busy")(late_busy)]
    fail_until["late_busy"] = 1
    assert durable.start(late_flow, "wf-late") == "late"
    assert calls["late_busy"] == 2


def test_retry_warning_drops_the_exception_text_and_otlp_is_off(counted, monkeypatch):
    import io
    import logging
    import sqlite3

    secret = "password=hunter2-secret"
    bound = "INSERT INTO answers VALUES ('回答の本文')"

    def busy_with_cause() -> BaseException:
        try:
            raise sqlite3.OperationalError(f"database is locked [{bound}] {secret}")
        except sqlite3.OperationalError as cause:
            try:
                raise _busy(f"書き込みが待った {secret}") from cause
            except StoreBusy as exc:
                return exc

    out = io.StringIO()
    handlers = logging.getLogger("dbos").handlers
    assert handlers
    for handler in handlers:
        monkeypatch.setattr(handler, "stream", out, raising=False)

    spans.clear()
    fail_until["busy_once"] = 1
    raising["busy_once"] = busy_with_cause
    assert durable.start(busy_flow, "wf-quiet") == ["before", "busy_once"]

    text = out.getvalue()
    assert "Step being automatically retried" in text
    assert "StoreBusy" in text and "OperationalError" in text
    assert secret not in text and bound not in text and "Traceback" not in text

    assert durable._dbos_runtime.dbos_tracer.disable_otlp is True
    assert spans and all(span is None for span in spans)


def test_launch_disables_otlp(tmp_path, monkeypatch):
    seen: dict = {}

    class FakeDBOS:
        def __init__(self, config):
            seen.update(config)

        @staticmethod
        def launch():
            pass

    durable._load()
    monkeypatch.setattr(durable, "DBOS", FakeDBOS)
    monkeypatch.setattr(durable, "_quiet_dbos_log", lambda: None)
    durable.launch(durable.run_url(tmp_path, "otlp"), "otlp")
    assert seen["enable_otlp"] is False
