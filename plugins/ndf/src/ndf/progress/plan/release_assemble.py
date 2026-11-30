"""まとめたリリースの組み立て（#4304 の詳細設計の「まとめたリリースの組み立て」）。

計画の記録（`lane.PlanView`）と観測の値から、まとめたリリースの進みと次の 1 つを決める。判断の関数は外を呼ばない。
進みの語は `PHASES`、組み立ての次の 1 つは `next_assembly`、承認の後の次の 1 つは `next_settle` が返す。

組み立てを進める `advance_assembly`・承認の後を進める `advance_settle`・片付けの `cleanup_bump` は、外への呼び出し（GitHub・git・組み立てのプラン）を `Ports` から受け、
1 回の呼び出しで `next_assembly`・`next_settle` の 1 つだけを行って返る。耐久ステップが長く止まると、レーンの起動と返送も止まるためである。
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters.git import GitError
from ndf.contracts import result
from ndf.contracts.worker_kinds import DELIVERY
from ndf.core import approval_words, branch_strategy, merge_approval
from ndf.progress import command, lane, model, store
from ndf.progress.lane.types import DISPATCH_ASSEMBLE, RELEASE_STUCK
from ndf.progress import plan as table
from ndf.progress.plan import RELEASE_KIND, RELEASE_LEVELS, RELEASE_READY, RELEASED
from ndf.progress.plan.run_acts import ASSEMBLE_PHASES, SETTLE_PHASES
from ndf.progress.plan.run_decide import WATCHED_STATES

# スナップショットの `release.phase` の語
NONE, ASSEMBLING = ASSEMBLE_PHASES
ANSWERED, SETTLING = SETTLE_PHASES
READY, STUCK, LEFTOVER = "ready", "stuck", "leftover"
PHASES = (NONE, ASSEMBLING, READY, ANSWERED, SETTLING, STUCK, LEFTOVER)
# 組み立てのプランのテンプレート（`contracts/templates/lanes-release.json`）
TEMPLATE = "lanes-release"
# 却下の後に削除できなかったブランチを知らせるリクエストの種類
RELEASE_LEFTOVER = "release_leftover"
# 起動済みの組み立ての読み取りが続けて失敗していることを知らせるリクエストの種類。進み（`phase`）は変えない
RELEASE_WAITING = "release_waiting"
# 組み直すときに指定できる上げる桁（`ndf lanes request close --level`）
LEVELS = RELEASE_LEVELS
APPROVED, REJECTED = approval_words.ANSWERS
log = logging.getLogger(__name__)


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


def observed_phase(view: lane.PlanView, cwd: Path) -> Optional[dict[str, Any]]:
    """耐久ワークフローの観測が写しに載せる `release`（`phase`）。組み立ての対象でない設定（`assemblable`）と、設定を読めない
    リポジトリでは None にし、今の手順（`parallel.md` の「まとめたリリース」）のままオーガナイザーが進める。`cwd` は打った場所。"""
    try:
        section = command.strategy(cwd).section
    except (command.FactUnknown, GitError) as exc:
        log.warning("ブランチ戦略の設定を読めないので、まとめたリリースを組み立てない", extra={"cwd": str(cwd), "error": str(exc)})
        return None
    return phase(view) if assemblable(section) is None else None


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


def bump_owner(created_at: str, runs: Sequence[Mapping[str, Any]]) -> str:
    """時刻 `created_at` に作られた版上げの PR が、この世代の開始より後の実行 `runs` の作ったものか（`OWN`・`WAIT`・`FOREIGN`）。

    `OWN` は、成功した実行の始まりから終わりまでの間に作られた PR だけである。終わっていない実行があれば、決めずに `WAIT`。
    """
    if any(r["conclusion"] == RUN_SUCCESS and r["created_at"] <= created_at <= r["updated_at"] for r in runs):
        return OWN
    return WAIT if any(r["status"] != RUN_COMPLETED for r in runs) else FOREIGN


def next_assembly(seen: Mapping[str, Any]) -> str:
    """組み立ての次の 1 つ（`cleanup`・`start`・`dispatch`・`launch`・`wait`・`ready`・`stuck`）。

    `seen` の項目: `unsettled`（前の版上げの PR かブランチの記録があり、片付いていない）・`started`（この世代の開始の記録が
    ある）・`plan_started`（この世代の組み立てのプランを起動した）・`bump`（この世代の実行が作った版上げの PR が開いている）・
    `foreign`（開いた版上げの PR が、この世代の実行の作ったものでない）・`dispatched`
    （この世代の組み立ての起動の記録がある）・`runs_done`（起動した組み立ての実行がすべて終わった）・`status`（プランの結果の
    `status`。流れている間は None）・`presented`（プランのステップ `present` の出力がある）。

    起動の記録が無くても、この世代の実行が作った版上げの PR が見つかれば起動し直さない（起動した後、記録を書く前に落ちた場合）。プランは提示の
    `gate` で終わるので、`ok` か `gate` で終わり、提示の出力があるときだけ `ready` にする（#4304 の決定の記録の前提 6）。
    """
    if seen["unsettled"]:
        return "cleanup"
    if not seen["started"]:
        return "start"
    if not seen["plan_started"]:
        if seen["bump"]:
            return "launch"
        if seen["foreign"]:
            return "stuck"
        if not seen["dispatched"]:
            return "dispatch"
        return "stuck" if seen["runs_done"] else "wait"
    if seen["status"] is None:
        return "wait"
    return "ready" if seen["status"] in PRESENTED_STATUSES and seen["presented"] else "stuck"


def next_settle(seen: Mapping[str, Any]) -> str:
    """承認の後の次の 1 つ（`merge`・`wait`・`stuck`・`record`・`close`・`cleanup`・`done`）。

    `seen` の項目: `open`（`release_ready` が開いている）・`answer`（回答の語。記録が無ければ None）・`dispatched`
    （有効な `release_dispatched` がある）・`landed`（版上げの PR が本番へ入り、リリース記録がそろった）・`runs_done`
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

# 組み立てのプラン（`TEMPLATE`）のステップのうち、組み立てが出力を読むもの。手引きに沿った書き足しの 4 つ（作業場所・
# 書き足し・書き足しの後の HEAD・作業場所の片付け）は、手引きを持つ手順が無ければ組む時点で外す（#4304 の決定の記録の前提 6）
GUIDE_STEPS = ("guide-worktree", "guide", "guide-head", "guide-clean")
GUIDE_HEAD = "guide-head"
GATE_STEP, READING_STEP, PRESENT_STEP = "gate", "reading", "present"
# ステップ `gate`（`ndf document-rebuild gate`）が承認資料のパスと SHA-256 を置く出力の名前（gate が読むスキーマと同じ語）
GATE_MATERIAL = contracts.schema_enum(contracts.schema_path("internal/reading-docs"), "/$defs/gated")[1]
# 提示の用意が済んだとみなすプランの結果の `status`。`present` は回答のルート（`on_answer`）を持たないので、プランは `gate` で終わる
PRESENTED_STATUSES = (result.OK, result.GATE)
# 資料の SHA-256 は、回答の記録（`ndf lanes answer`）が `release_ready` の中身から読む名前と同じにする
MATERIAL_SHA256 = model.MATERIAL_KEY
# 組み立てを進めない止まりで、`release_stuck` の `step` に置く語（片付け・CD の workflow の組み立て）。組み立ての語は、
# CD の workflow の入力 `step` の値と、起動の記録（`release_dispatched`）の `step` にも使う
CLEANUP, ASSEMBLE = "cleanup", DISPATCH_ASSEMBLE
# 承認の後のマージの起動の語（CD の workflow の入力 `step` と起動の記録の `step`）と、承認の後の手が失敗を返すときの `step` の語
MERGE, SETTLE = "merge", "settle"
# PR の状態の語（`Ports.pull` の `state`）と、終わった workflow の実行の `status`（`Ports.cd_runs`。GitHub の語）
PR_OPEN, PR_MERGED = "open", "merged"
RUN_COMPLETED, RUN_SUCCESS = "completed", "success"
# 開いた版上げの PR を誰が作ったかの語（`bump_owner`）
OWN, WAIT, FOREIGN = "own", "wait", "foreign"
# 書き足しの worker が push し得るステップ。ここで止まると `GUIDE_HEAD` の出力が無いので、作業場所の HEAD を読む
GUIDE_PUSHING = ("guide", GUIDE_HEAD)
ACTOR = model.WORKFLOW_ACTOR


class PortError(Exception):
    """外への呼び出し（`Ports`）に失敗した。組み立ては何も書かずに失敗を返し、次の観測で打ち直す（続けば `give_up`）。"""


class Ports(NamedTuple):
    """組み立てが外を呼ぶ口。テストで差し替える。失敗は `PortError` で上げる。

    - `dispatch(inputs)`: CD の workflow（`release.cd.workflow`）を `workflow_dispatch` で起動し、起動の直前の時刻（ISO 8601 の UTC）を
      返す。`inputs` は workflow の入力（組み立ては `step`・`level`、マージは `step`・`pr`。値が None の入力は付けない）
    - `latest_run()`: `workflow_dispatch` で始まった CD の workflow の実行のうち、最新のものの id。無ければ 0
    - `cd_runs(after)`: id が `after` より大きい（後に始まった）同じ実行の（`status`・`conclusion`・`created_at`・`updated_at`）の並び。
      手元の時計で絞らないのは、時計が GitHub より進んでいると自分の実行が外れるためである
    - `overdue(at)`: 起動の記録の時刻 `at`（手元の時計）から、実行が一覧に現れるのを待つ上限の秒を超えたか
    - `open_bump()`: 開いた版上げの PR の `pr`・`branch`・`head`（見つけた時点の PR の HEAD）・`created_at`。無ければ None
    - `start_plan(launch)`: 組み立てのプランを切り離して起動する。`launch` は `generation`・`batch`・`level`（無ければ None）と、
      版上げの PR の `pr`・`branch`・`assembled_head`
    - `plan_result(generation)`: その世代のプランの結果。起動していなければ None、流れている間は `status` が None の辞書。
      終われば `status`・`step`（止まったステップ）・`summary`・`steps`（ステップ → 出力）・`values`（起動の `pr`・`branch`・`assembled_head`）
    - `parent(commit)`: コミットの親
    - `pull(number)`: PR の `state`（`open`・`closed`・`merged`）と `head`。PR が無ければ None
    - `close_pull(number)`: PR を閉じる
    - `branch_head(branch)`: リモートのブランチの先頭のコミット。ブランチが無ければ None
    - `delete_branch(branch, commit)`: 先頭が `commit` のときだけリモートのブランチを削除する。断られたら偽
    - `discard_local(branch, published)`: 書き足しの作業場所とローカルのブランチのうち、先頭が `published` に含まれ、未コミットの
      変更が無いものを消す。残したものがあればその理由、無ければ空の文字列
    - `release_record(number)`: 本番へ入れた版上げの PR のリリースの `version` と、リリース記録の PR `release`（含めた PR のうち番号が
      最も小さいもの）。本番へ入っていないか、含めた PR のすべてがリリース記録を持つまで None
    - `strategy()`: 記録の時点のブランチ戦略の設定（`release_recorded` の保存先の種類と届け先を決める）
    - `pushed_head(branch)`: 書き足しの作業場所の HEAD。作業場所が無いか、HEAD がリモートのブランチに含まれなければ None
    """

    dispatch: Callable[[Mapping[str, Any]], str]
    latest_run: Callable[[], int]
    cd_runs: Callable[[int], Sequence[Mapping[str, Any]]]
    overdue: Callable[[str], bool]
    open_bump: Callable[[], Optional[Mapping[str, Any]]]
    start_plan: Callable[[Mapping[str, Any]], None]
    plan_result: Callable[[int], Optional[Mapping[str, Any]]]
    parent: Callable[[str], Optional[str]]
    pull: Callable[[int], Optional[Mapping[str, Any]]]
    close_pull: Callable[[int], None]
    branch_head: Callable[[str], Optional[str]]
    delete_branch: Callable[[str, str], bool]
    discard_local: Callable[[str, Sequence[str]], str]
    pushed_head: Callable[[str], Optional[str]]
    release_record: Callable[[int], Optional[Mapping[str, Any]]]
    strategy: Callable[[], Optional[branch_strategy.Strategy]]


def _discard_local(record: Mapping[str, Any], ports: Ports, *remote_heads: Optional[str]) -> str:
    """書き足しの作業場所とローカルのブランチを、記録の HEAD かリモートの先頭 `remote_heads` に含まれる分だけ消す。残した理由を返す。"""
    branch = record.get("branch")
    published = [str(c) for c in (record.get("recorded_head"), *remote_heads) if c]
    return ports.discard_local(str(branch), published) if branch and published else ""


def cleanup_bump(record: Mapping[str, Any], ports: Ports) -> tuple[bool, str]:
    """前の版上げの PR を閉じ、計画が作ったリリースブランチと、書き足しの作業場所・ローカルのブランチを削除する。（片付いたか, 理由）。

    `record` は直前の `release_ready`・`release_stuck` の中身（`pr`・`branch`・`recorded_head`）。PR がマージ済みならリモートの
    ブランチは消さない。リモートのブランチは先頭が記録の HEAD のときだけ、期待するコミットを条件にして削除する。先頭が違えば削除せずに
    偽を返す。手元は失うものの無いものだけを消し、残しても片付いたかは変えない（理由に添える）。
    """
    number, branch, recorded = record.get("pr"), record.get("branch"), record.get("recorded_head")
    if number is not None:
        got = ports.pull(int(number))
        if got is not None and got["state"] == PR_MERGED:
            left = _discard_local(record, ports, got["head"])
            return True, " ".join(filter(None, [f"版上げの PR #{number} はマージ済みで、ブランチを削除しない", left]))
        if got is not None and got["state"] == PR_OPEN:
            ports.close_pull(int(number))
    if not branch:
        return True, "削除するブランチの記録が無い"
    now = ports.branch_head(str(branch))
    left = _discard_local(record, ports, now)
    done, reason = _delete_remote(str(branch), now, recorded, ports)
    return done, " ".join(filter(None, [reason, left]))


def _delete_remote(branch: str, now: Optional[str], recorded: Any, ports: Ports) -> tuple[bool, str]:
    if now is None:
        return True, f"ブランチ {branch} は既に無い"
    if now != recorded:
        return False, f"ブランチ {branch} の先頭 {now} が、計画の記録した HEAD {recorded} と違う（ほかのコミットが積まれた）"
    if not ports.delete_branch(branch, str(recorded)):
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


def _released(view: lane.PlanView, record: Mapping[str, Any]) -> bool:
    """記録の版上げの PR を本番へ出し終えたと、計画に記録してあるか（その PR の `release_ready` の並びに `released` の結果がある）。

    PR の状態では見分けない。`strict` の squash で本番へ入れた PR は、マージ済みにならず閉じる。
    """
    number = record.get("pr")
    if number is None:
        return False
    batch = [k for r in _of_kind(view, RELEASE_READY) if r.body.get("pr") == number for k in r.body["batch"]]
    recorded = [view.requests[k].release for k in batch if k in view.requests]
    return any(r is not None and r["result"] == RELEASED for r in recorded)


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


def _step_output(steps: Mapping[str, Any], step: str, key: str) -> Any:
    """プランのステップ `step` の出力 `key`。ステップの出力が無ければ None。"""
    found = steps.get(step)
    return found.get(key) if found is not None else None


def _head_of(got: Mapping[str, Any], ports: Ports) -> Optional[str]:
    """プランの結果から、計画が記録する HEAD（`recorded_head`）。組み立ての時点の HEAD が無ければ None。

    書き足しの後の作業場所の HEAD（ステップ `guide-head` の `head`。PR の今の HEAD ではない）とその親で 1 回だけ進める。親が
    組み立ての時点の HEAD でなければ進めない。書き足しのステップ（`GUIDE_PUSHING`）で止まったときは、作業場所の push 済みの
    HEAD を同じ条件で使う（worker が push した後に止まる場合）。
    """
    values, steps = got["values"], got["steps"]
    base = values.get("assembled_head")
    if base is None:
        return None
    pushed = _step_output(steps, GUIDE_HEAD, "head")
    if pushed is None and got.get("step") in GUIDE_PUSHING:
        pushed = ports.pushed_head(str(values["branch"]))
    parent = ports.parent(str(pushed)) if pushed else None
    pushes = [(str(pushed), parent)] if pushed and parent is not None else []
    return recorded_head(str(base), pushes)


def _made_by_plan(got: Mapping[str, Any], ports: Ports) -> dict[str, Any]:
    """プランが作った版上げの PR・ブランチ（起動の値）と記録の HEAD（片付けが読む中身）。"""
    values = got["values"]
    return {"pr": values.get("pr"), "branch": values.get("branch"), "recorded_head": _head_of(got, ports)}


def _open_in(spec: Mapping[str, Any], generation: Optional[int], expect: str, body: dict[str, Any], reason: str) -> Optional[str]:
    """進みが `expect` のままならリクエストを開いてキーを返す。観測の後に進みが変わっていれば書かずに None。

    ほかの種類を開くときは組み立てが進んだので、開いたままの `release_waiting` を閉じる。
    """
    with _plan_conn(spec) as conn:
        lane.lock_plan(conn, spec["plan_id"])
        view = lane.read_plan(conn, spec["plan_id"])[0]
        started = view.assemblies[-1]["generation"] if view.assemblies else None
        if view.state != lane.RUNNING or phase(view)["phase"] != expect or (generation is not None and started != generation):
            return None
        if body["kind"] != RELEASE_WAITING and (waiting := _open_of(view, RELEASE_WAITING)) is not None:
            table.close_request(conn, spec["plan_id"], waiting.key, "組み立てが進んだ", actor=ACTOR)
        return table.open_request(conn, spec["plan_id"], {**body, "generation": generation}, reason, ACTOR)


def _write_started(spec: Mapping[str, Any], batch: list[str], after: int) -> Optional[dict[str, Any]]:
    """組み立ての開始の記録（`release_assembly_started`）を書き、その中身を返す。観測の後に進みか並びが変わっていれば None。"""
    with _plan_conn(spec) as conn:
        lane.lock_plan(conn, spec["plan_id"])
        view = lane.read_plan(conn, spec["plan_id"])[0]
        now = phase(view)
        if view.state != lane.RUNNING or now["phase"] != NONE or now["batch"] != batch:
            return None
        generation = len(view.assemblies) + 1
        level = level_of(view, batch)
        body = {"generation": generation, "batch": batch, "level": "" if level is None else level, "after": after}
        draft = model.EventDraft("release_assembly_started", ACTOR, str(generation), payload=body)
        table._append(conn, spec["plan_id"], [draft])
        return body


def _level(started: Mapping[str, Any]) -> Optional[str]:
    return None if started["level"] == "" else str(started["level"])


def _write_dispatched(spec: Mapping[str, Any], generation: int, at: str) -> bool:
    """組み立ての起動の記録（`release_dispatched`。`step` が `assemble`）を書く。観測の後に進みか世代が変わっていれば書かずに偽。"""
    with _plan_conn(spec) as conn:
        lane.lock_plan(conn, spec["plan_id"])
        view = lane.read_plan(conn, spec["plan_id"])[0]
        if view.state != lane.RUNNING or phase(view)["phase"] != ASSEMBLING or view.assemblies[-1]["generation"] != generation:
            return False
        body = {"step": ASSEMBLE, "generation": generation, "at": at}
        table._append(conn, spec["plan_id"], [model.EventDraft("release_dispatched", ACTOR, str(generation), payload=body)])
        return True


def _dispatch(spec: Mapping[str, Any], started: Mapping[str, Any], ports: Ports, step: str = "dispatch") -> dict[str, Any]:
    """CD の workflow を `step=assemble` で起動し、起動の記録を書く。桁は開始の記録の値（無ければ workflow の既定）。"""
    generation = int(started["generation"])
    at = ports.dispatch({"step": ASSEMBLE, "level": _level(started)})
    if not _write_dispatched(spec, generation, at):
        return _moved_on("観測の後に組み立ての進みが変わった")
    return {"ok": True, "step": step, "generation": generation}


def _start(spec: Mapping[str, Any], batch: list[str], ports: Ports) -> dict[str, Any]:
    """開始の記録を書き、その世代の組み立てを CD の workflow で起動する。起動に失敗しても開始の記録は残る（次は `dispatch`）。

    起動の前から開いている版上げの PR があれば、始めずに `release_stuck` を開く。この計画が作ったものではないので、
    採りも片付けもしない（中身に PR とブランチを持たせない）。
    """
    if (bump := ports.open_bump()) is not None:
        reason = (
            f"組み立ての起動の前から版上げの PR #{bump['pr']}（ブランチ {bump['branch']}）が開いている。"
            "この組み立てが作ったものではないので使わない。PR を閉じるかマージしてから、このリクエストを閉じる"
        )
        return _stuck_without_pr(spec, None, NONE, batch, reason)
    # この世代の実行は、起動の前の最新の実行より後のものである（前の世代の実行を拾わない）
    body = _write_started(spec, batch, ports.latest_run())
    if body is None:
        return _moved_on("観測の後に組み立ての進みか並びが変わった")
    return _dispatch(spec, body, ports, "start")


def _launch(spec: Mapping[str, Any], started: Mapping[str, Any], bump: Mapping[str, Any], ports: Ports) -> dict[str, Any]:
    """見つけた版上げの PR の番号・ブランチ・HEAD を値にして、この世代の組み立てのプランを起動する。"""
    generation = int(started["generation"])
    launch = {
        "generation": generation,
        "batch": list(started["batch"]),
        "level": _level(started),
        "pr": bump["pr"],
        "branch": bump["branch"],
        "assembled_head": bump["head"],
    }
    ports.start_plan(launch)
    return {"ok": True, "step": "launch", "generation": generation, "pr": bump["pr"]}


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


_NOTHING_MADE: Mapping[str, Any] = {"pr": None, "branch": None, "recorded_head": None}


def _stuck_without_pr(spec: Mapping[str, Any], generation: Optional[int], expect: str, batch: list[str], reason: str) -> dict[str, Any]:
    """作った PR とブランチを持たない、組み立ての `release_stuck` を開く。"""
    body = {"kind": RELEASE_STUCK, "batch": batch, "step": ASSEMBLE, "reason": reason, **_NOTHING_MADE}
    key = _open_in(spec, generation, expect, body, "まとめたリリースの組み立てが止まった（assemble）")
    return {"ok": True, "step": "stuck", "request": key} if key is not None else _moved_on("観測の後に組み立ての進みが変わった")


def _assembled_without_pr(spec: Mapping[str, Any], started: Mapping[str, Any], other: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """この組み立てが作った版上げの PR が無い。`other` は開いているがこの組み立てのものと確かめられない版上げの PR。"""
    reason = "CD の workflow の組み立ての実行がすべて終わったのに、開いた版上げの PR が無い"
    if other is not None:
        reason = (
            f"開いている版上げの PR #{other['pr']}（ブランチ {other['branch']}）は、この組み立ての実行が作ったと確かめられないので"
            "使わない。PR を閉じるかマージしてから、このリクエストを閉じる"
        )
    return _stuck_without_pr(spec, int(started["generation"]), ASSEMBLING, list(started["batch"]), reason)


def _tell_waiting(
    spec: Mapping[str, Any], view: lane.PlanView, batch: list[str], failure: Mapping[str, Any], reason: str
) -> dict[str, Any]:
    """世代を終わらせずに、組み立てが進まないことを `reason` で知らせる。開いた知らせがあれば重ねて開かない。"""
    if (told := _open_of(view, RELEASE_WAITING)) is not None:
        return {"ok": True, "step": "waiting", "request": told.key}
    step, detail = failure.get("step"), failure.get("detail")
    body = {"kind": RELEASE_WAITING, "batch": batch, "step": step, "reason": detail}
    key = _open_in(spec, view.assemblies[-1]["generation"], ASSEMBLING, body, reason)
    return {"ok": True, "step": "waiting", "request": key} if key is not None else _moved_on("観測の後に組み立ての進みが変わった")


def give_up(spec: Mapping[str, Any], batch: Sequence[str], failure: Mapping[str, Any]) -> dict[str, Any]:
    """失敗が続いた組み立てを打ち切り、理由を載せた `release_stuck` を開く。外は呼ばない（GitHub が読めなくても人へ戻す）。

    `failure` は `advance_assembly` が返した失敗。`made`（版上げの PR・ブランチ・記録の HEAD）があれば載せ、組み直しで片付ける。

    CD の組み立てを起動した後（起動の記録か版上げの PR がある）の失敗は、プランの起動（`launch`）を除いて打ち切らず、
    `release_waiting` で知らせるだけにする。世代を終わらせると、後からできる自分の版上げの PR を次の組み立てが使えないためである。
    """
    view = _plan_view(spec)
    now = phase(view)
    wanted = list(batch)
    if view.state != lane.RUNNING or now["phase"] not in (NONE, ASSEMBLING) or now["batch"] != wanted:
        return _moved_on("組み立てを打ち切る進みでない")
    if now["phase"] == ASSEMBLING and failure.get("step") != "launch":
        if "dispatched" in view.assemblies[-1] or "made" in failure:
            step, detail = failure.get("step"), failure.get("detail")
            reason = f"まとめたリリースの組み立ての読み取りが失敗し続けている（{step}）: {detail}。打ち直しは続けるので、直れば自動で進む"
            return _tell_waiting(spec, view, wanted, failure, reason)
    generation = view.assemblies[-1]["generation"] if now["phase"] == ASSEMBLING else None
    step, detail = failure.get("step"), failure.get("detail")
    made = failure["made"] if "made" in failure else _NOTHING_MADE
    body = {"kind": RELEASE_STUCK, "batch": wanted, "step": step, "reason": detail, **made}
    key = _open_in(spec, generation, now["phase"], body, f"まとめたリリースの組み立ての失敗が続いた（{step}）: {detail}")
    return {"ok": True, "step": "stuck", "request": key} if key is not None else _moved_on("観測の後に組み立ての進みが変わった")


def _bump_made(pr: Any, branch: Any, head: Any) -> dict[str, Any]:
    return {"pr": pr, "branch": branch, "recorded_head": head}


def _plan_ended(spec: Mapping[str, Any], started: Mapping[str, Any], got: Mapping[str, Any], step: str, ports: Ports) -> dict[str, Any]:
    """終わったプランの結果から、`release_ready`（`step` が `ready`）か `release_stuck`（ほか）を開く。"""
    generation, batch = int(started["generation"]), list(started["batch"])
    made = _made_by_plan(got, ports)
    steps = got["steps"]
    if step == "ready":
        material = _step_output(steps, GATE_STEP, GATE_MATERIAL)
        shown = {
            "material_file": material["path"] if material is not None else None,
            MATERIAL_SHA256: material["file_sha256"] if material is not None else None,
            "questions_file": _step_output(steps, READING_STEP, "questions"),
            # 回答のコマンドに固定する提示の値（`ndf lanes answer` が読む）
            **{name: steps[PRESENT_STEP].get(name) for name in merge_approval.ReleaseShown._fields},
        }
        body = {"kind": RELEASE_READY, "batch": batch, **made, **shown}
        key = _open_in(spec, generation, ASSEMBLING, body, f"まとめたリリース（版上げの PR #{made['pr']}）の承認を問う")
    else:
        body = {"kind": RELEASE_STUCK, "batch": batch, "step": got.get("step"), "reason": got.get("summary"), **made}
        key = _open_in(spec, generation, ASSEMBLING, body, f"まとめたリリースの組み立てが止まった（{got.get('step')}）")
    return {"ok": True, "step": step, "request": key} if key is not None else _moved_on("観測の後に組み立ての進みが変わった")


def _tell_unlisted(spec: Mapping[str, Any], view: lane.PlanView, batch: list[str]) -> dict[str, Any]:
    """起動した組み立ての実行が、上限の秒を超えても一覧に現れないことを知らせる。"""
    detail = "起動した組み立ての実行が、CD の workflow の実行の一覧に現れない"
    reason = f"{detail}。Actions の画面で起動を確かめる。待ちは続けるので、実行が現れれば自動で進む"
    return _tell_waiting(spec, view, batch, {"step": ASSEMBLE, "detail": detail}, reason)


def _assembling_seen(started: Mapping[str, Any], ports: Ports) -> dict[str, Any]:
    """組み立て中の世代の観測（`next_assembly` の `seen` と、プランの結果 `got`・版上げの PR `bump`・使わない PR `other`）。
    外を読むのは要る分だけ。

    開いた版上げの PR は、開始の記録の `after` より後の実行が作ったもの（`bump_owner`）だけを使う。起動の記録があるのに実行が
    まだ一覧に無ければ、誰が作ったかを決めずに待つ。待ちが上限を超えたら `unlisted` にする。
    """
    got = ports.plan_result(int(started["generation"]))
    dispatched = started.get("dispatched")
    found = ports.open_bump() if got is None else None
    runs = ports.cd_runs(int(started["after"])) if got is None and (found is not None or dispatched) else []
    owner = bump_owner(str(found["created_at"]), runs) if found is not None else None
    foreign = owner == FOREIGN and bool(runs or not dispatched)
    return {
        "unsettled": False,
        "started": True,
        "plan_started": got is not None,
        "bump": found if owner == OWN else None,
        "foreign": foreign,
        "other": found if foreign else None,
        "dispatched": dispatched is not None or owner == WAIT,
        "unlisted": got is None and dispatched is not None and not runs and ports.overdue(str(dispatched["at"])),
        "runs_done": bool(runs) and all(r["status"] == RUN_COMPLETED for r in runs),
        "status": None if got is None else got.get("status"),
        "presented": got is not None and got["status"] is not None and PRESENT_STEP in got["steps"],
        "got": got,
    }


def advance_assembly(spec: Mapping[str, Any], batch: Sequence[str], ports: Ports) -> dict[str, Any]:
    """まとめたリリースの組み立てを、`next_assembly` の 1 つだけ進める（片付け・開始と起動・起動し直し・プランの起動・待ち・
    提示の用意・止まり）。

    `spec` は計画の保存先（`url`・`root`・`plan_id`）、`batch` は観測の時点の組み立ての並び。計画が動いていない・進みが組み立ての
    前か組み立て中でない・並びが変わったときは何もせずに `stale` を返す。外への呼び出しの失敗（`PortError`）は、何も書かずに
    `{"ok": False, "step": …, "detail": …}` を返す（次の観測で打ち直す）。版上げの PR が分かっている失敗は `made` も持つ。
    """
    view = _plan_view(spec)
    now = phase(view)
    wanted = list(batch)
    if view.state != lane.RUNNING or now["phase"] not in (NONE, ASSEMBLING) or now["batch"] != wanted or not wanted:
        return _moved_on("組み立てを進める進みでない")
    step = "start" if now["phase"] == NONE else ASSEMBLE
    made: Optional[dict[str, Any]] = None
    try:
        if now["phase"] == NONE:
            record = _previous(view)
            # 出し終えた版上げのブランチは `release_ready` を閉じる時に扱う。ここで残っていても消さず、止めもしない
            unsettled = record is not None and not _released(view, record) and _bump_left(record, ports)
            step = next_assembly({"unsettled": unsettled, "started": False})
            if step == CLEANUP and record is not None:
                return _cleanup_step(spec, record, wanted, ports)
            if record is not None:
                # リモートが片付いた後に残った手元（片付けのステップの失敗・人がブランチを消した場合）を消す
                _discard_local(record, ports)
            return _start(spec, wanted, ports)
        started = view.assemblies[-1]
        seen = _assembling_seen(started, ports)
        step = next_assembly(seen)
        if step == "dispatch":
            return _dispatch(spec, started, ports)
        if step == "launch":
            bump = seen["bump"]
            made = _bump_made(bump["pr"], bump["branch"], bump["head"])
            return _launch(spec, started, seen["bump"], ports)
        if step == "wait":
            return _tell_unlisted(spec, view, wanted) if seen["unlisted"] else {"ok": True, "step": "wait"}
        if not seen["plan_started"]:
            return _assembled_without_pr(spec, started, seen["other"])
        values = seen["got"]["values"]
        made = _bump_made(values.get("pr"), values.get("branch"), values.get("assembled_head"))
        return _plan_ended(spec, started, seen["got"], step, ports)
    except PortError as exc:
        failed = {"ok": False, "step": step, "detail": str(exc)}
        return failed if made is None else {**failed, "made": made}


# --- 承認の後を進める（外を呼ぶ） -------------------------------------------------------------------


@contextlib.contextmanager
def _settling(spec: Mapping[str, Any], ready: str) -> Iterator[Optional[tuple[Any, lane.PlanView, lane.Lanes]]]:
    """計画の排他の中で読み直し、`ready` の承認の後の手を進められる間だけ（接続, 計画, 順番表）を渡す。ほかは None。"""
    with _plan_conn(spec) as conn:
        lane.lock_plan(conn, spec["plan_id"])
        view, rows = lane.read_view(conn, spec["plan_id"])
        yield (conn, view, rows) if _can_settle(view, ready) else None


def _can_settle(view: lane.PlanView, ready: str) -> bool:
    now = phase(view)
    return view.state in WATCHED_STATES and now["phase"] in SETTLE_PHASES and now["ready"] == ready


def _without_result(view: lane.PlanView, batch: Sequence[str]) -> list[str]:
    """まとめたリクエストのうち、結果の記録（`release_recorded`）が無いもの。"""
    return [k for k in batch if k in view.requests and view.requests[k].release is None]


def _close_waiting(conn: Any, plan_id: str, view: lane.PlanView) -> None:
    """承認の後の手が進んだら、開いたままの `release_waiting` を閉じる。"""
    if (waiting := _open_of(view, RELEASE_WAITING)) is not None:
        table.close_request(conn, plan_id, waiting.key, "まとめたリリースが進んだ", actor=ACTOR)


def _open_settling(spec: Mapping[str, Any], ready: str, body: dict[str, Any], reason: str) -> Optional[str]:
    """承認の後の知らせを開いてキーを返す。同じ種類の開いた知らせがあれば重ねない。進みが変わっていれば書かずに None。"""
    with _settling(spec, ready) as got:
        if got is None:
            return None
        conn, view, _rows = got
        if (told := _open_of(view, body["kind"])) is not None:
            return told.key
        if body["kind"] != RELEASE_WAITING:
            _close_waiting(conn, spec["plan_id"], view)
        return table.open_request(conn, spec["plan_id"], body, reason, ACTOR)


def _merge_stuck(spec: Mapping[str, Any], ready: lane.Request, reason: str) -> dict[str, Any]:
    """承認の後のマージの止まり（`release_stuck`）を開く。閉じると、起動の記録が無効になってマージを起動し直す。"""
    kept = {k: ready.body.get(k) for k in ("batch", "pr", "branch", "recorded_head")}
    body = {"kind": RELEASE_STUCK, "step": MERGE, "reason": reason, "ready": ready.key, "generation": ready.body.get("generation"), **kept}
    key = _open_settling(spec, ready.key, body, f"承認の後のマージが止まった: {reason}")
    return {"ok": True, "step": "stuck", "request": key} if key is not None else _moved_on("観測の後にまとめたリリースの進みが変わった")


def _dispatch_merge(spec: Mapping[str, Any], ready: lane.Request, ports: Ports) -> dict[str, Any]:
    """CD の workflow を `step=merge` で起動し、起動の記録（`release_dispatched`）を書く。起動の失敗は `release_stuck` にする。"""
    # この起動の実行は、起動の前の最新の実行より後のものである（組み立ての実行を数えない）
    after = ports.latest_run()
    try:
        at = ports.dispatch({"step": MERGE, "pr": ready.body["pr"]})
    except PortError as exc:
        return _merge_stuck(spec, ready, str(exc))
    with _settling(spec, ready.key) as got:
        if got is None:
            return _moved_on("観測の後にまとめたリリースの進みが変わった")
        conn, view, _rows = got
        body = {"step": MERGE, "after": after, "at": at}
        table._append(conn, spec["plan_id"], [model.EventDraft("release_dispatched", ACTOR, ready.key, payload=body)])
        _close_waiting(conn, spec["plan_id"], view)
    return {"ok": True, "step": MERGE}


def _recorded_result(ready: lane.Request, released: Optional[Mapping[str, Any]], ports: Ports) -> dict[str, Any]:
    """`release_recorded` に載せる値。`released` はそろったリリース記録（却下なら None）。"""
    batch = list(ready.body["batch"])
    if released is None:
        return {"result": table.REJECTED, "version": None, "release": None, "batch": batch}
    version = str(released["version"])
    if errs := table.release_answer_errors(RELEASED, version):
        raise PortError(f"リリース記録のバージョン {version!r} が 1 行のリリースの識別子でない: {'; '.join(errs)}")
    store_kind, delivery = table.released_where(ports.strategy())
    done = {"result": RELEASED, "version": version, "release": str(released["release"]), "batch": batch, "store": store_kind}
    return done if delivery is None else {**done, DELIVERY: delivery}


def _record(spec: Mapping[str, Any], ready: lane.Request, done: Mapping[str, Any]) -> dict[str, Any]:
    """結果の無い各リクエストへ `release_recorded` を書き、開いたリクエストはレーンの作業へ回答を載せる（閉じない。I1）。"""
    with _settling(spec, ready.key) as got:
        if got is None:
            return _moved_on("観測の後にまとめたリリースの進みが変わった")
        conn, view, rows = got
        reason = ready.answer["reason"] if ready.answer is not None else None
        for key in _without_result(view, done["batch"]):
            table._append(conn, spec["plan_id"], [model.EventDraft("release_recorded", ACTOR, key, payload=dict(done))])
            request = view.requests[key]
            found = table.answered_row(conn, spec["plan_id"], rows, request) if request.closed is None else None
            if found is not None:
                lane.record_answer(conn, found[1], {"answer": done["result"], "request": key, "reason": reason}, ACTOR)
        _close_waiting(conn, spec["plan_id"], view)
    return {"ok": True, "step": "record", "result": done["result"]}


def _finish_release(spec: Mapping[str, Any], ready: lane.Request, step: str, leftover: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """`release_ready` を閉じる。`leftover`（削除できないブランチ）があれば、同じトランザクションで `release_leftover` を開く。"""
    with _settling(spec, ready.key) as got:
        if got is None:
            return _moved_on("観測の後にまとめたリリースの進みが変わった")
        conn, view, _rows = got
        _close_waiting(conn, spec["plan_id"], view)
        out: dict[str, Any] = {"ok": True, "step": step}
        if leftover is not None:
            reason = f"承認されなかったリリースのブランチを削除できない: {leftover['reason']}"
            out["request"] = table.open_request(conn, spec["plan_id"], leftover, reason, ACTOR)
        table.close_request(conn, spec["plan_id"], ready.key, "まとめたリリースの結果を記録した", actor=ACTOR)
    return out


def _cleanup_rejected(spec: Mapping[str, Any], ready: lane.Request, ports: Ports) -> dict[str, Any]:
    done, reason = cleanup_bump(ready.body, ports)
    if done:
        return _finish_release(spec, ready, CLEANUP)
    branch = str(ready.body.get("branch"))
    kept = {k: ready.body.get(k) for k in ("batch", "pr", "branch", "recorded_head")}
    leftover = {"kind": RELEASE_LEFTOVER, "ready": ready.key, "current_head": ports.branch_head(branch), "reason": reason, **kept}
    return _finish_release(spec, ready, CLEANUP, leftover)


def _close_released(spec: Mapping[str, Any], ready: lane.Request, ports: Ports) -> dict[str, Any]:
    """出し終えた版上げを片付けて `release_ready` を閉じる。

    `strict` の squash で閉じた PR のブランチは GitHub が消さないので、ここで消す。条件に当たらず残る場合も止めない。
    開いたままの PR は閉じない。
    """
    got = ports.pull(int(ready.body["pr"]))
    if got is not None and got["state"] != PR_OPEN:
        done, reason = cleanup_bump(ready.body, ports)
        if not done:
            log.warning("出し終えた版上げのブランチを残す", extra={"ready": ready.key, "reason": reason})
    return _finish_release(spec, ready, "close")


def _settle_seen(ready: lane.Request, to_record: bool, ports: Ports) -> dict[str, Any]:
    """承認の後の観測（`next_settle` の `seen`）と、そろったリリース記録 `released`・実行が一覧に現れない `unlisted`。
    外を読むのは要る分だけで、リリース記録は承認で結果の記録が残る間だけ読む。"""
    answer = ready.answer["result"] if ready.answer is not None else None
    dispatched = ready.dispatched
    runs: Sequence[Mapping[str, Any]] = []
    released: Optional[Mapping[str, Any]] = None
    if answer == APPROVED and to_record:
        # 実行を先に読む。逆の順では、読む間に実行が終わって記録がそろうと、止まりと読み違える
        if dispatched is not None:
            runs = ports.cd_runs(int(dispatched["after"]))
        got = ports.pull(int(ready.body["pr"]))
        # `strict` の squash で本番へ入れた版上げの PR は、マージ済みにならず閉じる。本番へ入ったかは記録の読みが確かめる
        if got is not None and got["state"] != PR_OPEN:
            released = ports.release_record(int(ready.body["pr"]))
    return {
        "open": True,
        "answer": answer,
        "dispatched": dispatched is not None,
        "landed": released is not None,
        "runs_done": bool(runs) and all(r["status"] == RUN_COMPLETED for r in runs),
        "to_record": to_record,
        "released": released,
        "unlisted": answer == APPROVED and to_record and dispatched is not None and not runs and ports.overdue(str(dispatched["at"])),
    }


def _waiting_body(ready: lane.Request, step: str, detail: str) -> dict[str, Any]:
    return {"kind": RELEASE_WAITING, "batch": list(ready.body["batch"]), "step": step, "reason": detail, "ready": ready.key}


def _tell_unlisted_merge(spec: Mapping[str, Any], ready: lane.Request) -> dict[str, Any]:
    detail = "起動したマージの実行が、CD の workflow の実行の一覧に現れない"
    reason = f"{detail}。Actions の画面で起動を確かめる。待ちは続けるので、実行が現れれば自動で進む"
    key = _open_settling(spec, ready.key, _waiting_body(ready, MERGE, detail), reason)
    return {"ok": True, "step": "waiting", "request": key} if key is not None else _moved_on("観測の後にまとめたリリースの進みが変わった")


def give_up_settle(spec: Mapping[str, Any], ready: str, failure: Mapping[str, Any]) -> dict[str, Any]:
    """失敗が続いた承認の後の手を `release_waiting` で知らせる。進みは変えず、打ち直しは続ける（マージと記録は打ち直せる）。"""
    request = _plan_view(spec).requests.get(ready)
    if request is None:
        return _moved_on("まとめたリリースの承認の質問が無い")
    step, detail = failure.get("step"), failure.get("detail")
    reason = f"承認の後のまとめたリリースが失敗し続けている（{step}）: {detail}。打ち直しは続けるので、直れば自動で進む"
    key = _open_settling(spec, ready, _waiting_body(request, str(step), str(detail)), reason)
    return {"ok": True, "step": "waiting", "request": key} if key is not None else _moved_on("観測の後にまとめたリリースの進みが変わった")


def advance_settle(spec: Mapping[str, Any], ready: str, ports: Ports) -> dict[str, Any]:
    """回答を記録したまとめたリリース（`release_ready` のキー `ready`）を、`next_settle` の 1 つだけ進める（マージの起動・待ち・
    止まり・結果の記録・クローズ・却下の後の片付け）。

    計画が動いていない・進みが回答の後でない・`ready` が違うときは何もせずに `stale` を返す。外への呼び出しの失敗
    （`PortError`）は、何も書かずに `{"ok": False, "step": …, "detail": …}` を返す（次の観測で打ち直す）。
    """
    view = _plan_view(spec)
    if not _can_settle(view, ready):
        return _moved_on("承認の後の手を進める進みでない")
    request = view.requests[ready]
    unrecorded = _without_result(view, request.body["batch"])
    step = SETTLE
    try:
        seen = _settle_seen(request, bool(unrecorded), ports)
        step = next_settle(seen)
        if step == MERGE:
            return _dispatch_merge(spec, request, ports)
        if step == "record":
            return _record(spec, request, _recorded_result(request, seen["released"], ports))
        if step == "close":
            return _close_released(spec, request, ports)
        if step == CLEANUP:
            return _cleanup_rejected(spec, request, ports)
        if step == "stuck":
            return _merge_stuck(spec, request, "CD の workflow のマージの実行がすべて終わったのに、リリース記録がそろわない")
        return _tell_unlisted_merge(spec, request) if seen["unlisted"] else {"ok": True, "step": step}
    except PortError as exc:
        return {"ok": False, "step": step, "detail": str(exc)}
