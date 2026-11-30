"""まとめたリリースの組み立て（#4304 の詳細設計の「まとめたリリースの組み立て」）。

計画の記録（`lane.PlanView`）と観測の値から、まとめたリリースの進みと次の 1 つを決める。判断の関数は外を呼ばない。
進みの語は `PHASES`、組み立ての次の 1 つは `next_assembly`、承認の後の次の 1 つは `next_settle` が返す。

組み立てを進める `advance_assembly` と片付けの `cleanup_bump` は、外への呼び出し（GitHub・git・組み立てのプラン）を `Ports` から受け、
1 回の呼び出しで `next_assembly` の 1 つだけを行って返る。耐久ステップが長く止まると、レーンの起動と返送も止まるためである。
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.core import branch_strategy
from ndf.progress import lane, model, store
from ndf.progress.lane.types import RELEASE_STUCK
from ndf.progress import plan as table
from ndf.progress.plan import RELEASE_KIND, RELEASE_LEVELS, RELEASE_READY
from ndf.progress.plan.run_acts import ASSEMBLE_PHASES

# スナップショットの `release.phase` の語
NONE, ASSEMBLING = ASSEMBLE_PHASES
READY, ANSWERED = "ready", "answered"
SETTLING, STUCK, LEFTOVER = "settling", "stuck", "leftover"
PHASES = (NONE, ASSEMBLING, READY, ANSWERED, SETTLING, STUCK, LEFTOVER)
# 組み立てのプランのテンプレート（`contracts/templates/lanes-release.json`）
TEMPLATE = "lanes-release"
# 却下の後に削除できなかったブランチを知らせるリクエストの種類
RELEASE_LEFTOVER = "release_leftover"
# 組み直すときに指定できる上げる桁（`ndf lanes request close --level`）
LEVELS = RELEASE_LEVELS
APPROVED, REJECTED = "approved", "rejected"


def assemblable(section: Mapping[str, Any]) -> Optional[str]:
    """ブランチ戦略の設定（`.ndf/project.json` の `branch_strategy`。スキーマを通った値）が組み立ての対象でなければ、その理由を返す。

    対象でないリポジトリでは、今の手順（`parallel.md` の「まとめたリリース」）のままオーガナイザーが進める。
    """
    s = branch_strategy.Strategy(dict(section))
    checks = (
        (s.section["release"]["cd"] is not None, "CD の workflow（release.cd.workflow）が無い"),
        (s.section["approval"]["target"] != "production_pr", "承認の対象（approval.target）が版上げの PR でない"),
        (s.approval_via == "gate", "承認を証跡で取らない（approval.via が gate でない）"),
        (s.merge_actor != "human", "マージするのが NDF でない（merge.actor が human）"),
        (s.release_strategy != "release_branch", "リリース方式が release_branch で、集めるスプリントブランチの指定が要る"),
        (s.has_version_number, "バージョン番号を持たない（release.version_store.kind が none）"),
    )
    return next((reason for ok, reason in checks if not ok), None)


def targets(view: lane.PlanView) -> list[str]:
    """開いたリリースのリクエストのうち、結果の記録（`release_recorded`）が無いもののキー。"""
    return [r.key for r in view.open_requests() if r.body.get("kind") == RELEASE_KIND and r.release is None]


def _of_kind(view: lane.PlanView, kind: str) -> list[lane.Request]:
    return [r for r in view.requests.values() if r.body.get("kind") == kind]


def _open_of(view: lane.PlanView, kind: str) -> Optional[lane.Request]:
    return next((r for r in _of_kind(view, kind) if r.closed is None), None)


def _phase(name: str, batch: Sequence[str], ready: Optional[str] = None) -> dict[str, Any]:
    return {"phase": name, "batch": list(batch), "ready": ready}


def phase(view: lane.PlanView) -> dict[str, Any]:
    """計画の記録から、スナップショットの `release`（`phase`・`batch`・`ready`）を作る。

    `batch` は、`none` のときだけ組み立ての対象（`targets`）で、ほかは最後の開始の記録の並び。`ready` は開いた
    `release_ready` のキー（止まりでは中身の `ready`）。
    """
    started = view.assemblies[-1] if view.assemblies else None
    batch = list(started["batch"]) if started is not None else []
    if (stuck := _open_of(view, RELEASE_STUCK)) is not None:
        return _phase(STUCK, batch, stuck.body.get("ready"))
    if (left := _open_of(view, RELEASE_LEFTOVER)) is not None:
        return _phase(LEFTOVER, batch, left.body.get("ready"))
    if (ready := _open_of(view, RELEASE_READY)) is not None:
        if ready.answer is None:
            return _phase(READY, batch, ready.key)
        done = all(view.requests[k].release is not None for k in batch if k in view.requests)
        return _phase(SETTLING if done else ANSWERED, batch, ready.key)
    if started is not None:
        ended = [r for k in (RELEASE_READY, RELEASE_STUCK) for r in _of_kind(view, k) if r.body.get("generation") == started["generation"]]
        if not ended:
            return _phase(ASSEMBLING, batch)
    return _phase(NONE, targets(view))


def level_of(view: lane.PlanView, batch: Sequence[str]) -> Optional[str]:
    """まとめたリクエスト `batch` に対して直前に指定された桁（`release_ready` を閉じたときの `--level`）。無ければ None。

    並びの 1 つでも重なる `release_ready` を見る。組み直しで対象が増えても、指定した桁を保つためである。
    """
    wanted = set(batch)
    levels = [r.level for r in _of_kind(view, RELEASE_READY) if r.level and wanted & set(r.body["batch"])]
    return levels[-1] if levels else None


def recorded_head(base: str, pushes: Sequence[tuple[str, str]]) -> str:
    """組み立ての時点の HEAD `base` と、プランのステップの（作ったコミット, その親）の並びから、計画が記録する HEAD。

    親が直前の値と同じコミットだけで進め、親の違うコミットに当たったら、それより後ろも読まない。
    ブランチの今の HEAD で置き換えると、ほかの人が積んだコミットを確かめないまま削除できてしまうためである。
    """
    head = base
    for commit, parent in pushes:
        if parent != head:
            break
        head = commit
    return head


def next_assembly(seen: Mapping[str, Any]) -> str:
    """組み立ての次の 1 つ（`cleanup`・`start`・`wait`・`ready`・`stuck`）。

    `seen` の項目: `unsettled`（前の版上げの PR かブランチの記録があり、片付いていない）・`started`（この世代のプランを
    起動した）・`status`（プランの結果の `status`。流れている間は None）。
    """
    if seen["unsettled"]:
        return "cleanup"
    if not seen["started"]:
        return "start"
    if seen["status"] is None:
        return "wait"
    return "ready" if seen["status"] == "ok" else "stuck"


def next_settle(seen: Mapping[str, Any]) -> str:
    """承認の後の次の 1 つ（`merge`・`wait`・`stuck`・`record`・`close`・`cleanup`・`done`）。

    `seen` の項目: `open`（`release_ready` が開いている）・`answer`（回答の語。記録が無ければ None）・`dispatched`
    （有効な `release_dispatched` がある）・`landed`（版上げの PR がマージされ、リリース記録がそろった）・`runs_done`
    （起動した実行が一覧にあり、すべて終わった）・`to_record`（`release_recorded` の無いリクエストがある）。
    回答の記録が無い間は、マージへも記録へも進まない（I10）。
    """
    if not seen["open"]:
        return "done"
    answer = seen["answer"]
    if answer not in (APPROVED, REJECTED):
        return "wait"
    if seen["to_record"]:
        if answer == REJECTED or seen["landed"]:
            return "record"
    else:
        return "close" if answer == APPROVED else "cleanup"
    if not seen["dispatched"]:
        return "merge"
    return "stuck" if seen["runs_done"] else "wait"


# --- 組み立てを進める（外を呼ぶ） ---------------------------------------------------------------------

# 組み立てのプランの結果の `outputs` のうち、組み立てが読む値の名前（プランのテンプレートの各ステップが返す）。
# 版上げの PR・リリースブランチ・組み立ての時点の HEAD・承認資料と質問のファイル・提示した HEAD と資料の SHA-256
BUMP_PR, BRANCH, ASSEMBLED_HEAD = "bump_pr", "branch", "assembled_head"
MATERIAL, QUESTIONS, PRESENTED_HEAD = "material_file", "questions_file", "head"
# 資料の SHA-256 は、回答の記録（`ndf lanes answer`）が `release_ready` の中身から読む名前と同じにする
MATERIAL_SHA256 = model.MATERIAL_KEY
# リリースブランチへ push するステップの（作ったコミット, その親）の名前の組（push の順）。計画が記録する HEAD を進める
PUSHES = (("guide_head", "guide_parent"),)
# 組み立てを進めない片付けの止まりで、`release_stuck` の `step` に置く語
CLEANUP = "cleanup"
# PR の状態の語（`Ports.pull` の `state`）
PR_OPEN, PR_MERGED = "open", "merged"
ACTOR = model.WORKFLOW_ACTOR


class PortError(Exception):
    """外への呼び出し（`Ports`）に失敗した。組み立ては何も書かずに失敗を返し、次の観測で打ち直す。"""


class Ports(NamedTuple):
    """組み立てが外を呼ぶ口。テストで差し替える。失敗は `PortError` で上げる。

    - `start_plan(launch)`: 組み立てのプランを切り離して起動する。`launch` は `generation`・`batch`・`level`（無ければ None）
    - `plan_result(generation)`: その世代のプランの結果。起動していなければ None、流れている間は `status` が None の辞書
    - `pull(number)`: PR の `state`（`open`・`closed`・`merged`）と `head`。PR が無ければ None
    - `close_pull(number)`: PR を閉じる
    - `branch_head(branch)`: リモートのブランチの先頭のコミット。ブランチが無ければ None
    - `delete_branch(branch, commit)`: 先頭が `commit` のときだけリモートのブランチを削除する。断られたら偽
    """

    start_plan: Callable[[Mapping[str, Any]], None]
    plan_result: Callable[[int], Optional[Mapping[str, Any]]]
    pull: Callable[[int], Optional[Mapping[str, Any]]]
    close_pull: Callable[[int], None]
    branch_head: Callable[[str], Optional[str]]
    delete_branch: Callable[[str, str], bool]


def cleanup_bump(record: Mapping[str, Any], ports: Ports) -> tuple[bool, str]:
    """前の版上げの PR を閉じ、計画が作ったリリースブランチを削除する。（片付いたか, 理由）。

    `record` は直前の `release_ready`・`release_stuck` の中身（`pr`・`branch`・`recorded_head`）。PR がマージ済みなら何も
    しない。ブランチは先頭が記録の HEAD のときだけ、期待するコミットを条件にして削除する。先頭が違えば削除せずに偽を返す。
    """
    number, branch, recorded = record.get("pr"), record.get("branch"), record.get("recorded_head")
    if number is not None:
        got = ports.pull(int(number))
        if got is not None and got["state"] == PR_MERGED:
            return True, f"版上げの PR #{number} はマージ済みで、ブランチを削除しない"
        if got is not None and got["state"] == PR_OPEN:
            ports.close_pull(int(number))
    if not branch:
        return True, "削除するブランチの記録が無い"
    now = ports.branch_head(str(branch))
    if now is None:
        return True, f"ブランチ {branch} は既に無い"
    if now != recorded:
        return False, f"ブランチ {branch} の先頭 {now} が、計画の記録した HEAD {recorded} と違う（ほかのコミットが積まれた）"
    if not ports.delete_branch(str(branch), str(recorded)):
        return False, f"ブランチ {branch} の削除が断られた（記録した HEAD {recorded} の後に push された）"
    return True, f"ブランチ {branch} を削除した"


@contextlib.contextmanager
def _plan_conn(spec: Mapping[str, Any]) -> Iterator[Any]:
    with store.open_store(spec["url"], Path(spec["root"])) as st, store.transaction(st) as conn:
        yield conn


def _plan_view(spec: Mapping[str, Any]) -> lane.PlanView:
    with _plan_conn(spec) as conn:
        return lane.read_plan(conn, spec["plan_id"])[0]


def _previous(view: lane.PlanView) -> Optional[dict[str, Any]]:
    """片付ける版上げの記録: 閉じた `release_ready`・`release_stuck` のうち、PR かブランチを持つ最後のもの。無ければ None。"""
    held = [r.body for r in view.requests.values() if r.closed is not None and r.body.get("kind") in (RELEASE_READY, RELEASE_STUCK)]
    return next((b for b in reversed(held) if b.get("pr") is not None or b.get("branch")), None)


def _bump_left(record: Optional[Mapping[str, Any]], ports: Ports) -> bool:
    """前の版上げが片付いていないか: PR がマージされておらず、PR が開いているかブランチが残っている。"""
    if record is None:
        return False
    number = record.get("pr")
    got = ports.pull(int(number)) if number is not None else None
    if got is not None and got["state"] == PR_MERGED:
        return False
    if got is not None and got["state"] == PR_OPEN:
        return True
    return bool(record.get("branch")) and ports.branch_head(str(record["branch"])) is not None


def _head_of(outputs: Mapping[str, Any]) -> Optional[str]:
    """プランの結果から、計画が記録する HEAD（`recorded_head`）。組み立ての時点の HEAD が無ければ None。"""
    base = outputs.get(ASSEMBLED_HEAD)
    if base is None:
        return None
    pushes = [(str(outputs[c]), str(outputs[p])) for c, p in PUSHES if outputs.get(c) and outputs.get(p)]
    return recorded_head(str(base), pushes)


def _made_by_plan(outputs: Mapping[str, Any]) -> dict[str, Any]:
    """プランが作った版上げの PR・ブランチ・記録の HEAD（片付けが読む中身）。"""
    return {"pr": outputs.get(BUMP_PR), "branch": outputs.get(BRANCH), "recorded_head": _head_of(outputs)}


def _open_in(spec: Mapping[str, Any], generation: Optional[int], expect: str, body: dict[str, Any], reason: str) -> Optional[str]:
    """進みが `expect` のままならリクエストを開いてキーを返す。観測の後に進みが変わっていれば書かずに None。"""
    with _plan_conn(spec) as conn:
        lane.lock_plan(conn, spec["plan_id"])
        view = lane.read_plan(conn, spec["plan_id"])[0]
        started = view.assemblies[-1]["generation"] if view.assemblies else None
        if view.state != lane.RUNNING or phase(view)["phase"] != expect or (generation is not None and started != generation):
            return None
        return table.open_request(conn, spec["plan_id"], {**body, "generation": generation}, reason, ACTOR)


def _write_started(spec: Mapping[str, Any], batch: list[str]) -> Optional[dict[str, Any]]:
    """組み立ての開始の記録（`release_assembly_started`）を書き、その中身を返す。観測の後に進みか並びが変わっていれば None。"""
    with _plan_conn(spec) as conn:
        lane.lock_plan(conn, spec["plan_id"])
        view = lane.read_plan(conn, spec["plan_id"])[0]
        now = phase(view)
        if view.state != lane.RUNNING or now["phase"] != NONE or now["batch"] != batch:
            return None
        generation = len(view.assemblies) + 1
        level = level_of(view, batch)
        body = {"generation": generation, "batch": batch, "level": "" if level is None else level}
        draft = model.EventDraft("release_assembly_started", ACTOR, str(generation), payload=body)
        table._append(conn, spec["plan_id"], [draft])
        return body


def _launch_generation(spec: Mapping[str, Any], started: Optional[Mapping[str, Any]], batch: list[str], ports: Ports) -> dict[str, Any]:
    """開始の記録が無ければ書き、その世代のプランを起動する。"""
    body = dict(started) if started is not None else _write_started(spec, batch)
    if body is None:
        return _moved_on("観測の後に組み立ての進みか並びが変わった")
    level = None if body["level"] == "" else body["level"]
    ports.start_plan({"generation": body["generation"], "batch": list(body["batch"]), "level": level})
    return {"ok": True, "step": "start", "generation": body["generation"]}


def _moved_on(detail: str) -> dict[str, Any]:
    return {"ok": False, "stale": True, "detail": detail}


def _cleanup_step(spec: Mapping[str, Any], record: Mapping[str, Any], batch: list[str], ports: Ports) -> dict[str, Any]:
    """組み直しの前の片付け。片付かなければ、ブランチの今の HEAD を載せた `release_stuck` を開く。"""
    done, reason = cleanup_bump(record, ports)
    if done:
        return {"ok": True, "step": CLEANUP, "detail": reason}
    branch = str(record.get("branch"))
    body = {
        "kind": RELEASE_STUCK,
        "batch": batch,
        "step": CLEANUP,
        "reason": reason,
        "pr": record.get("pr"),
        "branch": branch,
        "recorded_head": record.get("recorded_head"),
        "current_head": ports.branch_head(branch),
    }
    key = _open_in(spec, None, NONE, body, f"前の版上げのブランチ {branch} を片付けられない")
    return {"ok": True, "step": CLEANUP, "request": key} if key is not None else _moved_on("観測の後に組み立ての進みが変わった")


def _plan_ended(spec: Mapping[str, Any], started: Mapping[str, Any], got: Mapping[str, Any]) -> dict[str, Any]:
    """終わったプランの結果から、`release_ready`（`ok`）か `release_stuck`（ほか）を開く。"""
    outputs = dict(got["outputs"]) if got.get("outputs") is not None else {}
    generation, batch = int(started["generation"]), list(started["batch"])
    if got["status"] == "ok":
        shown = {k: outputs.get(k) for k in (MATERIAL, QUESTIONS, PRESENTED_HEAD, MATERIAL_SHA256)}
        body = {"kind": RELEASE_READY, "batch": batch, **_made_by_plan(outputs), **shown}
        key = _open_in(spec, generation, ASSEMBLING, body, f"まとめたリリース（版上げの PR #{outputs.get(BUMP_PR)}）の承認を問う")
        step = "ready"
    else:
        body = {"kind": RELEASE_STUCK, "batch": batch, "step": got.get("step"), "reason": got.get("summary"), **_made_by_plan(outputs)}
        key = _open_in(spec, generation, ASSEMBLING, body, f"まとめたリリースの組み立てが止まった（{got.get('step')}）")
        step = "stuck"
    return {"ok": True, "step": step, "request": key} if key is not None else _moved_on("観測の後に組み立ての進みが変わった")


def advance_assembly(spec: Mapping[str, Any], batch: Sequence[str], ports: Ports) -> dict[str, Any]:
    """まとめたリリースの組み立てを、`next_assembly` の 1 つだけ進める（片付け・開始・待ち・提示の用意・止まり）。

    `spec` は計画の保存先（`url`・`root`・`plan_id`）、`batch` は観測の時点の組み立ての並び。計画が動いていない・進みが組み立ての
    前か組み立て中でない・並びが変わったときは何もせずに `stale` を返す。外への呼び出しの失敗（`PortError`）は、何も書かずに
    `{"ok": False, "step": …, "detail": …}` を返す（次の観測で打ち直す）。
    """
    view = _plan_view(spec)
    now = phase(view)
    wanted = list(batch)
    if view.state != lane.RUNNING or now["phase"] not in (NONE, ASSEMBLING) or now["batch"] != wanted or not wanted:
        return _moved_on("組み立てを進める進みでない")
    step = "start"
    try:
        if now["phase"] == NONE:
            record = _previous(view)
            step = next_assembly({"unsettled": _bump_left(record, ports), "started": False, "status": None})
            if step == CLEANUP and record is not None:
                return _cleanup_step(spec, record, wanted, ports)
            return _launch_generation(spec, None, wanted, ports)
        started = view.assemblies[-1]
        got = ports.plan_result(int(started["generation"]))
        step = next_assembly({"unsettled": False, "started": got is not None, "status": None if got is None else got.get("status")})
        if got is None:
            return _launch_generation(spec, started, wanted, ports)
    except PortError as exc:
        return {"ok": False, "step": step, "detail": str(exc)}
    if step == "wait":
        return {"ok": True, "step": "wait"}
    return _plan_ended(spec, started, got)
