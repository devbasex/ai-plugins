"""まとめたリリースの組み立て（#4304 の詳細設計の「まとめたリリースの組み立て」）。

計画の記録（`lane.PlanView`）と観測の値から、まとめたリリースの進みと次の 1 つを決める。判断の関数は外を呼ばない。
進みの語は `PHASES`、組み立ての次の 1 つは `next_assembly` が返す（承認の後の次の 1 つは `release_settle.next_settle`）。

組み立てを進める `advance_assembly`・承認の後を進める `advance_settle`・片付けの `cleanup_bump` は、外への呼び出し（GitHub・git・組み立てのプラン）を `Ports` から受け、
1 回の呼び出しで次の 1 つだけを行って返る。耐久ステップが長く止まると、レーンの起動と返送も止まるためである。
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters.ci import CANCELLED
from ndf.adapters.git import GitError
from ndf.contracts import result
from ndf.core import approval_words, branch_strategy, merge_approval
from ndf.progress import command, lane, model, store
from ndf.progress.lane.types import DISPATCH_ASSEMBLE, RELEASE_STUCK
from ndf.progress import plan as table
from ndf.progress.plan import RELEASE_KIND, RELEASE_LEVELS, RELEASE_READY, RELEASED
from ndf.progress.plan.run_acts import ASSEMBLE_PHASES, SETTLE_PHASES, WATCHED

# スナップショットの `release.phase` の語
NONE, ASSEMBLING = ASSEMBLE_PHASES
READY, ANSWERED, SETTLING = SETTLE_PHASES
STUCK, LEFTOVER = "stuck", "leftover"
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
    `release_ready` のキー（止まりでは中身の `ready`）。`ready` の進みだけ、質問の間に HEAD を照らす PR がある世代か（`watched`）を持つ。
    """
    started = view.assemblies[-1] if view.assemblies else None
    batch = list(started["batch"]) if started is not None else []
    if (stuck := _open_of(view, RELEASE_STUCK)) is not None:
        return _phase(STUCK, batch, stuck.body.get("ready"))
    if (left := _open_of(view, RELEASE_LEFTOVER)) is not None:
        return _phase(LEFTOVER, batch, left.body.get("ready"))
    if (ready := _open_of(view, RELEASE_READY)) is not None:
        if ready.answer is None:
            # 質問の間に照らす PR（開始の記録の `prs`）がある世代か。無ければ観測は外へ接続しない（#5119 の I6）
            pinned = next((a.get("prs") for a in view.assemblies if a["generation"] == ready.body.get("generation")), None)
            return {**_phase(READY, batch, ready.key), WATCHED: bool(pinned)}
        done = all(view.requests[k].release is not None for k in batch if k in view.requests)
        return _phase(SETTLING if done else ANSWERED, batch, ready.key)
    if started is not None:
        ended = [r for k in (RELEASE_READY, RELEASE_STUCK) for r in _of_kind(view, k) if r.body.get("generation") == started["generation"]]
        # 並びのリクエストがすべて結果（出し直しの `returned` を含む）を持てば、その世代はもう組み立てるものが無い
        held = [view.requests[k] for k in batch if k in view.requests]
        if not ended and not (held and all(r.release is not None for r in held)):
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


def bump_owner(found: Mapping[str, Any], runs: Sequence[Mapping[str, Any]], made_by: Callable[[int], Sequence[Mapping[str, Any]]]) -> str:
    """開いた版上げの PR `found`（`Ports.open_bump` の値）が、この世代の開始より後の実行 `runs` の作ったものか（`OWN`・`WAIT`・`FOREIGN`）。

    `OWN` は、成功した実行の始まりから終わりまでの間に作られ、その実行の結果（`made_by(実行の id)`。CD が作った PR の注記）が
    PR の番号・ブランチ・HEAD のすべてで一致する PR だけである。ブランチ名の書式と作成時刻だけでは、利用者が同じ書式で作った PR と
    見分けられず、片付けで閉じてブランチを消しうるためである（Value 6・C4）。終わっていない実行があれば、決めずに `WAIT`。
    """
    wanted = (int(found["pr"]), str(found["branch"]), str(found["head"]))
    for r in runs:
        if r["conclusion"] == RUN_SUCCESS and r["created_at"] <= str(found["created_at"]) <= r["updated_at"]:
            if any((int(m["pr"]), str(m["branch"]), str(m["head"])) == wanted for m in made_by(int(r["id"]))):
                return OWN
    return WAIT if any(r["status"] != RUN_COMPLETED for r in runs) else FOREIGN


def next_assembly(seen: Mapping[str, Any]) -> str:
    """組み立ての次の 1 つ（`cleanup`・`start`・`dispatch`・`launch`・`wait`・`restart`・`ready`・`stuck`）。

    `seen` の項目: `unsettled`（前の版上げの PR かブランチの記録があり、片付いていない）・`started`（この世代の開始の記録が
    ある）・`plan_started`（この世代の組み立てのプランを起動した）・`bump`（この世代の実行が作った版上げの PR が開いている）・
    `foreign`（開いた版上げの PR が、この世代の実行の作ったものでない）・`dispatched`
    （この世代の組み立ての起動の記録がある）・`runs_done`（起動した組み立ての実行がすべて終わった）・`status`（プランの結果の
    `status`。流れている間は None）・`presented`（プランのステップ `present` の出力がある）・`moved`（実行が PR を作らずに終わった後、
    照会し直すと HEAD の動いた PR か入らなかった古いリクエストがある。あれば `restart`）。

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
        if not seen["runs_done"]:
            return "wait"
        return "restart" if seen.get("moved") else "stuck"
    if seen["status"] is None:
        return "wait"
    return "ready" if seen["status"] in PRESENTED_STATUSES and seen["presented"] else "stuck"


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
PR_OPEN, PR_MERGED, PR_CLOSED = "open", "merged", "closed"
RUN_COMPLETED, RUN_SUCCESS = "completed", "success"
# 取り消された実行の結論（事実の表 `ci-outcomes` の取り消しの区分）
RUN_CANCELLED = CANCELLED
# 観測の値（`seen`）の、組み立ての実行を起動した記録があるかのキー
DISPATCHED = "dispatched"


def dispatch_id(record: Mapping[str, Any]) -> Optional[str]:
    """起動の記録か起動の入力 `record` の、マージの起動の識別子。持たなければ None。"""
    got = record.get("dispatch")
    return None if got is None else str(got)


def takes_dispatch(inputs: frozenset[str]) -> bool:
    """CD の workflow の入力の名前 `inputs` が、マージの起動の識別子を受けるか。"""
    return "dispatch" in inputs


def with_dispatch(body: Mapping[str, Any], ident: str) -> dict[str, Any]:
    """`body` の写しに識別子 `ident` を足す（項目の名前は CD の workflow の入力と起動の記録 `release_dispatched` で同じ）。"""
    return {**body, "dispatch": ident}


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
    - `cd_runs(after)`: id が `after` より大きい（後に始まった）同じ実行の（`id`・`status`・`conclusion`・`created_at`・`updated_at`・
      `display_title`（`run-name` の値）・`html_url`）の並び。手元の時計で絞らないのは、時計が GitHub より進んでいると自分の実行が外れるためである
    - `made_by(run)`: CD の実行 `run`（id）が作った PR の `pr`・`branch`・`head` の並び（組み立てが実行の結果に残した注記。
      `ndf.values.ASSEMBLED_NOTICE`）。無ければ空
    - `overdue(at)`: 起動の記録の時刻 `at`（手元の時計）から、実行が一覧に現れるのを待つ上限の秒を超えたか
    - `open_bump()`: 開いた版上げの PR の `pr`・`branch`・`head`（見つけた時点の PR の HEAD）・`created_at`。無ければ None
    - `start_plan(launch)`: 組み立てのプランを切り離して起動する。`launch` は `generation`・`batch`・`level`（無ければ None）と、
      版上げの PR の `pr`・`branch`・`assembled_head`
    - `plan_result(generation)`: その世代のプランの結果。起動していなければ None、流れている間は `status` が None の辞書。
      終われば `status`・`step`（止まったステップ）・`summary`・`steps`（ステップ → 出力）・`values`（起動の `pr`・`branch`・`assembled_head`）
    - `parent(commit)`: コミットの親
    - `pull(number)`: PR の `state`（`open`・`closed`・`merged`）と `head`（マージ済みなら `merge_commit` も）。PR が無ければ None
    - `pulls(numbers)`: 番号ごとの PR の `state` と `head`（`pull` と同じ形。無い番号は None）。マージ済みの PR は、マージコミットが
      本番ブランチの先頭から辿れるかの `landed` も持つ。GraphQL の一括照会（`GitHub.nodes`）で
      まとめて読む。起動の前と組み直しの前にスプリントの PR を照らすので、PR の数だけ REST を打たない（CD が渡された PR を確かめるときも同じ一括照会を使う）
    - `pull_heads(numbers)`: 番号ごとの PR の `state`・`head`（マージ済みなら `merge_commit` も。無い番号は None）。`landed` を読まず、
      GraphQL の照会 1 回に並べる数の上限は `github.pull-heads-per-query`。質問の間に HEAD を照らす観測（I6）と記録の前の判定（I7）が読む
    - `close_pull(number)`: PR を閉じる
    - `branch_head(branch)`: リモートのブランチの先頭のコミット。ブランチが無ければ None
    - `delete_branch(branch, commit)`: 先頭が `commit` のときだけ、照会したリポジトリのブランチを削除する。消せなければ理由（送り先を
      確かめられない・断られた）、消せば空の文字列
    - `discard_local(branch, published)`: 書き足しの作業場所とローカルのブランチのうち、先頭が `published` に含まれ、未コミットの
      変更も追跡していないファイルも無いものを消す。残したものがあればその理由、無ければ空の文字列
    - `release_record(number)`: 本番へ入れた版上げの PR のリリースの `version` と、リリース記録の PR `release`（含めた PR のうち番号が
      最も小さいもの）。本番へ入っていないか、含めた PR のすべてがリリース記録を持つまで None
    - `strategy()`: 記録の時点のブランチ戦略の設定（`release_recorded` の保存先の種類と届け先を決める）
    - `pushed_head(branch)`: 書き足しの作業場所の HEAD。作業場所が無いか、HEAD がリモートのブランチに含まれなければ None
    - `workflow_inputs()`: 本番ブランチの先頭の CD の workflow の、`workflow_dispatch` の入力の名前（`prs` を送れるかを確かめる）
    - `reaches(commit, of)`: コミット `commit` から、コミット `of` へ辿れるか（`of` が `commit` の祖先か同じコミット）。反映のコミットから
      スプリントの PR の HEAD に辿れるかの判定（I7）に使う
    - `bundle_landed(number)`: 本番へ入ったまとめの PR `number` が入ったコミットの、代表の単位のバージョン `version`（版上げの PR と
      違い、リリース記録を持たないので、保存先から読む）と、そのコミットの設定の本番の自動の届け先 `delivery`（1 つに決まらなければ
      None）。`strict` の squash で閉じて入れた PR も読む。本番へ入っていなければ None
    - `queued_pull(number)`: `pull` の形に、マージキューに入っているか（`queued`）を足した PR（GraphQL の 1 回の照会で同時に読む）
    - `approval_lapsed(number)`: CD のマージと同じ判定（`release-steps approval-state`）で承認が今は有効でなければ、その理由の文。有効なら None
    - `on_production(commit)`: コミットが本番ブランチの先頭から辿れるか（マージ済みの承認の対象の PR が本番へ入ったかを確かめるときだけ読む）
    - `cancel_cause(run)`: 取り消された CD の実行を取り消した主体（`human`・`operational`・`unknown`。`release-steps dispatch-merge` と同じ判定）
    - `squash_landed(number)`: 閉じた PR を `strict` の squash で本番へ入れたか（正規のコミットがあるか）。承認の後の観測が、閉じた承認の
      対象の PR の反映を確かめるときだけ読む（組み立てと片付けの照会を重くしない）
    - `dequeued_after(number, at)`: 時刻 `at` より後に、マージキューが PR を外したか（マージで外れたものは数えない）
    - `now()`: 手元の時計の今（ISO 8601 の UTC）。マージの起動の記録を、起動の要求を送る前に書くために使う
    - `new_dispatch()`: マージの起動ごとに新しく作る識別子（CD の入力 `dispatch` と起動の記録の `dispatch`）
    """

    dispatch: Callable[[Mapping[str, Any]], str]
    latest_run: Callable[[], int]
    cd_runs: Callable[[int], Sequence[Mapping[str, Any]]]
    made_by: Callable[[int], Sequence[Mapping[str, Any]]]
    overdue: Callable[[str], bool]
    open_bump: Callable[[], Optional[Mapping[str, Any]]]
    start_plan: Callable[[Mapping[str, Any]], None]
    plan_result: Callable[[int], Optional[Mapping[str, Any]]]
    parent: Callable[[str], Optional[str]]
    pull: Callable[[int], Optional[Mapping[str, Any]]]
    pulls: Callable[[Sequence[int]], Mapping[int, Optional[Mapping[str, Any]]]]
    pull_heads: Callable[[Sequence[int]], Mapping[int, Optional[Mapping[str, Any]]]]
    close_pull: Callable[[int], None]
    branch_head: Callable[[str], Optional[str]]
    delete_branch: Callable[[str, str], str]
    discard_local: Callable[[str, Sequence[str]], str]
    pushed_head: Callable[[str], Optional[str]]
    release_record: Callable[[int], Optional[Mapping[str, Any]]]
    strategy: Callable[[], Optional[branch_strategy.Strategy]]
    workflow_inputs: Callable[[], frozenset[str]]
    reaches: Callable[[str, str], bool]
    bundle_landed: Callable[[int], Optional[Mapping[str, Any]]]
    queued_pull: Callable[[int], Optional[Mapping[str, Any]]]
    approval_lapsed: Callable[[int], Optional[str]]
    squash_landed: Callable[[int], bool]
    on_production: Callable[[str], bool]
    cancel_cause: Callable[[int], str]
    dequeued_after: Callable[[int, str], bool]
    now: Callable[[], str]
    new_dispatch: Callable[[], str]


class Bundle(NamedTuple):
    """起動の前に PR を照会して分けた結果。`prs` は起動の入力に載せる `<番号>@<SHA>`、`returned` は出し直させるリクエストと理由、
    `kept` は組み立てに残すリクエスト。"""

    prs: tuple[str, ...]
    returned: dict[str, str]
    kept: tuple[str, ...]


def valued(body: Mapping[str, Any], key: str, empty: Any) -> Any:
    """リクエストの本文の値。キーが無いか値が None なら `empty`。"""
    got = body.get(key)
    return empty if got is None else got


def numbers_of(request: lane.Request) -> list[int]:
    """リクエストが持つスプリントの PR の番号（`prs`。`heads` のキーも足す）。"""
    found = {int(n) for n in valued(request.body, "prs", [])} | {int(n) for n in valued(request.body, "heads", {})}
    return sorted(found)


def _numbers_of_all(requests: Mapping[str, lane.Request], keys: Sequence[str]) -> list[int]:
    """リクエスト `keys` が持つスプリントの PR の番号を、重複なしの昇順で集める。"""
    return sorted({n for key in keys for n in numbers_of(requests[key])})


def pin_of(number: int, head: str) -> str:
    """スプリントの PR の固定の書式（`<番号>@<SHA>`）。CD へ渡す `prs` の 1 件。"""
    return f"{number}@{head}"


def pinned_number(pin: Any) -> int:
    """固定の書式（`<番号>@<SHA>`）の `pin` から PR の番号を読む（`pin_of` の逆）。"""
    return int(str(pin).partition("@")[0])


def bundle_of(requests: Mapping[str, lane.Request], batch: Sequence[str], pulls: Mapping[int, Optional[Mapping[str, Any]]]) -> Bundle:
    """照会した PR の状態と HEAD から、出し直させるリクエスト・`prs`・残すリクエストを分ける（I2）。

    本番ブランチへ入ったマージ済みの PR（`landed`。マージコミットが本番ブランチの先頭から辿れる）は `prs` に入れない。マージ済みでも
    本番ブランチから辿れない PR（本番以外へマージされた）は、組み立てから黙って落とさず、理由を付けてそのリクエストを `returned` にする
    （CD の `pull_pins.pin_pulls` と同じ判定）。未マージの PR を持つリクエストは、保存した HEAD（`heads`）と今の HEAD が同じ PR だけを
    `prs` に入れ、1 つでも違うか、`heads` を持たなければ、そのリクエストを `returned` にする。
    """
    prs: list[str] = []
    returned: dict[str, str] = {}
    for key in batch:
        request = requests[key]
        heads = valued(request.body, "heads", {})
        pins: list[str] = []
        for number in numbers_of(request):
            got = pulls.get(number)
            if got is not None and got["state"] == PR_MERGED and got.get("landed"):
                continue
            why = _unpinnable(number, got, heads.get(str(number)))
            if why is not None:
                returned[key] = why
                break
            pins.append(pin_of(number, heads[str(number)]))
        else:
            prs.extend(p for p in pins if p not in prs)
    return Bundle(tuple(prs), returned, tuple(k for k in batch if k not in returned))


def _unpinnable(number: int, got: Optional[Mapping[str, Any]], saved: Optional[str]) -> Optional[str]:
    """本番ブランチへ入っていない PR `number` を、保存した HEAD `saved` で組めない理由。組めれば None。"""
    if got is not None and got["state"] == PR_MERGED:
        return f"#{number} はマージ済みだが、本番ブランチの先頭から辿れない（本番ブランチ以外へマージされた）"
    if saved is None:
        return "HEAD を保存していないリクエストで、未マージの PR を組めない"
    now = None if got is None else got["head"]
    if got is None or got["state"] != PR_OPEN or now != saved:
        return head_moved_reason(number, saved, now)
    return None


def head_moved_reason(number: int, saved: Optional[str], now: Optional[str]) -> str:
    """スプリントの PR `number` の HEAD が、保存した `saved` から `now` へ動いた理由の文（動いたリクエストを `returned` にするときの理由）。"""
    return f"#{number} の HEAD が {saved} から {now} へ動いた"


def _sprint_pulls(requests: Mapping[str, lane.Request], batch: Sequence[str], ports: "Ports") -> dict[int, Optional[Mapping[str, Any]]]:
    """まとめたリクエストのスプリントの PR を、1 回の一括照会（`Ports.pulls`）で読む。PR が無ければ照会しない。"""
    numbers = _numbers_of_all(requests, batch)
    if not numbers:
        return {}
    got = ports.pulls(numbers)
    return {n: got.get(n) for n in numbers}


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
    refused = ports.delete_branch(branch, str(recorded))
    if refused:
        return False, f"ブランチ {branch} を削除できない: {refused}"
    return True, f"ブランチ {branch} を削除した"


@contextlib.contextmanager
def _plan_conn(spec: Mapping[str, Any]) -> Iterator[Any]:
    """耐久ステップがステートマシンを読み書きする接続（保存先を開き、トランザクションを張る）。`run._conn` もこれを指す。"""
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


def _open_in(
    spec: Mapping[str, Any],
    generation: Optional[int],
    expect: str,
    body: dict[str, Any],
    reason: str,
    returned: Optional[Mapping[str, str]] = None,
) -> Optional[str]:
    """進みが `expect` のままならリクエストを開いてキーを返す。観測の後に進みが変わっていれば書かずに None。

    ほかの種類を開くときは組み立てが進んだので、開いたままの `release_waiting` を閉じる。`returned`（出し直させるリクエストと理由）が
    あれば、同じ排他の中で先に書く。残りの起動を止めても、HEAD が動いたレーンの出し直しは止めないためである。
    """
    with _plan_conn(spec) as conn:
        lane.lock_plan(conn, spec["plan_id"])
        # レーンの順番表の行は、出し直しの回答を載せるときだけ読む
        view, rows = lane.read_view(conn, spec["plan_id"]) if returned else (lane.read_plan(conn, spec["plan_id"])[0], {})
        started = view.assemblies[-1]["generation"] if view.assemblies else None
        if view.state != lane.RUNNING or phase(view)["phase"] != expect or (generation is not None and started != generation):
            return None
        if returned:
            _return_requests(conn, spec["plan_id"], view, rows, returned)
        if body["kind"] != RELEASE_WAITING and (waiting := _open_of(view, RELEASE_WAITING)) is not None:
            table.close_request(conn, spec["plan_id"], waiting.key, "組み立てが進んだ", actor=ACTOR)
        return table.open_request(conn, spec["plan_id"], {**body, "generation": generation}, reason, ACTOR)


def _return_requests(conn: Any, plan_id: str, view: lane.PlanView, rows: lane.Lanes, returned: Mapping[str, str]) -> None:
    """リクエストごとに `release_recorded`（`result` が `returned`・`reason`）を書き、開いたリクエストはレーンの作業へ回答 `returned` を載せる。

    結果の無いリクエストにだけ書く（同じ観測の打ち直しで重ねない）。レーンは `returned` を受けて新しい HEAD でリクエストを出し直す。
    """
    for key, reason in returned.items():
        request = view.requests[key]
        if request.release is not None:
            continue
        body = {"result": table.RETURNED, "reason": reason, "batch": [key]}
        table._append(conn, plan_id, [model.EventDraft("release_recorded", ACTOR, key, payload=body)])
        found = table.answered_row(conn, plan_id, rows, request) if request.closed is None else None
        if found is not None:
            lane.record_answer(conn, found[1], {"answer": table.RETURNED, "request": key, "reason": reason}, ACTOR)


def _append_generation(
    conn: Any, plan_id: str, view: lane.PlanView, rows: lane.Lanes, after: int, bundle: Bundle
) -> Optional[dict[str, Any]]:
    """排他の中で呼ぶ。`bundle.returned` を書き、`bundle.kept` が空でなければ、次の世代の開始の記録を同じトランザクションで追記して返す。

    開始の記録は並びに `bundle.kept`、中身の `prs` に `bundle.prs`（空でも必ずキーを持つ。キーの無い記録はこのバージョンより前の世代）を持つ。
    進みと世代の確かめは呼び手が排他の中で済ませる。
    """
    _return_requests(conn, plan_id, view, rows, bundle.returned)
    if not bundle.kept:
        return None
    generation = len(view.assemblies) + 1
    batch = list(bundle.kept)
    level = level_of(view, batch)
    body = {"generation": generation, "batch": batch, "level": "" if level is None else level, "after": after, "prs": list(bundle.prs)}
    table._append(conn, plan_id, [model.EventDraft("release_assembly_started", ACTOR, str(generation), payload=body)])
    return body


class _Wrote(NamedTuple):
    """排他の中で書き終えた結果。`started` は書いた開始の記録で、並びが空（すべて出し直し）なら None。"""

    started: Optional[dict[str, Any]]


def _write_started(spec: Mapping[str, Any], batch: list[str], after: int, bundle: Bundle) -> Optional[_Wrote]:
    """組み立ての開始の記録（`release_assembly_started`）と出し直しの記録を書く。観測の後に進みか並びが変わっていれば None。"""
    with _plan_conn(spec) as conn:
        lane.lock_plan(conn, spec["plan_id"])
        view, rows = lane.read_view(conn, spec["plan_id"])
        now = phase(view)
        if view.state != lane.RUNNING or now["phase"] != NONE or now["batch"] != batch:
            return None
        return _Wrote(_append_generation(conn, spec["plan_id"], view, rows, after, bundle))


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


# 古いテンプレートの写しの手引き（止めるときの理由に添え、足りない入力はまとめて示す。r6-6）。`dispatch` は起動の条件と設定を変えずに足す（r5-4）
WORKFLOW_GUIDE = "release Skill の release-workflow.md（テンプレートは assets/workflows/ndf-release.yml）"
DISPATCH_GUIDE = "release Skill の release-workflow.md の「入力 dispatch が無い写し」の手順で入力 dispatch と run-name を足してから"
PRS_INPUT = "prs"


def _blocker(bundle: Bundle, ports: Ports, before_start: bool) -> Optional[str]:
    """残すリクエスト（`bundle.kept`）で組み立てを起動できない理由（起動できるか、残りが無ければ None）。

    起動の条件は残りの起動だけに課し、出し直し（`bundle.returned`）には課さない。呼び手は理由があっても `returned` を書く。
    残りが無ければ起動しないので、外を読まない。`before_start` なら、起動の前から開いている版上げの PR も確かめる。
    `prs` を付けるときのブランチ戦略の対象外は、外を読まずに先に止める。workflow の定義（Contents API）は 1 回だけ読み、入力 `dispatch`（無ければ承認を
    求める前に止める）と `prs` を確かめる。全 PR が本番に入っていても読むのは承認の後まで不足に気づけないためで、開始と組み直しに 1 回ずつ（r5-3）。
    """
    if not bundle.kept:
        return None
    if before_start and (bump := ports.open_bump()) is not None:
        return (
            f"組み立ての起動の前から版上げの PR #{bump['pr']}（ブランチ {bump['branch']}）が開いている。"
            "この組み立てが作ったものではないので使わない。PR を閉じるかマージしてから、このリクエストを閉じる"
        )
    strategy = ports.strategy() if bundle.prs else None
    why = ("ブランチ戦略の設定を読めない" if strategy is None else branch_strategy.bundle_unsupported(strategy)) if bundle.prs else None
    if why is not None:
        return (
            f"{why}。この設定では、スプリントの PR をプロジェクトで定めた承認とマージの手順で先にマージしてから、このリクエストを閉じる"
            "（リリース承認ゲートの回答を待たずに本番ブランチへマージしない）"
        )
    inputs = ports.workflow_inputs()
    missing = ([] if takes_dispatch(inputs) else ["dispatch"]) + ([PRS_INPUT] if bundle.prs and PRS_INPUT not in inputs else [])
    if not missing:
        return None
    sections = "".join(f"「入力 {n} が無い写し」" for n in missing)
    return (
        f"本番ブランチの CD の workflow が入力 {'・'.join(missing)} を持たない（古いテンプレートの写し）。{WORKFLOW_GUIDE} の {sections} の手順で"
        "足りない入力をすべて足し、本番ブランチへ入れてから、このリクエストを閉じる"
    )


def _stuck_returning(spec: Mapping[str, Any], bundle: Bundle, generation: Optional[int], expect: str, why: str) -> dict[str, Any]:
    """残りの起動を止める `release_stuck`（並びは残すリクエスト）を開き、同じ排他の中で出し直しも書く。

    出し直しがあるときだけ、結果に `returned`（書いたリクエストのキー）を足す。無ければ、ほかの止まりと同じ形のまま返す。
    """
    got = _stuck_without_pr(spec, generation, expect, list(bundle.kept), why, bundle.returned)
    return {**got, table.RETURNED: sorted(bundle.returned)} if got.get("ok") and bundle.returned else got


def _dispatch(
    spec: Mapping[str, Any],
    started: Mapping[str, Any],
    ports: Ports,
    step: str = "dispatch",
    requests: Optional[Mapping[str, lane.Request]] = None,
) -> dict[str, Any]:
    """CD の workflow を `step=assemble` で起動し、起動の記録を書く。桁は開始の記録の値（無ければ workflow の既定）。

    開始の記録の `prs` が空でなければ、入力 `prs` に空白でつないで載せる。`prs` のキーを持たない世代（このバージョンより前に書かれ、まだ起動して
    いない）は、そのまま起動せず、今の PR で分け直して次の世代として書いてから起動する（`requests` を渡されたときだけ）。
    """
    if "prs" not in started and requests is not None:
        return _regenerate(spec, started, ports, requests)
    generation = int(started["generation"])
    joined = " ".join(valued(started, "prs", []))
    at = ports.dispatch({"step": ASSEMBLE, "level": _level(started), "prs": joined if joined != "" else None})
    if not _write_dispatched(spec, generation, at):
        return _moved_on("観測の後に組み立ての進みが変わった")
    return {"ok": True, "step": step, "generation": generation}


def _regenerate(spec: Mapping[str, Any], started: Mapping[str, Any], ports: Ports, requests: Mapping[str, lane.Request]) -> dict[str, Any]:
    """`prs` のキーを持たない未起動の世代を、新しい組み立ての始まりと同じ照会と確かめを通して、次の世代として起動する。"""
    batch = list(started["batch"])
    bundle = bundle_of(requests, batch, _sprint_pulls(requests, batch, ports))
    return _rebuild_ended(spec, started, bundle, ports)


def _reassemble(spec: Mapping[str, Any], started: Mapping[str, Any], bundle: Bundle, ports: Ports) -> dict[str, Any]:
    """`returned` と次の世代の開始の記録を同じトランザクションで書き、次の世代を起動する。

    進みが組み立て中で、最新の世代が `started` と同じときだけ書く。違えば何も書かずに `stale`。残りが空なら `returned` だけを書き、
    起動しないので CD の実行の一覧（`latest_run`）も読まない。
    """
    after = ports.latest_run() if bundle.kept else 0
    with _plan_conn(spec) as conn:
        lane.lock_plan(conn, spec["plan_id"])
        view, rows = lane.read_view(conn, spec["plan_id"])
        if view.state != lane.RUNNING or phase(view)["phase"] != ASSEMBLING or view.assemblies[-1]["generation"] != started["generation"]:
            return _moved_on("観測の後に組み立ての進みか世代が変わった")
        body = _append_generation(conn, spec["plan_id"], view, rows, after, bundle)
    if body is None:
        return {"ok": True, "step": "restart", table.RETURNED: sorted(bundle.returned)}
    return _dispatch(spec, body, ports, "restart")


def _rebuild_ended(spec: Mapping[str, Any], started: Mapping[str, Any], bundle: Bundle, ports: Ports) -> dict[str, Any]:
    """組み立ての実行が PR を作らずに終わった世代を、動いた PR のリクエストへ `returned` を書いて、残りで次の世代として組み直す。

    `bundle` は終わった実行を見つけた観測の照会の結果（`_assembling_seen`。同じ呼び出しの中で照会し直さない）。
    `_write_started` は呼ばない（進みが `none` でないと次の世代を書かない）。
    """
    why = _blocker(bundle, ports, before_start=False)
    if why is not None:
        return _stuck_returning(spec, bundle, int(started["generation"]), ASSEMBLING, why)
    return _reassemble(spec, started, bundle, ports)


def _start(spec: Mapping[str, Any], batch: list[str], requests: Mapping[str, lane.Request], ports: Ports) -> dict[str, Any]:
    """PR を照会して分け、開始の記録を書き、その世代の組み立てを CD の workflow で起動する。起動に失敗しても開始の記録は残る（次は `dispatch`）。

    HEAD が動いた PR のリクエストは `returned` にして外し、それだけでは `release_stuck` を開かない（I2）。照会は一括で 1 回で、同じ結果から
    main に入った PR を `prs` から外す。残りを起動できない（`_blocker`。起動の前から開いている版上げの PR・`prs` を送れない設定や
    workflow）ときは、`returned` を書いたうえで残りの `release_stuck` を開く。開いている PR はこの計画が作ったものではないので、
    採りも片付けもしない（中身に PR とブランチを持たせない）。残りが無ければ、`returned` だけを書き、外を読まない。
    """
    bundle = bundle_of(requests, batch, _sprint_pulls(requests, batch, ports))
    why = _blocker(bundle, ports, before_start=True)
    if why is not None:
        return _stuck_returning(spec, bundle, None, NONE, why)
    # この世代の実行は、起動の前の最新の実行より後のものである（前の世代の実行を拾わない）。起動しないなら一覧を読まない
    wrote = _write_started(spec, batch, ports.latest_run() if bundle.kept else 0, bundle)
    if wrote is None:
        return _moved_on("観測の後に組み立ての進みか並びが変わった")
    if wrote.started is None:
        return {"ok": True, "step": "start", table.RETURNED: sorted(bundle.returned)}
    return _dispatch(spec, wrote.started, ports, "start")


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


# 知らせを開く前に進みが変わっていたときの文（組み立て・承認の後）
_ASSEMBLY_MOVED = "観測の後に組み立ての進みが変わった"
_SETTLE_MOVED = "観測の後にまとめたリリースの進みが変わった"


def _told(step: str, key: Optional[str], moved: str) -> dict[str, Any]:
    """知らせを開いた結果。`key` が None（開く前に進みが変わった）なら、`moved` を載せた `stale` にする。"""
    return {"ok": True, "step": step, "request": key} if key is not None else _moved_on(moved)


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
    return _told(CLEANUP, key, _ASSEMBLY_MOVED)


_NOTHING_MADE: Mapping[str, Any] = {"pr": None, "branch": None, "recorded_head": None}


def _stuck_without_pr(
    spec: Mapping[str, Any],
    generation: Optional[int],
    expect: str,
    batch: list[str],
    reason: str,
    returned: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """作った PR とブランチを持たない、組み立ての `release_stuck` を開く。`returned` は同じ排他の中で書く出し直し。"""
    body = {"kind": RELEASE_STUCK, "batch": batch, "step": ASSEMBLE, "reason": reason, **_NOTHING_MADE}
    key = _open_in(spec, generation, expect, body, "まとめたリリースの組み立てが止まった（assemble）", returned)
    return _told("stuck", key, _ASSEMBLY_MOVED)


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
    return _told("waiting", key, _ASSEMBLY_MOVED)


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
    return _told("stuck", key, _ASSEMBLY_MOVED)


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
    return _told(step, key, _ASSEMBLY_MOVED)


def _tell_unlisted(spec: Mapping[str, Any], view: lane.PlanView, batch: list[str]) -> dict[str, Any]:
    """起動した組み立ての実行が、上限の秒を超えても一覧に現れないことを知らせる。"""
    detail = "起動した組み立ての実行が、CD の workflow の実行の一覧に現れない"
    reason = f"{detail}。Actions の画面で起動を確かめる。待ちは続けるので、実行が現れれば自動で進む"
    return _tell_waiting(spec, view, batch, {"step": ASSEMBLE, "detail": detail}, reason)


def _bundle_sent(branch: str, started: Mapping[str, Any]) -> bool:
    """まとめの PR のブランチなら、その番号がこの世代の起動で渡した PR（開始の記録の `prs`）にすべて含まれるか。版上げの PR のブランチは真。

    CD はまとめの PR のブランチ名を、渡された PR のうち入れたものの番号から決め、同じ名前のブランチが既にあれば作らずに止まる。
    番号が渡した PR に収まらないブランチは、ブランチ名の書式と作成時刻が合っても CD の成果と確かめられないので、利用者の作業として
    採らず、片付けもしない（`release_stuck` で人へ知らせる）。
    """
    numbers = branch_strategy.bundle_numbers(branch)
    if numbers is None:
        return True
    sent = {pinned_number(p) for p in valued(started, "prs", [])}
    return set(numbers) <= sent


def _assembling_seen(started: Mapping[str, Any], ports: Ports, requests: Optional[Mapping[str, lane.Request]] = None) -> dict[str, Any]:
    """組み立て中の世代の観測（`next_assembly` の `seen` と、プランの結果 `got`・版上げの PR `bump`・使わない PR `other`）。
    外を読むのは要る分だけ。

    開いた版上げの PR は、開始の記録の `after` より後の実行が作ったと実行の結果で確かめたもの（`bump_owner`）だけを使う。起動の記録があるのに実行が
    まだ一覧に無ければ、誰が作ったかを決めずに待つ。待ちが上限を超えたら `unlisted` にする。
    """
    got = ports.plan_result(int(started["generation"]))
    dispatched = started.get("dispatched")
    found = ports.open_bump() if got is None else None
    runs = ports.cd_runs(int(started["after"])) if got is None and (found is not None or dispatched) else []
    owner = None
    if found is not None:
        owner = FOREIGN if not _bundle_sent(str(found["branch"]), started) else bump_owner(found, runs, ports.made_by)
    foreign = owner == FOREIGN and bool(runs or not dispatched)
    runs_done = bool(runs) and all(r["status"] == RUN_COMPLETED for r in runs)
    # 実行がすべて終わって、版上げの PR もまとめの PR も無いときだけ照会し直す（動いた PR か入らなかった古いリクエストが原因かを見る）
    bundle = None
    if got is None and found is None and runs_done and requests is not None:
        batch = list(started["batch"])
        bundle = bundle_of(requests, batch, _sprint_pulls(requests, batch, ports))
    return {
        "unsettled": False,
        "started": True,
        "plan_started": got is not None,
        "bump": found if owner == OWN else None,
        "foreign": foreign,
        "other": found if foreign else None,
        "dispatched": dispatched is not None or owner == WAIT,
        "unlisted": got is None and dispatched is not None and not runs and ports.overdue(str(dispatched["at"])),
        "runs_done": runs_done,
        "moved": bundle is not None and bool(bundle.returned),
        "bundle": bundle,
        "status": None if got is None else got.get("status"),
        "presented": got is not None and got["status"] is not None and PRESENT_STEP in got["steps"],
        "got": got,
    }


def _begin(spec: Mapping[str, Any], view: lane.PlanView, wanted: list[str], ports: Ports) -> dict[str, Any]:
    """進みが `none`（組み立ての前）の 1 つ: 前の版上げのブランチの片付け、無ければ開始と起動。失敗は何も書かずに返す。"""
    step = "start"
    try:
        record = _previous(view)
        # 出し終えた版上げのブランチは `release_ready` を閉じる時に扱う。ここで残っていても消さず、止めもしない
        unsettled = record is not None and not _released(view, record) and _bump_left(record, ports)
        step = next_assembly({"unsettled": unsettled, "started": False})
        if step == CLEANUP and record is not None:
            return _cleanup_step(spec, record, wanted, ports)
        if record is not None:
            # リモートが片付いた後に残った手元（片付けのステップの失敗・人がブランチを消した場合）を消す
            _discard_local(record, ports)
        return _start(spec, wanted, view.requests, ports)
    except PortError as exc:
        return {"ok": False, "step": step, "detail": str(exc)}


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
    if now["phase"] == NONE:
        return _begin(spec, view, wanted, ports)
    step = ASSEMBLE
    made: Optional[dict[str, Any]] = None
    try:
        started = view.assemblies[-1]
        seen = _assembling_seen(started, ports, view.requests)
        step = next_assembly(seen)
        if step == "dispatch":
            return _dispatch(spec, started, ports, requests=view.requests)
        if step == "launch":
            bump = seen["bump"]
            made = _bump_made(bump["pr"], bump["branch"], bump["head"])
            return _launch(spec, started, seen["bump"], ports)
        if step == "wait":
            return _tell_unlisted(spec, view, wanted) if seen["unlisted"] else {"ok": True, "step": "wait"}
        if step == "restart":
            return _rebuild_ended(spec, started, seen["bundle"], ports)
        if not seen["plan_started"]:
            return _assembled_without_pr(spec, started, seen["other"])
        values = seen["got"]["values"]
        made = _bump_made(values.get("pr"), values.get("branch"), values.get("assembled_head"))
        return _plan_ended(spec, started, seen["got"], step, ports)
    except PortError as exc:
        failed = {"ok": False, "step": step, "detail": str(exc)}
        return failed if made is None else {**failed, "made": made}


# --- 承認の後を進める（外を呼ぶ） -------------------------------------------------------------------
