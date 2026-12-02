"""`ndf route lint` の本体: 設定の静的解析の suite（`kind: lint`）を push の前に手元で打ち、合否を結果 JSON にする（#5007）。

    ndf route lint --result <結果 JSON のファイル> --log-dir <回のディレクトリの保存先> --causes-log <同じ原因の記録>

- 打つ順は 3 つ: 止める suite を設定の順に 1 回ずつ → 上限を超えた止める suite だけを 1 回打ち直す → 止めない suite
  （`test.lint_advisory_suites`）を 1 回ずつ。終了コード 127 の suite は飛ばし（判定は CI に任せる）、止めない suite の落ちは `ok`。
- suite 1 本の上限は `test.lint_suite_seconds`（無ければ `route.lint`）。ステップ全体の上限（`supervise.run-step`）から
  取り置きを引いた期限までの残りに合わせて縮める。
- 打つたびに `--log-dir` の下の番号つきのディレクトリへ suite ごとの出力と結果の写し（`lint.json`）を残す。落ちている間は
  新しいものから `keep_runs()` 個、`ok` の回にはその回のほかを消す。
- `ok` の回は合格の記録（`passed.json`: 木の id・上限・suite の並びと回のディレクトリ）を残す。作業場所に未コミットの変更が無く、
  キーが同じなら、suite を打たずに合格の回の結果を使う（決定 8）。
- SIGTERM を受けたら、動いている suite のプロセスの組へ猶予なしで SIGKILL を送ってから終わる。残った組は次の回の最初に止める。

結果 JSON を標準出力へ 1 行で出す。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Optional

from ndf import cli, process_group
from ndf.adapters.git import Git, GitError
from ndf.contracts import limits, result
from ndf.contracts.exit_codes import OK
from ndf.core.plan import steps
from ndf.core.route import local_tests
from ndf.testing import declared, means, scoped, slots

TOOL = cli.tool_of(__package__)
# 打ち切った suite の組を止める猶予の上限の設定の名前
STOP_POLICY = slots.STOP_TEST
# コマンドが見つからない終了コード（シェル）
NOT_FOUND_EXIT = 127
STAMP_FILE = "passed.json"
RUNNING_FILE = "running.json"
RESULT_COPY = "lint.json"

Runner = Callable[..., subprocess.CompletedProcess[str]]
Probe = Callable[[Path], Optional[str]]


@dataclass(frozen=True)
class Ran:
    """suite 1 本の結果。`exit_code` は上限を超えたときと飛ばしたときは None。"""

    suite: str
    command: str
    exit_code: Optional[int] = None
    passed: bool = False
    timed_out: bool = False
    skipped: bool = False
    skipped_by: Optional[str] = None
    advisory: bool = False
    reason: str = ""
    log: Optional[str] = None
    seconds: float = 0.0
    limit: Optional[float] = None
    capped: bool = False
    retried: bool = False
    first_seconds: float = 0.0


@dataclass(frozen=True)
class Session:
    """suite を打つ場所と道具: 作業場所・回のディレクトリ・設定の suite の記述（重さの判定に渡す）・起動と時計の関数。"""

    cwd: Path
    run_dir: Path
    declared: Sequence[Mapping[str, object]]
    runner: Runner
    clock: Callable[[], float] = time.monotonic


@dataclass(frozen=True)
class Key:
    """記録と比べるキー: 木の id・上限の秒・suite の名前とコマンドの並び。"""

    tree: str
    timeout: float
    suites: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Reused:
    """使える合格: 合格の回のディレクトリと、その回で落ちたか上限を超えた止めない suite の名前。"""

    run_dir: Path
    advisory_failed: tuple[str, ...]


def step_budget() -> float:
    """suite を打ってよい期限までの秒: ステップ全体の上限から取り置きを引く。0 より小さければ 0。

    取り置きは、打ち切った suite の回収の猶予（`procs.stop-test`）と、起動と結果の書き出しの分（`route.lint` の `margin`）の和。
    """
    spare = limits.seconds(STOP_POLICY) + limits.value(means.LINT_POLICY, "margin")
    return max(0.0, limits.seconds(steps.RUN_STEP_LIMIT) - spare)


def keep_runs() -> int:
    """落ちている間に残す回のディレクトリの数（同じ原因の上限で止まるまでに同じ原因で落ちる回の数。`route.lint` の `count`）。"""
    return int(limits.value(means.LINT_POLICY, "count"))


def log_path(run_dir: Path, index: int, name: str) -> Path:
    """出力のファイルのパス（`<番号 2 桁>-<名前>.log`）。名前の `/`・`\\`・NUL と先頭の `.` は `_` にする。番号で名前の衝突を避ける。"""
    safe = name.replace("/", "_").replace("\\", "_").replace("\0", "_")
    if safe.startswith("."):
        safe = "_" + safe[1:]
    return run_dir / f"{index:02d}-{safe}.log"


def _run_dirs(log_dir: Path) -> list[tuple[int, Path]]:
    """`log_dir` の下の番号つきのディレクトリ（番号の小さい順）。"""
    if not log_dir.is_dir():
        return []
    return sorted((int(p.name), p) for p in log_dir.iterdir() if p.is_dir() and p.name.isdigit())


def next_run_dir(log_dir: Path) -> Path:
    """既にある番号の最大に 1 を足した 3 桁の番号のディレクトリを作って返す。"""
    found = _run_dirs(log_dir)
    run_dir = log_dir / f"{(found[-1][0] if found else 0) + 1:03d}"
    run_dir.mkdir(parents=True)
    return run_dir


def prune_runs(log_dir: Path, keep: Sequence[Path], *, limit: Optional[int]) -> None:
    """回のディレクトリを消す。`limit` が None なら `keep` 以外すべて、数なら新しい順にその数と `keep` を残す。消せなければ残す。"""
    found = _run_dirs(log_dir)
    kept = {p.resolve() for p in keep}
    if limit is not None:
        kept |= {p.resolve() for _, p in found[max(0, len(found) - limit) :]}
    for _, path in found:
        if path.resolve() not in kept:
            shutil.rmtree(path, ignore_errors=True)


def clear_causes(path: Path) -> None:
    """同じ原因の記録を消す。無ければ何もしない。"""
    path.unlink(missing_ok=True)


def tree_state(cwd: Path, *, git_of: Callable[[Path], Git] = Git) -> Optional[str]:
    """未コミットの変更が無ければ HEAD の木の id。変更があるか git を打てなければ None。

    `Git.rev_parse` は参照の後ろに `^{commit}` を足すので木に使えない（`HEAD^{tree}^{commit}` は失敗する）。
    """
    try:
        git = git_of(cwd)
        if git.status_paths():
            return None
        return git.run("rev-parse", "HEAD^{tree}").strip()
    except (GitError, OSError):  # noqa: NDF401 外部コマンド: git を打てなければ同じ内容の合格を調べず、suite を打つ
        return None


def stamp_of(tree: Optional[str], suites: Sequence[scoped.LintSuite], timeout: float) -> Optional[Key]:
    """記録と比べるキー。`tree` が None なら None。"""
    if tree is None:
        return None
    return Key(tree, float(timeout), tuple((s.name, s.command) for s in suites))


def _load_mapping(path: Path) -> Optional[Mapping[str, Any]]:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 読めない記録は無いものとして suite を打つ
        return None
    return found if isinstance(found, Mapping) else None


def _stamp_key(stamp: Mapping[str, Any]) -> Optional[Key]:
    tree, timeout, suites = stamp.get("tree"), stamp.get("timeout"), stamp.get("suites")
    if not isinstance(tree, str) or isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not isinstance(suites, list):
        return None
    pairs = [tuple(s) for s in suites if isinstance(s, list) and len(s) == 2 and all(isinstance(x, str) for x in s)]
    return Key(tree, float(timeout), tuple(pairs)) if len(pairs) == len(suites) else None  # type: ignore[arg-type]


def _stamped_dir(log_dir: Path) -> list[Path]:
    """記録が指す回のディレクトリ（無ければ空）。"""
    stamp = _load_mapping(log_dir / STAMP_FILE)
    run_dir = stamp.get("run_dir") if stamp is not None else None
    return [Path(run_dir)] if isinstance(run_dir, str) and run_dir else []


def _failed_in(item: Mapping[str, Any]) -> bool:
    """`lint.json` の `items` の 1 件が、落ちたか上限を超えたか。飛ばした件は含まない。"""
    return item.get("timed_out") is True or (item.get("skipped") is not True and item.get("passed") is not True)


def passed_before(log_dir: Path, key: Key, advisory: frozenset[str]) -> Optional[Reused]:
    """記録が同じキーを持ち、今の設定で止める suite が合格の回ですべて通ったか `not_found` で飛ばされていれば `Reused`。使えなければ None。"""
    stamp = _load_mapping(log_dir / STAMP_FILE)
    if stamp is None or _stamp_key(stamp) != key or not isinstance(stamp.get("run_dir"), str):
        return None
    run_dir = Path(stamp["run_dir"])
    saved = _load_mapping(run_dir / RESULT_COPY)
    items = saved.get("items") if saved is not None else None
    if not isinstance(items, list):
        return None
    by_name = {i.get("suite"): i for i in items if isinstance(i, Mapping)}
    for name, _ in key.suites:
        item = by_name.get(name)
        if name in advisory:
            continue
        if item is None or not (item.get("passed") is True or item.get("skipped_by") == "not_found"):
            return None
    failed = tuple(str(i["suite"]) for i in by_name.values() if i.get("suite") in dict(key.suites) and _failed_in(i))
    return Reused(run_dir, failed)


def write_stamp(log_dir: Path, key: Optional[Key], run_dir: Path, *, ok: bool) -> None:
    """結果が `ok` の回はキーと回のディレクトリだけを記録へ書く（suite ごとの結果は回の `lint.json` が持つ）。そうでなければ記録を消す。"""
    path = log_dir / STAMP_FILE
    if not ok or key is None:
        path.unlink(missing_ok=True)
        return
    body = {"tree": key.tree, "timeout": key.timeout, "suites": [list(s) for s in key.suites], "run_dir": str(run_dir)}
    path.write_text(json.dumps(body, ensure_ascii=False) + "\n", encoding="utf-8")


def _decoded(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value if isinstance(value, str) else ""


def _write_log(path: Path, text: str, append: bool) -> None:
    with path.open("a" if append else "w", encoding="utf-8") as f:
        f.write(text)


def run_one(suite: scoped.LintSuite, index: int, box: Session, timeout: float, *, advisory: bool, append: bool = False) -> Ran:
    """suite 1 本を上限つきで打ち、出力をファイルへ書き、通った・落ちた・超えた・飛ばしたのどれかを返す。"""
    log = log_path(box.run_dir, index, suite.name)
    base = Ran(suite.name, suite.command, advisory=advisory, log=str(log))
    started = box.clock()
    try:
        done = box.runner(suite.command, box.cwd, timeout, suites=box.declared)
    except subprocess.TimeoutExpired as exc:
        out = _decoded(exc.stdout) + _decoded(exc.stderr)
        _write_log(log, f"{out}上限 {timeout:g} 秒を超えた\n", append)
        return replace(base, timed_out=True, limit=timeout, seconds=box.clock() - started)
    seconds = box.clock() - started
    _write_log(log, _decoded(done.stdout) + _decoded(done.stderr), append)
    code = done.returncode
    if code == 0:
        return replace(base, exit_code=0, passed=True, seconds=seconds)
    if code == NOT_FOUND_EXIT:
        reason = f"コマンドが見つからない（終了コード {NOT_FOUND_EXIT}）。判定は CI に任せる"
        return replace(base, skipped=True, skipped_by="not_found", reason=reason, seconds=seconds)
    return replace(base, exit_code=code, seconds=seconds)


def _attempt(index: int, suite: scoped.LintSuite, box: Session, timeout: float, deadline: float, **kw: bool) -> Optional[Ran]:
    """期限までの残りに合わせて上限を縮めて 1 回打つ。残りが無ければ None。縮めた上限で時間切れなら `capped`。"""
    remaining = deadline - box.clock()
    if remaining <= 0:
        return None
    limit = min(timeout, remaining)
    ran = run_one(suite, index, box, limit, **kw)
    return replace(ran, capped=True) if ran.timed_out and limit < timeout else ran


def run_lint_suites(
    suites: Sequence[scoped.LintSuite], box: Session, timeout: float, *, deadline: float, advisory: frozenset[str]
) -> list[Ran]:
    """止める suite → 上限を超えた止める suite の打ち直し → 止めない suite の順に打ち、suite ごとの最後の結果を設定の順に返す。

    `deadline`（`box.clock` の時刻）までの残りが無い止める suite は打たず、返さない。打たなかった止めない suite は
    `skipped_by: budget` の件にする。残りが上限より短ければ上限を残りに縮め（`capped`）、その上限を超えた suite は打ち直さない。
    """
    numbered = list(enumerate(suites, 1))
    hard = [(i, s) for i, s in numbered if s.name not in advisory]
    done: dict[int, Ran] = {}
    for i, s in hard:
        got = _attempt(i, s, box, timeout, deadline, advisory=False)
        if got is not None:
            done[i] = got
    for i, s in hard:
        first = done.get(i)
        if first is None or not first.timed_out or first.capped:
            continue
        again = _attempt(i, s, box, timeout, deadline, advisory=False, append=True)
        if again is not None:
            done[i] = replace(again, retried=True, first_seconds=first.seconds)
    for i, s in numbered:
        if s.name in advisory:
            done[i] = _attempt(i, s, box, timeout, deadline, advisory=True) or _unrun_advisory(s)
    return [done[i] for i, _ in numbered if i in done]


def _unrun_advisory(suite: scoped.LintSuite) -> Ran:
    """全体の期限までに時間が残っておらず打たなかった止めない suite。"""
    reason = "ステップ全体の期限までに時間が残っていないので打たなかった"
    return Ran(suite.name, suite.command, advisory=True, skipped=True, skipped_by="budget", reason=reason)


def _lint_item(r: Ran) -> dict[str, Any]:
    item: dict[str, Any] = {"kind": "lint_run", "suite": r.suite, "command": r.command}
    if r.skipped:
        item.update(skipped=True, skipped_by=r.skipped_by, reason=r.reason)
    else:
        if r.exit_code is not None:
            item["exit_code"] = r.exit_code
        item["passed"] = r.passed
        if r.timed_out:
            item.update(timed_out=True, limit=r.limit)
            if r.capped:
                item["capped"] = True
    if r.log is not None and (not r.skipped or r.skipped_by != "budget"):
        item["log"] = r.log
    item["seconds"] = round(r.seconds, 3)
    if r.retried:
        item.update(retried=True, first_seconds=round(r.first_seconds, 3))
    if r.advisory:
        item["advisory"] = True
    return item


def _names_where(ran: Sequence[Ran], pick: Callable[[Ran], bool]) -> list[str]:
    return [r.suite for r in ran if pick(r)]


def _failed_run(r: Ran) -> bool:
    return not r.skipped and not r.timed_out and not r.passed


def _advisory_note(names: Sequence[str]) -> str:
    return f"（止めない suite の落ち・上限超え: {', '.join(names)}）" if names else ""


def verdict(ran: Sequence[Ran], run_dir: Path, timeout: float, seconds: float, *, unrun: Sequence[str]) -> dict[str, Any]:
    """suite ごとの結果から結果 JSON（`ok`・`check_failed`・`check_timeout`）を組む。`summary` の先頭に回のディレクトリを書く。"""
    hard = [r for r in ran if not r.advisory]
    failed = _names_where(hard, _failed_run)
    over = [r for r in hard if r.timed_out]
    soft_bad = _names_where([r for r in ran if r.advisory], lambda r: r.timed_out or _failed_run(r))
    metrics: dict[str, Any] = {
        "runs": sum(1 + int(r.retried) for r in ran if r.skipped_by != "budget"),
        "failed_suites": failed,
        "timed_out_suites": [r.suite for r in over],
        "skipped_suites": _names_where(ran, lambda r: r.skipped),
        "advisory_failed_suites": soft_bad,
        "unrun_suites": list(unrun),
        "seconds": round(seconds, 3),
        "reused": False,
    }
    items = [_lint_item(r) for r in ran]
    head = f"{run_dir}: "
    if over or unrun:
        metrics[local_tests.FAILED_TESTS_KEY] = []
        names = ", ".join([*(r.suite for r in over), *unrun])
        if unrun or any(r.capped for r in over):
            why = f"ステップ全体の上限（{steps.RUN_STEP_LIMIT}）に当たった。時間切れか打たなかった suite: {names}"
        else:
            why = f"suite の上限 {timeout:g} 秒を打ち直しても超えた: {names}。test.lint_suite_seconds で上限を上げられる"
        tail = f"。落ちた suite: {', '.join(failed)}" if failed else ""
        text = head + why + tail
        return result.stopped(TOOL, "check_timeout", text, items=items, metrics=metrics)
    if failed:
        metrics[local_tests.FAILED_TESTS_KEY] = []
        text = f"{head}静的解析が落ちた: {', '.join(failed)}（出力は {run_dir} の下にある）"
        return result.stopped(TOOL, "check_failed", text, items=items, metrics=metrics)
    skipped = metrics["skipped_suites"]
    text = f"{head}静的解析の suite {len(ran)} 本を打ち、止める suite はすべて通った"
    text += f"（飛ばした: {', '.join(skipped)}）" if skipped else ""
    return result.result(TOOL, OK, text + _advisory_note(soft_bad), items, metrics)


def reused_result(got: Reused, key: Key) -> dict[str, Any]:
    """合格を使った回の結果 JSON。止めない suite の落ちは走った回と同じ形で載せる。"""
    metrics = {"runs": 0, "reused": True, "seconds": 0, "failed_suites": [], "advisory_failed_suites": list(got.advisory_failed)}
    text = f"{got.run_dir}: 同じ内容（木 {key.tree}）で通った結果を使った{_advisory_note(got.advisory_failed)}"
    return result.result(TOOL, OK, text, [], metrics)


def _running_file(log_dir: Path) -> Path:
    return log_dir / RUNNING_FILE


@contextmanager
def stop_on_sigterm(log_dir: Path, *, kill: Callable[[int, int], None] = os.killpg) -> Iterator[Callable[[subprocess.Popen], None]]:
    """囲んだ間だけ、SIGTERM を受けたら動いている suite のプロセスの組へ猶予なしで SIGKILL を送ってから `SystemExit` を上げる。

    返す関数は `slots.run_command` の `on_start` へ渡し、起動した組の番号を `running.json` へ書く（suite が終わったら呼び手が消す）。
    プランを実行する側は SIGTERM の 3 秒後に SIGKILL するので、`run_command` の 10 秒の猶予は待たない。
    """
    current: list[int] = []

    def track(proc: subprocess.Popen) -> None:
        current[:] = [proc.pid]  # suite は自分のセッションで起動するので、組の番号は pid と同じ
        _running_file(log_dir).write_text(json.dumps({"pgid": proc.pid, "command": str(proc.args)}) + "\n", encoding="utf-8")

    def on_term(signum: int, _frame: object) -> None:
        for pgid in current:
            try:
                kill(pgid, signal.SIGKILL)
            except OSError:  # noqa: S110 外部コマンド: 組が既に無ければ送る先が無い
                pass
        raise SystemExit(128 + signum)

    try:
        previous = signal.signal(signal.SIGTERM, on_term)
    except ValueError:  # 主スレッド以外はハンドラを置けない
        previous = None
    try:
        yield track
    finally:
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)


def stop_leftover(log_dir: Path, *, stop: Optional[Callable[[int], None]] = None) -> None:
    """前の回が残した `running.json` の組が生きていれば止めてからファイルを消す。`stop` を省けば `process_group.stop_detached_group`。"""
    found = _load_mapping(_running_file(log_dir))
    pgid = found.get("pgid") if found is not None else None
    if isinstance(pgid, int) and not isinstance(pgid, bool) and pgid > 1:
        if stop is None:
            process_group.stop_detached_group(pgid)
        else:
            stop(pgid)
    _running_file(log_dir).unlink(missing_ok=True)


def _with_tracking(runner: Runner, track: Callable[[subprocess.Popen], None], log_dir: Path) -> Runner:
    """suite の起動を `track` へ知らせ、終わったら `running.json` を消す `Runner`。"""

    def run(command: str, cwd: Path, timeout: float, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        try:
            return runner(command, cwd, timeout, on_start=track, **kwargs)
        finally:
            _running_file(log_dir).unlink(missing_ok=True)

    return run


def _save_result(path: str, found: Mapping[str, Any]) -> None:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(found, ensure_ascii=False) + "\n", encoding="utf-8")


def _lint(a: argparse.Namespace, cwd: Path, project: Mapping[str, Any], runner: Runner, clock: Callable[[], float], probe: Probe) -> int:
    test = project.get("test") if isinstance(project.get("test"), Mapping) else {}
    suites = scoped.lint_suites(test)
    causes_log = Path(a.causes_log)
    if not suites:
        found = result.result(TOOL, OK, "静的解析の suite が無い", metrics={"runs": 0})
        clear_causes(causes_log)
        _save_result(a.result, found)
        return result.emit(found)
    log_dir = Path(a.log_dir)
    stop_leftover(log_dir)
    advisory = means.lint_advisory_suites(project)
    timeout = means.lint_suite_limit(project)
    key = stamp_of(probe(cwd), suites, timeout)
    reused = passed_before(log_dir, key, advisory) if key is not None else None
    if key is not None and reused is not None:
        found = reused_result(reused, key)
        clear_causes(causes_log)
        _save_result(a.result, found)
        prune_runs(log_dir, [reused.run_dir], limit=None)
        return result.emit(found)
    raw = test.get("suites")
    declared_suites = [s for s in raw if isinstance(s, Mapping)] if isinstance(raw, list) else []
    run_dir = next_run_dir(log_dir)
    prune_runs(log_dir, [run_dir, *_stamped_dir(log_dir)], limit=keep_runs())
    start = clock()
    with stop_on_sigterm(log_dir) as track:
        box = Session(cwd, run_dir, declared_suites, _with_tracking(runner, track, log_dir), clock)
        ran = run_lint_suites(suites, box, timeout, deadline=start + step_budget(), advisory=advisory)
    seen = {r.suite for r in ran}
    unrun = [s.name for s in suites if s.name not in advisory and s.name not in seen]
    found = verdict(ran, run_dir, timeout, clock() - start, unrun=unrun)
    ok = found["status"] == "ok"
    (run_dir / RESULT_COPY).write_text(json.dumps(found, ensure_ascii=False) + "\n", encoding="utf-8")
    _save_result(a.result, found)
    if ok:
        clear_causes(causes_log)
    write_stamp(log_dir, key, run_dir, ok=ok)
    if ok:
        prune_runs(log_dir, [run_dir], limit=None)
    return result.emit(found)


def cmd_lint(
    a: argparse.Namespace,
    *,
    runner: Runner = slots.run_command,
    clock: Callable[[], float] = time.monotonic,
    probe: Probe = tree_state,
) -> int:
    cwd = Path.cwd()
    try:
        read = declared.read_ndf_settings(cwd)
    except declared.NdfSettingsError as exc:
        return result.emit(result.stopped(TOOL, "invalid", f"設定 {exc.path} を読めない: {exc.cause}"))
    project = read[1] if read is not None and isinstance(read[1], Mapping) else {}
    try:
        return _lint(a, cwd, project, runner, clock, probe)
    except slots.Stopped as exc:
        found = result.stopped(TOOL, exc.cause, exc.summary(), items=exc.retired)
        _save_result(a.result, found)
        return result.emit(found)
    except OSError as exc:
        where = f"{exc.filename}: " if exc.filename else ""
        return result.emit(result.stopped(TOOL, "precondition", f"{where}{exc.strerror or exc}"))
