"""ステップのコマンドを打ち、結果 JSON を読む。

- 作業ディレクトリは打つたびに決める。マージで作業場所が消えた・登録が外れた後はリポジトリの根で打つ
- 子のプロセスは自分のプロセスの組で起動し、pid とホスト名を状態の保存先の `steps/<ステップ>.pid.json` に書く。
  打ち直しの前に、前の回の子が残っていれば `process_group` で止めてから打つ。別のホストの子が残っていれば打たずに止まる（B10）
- 結果は標準出力の最後の JSON の行から読む。JSON を出さないコマンドは終了コードと `exit_cause` で種類を決める
- 結果に載せる文は、秘密の環境変数の値とトークンの形を伏せてから返す（耐久の記録と結果 JSON へ秘密を入れない）
- 結果 JSON の items の `{"kind": "pr", "number": <番号>}` を拾い、プランの結果とキューの `{queue_prs}` へ渡す
- 結果 JSON の `outputs`（工程どうしで渡す値）を拾い、プランの結果の `outputs` へ渡す
- 結果 JSON の `gaps`（止まったステップが残した欠け。`incomplete` の詳細）を拾い、プランの停止結果へ渡す

外部への操作（push・PR の作成・マージ・Issue を閉じる・ラベル・コメント・リリース）のステップは、`probe` に相手の状態を
読むコマンドを持つ（B9）。`run` の前に毎回打ち、済んでいれば `run` を打たずに ok を返す。操作の直後にプロセスが落ちて
耐久ステップの記録が残らなくても、回復で打ち直したステップは済んだ操作を繰り返さない。`probe` の回答:

- 終了コードが成功（終了コードの表の `ok`。結果 JSON なら `ok`）: 済んでいる。`run` を打たない
- 終了コードが失敗（終了コードの表の `failed`。結果 JSON なら `not_applicable` で止まった）: まだ。`run` を打つ
- ほか: 済んだかを確かめられない。`run` を打たずに、その種類（結果 JSON の種類か `exit_cause`、無ければ unknown）で止まる
  （結果 JSON の `gaps` はそのまま運ぶ）

見本（ブランチの push。リモートの head が手元の head と同じなら済んでいる）:

    {"id": "push", "run": ["git", "push", "origin", "HEAD:refs/heads/feat/x"],
     "probe": ["sh", "-c", "test \"$(git ls-remote origin refs/heads/feat/x | cut -f1)\" = \"$(git rev-parse HEAD)\""]}
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from ndf import contracts, process_group
from ndf.adapters import git, run_log
from ndf.contracts import exit_codes, limits, result
from ndf.contracts.exit_codes import GATE, OK, STATUSES, STOPPED
from ndf.core.plan import assemble_decide
from ndf.core.plan.files import write_json
from ndf.core.plan.model import Plan, Step

STEPS_DIR = "steps"
PID_SUFFIX = ".pid.json"
LOG_SUFFIX = ".log"
RUN_STEP_LIMIT = "supervise.run-step"
# マージの結果の語（`ndf ci merge` の `metrics.merge`）。プランの結果の `metrics.merge` に引き継ぐ（#4304 の Task 7）
MERGE_VALUES = contracts.schema_enum(contracts.schema_path("io/plan.result"), "/properties/metrics/properties/merge")
# マージ済みを表す語（`ndf ci merge` がマージした・マージ済みだった）。済んだかの確かめで飛ばしたマージは `already` にする
MERGED, ALREADY = "merged", "already"
# マージを打つステップのコマンドの先頭
MERGE_COMMAND = tuple(result.command("ci", "merge")["argv"])
# PR の今のマージ先との差分をレビューするステップの引数
FOLLOW_BASE = "--follow-base"


class StepRefused(Exception):
    """前の回の子のプロセスが別のホストに残っていて、止めたかを確かめられない。"""


@dataclass(frozen=True)
class StepContext:
    """ステップを打つ文脈。`values` は差し込みの値（`state_dir` など）、`env` は子の環境に重ねる値（#1959 の「子へ渡す環境変数」）。

    `env` の値が None の名前は、親から継いだ値を子の環境から外す（#2944）。
    """

    plan: Plan
    state_dir: Path
    values: dict[str, str]
    env: Mapping[str, Optional[str]] = field(default_factory=dict)


def usable_worktree(path: Optional[str]) -> bool:
    """作業場所として使えるか（ディレクトリがあり、git の worktree の中か）。"""
    if path is None or not Path(path).is_dir():
        return False
    try:
        return git.Git(Path(path)).run("rev-parse", "--is-inside-work-tree").strip() == "true"
    except git.GitError:  # noqa: NDF401 外部コマンド: 登録の外れた作業場所は git が読めない
        return False


def workdir(plan: Plan, step: Step) -> Optional[str]:
    """ステップを打つ作業ディレクトリ（`assemble_decide.workdir_for` の判断に作業場所の今の状態を渡す）。"""
    return assemble_decide.workdir_for(step.location, plan.worktree, plan.repo, usable_worktree(plan.worktree))


def _pid_path(state_dir: Path, step_id: str) -> Path:
    return state_dir / STEPS_DIR / f"{step_id}{PID_SUFFIX}"


def ensure_previous_stopped(state_dir: Path, step_id: str) -> Optional[int]:
    """前の回の子のプロセスが残っていれば止める。止めた pid を返す。別のホストの記録なら `StepRefused`。"""
    path = _pid_path(state_dir, step_id)
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):  # noqa: NDF401 ファイル: 記録が無い・壊れている（前の回は子を起動する前に終わった）
        return None
    if record["host"] != socket.gethostname():
        raise StepRefused(f"ステップ {step_id} の前の子（pid {record['pid']}）が別のホスト {record['host']} に残っている")
    if not process_group.group_alive(record["pid"]):
        path.unlink(missing_ok=True)
        return None
    process_group.stop_detached_group(record["pid"])
    path.unlink(missing_ok=True)
    return record["pid"]


def running_steps(state_dir: Path) -> dict[str, float]:
    """子のプロセスの記録（`steps/<ステップ>.pid.json`）が残り、その子が動いているステップと、子を起動した時刻（epoch 秒）。

    記録は子が終わると消えるが、プランが中断されると残る。このホストの記録は子のプロセスの組が残るときだけ数える（#5230）。
    別のホストの記録は確かめられないので数える。読めない記録は数えない。"""
    found = {path.name.removesuffix(PID_SUFFIX): _live_start(path) for path in sorted((state_dir / STEPS_DIR).glob(f"*{PID_SUFFIX}"))}
    return {step: at for step, at in found.items() if at is not None}


def _live_start(path: Path) -> Optional[float]:
    """子のプロセスの記録の起動の時刻。消えかけ・書きかけで読めないか、このホストの子が終わっていれば None。"""
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        started, pid, host = record.get("started"), record.get("pid"), record.get("host")
    except (OSError, ValueError, AttributeError):  # noqa: NDF401 ファイル: 消えかけ・書きかけの記録は数えない
        return None
    if host == socket.gethostname() and isinstance(pid, int) and not process_group.group_alive(pid):
        return None
    return float(started) if isinstance(started, (int, float)) else None


def _write_pid(state_dir: Path, step_id: str, pid: int) -> Path:
    path = _pid_path(state_dir, step_id)
    write_json(path, {"pid": pid, "host": socket.gethostname(), "started": time.time()})
    return path


def last_json(stdout: str) -> Optional[dict[str, Any]]:
    """標準出力の最後の空でない行が結果 JSON（`status` を持つ辞書）なら返す。新しいバージョンの結果は代わりの `stopped` にする。"""
    lines = [line for line in stdout.splitlines() if line.strip()]
    if not lines:
        return None
    try:
        found = json.loads(lines[-1])
    except json.JSONDecodeError:  # noqa: NDF401 外部コマンド: 結果 JSON を出さないコマンド
        return None
    if not isinstance(found, dict):
        return None
    known = found.get("status") in STATUSES
    # 新しいバージョンの結果は status の語彙も違いうるので、結果の欄（tool と status）があれば結果と見る
    refused = result.refused_newer(found) if known or {"tool", "status"} <= found.keys() else None
    if refused is not None:
        return refused
    return found if known else None


def _plain(status: str, kind: Optional[str], summary: str, code: Optional[int]) -> dict[str, Any]:
    """結果 JSON を持たないステップの結果。"""
    return {
        "status": status,
        "kind": kind,
        "retry_after": None,
        "routes": None,
        "summary": summary,
        "code": code,
        "prs": [],
        "outputs": None,
        "gaps": None,
        result.MISSING_OUTPUTS: None,
        "merge": None,
    }


def _step_outputs(step: Step, found: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """ステップの結果 `found` の outputs。無ければ None。

    プランの outputs はステップの値をキーごとに重ねるので、`--follow-base` のレビューが返さなかった対象と理由は null で補う。
    補わないと、差し替えたレビューの起動（`workflow.launch.review`）がキーを省いたとき、前のレビューの値が残る（#4987）。
    """
    given = found.get("outputs")
    own = given if isinstance(given, dict) and given else None
    if FOLLOW_BASE not in step.run:
        return own
    filled: dict[str, Any] = {result.REVIEWED: None, result.REVIEWED_REASON: None}
    return filled if own is None else {**filled, **own}


def outcome_of(step: Step, code: int, stdout: str) -> dict[str, Any]:
    """終了コードと標準出力からステップの結果を作る（`status`・`kind`・`retry_after`・`routes`・`summary`・`code`・`prs`・`outputs`・`gaps`）。

    結果 JSON を持つステップの結果は、承認の提示の欄と起動の値（`launch`）も持つ。
    """
    found = last_json(stdout)
    if found is None:
        if code == exit_codes.code_of("ok"):
            return {**_plain(OK, None, "", code), "outputs": _step_outputs(step, {})}
        kind = step.exit_cause[code] if code in step.exit_cause else "unknown"
        return _plain(STOPPED, kind, f"終了コード {code}", code)
    cause = found.get("cause") if isinstance(found.get("cause"), dict) else None
    gaps = found.get("gaps")
    return {
        "status": found["status"],
        "kind": cause.get("kind") if cause else None,
        "retry_after": cause.get("retry_after") if cause else None,
        "routes": found.get("routes") if found["status"] == GATE else None,
        "summary": str(found.get("summary")),
        "code": code,
        "prs": result.pr_numbers(found),
        "outputs": _step_outputs(step, found),
        "gaps": gaps if found["status"] == STOPPED and isinstance(gaps, list) and gaps else None,
        result.MISSING_OUTPUTS: _missing_outputs(found),
        "presented_id": _presented_id(found),
        "presentation_path": _presentation_path(found),
        "production": _gate_reaches_production(found),
        "launch": _launch_values(found),
        "merge": _merge_value(found),
    }


def _merge_value(found: dict[str, Any]) -> Optional[str]:
    """`ndf ci merge` の結果のマージの語（`metrics.merge`。#4304 の Task 7）。無いか知らない語なら None。"""
    metrics = found.get("metrics")
    got = metrics.get("merge") if isinstance(metrics, dict) else None
    return got if got in MERGE_VALUES else None


def _launch_values(found: dict[str, Any]) -> Optional[dict[str, Any]]:
    """worker の結果の起動の値と割り付け ID（`metrics.launch`。#2944）。無いか形が違えば None。"""
    metrics = found.get("metrics")
    got = metrics.get("launch") if isinstance(metrics, dict) else None
    return got if isinstance(got, dict) and got else None


def _missing_outputs(found: dict[str, Any]) -> Optional[list[str]]:
    """判断を求めた結果が確かめを通さなかった必須の出力の名前（`metrics.missing_outputs`。#4513）。名前の並びでなければ None。"""
    metrics = found.get("metrics")
    got = metrics.get(result.MISSING_OUTPUTS) if isinstance(metrics, dict) else None
    return list(got) if isinstance(got, list) and got and all(isinstance(n, str) for n in got) else None


def _presented_id(found: dict[str, Any]) -> Optional[str]:
    """承認待ちの結果の提示の識別子（`metrics.presented_id`。`ndf ci merge`・`ndf ci ask` が出す。#4409）。無ければ None。"""
    metrics = found.get("metrics")
    got = metrics.get("presented_id") if isinstance(metrics, dict) else None
    return got if found["status"] == GATE and isinstance(got, str) and got else None


def _presentation_path(found: dict[str, Any]) -> Optional[str]:
    """承認待ちの結果の承認資料のパス（`presentation_path`）。無ければ None。"""
    got = found.get("presentation_path")
    return got if found["status"] == GATE and isinstance(got, str) and got else None


def _gate_reaches_production(found: dict[str, Any]) -> Optional[bool]:
    """承認待ちの結果の「この承認でマージが本番へ反映され得るか」（`metrics.production`）。無ければ None。"""
    metrics = found.get("metrics")
    got = metrics.get("production") if isinstance(metrics, dict) else None
    return got if found["status"] == GATE and isinstance(got, bool) else None


def _probe(ctx: StepContext, step: Step, timeout: float) -> Optional[dict[str, Any]]:
    """`probe` を打ち、済んでいれば ok の結果、確かめられなければ止まった結果、まだなら None を返す（B9）。"""
    args = assemble_decide.fill(step.probe if step.probe is not None else (), ctx.values)
    try:
        done = subprocess.run(args, cwd=workdir(ctx.plan, step), capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return _stopped("precondition", f"ステップ {step.id} の probe を打てない: {exc}")
    found = outcome_of(step, done.returncode, done.stdout)
    if found["status"] == OK:
        # マージのステップを確かめで飛ばしたときは、マージ済みを確かめたのでマージの語を `already` にする（#4304 の Task 7）
        merge = ALREADY if tuple(step.run[: len(MERGE_COMMAND)]) == MERGE_COMMAND else found["merge"]
        return {**found, "summary": f"済んでいた（{step.id} の probe）", "merge": merge}
    not_yet = found["code"] == exit_codes.code_of("failed") and last_json(done.stdout) is None
    if found["kind"] == "not_applicable" or not_yet:
        return None
    kind = found["kind"] if found["kind"] is not None else "unknown"
    out = _stopped(kind, f"ステップ {step.id} の probe で済んだかを確かめられない: {found['summary']}")
    return {**out, "gaps": found["gaps"]}


def _stopped(kind: str, summary: str) -> dict[str, Any]:
    return _plain(STOPPED, kind, summary, None)


def _log_path(ctx: StepContext, step: Step) -> Path:
    return ctx.state_dir / STEPS_DIR / f"{step.id}{LOG_SUFFIX}"


def _launch(ctx: StepContext, step: Step) -> subprocess.Popen:
    args = assemble_decide.fill(step.run, ctx.values)
    _log_path(ctx, step).parent.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in {**os.environ, **ctx.env}.items() if v is not None} if ctx.env else None
    return subprocess.Popen(
        args, cwd=workdir(ctx.plan, step), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True
    )


def _keep_stderr(ctx: StepContext, step: Step, stderr: Optional[str]) -> None:
    """子の標準エラーを、秘密を伏せてからステップのログへ足す（B8）。"""
    if stderr:
        with _log_path(ctx, step).open("a", encoding="utf-8") as log:
            log.write(run_log.redact(stderr))


def run(ctx: StepContext, step: Step) -> dict[str, Any]:
    """ステップを 1 回打ち、結果を返す。上限を超えたら組を止めて interrupted、別のホストの子が残れば refused。"""
    try:
        ensure_previous_stopped(ctx.state_dir, step.id)
    except StepRefused as exc:
        return _stopped("refused", str(exc))
    timeout = step.timeout if step.timeout is not None else limits.seconds(RUN_STEP_LIMIT)
    if step.probe is not None:
        checked = _probe(ctx, step, timeout)
        if checked is not None:
            return run_log.redact(checked)
    try:
        proc = _launch(ctx, step)
    except OSError as exc:
        return _stopped("precondition", f"ステップ {step.id} を起動できない: {exc}")
    pid_path = _write_pid(ctx.state_dir, step.id, proc.pid)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        process_group.stop_group(proc)
        _, stderr = proc.communicate()
        out = _stopped("interrupted", f"{timeout:.0f} 秒で打ち切った")
    else:
        out = outcome_of(step, proc.returncode, stdout)
    pid_path.unlink(missing_ok=True)
    _keep_stderr(ctx, step, stderr)
    return run_log.redact(out)
