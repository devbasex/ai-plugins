"""#7359: `ndf verify` の確かめの中から別のセッションで起動したプロセスを、確かめが終わった後に残さない。"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from ndf.core import places
from ndf.core.json_files import write_json
from ndf.domains.queue import verify_run, verify_steps
from ndf.domains.queue import world as world_mod
from ndf.domains.run import children, scratch, strays
from ndf.domains.run import start_conditions as sc
from ndf.domains.run.ai import Failed, TimedOut
from ndf.domains.run.spend import Spend

from .test_queue_verify import ENVIRONMENTS, RESTART, STATUS
from .test_queue_verify_cycle import _dbos_closed, _verify_issues  # noqa: F401 fixture も持ち込む

pytestmark = pytest.mark.usefixtures("_dbos_closed")
Sleep = Callable[[dict[str, str]], subprocess.Popen]
ONE = [{"kind": "ai", "do": "見る", "rows": [RESTART, STATUS]}]


@pytest.fixture
def sleep() -> Iterator[Sleep]:
    """渡した環境変数を重ねて、別のセッションの sleep（AI が裏に起動したサーバーの代わり）を起動する口。"""
    procs: list[subprocess.Popen] = []

    def start(env: dict[str, str]) -> subprocess.Popen:
        kept = {k: v for k, v in os.environ.items() if k not in scratch.NAMES}
        procs.append(subprocess.Popen(["sleep", "60"], env={**kept, **env}, start_new_session=True))
        return procs[-1]

    yield start
    for proc in procs:
        proc.kill()
        proc.wait()


@pytest.fixture(autouse=True)
def _main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`tmp_path` をメインディレクトリにする。"""
    monkeypatch.setattr(places, "main_dir", lambda _cwd: tmp_path)


@pytest.fixture
def left() -> list[subprocess.Popen]:
    """AI が裏に起動したプロセス。"""
    return []


@pytest.fixture
def verify(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sleep: Sleep, left: list[subprocess.Popen]) -> Callable[..., Any]:
    """確かめの Issue 201 を手順 `steps` で 1 回流す。AI は呼ばれるたびに裏のプロセスを 1 つ残し、`answer` の結果を返すか上げる。"""
    issues = _verify_issues()

    def run(answer: Any = "passed", steps: list[dict[str, Any]] = ONE) -> Any:
        outside = object.__new__(verify_run.RealOutside)
        outside.main, outside.issues, outside.version, outside.spent = tmp_path, issues, "12.0.0", Spend()
        outside._environments = ENVIRONMENTS
        monkeypatch.setattr(outside, "plan", lambda *_args: steps)

        def call_ai(*_args: Any) -> Any:
            left.append(sleep(children.scratch_env()))
            if answer == "stopped":  # シグナルか Ctrl+C を受けて、AI が止められた
                outside.end()
                raise Failed("止めた")
            if isinstance(answer, BaseException):
                raise answer
            more = {"evidence": "見た", "shots": [], "reason": "起きたこと", "watch": [], "watch_failed": []}
            return {"rows": [{"row": t, "result": answer, **more} for t in (RESTART, STATUS)]}, Spend(), None

        monkeypatch.setattr(verify_run, "call_ai", call_ai)
        return verify_run.run_owned(tmp_path, 201, outside)["metrics"]["verify"]

    run.issues = issues  # type: ignore[attr-defined]
    return run


def _folder(main: Path) -> Path:
    return places.resolve("ndf-run", main)


def _notes(main: Path) -> list[tuple[int, int]]:
    """記録の、Issue の番号と止めた数。"""
    path = _folder(main) / strays.RECORD
    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return [(row["issue"], row["stopped"]) for row in rows]


def _records(main: Path) -> list[Path]:
    return list((_folder(main) / scratch.FOLDER).glob("*.json"))


def _owner_ended(main: Path, **changed: Any) -> None:
    """確かめの一時領域のオーナーを、終わったプロセスにする（このテストのプロセスは動いているため）。"""
    ended = subprocess.Popen(["true"])
    ended.wait()
    for record in _records(main):
        write_json(record, {**json.loads(record.read_text()), "pid": ended.pid, **changed})


def _supervise(main: Path) -> None:
    """`ndf supervisor` の周の片付け。"""
    world_mod.World(1).sweep_scratch(str(main))


@pytest.mark.parametrize("answer", ["passed", "failed", TimedOut("期限を超えた"), RuntimeError("落ちた"), KeyboardInterrupt()], ids=repr)
def test_確かめがどう終わっても_中から起動した別のセッションのプロセスは止まり_ほかの実行と人のプロセスは残る(
    tmp_path: Path, verify: Callable[..., Any], sleep: Sleep, left: list[subprocess.Popen], answer: Any
) -> None:
    by_hand = sleep({})
    with children.owned_by_issue(_folder(tmp_path), 8):
        other = sleep(children.scratch_env())
        try:
            verify(answer)
        except (RuntimeError, KeyboardInterrupt):
            assert isinstance(answer, BaseException)
        assert left and all(proc.poll() is not None for proc in left)
        assert other.poll() is None and by_hand.poll() is None
        assert _notes(tmp_path) == [(201, len(left))] and len(_records(tmp_path)) == 1  # 残るのは流れているほかの実行の分だけ


def test_止められた確かめは結果を書かずに終わり_続きの回が起動したプロセスも止まる(
    verify: Callable[..., Any], left: list[subprocess.Popen]
) -> None:
    with pytest.raises(KeyboardInterrupt):
        verify("stopped")
    body = verify.issues.bodies[101]  # type: ignore[attr-defined]
    assert not sc.read_conditions(body)[0]["checked"] and "## 確かめの結果" not in body
    assert verify()["state"] == verify_steps.FINISHED
    assert len(left) == 2 and all(proc.poll() is not None for proc in left)


@pytest.fixture
def waiting(tmp_path: Path, verify: Callable[..., Any]) -> Callable[[], Any]:
    """準備のプロセスを残して待つステップで終えた回。続きを流す口を返す。"""
    steps = [
        {"kind": "ai", "do": "準備する", "rows": [RESTART]},
        {"kind": "wait", "until": f"test -e {tmp_path / 'ready'}", "cap": 600},
        {"kind": "ai", "do": "見る", "rows": [STATUS]},
    ]
    assert verify(steps=steps)["state"] == verify_steps.WAITING
    return lambda: verify(steps=steps)


def test_待つステップの間は準備のプロセスを残し_最後のステップの後に止める(
    tmp_path: Path, waiting: Callable[[], Any], left: list[subprocess.Popen]
) -> None:
    _owner_ended(tmp_path)
    _supervise(tmp_path)
    assert left[0].poll() is None and _notes(tmp_path) == []
    (tmp_path / "ready").touch()
    assert waiting()["state"] == verify_steps.FINISHED
    assert len(left) == 2 and all(proc.poll() is not None for proc in left)
    assert _notes(tmp_path) == [(201, 2)] and _records(tmp_path) == []


@pytest.mark.usefixtures("waiting")
def test_supervisor_は続きが始まらなかった確かめのプロセスを止めて数を残す(tmp_path: Path, left: list[subprocess.Popen]) -> None:
    _owner_ended(tmp_path, until=0)
    _supervise(tmp_path)
    assert left[0].poll() is not None and _notes(tmp_path) == [(201, 1)] and _records(tmp_path) == []


def test_supervisor_は落ちた確かめが残したプロセスを止めて数を残す(tmp_path: Path, sleep: Sleep) -> None:
    made = scratch.create_scratch(_folder(tmp_path), 201)
    proc = sleep(made.env())
    _supervise(tmp_path)
    assert proc.poll() is None  # オーナーの `ndf verify` が動いている間は止めない
    _owner_ended(tmp_path)
    _supervise(tmp_path)
    assert proc.poll() is not None and _notes(tmp_path) == [(201, 1)]
