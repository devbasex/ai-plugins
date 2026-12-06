"""まとめたリリースの組み立て（`release_assemble`）と承認の後（`release_settle`）が共有する部品。

外を呼ぶ口（`Ports`・`PortError`）と、その本物（`release_ports`）も読む定数・リクエストの本文の値と PR の番号・固定の書式「番号@SHA」・
マージの起動の識別子・知らせを開いた結果・計画の接続と読み出し・出し直しの記録・前の版上げの片付け（`cleanup_bump`）を置く。
組み立てと承認の後で同じ値と処理を 2 か所に持たないためである。
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters.ci import CANCELLED
from ndf.core import approval_words, branch_strategy
from ndf.progress import lane, model, store
from ndf.progress import plan as table
from ndf.progress.lane.types import DISPATCH_ASSEMBLE

# 組み立てのプランのテンプレート（`contracts/templates/lanes-release.json`）
TEMPLATE = "lanes-release"
# 却下の後に削除できなかったブランチを知らせるリクエストの種類
RELEASE_LEFTOVER = "release_leftover"
# 起動済みの組み立ての読み取りが続けて失敗していることを知らせるリクエストの種類。進み（`phase`）は変えない
RELEASE_WAITING = "release_waiting"
APPROVED, REJECTED = approval_words.ANSWERS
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
ACTOR = model.WORKFLOW_ACTOR
# 古いテンプレートの写しの手引き。`dispatch` は起動の条件と設定を変えずに足す（r5-4）
DISPATCH_GUIDE = "release Skill の release-workflow.md の「入力 dispatch が無い写し」の手順で入力 dispatch と run-name を足してから"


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


class PortError(Exception):
    """外への呼び出し（`Ports`）に失敗した。組み立ては何も書かずに失敗を返し、次の観測で打ち直す（続けば `give_up`）。"""


class Ports(NamedTuple):
    """組み立てと承認の後が外を呼ぶ口。テストで差し替える。失敗は `PortError` で上げる。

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


# --- リクエストの本文の値と PR の番号・固定の書式 ------------------------------------------------------------


def valued(body: Mapping[str, Any], key: str, empty: Any) -> Any:
    """リクエストの本文の値。キーが無いか値が None なら `empty`。"""
    got = body.get(key)
    return empty if got is None else got


def numbers_of(request: lane.Request) -> list[int]:
    """リクエストが持つスプリントの PR の番号（`prs`。`heads` のキーも足す）。"""
    found = {int(n) for n in valued(request.body, "prs", [])} | {int(n) for n in valued(request.body, "heads", {})}
    return sorted(found)


def numbers_of_all(requests: Mapping[str, lane.Request], keys: Sequence[str]) -> list[int]:
    """リクエスト `keys` が持つスプリントの PR の番号を、重複なしの昇順で集める。"""
    return sorted({n for key in keys for n in numbers_of(requests[key])})


def pin_of(number: int, head: str) -> str:
    """スプリントの PR の固定の書式（`<番号>@<SHA>`）。CD へ渡す `prs` の 1 件。"""
    return f"{number}@{head}"


def pinned_number(pin: Any) -> int:
    """固定の書式（`<番号>@<SHA>`）の `pin` から PR の番号を読む（`pin_of` の逆）。"""
    return int(str(pin).partition("@")[0])


def started_of(view: lane.PlanView, generation: Any) -> Optional[Mapping[str, Any]]:
    """世代 `generation` の開始の記録（`release_assembly_started`）。同じ世代が複数あれば最初のもの、無ければ None。"""
    return next((a for a in view.assemblies if a["generation"] == generation), None)


def pinned_numbers(started: Optional[Mapping[str, Any]]) -> set[int]:
    """開始の記録の `prs`（`<番号>@<SHA>`）が載せた PR の番号。記録が無いか `prs` のキーが無い世代（この時点より前に書かれた世代）は空。"""
    if started is None:
        return set()
    return {pinned_number(pin) for pin in valued(started, "prs", [])}


def head_moved_reason(number: int, saved: Optional[str], now: Optional[str]) -> str:
    """スプリントの PR `number` の HEAD が、保存した `saved` から `now` へ動いた理由の文（動いたリクエストを `returned` にするときの理由）。"""
    return f"#{number} の HEAD が {saved} から {now} へ動いた"


# --- 知らせを開いた結果 -----------------------------------------------------------------------------------


def moved_on(detail: str) -> dict[str, Any]:
    return {"ok": False, "stale": True, "detail": detail}


# 知らせを開く前に進みが変わっていたときの文（組み立て・承認の後）
ASSEMBLY_MOVED = "観測の後に組み立ての進みが変わった"
SETTLE_MOVED = "観測の後にまとめたリリースの進みが変わった"


def told(step: str, key: Optional[str], moved: str) -> dict[str, Any]:
    """知らせを開いた結果。`key` が None（開く前に進みが変わった）なら、`moved` を載せた `stale` にする。"""
    return {"ok": True, "step": step, "request": key} if key is not None else moved_on(moved)


# --- 計画の接続と出し直しの記録 -------------------------------------------------------------------------------


@contextlib.contextmanager
def plan_conn(spec: Mapping[str, Any]) -> Iterator[Any]:
    """耐久ステップがステートマシンを読み書きする接続（保存先を開き、トランザクションを張る）。`run._conn` もこれを指す。"""
    with store.open_store(spec["url"], Path(spec["root"])) as st, store.transaction(st) as conn:
        yield conn


def plan_view(spec: Mapping[str, Any]) -> lane.PlanView:
    with plan_conn(spec) as conn:
        return lane.read_plan(conn, spec["plan_id"])[0]


def return_requests(conn: Any, plan_id: str, view: lane.PlanView, rows: lane.Lanes, returned: Mapping[str, str]) -> None:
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


# --- 前の版上げの片付け -----------------------------------------------------------------------------------


def discard_local(record: Mapping[str, Any], ports: Ports, *remote_heads: Optional[str]) -> str:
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
            left = discard_local(record, ports, got["head"])
            return True, " ".join(filter(None, [f"版上げの PR #{number} はマージ済みで、ブランチを削除しない", left]))
        if got is not None and got["state"] == PR_OPEN:
            ports.close_pull(int(number))
    if not branch:
        return True, "削除するブランチの記録が無い"
    now = ports.branch_head(str(branch))
    left = discard_local(record, ports, now)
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
