"""まとめたリリースの承認の後（#4304 の詳細設計の「まとめたリリースの組み立て」）。

承認の後の手（マージの起動・結果の記録・却下の後の片付け）を、外への呼び出しを `release_shared.Ports` から受けて 1 周に 1 つ進める
（`advance_settle`）。進みの語と判断の関数は `release_assemble`、組み立てと共有する部品（外を呼ぶ口・定数・計画の接続・出し直しの記録・
片付け）は `release_shared` が持つ。
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Collection, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters.ci import CANCELLED
from ndf.contracts import limits
from ndf.contracts.worker_kinds import DELIVERY
from ndf.core import branch_strategy
from ndf.core.release_approval import OPERATIONAL
from ndf.progress import lane, model, store
from ndf.progress import plan as table
from ndf.progress.lane.types import RELEASE_STUCK, RESUMED, RESUMED_RUN
from ndf.progress.plan import RELEASED
from ndf.progress.plan import keep_decide
from ndf.progress.plan import release_assemble as ra
from ndf.progress.plan import release_shared as shared
from ndf.progress.plan.run_acts import SETTLE_PHASES
from ndf.progress.plan.run_decide import WATCHED_STATES


# 取り消された実行の結論（事実の表 `ci-outcomes` の取り消しの区分）
RUN_CANCELLED = CANCELLED
# 古いテンプレートの写しに入力 `dispatch` が無いときの手引き（`release_assemble.WORKFLOW_GUIDE` と並べて示す。r5-4）
DISPATCH_GUIDE = "release Skill の release-workflow.md の「入力 dispatch が無い写し」の手順で入力 dispatch と run-name を足してから"
# 観測から排他の中の読み直しまでの間に、まとめたリリースの進みが変わったときの理由
SETTLE_MOVED = "観測の後にまとめたリリースの進みが変わった"


def dispatch_id(record: Mapping[str, Any]) -> Optional[str]:
    """起動の記録か起動の入力 `record` の、マージの起動の識別子。持たなければ None。"""
    got = record.get(ra.DISPATCH_INPUT)
    return None if got is None else str(got)


def with_dispatch(body: Mapping[str, Any], ident: str) -> dict[str, Any]:
    """`body` の写しに識別子 `ident` を足す（項目の名前は CD の workflow の入力と起動の記録 `release_dispatched` で同じ）。"""
    return {**body, ra.DISPATCH_INPUT: ident}


def next_settle(seen: Mapping[str, Any]) -> str:
    """承認の質問の間と承認の後の次の 1 つ（`withdraw`・`merge`・`wait`・`stuck`・`record`・`close`・`cleanup`・`done`）。

    `seen` の項目: `open`（`release_ready` が開いている）・`answer`（回答の語。記録が無ければ None）・`dispatched`（有効な
    `release_dispatched` がある）・`landed`（承認の対象の PR が本番へ入ったか。`landing` の語）・`recordable`（結果の記録の材料が
    そろった。版上げの PR ではリリース記録、まとめの PR では PR が入ったコミットのバージョン）・`run_state`（起動の状態。`dispatch_state`
    の語）・`post_done`（結び付けた実行が成功で終わり、後処理が済んだ）・`to_record`（`release_recorded` の無いリクエストがある）・
    `moved`（まとめたスプリントの PR の HEAD が保存した `heads` と違うリクエストと理由）・`stale`（承認の対象の PR の HEAD が承認した
    HEAD と違うか、実行し直しの候補で CD と同じ承認の判定が承認でない）・`lapse`（後者のときの判定の理由の文。無ければ None）・`dequeued`（起動の後にマージキューが PR を外した）・`closed`（承認の対象の PR が反映の証跡無しに閉じた）・
    `attempts`（打ったマージの起動の回数）・`limit`（実行し直しの上限）・`entered`（承認の対象の PR がもう開いていない）・`cancelled_run`
    （結び付けた最後の実行を人か確かめられない主体が取り消していれば、その実行の id。無ければ None）。

    反映（`landed`）と後処理（`post_done`）は別に判定し、3 つ（反映・記録の材料・後処理）がそろったときだけ記録へ進む。CD は戻す処理の前に
    リリース記録を書くので、記録がそろっても後処理が済んだ証拠にならないためである（#5119 の決定 6）。反映と後処理の成功を観測した後は、
    実行し直しも止まりも選ばずに記録の材料だけを待つ。一時的な失敗は上限まで `merge` を実行し直し、上限は実行が終わってから判定する。
    人へ戻す（`stuck`）のは、上限・証跡が古い・キューからの除外・反映の無いクローズ・人による取り消しだけである。HEAD が動いたときは、
    質問の間・マージの起動の前・安全に実行し直せる候補（`retryable`）でだけ取り下げる（I6）。回答の記録が無い間は、マージへも記録へも
    進まない（I10）。起動の記録は起動の要求の前に書くので、起動の記録の無いまま開いていない PR は、ほかの手で入れたか人が閉じたもので
    ある。そこへはマージを起動せず、本番へ入っていれば、結び付ける実行が無いので後処理も判定せずに記録の材料を待つ（#5119 の r1-4・r3-7）。
    本番へ入らないまま開いていない PR（`unreachable`）は、起動の記録の有無によらず止める（PR 5319 の r1-5）。
    """
    if not seen["open"]:
        return "done"
    answer, landed = seen["answer"], seen["landed"]
    if seen.get("moved") and answer in (None, shared.APPROVED) and landed != LANDED and (not seen[ra.DISPATCHED] or retryable(seen)):
        return "withdraw"
    if answer not in (shared.APPROVED, shared.REJECTED):
        return "wait"
    complete = landed == LANDED and seen["recordable"] and (seen["post_done"] or not seen[ra.DISPATCHED])
    if seen["to_record"]:
        if answer == shared.REJECTED or complete:
            return "record"
    else:
        return "close" if answer == shared.APPROVED else "cleanup"
    return _after_dispatch(seen)


def _after_dispatch(seen: Mapping[str, Any]) -> str:
    """承認され、結果の記録へ進めないときの次の 1 つ（起動・待ち・止まり・実行し直し）。"""
    landed = seen["landed"]
    if seen.get("unreachable"):
        # PR が本番へ入らずに開いていない。起動の前でも後でも、再開の前でも後でも、待たずに理由を知らせる（r10-1・PR 5319 の r1-5）
        return "stuck"
    if not seen[ra.DISPATCHED]:
        return "wait" if seen["entered"] else shared.MERGE
    if seen["run_state"] == UNLINKED:
        # 前のバージョンの起動は、開いた PR をキューが処理している間だけ待つ。本番の外へのマージなど、反映を確かめられない状態では
        # 待ち続けずに人へ戻す（r9-3・r9-4）
        return "wait" if landed == UNKNOWN and not seen["entered"] else "stuck"
    if seen["run_state"] == RUNNING or landed == UNKNOWN:
        return "wait"
    if landed == LANDED and seen["post_done"]:
        # 本番へ入り、後処理も成功した。記録の材料（リリース記録など）の反映を待つだけで、CD を実行し直さず人も呼ばない
        return "wait"
    if _returns_to_person(seen) or seen["attempts"] >= seen["limit"]:
        return "stuck"
    return shared.MERGE if seen["run_state"] in (DONE, UNSENT) else "wait"


def _returns_to_person(seen: Mapping[str, Any]) -> bool:
    """人へ戻す理由（上限を除く）があるか。人による取り消し、または本番へ入っていない PR の証跡が古い・キューからの除外・反映の無いクローズ。"""
    landed_not = seen["landed"] == NOT_LANDED and (seen["stale"] or seen["dequeued"] or seen["closed"])
    return seen.get("cancelled_run") is not None or landed_not


def retryable(seen: Mapping[str, Any]) -> bool:
    """起動の後で、安全に実行し直せる候補か。本番へ入っておらず、結び付けた実行が終わったか起動未成立で、人へ戻す理由も上限も無い。

    HEAD が動いたときに起動の後の承認を取り下げてよいのはこの候補だけである（実行中・キューからの除外・閉じた PR を取り下げない）。"""
    done = seen["landed"] == NOT_LANDED and seen["run_state"] in (DONE, UNSENT)
    return done and not _returns_to_person(seen) and seen["attempts"] < seen["limit"]


# 起動の状態の語（`dispatch_state`）と、本番へ入ったかの語（`landing`。`release_stuck` の `landed` にも使う）
RUNNING, DONE, UNSENT = "running", "done", "unsent"
# 識別子の無い起動の記録（前の NDF のバージョンの起動）で、実行を結び付けられない状態。名前や時刻から実行を推測しない（r7-1〜r7-5）。
# 特定できない実行の取り消しと同じく扱い、人が `--resume-run` に `UNKNOWN_RUN` を指定して閉じるまで起動し直さない（r8-1）
UNLINKED = "unlinked"
UNKNOWN_RUN = 0
LANDED, NOT_LANDED, UNKNOWN = "landed", "not_landed", "unknown"
# CD の workflow の実行の表示名（`run-name`。GitHub の `display_title`）のうち、承認の後のマージの起動の形。`approval=` は空か数字、
# `dispatch=` は起動の識別子（入力 `dispatch` を渡さない起動では空）
_MERGE_RUN = re.compile(r"ndf merge pr=(?P<pr>\d+) approval=\d* dispatch=(?P<ident>\S*)")


def merge_run_matches(title: str, pr: int, dispatch: str) -> bool:
    """実行の表示名 `title` が、PR `pr` と起動の識別子 `dispatch` のマージの起動の形（`ndf merge pr=<pr> approval=<数字か空> dispatch=<dispatch>`）か。
    ほかの PR・ほかの起動・組み立ての実行には合わない。"""
    got = _MERGE_RUN.fullmatch(title)
    return got is not None and int(got["pr"]) == pr and got["ident"] == dispatch


class Linked(NamedTuple):
    """起動の記録に結び付けた実行の状態（`dispatch_state`）。`cancelled` は、結び付けた最後の実行が取り消されていればその実行の id。"""

    state: Optional[str]
    run_url: Optional[str]
    post_done: bool
    cancelled: Optional[int] = None


def dispatch_state(dispatched: Mapping[str, Any], runs: Sequence[Mapping[str, Any]], pr: int, overdue: bool) -> Linked:
    """マージの起動の記録 `dispatched` と、その `after` より後の実行 `runs`（起動先の本番ブランチの実行）から、結び付けた実行の状態
    （`Linked`）を決める。

    起動の識別子（`dispatch`）を持つ記録は、表示名が PR と識別子に合う実行だけを結び付ける。合う実行が無いまま一覧の待ちの上限（`overdue`）を
    過ぎれば起動未成立（`unsent`）。後処理が済んだのは、結び付けた実行がすべて成功で終わったときだけで、最後の実行が取り消されていれば
    その id を返す（取り消した主体を確かめるまで実行し直さない）。

    識別子を持たない記録（この NDF のバージョンより前の起動）は、どの実行がその起動かを名前でも時刻でも言い切れない（利用先の実行の名前は
    組み立てや公開と同じことがあり、取り消しも誰のものか分からない）。推測で待ち・実行し直し・取り消しを決めると、二重の起動か、人が止めた
    マージの実行し直しになるので、実行を読まずに `unlinked` を返す。PR とキューの観測は続け、キューが処理している間は待ち、人にしか決められない
    状態になってから止める（r8-4・r8-6）。止まりは特定できない実行の取り消しと同じく扱い、人が実行の終わりを確かめて `--resume-run 0` で
    再開を指示した（`RESUMED_RUN` が `UNKNOWN_RUN`）ときだけ起動し直す。知らせを閉じるだけでは起動し直さない（r7-1〜r7-5・r8-1・r8-2。
    後方互換は求めない Value に沿い、前のバージョンの記録のためだけの推測の仕組みを持たない）。再開の後も、どれかの実行をその起動と
    断定せず、一覧への反映の上限（`overdue`）を過ぎ、その起動であり得る本番ブランチの実行がすべて終わるまでは待つ（`running`）。そろえば
    起動未成立（`unsent`）として識別子を付けて起動し直す（r9-1）。表示名から別の PR か識別子のある起動のマージと分かる実行は待たない（r10-2）。
    """
    ident = dispatch_id(dispatched)
    if ident is None:
        if dispatched.get(RESUMED_RUN) != UNKNOWN_RUN:
            return Linked(UNLINKED, None, False, UNKNOWN_RUN)
        pending = [r for r in runs if r["status"] != shared.RUN_COMPLETED and _maybe_legacy(r.get("display_title"), pr)]
        return Linked(UNSENT if overdue and not pending else RUNNING, None, False)
    linked = [r for r in runs if r.get("display_title") is not None and merge_run_matches(str(r["display_title"]), pr, ident)]
    url = str(linked[-1]["html_url"]) if linked and linked[-1].get("html_url") else None
    if not linked:
        return Linked(UNSENT if overdue else RUNNING, None, False)
    if any(r["status"] != shared.RUN_COMPLETED for r in linked):
        return Linked(RUNNING, url, False)
    last = max(linked, key=lambda r: int(r["id"]))
    cancelled = int(last["id"]) if last["conclusion"] == RUN_CANCELLED else None
    return Linked(DONE, url, all(r["conclusion"] == shared.RUN_SUCCESS for r in linked), cancelled)


def _maybe_legacy(title: Any, pr: int) -> bool:
    """識別子の無い起動の実行であり得る表示名か。マージの形で PR が違うか識別子を持つ実行だけを外し、ほか（名前の無い実行を含む）は外さない。"""
    got = None if title is None else _MERGE_RUN.fullmatch(str(title))
    return got is None or (int(got["pr"]) == pr and got["ident"] == "")


def landing(pull: Optional[Mapping[str, Any]], state: Optional[str], queued: Optional[bool], dequeued: Optional[bool]) -> str:
    """承認の対象の PR が本番へ入ったか（`landed`・`not_landed`・`unknown`）。

    `pull` は `Ports.pull` の値に、反映のコミット（`landing_commit`。マージ済みならマージのコミット、`strict` の squash で閉じて入れたなら
    PR の HEAD。観測が `Ports.squash_landed` で確かめて足す）を持たせたもので、反映のコミットがあれば `landed`。反映の証跡の無い閉じた PR（人が閉じた）は `not_landed`。開いたままの PR は、キューに無く
    （`queued` が偽）、起動の状態 `state` が終了済みか起動未成立のときだけ `not_landed` で、ほか（キューにある・実行中・読んでいない）は
    `unknown`。`dequeued`（起動の後の除外）は `not_landed` のまま返し、止めるかは `next_settle` が決める。
    """
    if pull is None:
        return UNKNOWN
    if pull.get("landing_commit"):
        return LANDED
    if pull["state"] == shared.PR_CLOSED:
        return NOT_LANDED
    if pull["state"] != shared.PR_OPEN or queued is None or queued or state not in (DONE, UNSENT, UNLINKED):
        return UNKNOWN
    return NOT_LANDED


@contextlib.contextmanager
def _settling(
    spec: Mapping[str, Any], ready: str, opened: Optional[store.Store] = None
) -> Iterator[Optional[tuple[Any, lane.PlanView, lane.Lanes]]]:
    """計画の排他の中で読み直し、`ready` の承認の後の手を進められる間だけ（接続, 計画, 順番表）を渡す。ほかは None。

    `opened` を渡すと、開いた保存先でトランザクションだけを張る（保存先を開き直さない）。"""
    with contextlib.ExitStack() as stack:
        conn = stack.enter_context(shared.plan_conn(spec) if opened is None else store.transaction(opened))
        lane.lock_plan(conn, spec["plan_id"])
        view, rows = lane.read_view(conn, spec["plan_id"])
        yield (conn, view, rows) if _can_settle(view, ready) else None


def _can_settle(view: lane.PlanView, ready: str) -> bool:
    now = ra.phase(view)
    return view.state in WATCHED_STATES and now["phase"] in SETTLE_PHASES and now["ready"] == ready


def _without_result(view: lane.PlanView, batch: Sequence[str]) -> list[str]:
    """まとめたリクエストのうち、結果の記録（`release_recorded`）が無いもの。"""
    return [k for k in batch if k in view.requests and view.requests[k].release is None]


def _close_waiting(conn: Any, plan_id: str, view: lane.PlanView) -> None:
    """承認の後の手が進んだら、開いたままの `release_waiting` を閉じる。"""
    if (waiting := ra._open_of(view, shared.RELEASE_WAITING)) is not None:
        table.close_request(conn, plan_id, waiting.key, "まとめたリリースが進んだ", actor=shared.ACTOR)


def _open_settling(spec: Mapping[str, Any], ready: str, body: dict[str, Any], reason: str) -> Optional[str]:
    """承認の後の知らせを開いてキーを返す。同じ種類の開いた知らせがあれば重ねない。進みが変わっていれば書かずに None。"""
    with _settling(spec, ready) as got:
        if got is None:
            return None
        conn, view, _rows = got
        if (told := ra._open_of(view, body["kind"])) is not None:
            return told.key
        if body["kind"] != shared.RELEASE_WAITING:
            _close_waiting(conn, spec["plan_id"], view)
        return table.open_request(conn, spec["plan_id"], body, reason, shared.ACTOR)


# 止まりの中身に載せる観測の値（決定 6 の 6）。実行のログの文・ジョブとステップの名前は載せない。`cancelled_run` は人か確かめられない
# 主体が取り消した実行の id で、再開（`ndf lanes request close --resume-run`）はこの id を指定したときだけ受ける
STUCK_FACTS = ("prs", "landed", "dequeued", "run_url", "attempts", "cancelled_run")


def attempt_limit() -> int:
    """承認の後のマージを実行し直す上限の回数（最初の起動を含む）。耐久ワークフローの既存の上限（`keep_decide.Policy.attempts` と同じ
    上限の設定の `attempts`）を使い、閾値を足さない。"""
    return int(limits.value(keep_decide.LIMITS, "attempts"))


def _merge_stuck(spec: Mapping[str, Any], ready: lane.Request, reason: str, facts: Mapping[str, Any]) -> dict[str, Any]:
    """承認の後のマージの止まり（`release_stuck`）を開く。閉じると、起動の記録の打った回数が 0 に戻り、再開の項目（`resumed`）が立つ（記録と後処理の
    結果は残る。`lane.fold`）。再開の後は、前の起動の除外と取り消しを人が確かめたものとして、止まらずに実行し直す。

    中身には、まとめたスプリントの PR（`prs`）・本番へ入ったか（`landed`）・キューから外されたか（`dequeued`）・結び付けた実行の URL
    （`run_url`）・打った回数（`attempts`）だけを観測の値 `facts` から載せる。外された理由と失敗の箇所は、実行の URL から読める人が読む。"""
    kept = {k: ready.body.get(k) for k in ("batch", "pr", "branch", "recorded_head")}
    body = {
        "kind": RELEASE_STUCK,
        "step": shared.MERGE,
        "reason": reason,
        "ready": ready.key,
        "generation": ready.body.get("generation"),
        **kept,
        **{k: facts.get(k) for k in STUCK_FACTS},
    }
    key = _open_settling(spec, ready.key, body, f"承認の後のマージが止まった: {reason}")
    return shared.told("stuck", key, SETTLE_MOVED)


def _stuck_reason(seen: Mapping[str, Any]) -> str:
    """人へ戻す理由の文（`next_settle` の止まりの行と同じ順で選ぶ）。本番へ入った後は、マージの実行し直しを案内しない。
    結び付けた実行が 1 つも無ければ、実行の URL ではなく、起動の要求が受理されなかったことと確かめる先を案内する。"""
    if seen.get("unreachable"):
        return UNREACHABLE_PULL
    if seen["run_state"] == UNLINKED:
        return UNLINKED_DISPATCH
    if seen.get("cancelled_run") is not None:
        return (
            f"承認の後のマージの実行 {seen['cancelled_run']} が取り消された（人か、取り消した主体を確かめられない）。自動では起動し直さず、"
            f"知らせを閉じるだけでも起動し直さない。続けるときは ndf lanes request close に --resume-run {seen['cancelled_run']} を付けて閉じる"
        )
    if seen["landed"] == NOT_LANDED and seen.get("lapse"):
        # CD と同じ判定が返した理由（取り消し・資料の不一致・HEAD などの変化）をそのまま示し、原因を決めつけない（r4-9）
        return f"承認の対象の PR の承認が今は有効でない（{seen['lapse']}）。同じ承認では実行し直さない。理由を確かめ、承認を取り直すか PR を戻す"
    if seen["landed"] == NOT_LANDED and seen["stale"]:
        return "承認の対象の PR の HEAD が承認した HEAD と違う（承認の証跡が古い）。同じ承認では実行し直さない。承認し直すか、PR を戻す"
    if seen["landed"] == NOT_LANDED and seen["dequeued"]:
        return "マージの起動の後に、マージキューが承認の対象の PR を外した（原因は読んでいない）。PR のタイムラインと実行の URL から原因を確かめる"
    if seen["landed"] == NOT_LANDED and seen["closed"]:
        return "承認の対象の PR が本番へ入らずに閉じられた"
    where = "実行の URL から原因を確かめる" if seen.get("run_url") else _UNSENT_WHERE
    if seen["landed"] == LANDED:
        return f"本番へは入ったが、後処理（ベースブランチへ戻す PR・リリース記録）が {seen['attempts']} 回打っても済まない。{where}"
    return f"承認の対象の PR が、マージを {seen['attempts']} 回打っても本番へ入らない。{where}"


# 本番ブランチの CD の workflow が入力 `dispatch` を持たないときの止まりの理由。実行を起動に結び付けられず、後処理が済んだかを確かめられない
# ので起動しない（同じ PR の別の起動の成功を完了と取り違えず、成功した CD を上限まで実行し直さない。r1-5・r3-4）
UNBOUND_WORKFLOW = (
    "本番ブランチの CD の workflow（release.cd.workflow）が入力 dispatch を持たず、起動した実行を結び付けられないので、マージを起動しない。"
    f"{DISPATCH_GUIDE}、この知らせを閉じる"
)

# 識別子の無い、前の NDF のバージョンの起動の記録で止めるときの理由。閉じると、識別子を付けてマージを起動し直す
UNLINKED_DISPATCH = (
    "前のバージョンの NDF が起動した承認の後のマージで、起動した CD の実行を特定できない。本番ブランチの CD のマージの実行が終わったこと"
    "（実行中なら終わるのを待つ）と、取り消された実行があれば起動し直してよいことを確かめる。続けるときは ndf lanes request close に"
    f" --resume-run {UNKNOWN_RUN} を付けて閉じると、マージを起動し直す。知らせを閉じるだけでは起動し直さない"
)

# 前のバージョンの起動で、承認の対象の PR が本番へ入らずに開いていないときの理由。再開しても本番へは入らないので、組み直しを案内する
UNREACHABLE_PULL = (
    "承認の対象の PR が本番ブランチへ入らないまま開いていない（本番の外へマージされたか、閉じられた）。マージを起動しても本番へは"
    "入らないので、自動では進めない。PR のマージ先と状態を確かめ、承認の質問（release_ready）を ndf lanes request close で閉じて、"
    "まとめたリリースを組み直す"
)

# 結び付けた実行が無いまま上限に達したときの、確かめる先（起動の要求の応答の本文は載せない）
_UNSENT_WHERE = "起動の要求が受理されず、CD の実行が作られなかった。CD の workflow の起動の設定と GitHub Actions の状態を確かめる"


def attempts_of(dispatched: Optional[Mapping[str, Any]]) -> int:
    """起動の記録が数えるマージの起動の回数。記録が無ければ 0、回数を持たない前のバージョンの記録は 1 回。"""
    if dispatched is None:
        return 0
    return int(dispatched["attempt"]) if "attempt" in dispatched else 1


def same_dispatch(now: Optional[Mapping[str, Any]], seen: Optional[Mapping[str, Any]]) -> bool:
    """起動の記録 `now` が、観測のときの記録 `seen` と同じ起動か（どちらも無いか、識別子が同じ。識別子の無い記録は起動の時刻が同じ）。"""
    if now is None or seen is None:
        return now is None and seen is None
    if dispatch_id(now) is not None or dispatch_id(seen) is not None:
        return dispatch_id(now) == dispatch_id(seen)
    return now.get("at") == seen.get("at")


def _dispatch_merge(
    spec: Mapping[str, Any], ready: lane.Request, seen_dispatched: Optional[Mapping[str, Any]], ports: shared.Ports
) -> dict[str, Any]:
    """CD の workflow を `step=merge` で起動する。起動の要求を送る前に、起動の記録（`release_dispatched`）を書く。

    記録は排他の中で、今の起動の記録が観測のとき（`seen_dispatched`）と同じときだけ書き、書けた処理だけが起動を送る（同じ試行の CD を
    2 回起動しない）。記録から起動の要求までは、質問の取り下げ（`_withdraw_question`）と同じリクエストごとの排他を持つ。取り下げと
    実行し直しは、先に排他を取った一方だけが外へ進み、もう一方は記録が変わったのを見て何もしない（起動した PR を閉じない）。排他を
    取れなければ次の観測まで待つ。識別子は起動ごとに新しく作って記録して渡す（入力 `dispatch` の無い workflow へは起動しない。
    `advance_settle` が移行を案内して止める）。`attempt` は観測のときの回数に 1 を足す。起動の要求を GitHub が断っても止めず、合う実行が
    現れないまま一覧の待ちの上限を過ぎれば起動未成立として実行し直す。"""
    ident = ports.new_dispatch()
    attempt = attempts_of(seen_dispatched) + 1
    # この起動の実行は、起動の前の最新の実行より後のものである（組み立ての実行を数えない）
    after = ports.latest_run()
    with store.open_store(spec["url"], Path(spec["root"])) as st, contextlib.ExitStack() as stack:
        try:
            stack.enter_context(store.run_lock(st, _request_lock(spec, ready)))
        except model.Refused:
            return {
                "ok": True,
                "step": "wait",
                "detail": "まとめたリリースの質問を取り下げているか回答を書いているので、起動を次の観測まで待つ",
            }
        with _settling(spec, ready.key, st) as got:
            if got is None:
                return shared.moved_on(SETTLE_MOVED)
            conn, view, _rows = got
            if not same_dispatch(view.requests[ready.key].dispatched, seen_dispatched):
                return shared.moved_on("観測の後にマージの起動の記録が変わった（別の観測が先に起動した）")
            body = with_dispatch({"step": shared.MERGE, "after": after, "at": ports.now(), "attempt": attempt}, ident)
            table._append(conn, spec["plan_id"], [model.EventDraft("release_dispatched", shared.ACTOR, ready.key, payload=body)])
            _close_waiting(conn, spec["plan_id"], view)
        try:
            ports.dispatch(with_dispatch({"step": shared.MERGE, "pr": ready.body["pr"], **_answered_approval(ready)}, ident))
        except shared.PortError as exc:
            ra.log.warning("承認の後のマージの起動を断られた。起動未成立として実行し直す", extra={"ready": ready.key, "attempt": attempt})
            return {"ok": True, "step": shared.MERGE, "attempt": attempt, "detail": f"起動の要求を断られた: {exc}"}
    return {"ok": True, "step": shared.MERGE, "attempt": attempt}


def _answered_approval(ready: lane.Request) -> dict[str, int]:
    """起動の入力に足す、回答の記録に写した承認の SSOT のコメントの ID（`merge_on: dispatch` の設定で承認したときだけある）。

    CD の `release-steps merge` はこの設定で承認の ID を必須にするので、初回の起動と実行し直しの両方へ同じ値を渡す（PR 5319 の r1-2）。
    無ければ空で、入力 `approval` の無い workflow へも起動できる。"""
    got = ready.answer.get("approval") if ready.answer is not None else None
    return {"approval": got} if isinstance(got, int) else {}


def _request_lock(spec: Mapping[str, Any], ready: lane.Request) -> str:
    """まとめたリリースの質問ごとの排他の名前（回答の記録・質問の取り下げ・マージの起動が共有する）。"""
    return f"{spec['plan_id']}/request/{ready.key}"


def _recorded_body(ready: lane.Request, released: Mapping[str, Any], ports: shared.Ports) -> dict[str, Any]:
    """`released` の結果に載せる値。まとめの PR にはリリース記録の PR（`release`）が無いので載せず、代わりにまとめの PR の番号
    （`bundle`。レーンの文脈の `release_bundle`）を載せる。後の工程はこれでリリース記録を探さずに進む（#5119 の決定 5）。

    まとめの PR は worker が届け先を確かめないので、届け先は記録の時点のメインディレクトリの設定でなく、入ったコミットの設定の自動の行
    （`released` の `delivery`。`Ports.bundle_landed`）を載せる。"""
    batch = list(ready.body["batch"])
    version = str(released["version"])
    if errs := table.release_answer_errors(RELEASED, version):
        raise shared.PortError(f"リリース記録のバージョン {version!r} が 1 行のリリースの識別子でない: {'; '.join(errs)}")
    store_kind, delivery = table.released_where(ports.strategy())
    if released.get("bundle") is not None:
        delivery = released.get(DELIVERY)
    done = {"result": RELEASED, "version": version, "batch": batch, "store": store_kind}
    if released.get("release") is not None:
        done["release"] = str(released["release"])
    if released.get("bundle") is not None:
        done["bundle"] = int(released["bundle"])
    return done if delivery is None else {**done, DELIVERY: delivery}


def moved_heads(
    requests: Mapping[str, lane.Request],
    batch: Sequence[str],
    pinned: Collection[int],
    pulls: Mapping[int, Optional[Mapping[str, Any]]],
) -> dict[str, str]:
    """組み立てに載せた PR（`pinned`）の今の HEAD が、リクエストの保存した `heads` と違うリクエストと理由（I6）。

    `pulls` は番号 → PR の状態（`state`・`head`。無ければ None）。PR が無い・閉じられた・HEAD が違うものを動いたとして数える。
    マージ済みで HEAD が同じ PR は動いていない（入れた分の結果は記録の前の判定が決める）。組み立てに載せていない PR は照らさない。
    """
    moved: dict[str, str] = {}
    for key in batch:
        request = requests.get(key)
        if request is None:
            continue
        heads = shared.valued(request.body, "heads", {})
        for number in shared.numbers_of(request):
            saved = heads.get(str(number))
            if number not in pinned or saved is None:
                continue
            got = pulls.get(number)
            now = None if got is None else got["head"]
            if got is not None and got["state"] == shared.PR_CLOSED:
                moved[key] = f"#{number} が閉じられた"
            elif now != saved:
                moved[key] = shared.head_moved_reason(number, saved, now)
            if key in moved:
                break
    return moved


# `pull_outcome` の判定の経路: 承認の対象の PR の中に入れた・組み立ての前に入っていた・どちらでもない
BUNDLED, MERGED_BEFORE, NEITHER = "bundled", "merged_before", "neither"
NOT_IN_APPROVED = "承認の対象の PR に入っていなかった"


def pull_outcome(
    path: str,
    reach: Mapping[str, Optional[bool]],
    *,
    version: Optional[str] = None,
    saved: Optional[str] = None,
    current: Optional[str] = None,
) -> tuple[str, Optional[str]]:
    """スプリントの PR 1 本の結果（`released`・`returned`）と、`returned` の理由を決める（I7）。

    `reach` は、反映のコミットから `saved`（組み立てで保存した HEAD）と `current`（PR の今の HEAD）に辿れるか（`bundled` だけが読む）。
    `merged_before` は組み立ての前に入っていたので常に `released`、`neither` は承認の対象に入っていないので `returned`。
    `version` は承認したリリースのバージョン、`saved`・`current` は理由に載せる。
    """
    if path == MERGED_BEFORE:
        return RELEASED, None
    if path != BUNDLED or not reach.get("saved"):
        return table.RETURNED, NOT_IN_APPROVED
    if reach.get("current"):
        return RELEASED, None
    return table.RETURNED, f"承認したリリースのバージョン {version} の後に積まれたコミット {saved}..{current} が入っていない"


def _started_of(view: lane.PlanView, ready: lane.Request) -> Optional[Mapping[str, Any]]:
    """`ready` の世代の開始の記録（`release_assembly_started`）。無ければ None。"""
    return shared.started_of(view, ready.body.get("generation"))


_pinned_numbers = shared.pinned_numbers


def _landing_of(got: Optional[Mapping[str, Any]]) -> Optional[str]:
    """承認の対象の PR（観測で読んだ `got`）の中身が入ったと辿るコミット。本番へ入ったと記録が確かめた後だけ呼ぶ。

    マージ済みならマージのコミット。`strict` の squash は PR をマージ済みにせず閉じ、squash のコミットは PR の HEAD を祖先に持たない。
    そのコミットの木は PR の HEAD の木と同じ（`record.landed_squash` が確かめる）なので、閉じた PR は HEAD から辿る。どちらでもなければ None。"""
    if got is None:
        return None
    if got.get("merge_commit"):
        return str(got["merge_commit"])
    return str(got["head"]) if got["state"] == shared.PR_CLOSED and got.get("head") else None


class _Judged(NamedTuple):
    """1 つのリクエストの結果を決める材料。`pinned` は組み立てに載せた PR の番号、`approved` は承認した HEAD、`landing` は反映のコミット。"""

    pinned: set[int]
    approved: Optional[str]
    landing: Optional[str]
    version: str


def _pull_verdict(
    number: int, saved: Optional[str], got: Optional[Mapping[str, Any]], j: _Judged, ports: shared.Ports
) -> tuple[str, Optional[str]]:
    """スプリントの PR 1 本の結果と理由（`pull_outcome` の経路を決めて呼ぶ）。"""
    current = None if got is None else got["head"]
    if number in j.pinned:
        if j.landing is None:
            raise shared.PortError("承認の対象の PR が入ったコミットを読めない")
        saved_in = saved is not None and ports.reaches(j.landing, saved)
        current_in = saved_in and (current == saved or (current is not None and ports.reaches(j.landing, current)))
        return pull_outcome(BUNDLED, {"saved": saved_in, "current": current_in}, version=j.version, saved=saved, current=current)
    merge = got["merge_commit"] if got is not None and got["state"] == shared.PR_MERGED and got.get("merge_commit") else None
    before = merge is not None and j.approved is not None and ports.reaches(j.approved, merge)
    return pull_outcome(MERGED_BEFORE if before else NEITHER, {})


def _verdicts(view: lane.PlanView, keys: Sequence[str], j: _Judged, ports: shared.Ports) -> dict[str, tuple[str, Optional[str]]]:
    """結果の無いリクエストごとの結果（`released`・`returned`）と理由（I7）。

    スプリントの PR を持たないリクエスト（前のバージョンが書いたもの）は `released` のままにする。PR ごとの経路は、開始の記録の `prs` に
    載せたものが `bundled`（反映のコミットから保存した HEAD と今の HEAD に辿れるかで決める）、載せていない PR は、マージのコミットが
    承認した HEAD（`recorded_head`）から辿れれば組み立ての前に入っていた `merged_before`、辿れなければ `neither`。基準は組み立ての時点で、
    承認待ちの間に別途マージされた PR を、承認したリリースの結果にしない。`j` は観測で読んだ材料（承認の対象の PR を読み直さない）。
    """
    numbers = shared.numbers_of_all(view.requests, keys)
    if not numbers:
        return {key: (RELEASED, None) for key in keys}
    pulls = ports.pull_heads(numbers)
    out: dict[str, tuple[str, Optional[str]]] = {}
    for key in keys:
        heads = shared.valued(view.requests[key].body, "heads", {})
        verdicts = (_pull_verdict(n, heads.get(str(n)), pulls.get(n), j, ports) for n in shared.numbers_of(view.requests[key]))
        out[key] = next((v for v in verdicts if v[0] != RELEASED), (RELEASED, None))
    return out


def _recorded_results(ready: lane.Request, view: lane.PlanView, seen: Mapping[str, Any], ports: shared.Ports) -> dict[str, dict[str, Any]]:
    """結果の無いリクエストごとに、`release_recorded` に載せる値。リクエストごとに結果が違いうる（`returned` は次の世代へ回す）。

    却下なら全リクエストを `rejected` にする（`pull_outcome` は呼ばない）。`seen["released"]` はそろった記録の材料（却下なら None）、
    `seen["pull"]` は観測で読んだ承認の対象の PR。
    """
    batch = list(ready.body["batch"])
    keys = _without_result(view, batch)
    released = seen["released"]
    if released is None:
        return {key: {"result": table.REJECTED, "version": None, "release": None, "batch": batch} for key in keys}
    done = _recorded_body(ready, released, ports)
    approved = ready.body["recorded_head"] if "recorded_head" in ready.body else None
    pinned = _pinned_numbers(_started_of(view, ready))
    verdicts = _verdicts(view, keys, _Judged(pinned, approved, _landing_of(seen["pull"]), str(released["version"])), ports)
    return {
        key: done if result == RELEASED else {"result": table.RETURNED, "reason": reason, "batch": [key]}
        for key, (result, reason) in verdicts.items()
    }


def _record(spec: Mapping[str, Any], ready: lane.Request, done: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """結果の無い各リクエストへ `release_recorded` を書き、開いたリクエストはレーンの作業へ回答を載せる（閉じない。I1）。
    リクエストごとに違う中身を書く（`done` はリクエストのキー → 中身）。"""
    with _settling(spec, ready.key) as got:
        if got is None:
            return shared.moved_on("観測の後にまとめたリリースの進みが変わった")
        conn, view, rows = got
        reason = ready.answer["reason"] if ready.answer is not None else None
        for key in _without_result(view, list(ready.body["batch"])):
            if key not in done:
                continue
            body = dict(done[key])
            table._append(conn, spec["plan_id"], [model.EventDraft("release_recorded", shared.ACTOR, key, payload=body)])
            request = view.requests[key]
            found = table.answered_row(conn, spec["plan_id"], rows, request) if request.closed is None else None
            if found is not None:
                said = body.get("reason") or reason
                lane.record_answer(conn, found[1], {"answer": body["result"], "request": key, "reason": said}, shared.ACTOR)
        _close_waiting(conn, spec["plan_id"], view)
    results = {body["result"] for body in done.values()}
    return {"ok": True, "step": "record", "result": results.pop() if len(results) == 1 else "mixed"}


def _withdraw_question(spec: Mapping[str, Any], ready: lane.Request, moved: Mapping[str, str], ports: shared.Ports) -> dict[str, Any]:
    """HEAD が動いたまとめたリリースの質問を取り下げる（I6）。承認の対象の PR を閉じてブランチを消し（承認されなかったときと同じ
    片付け `cleanup_bump`。消せなければ `release_leftover`）、動いた PR のリクエストへ `returned` を書き、`release_ready` を閉じる。
    動いていないリクエストは結果を持たないまま残り、次の組み立てで新しい PR に載る（承認は新しい PR で取り直す）。

    回答の記録（`ndf lanes request answer`）と同じリクエストごとの排他を、確かめから書き込みまで持つ。回答は排他の中で証跡を
    GitHub へ書いてから計画へ記録するので、証跡だけが残って計画に無い回答を作らない。排他を取れなければ取り下げだけを次の観測まで
    待ち（`wait`。観測をすぐにやり直さず、ほかのレーンの手へ進む）、そのとき決め直す。
    片付けの GitHub の呼び出しは計画の書き込みのトランザクションの外で行い、ほかのレーンの記録を待たせない。保存先は 1 回だけ開き、
    確かめと書き込みのトランザクションで使い回す。"""
    with store.open_store(spec["url"], Path(spec["root"])) as st, contextlib.ExitStack() as stack:
        try:
            stack.enter_context(store.run_lock(st, _request_lock(spec, ready)))
        except model.Refused:
            return {"ok": True, "step": "wait", "detail": "まとめたリリースの質問へ回答を書いているので、取り下げを次の観測まで待つ"}
        if not _unchanged(spec, ready, st):
            return shared.moved_on("観測の後にまとめたリリースの回答か起動の記録が変わった")
        done, reason = shared.cleanup_bump(ready.body, ports)
        return _write_withdrawal(spec, ready, moved, reason, None if done else _leftover_of(ready, reason, ports), st)


def _unchanged(spec: Mapping[str, Any], ready: lane.Request, opened: store.Store) -> bool:
    """観測の後に、`ready` の進み・回答・起動の記録が変わっていないか。観測と重なった却下や起動を、取り下げで上書きしない。"""
    with _settling(spec, ready.key, opened) as got:
        if got is None:
            return False
        now = got[1].requests[ready.key]
        return _recorded_answer(now) == _recorded_answer(ready) and same_dispatch(now.dispatched, ready.dispatched)


def _write_withdrawal(
    spec: Mapping[str, Any],
    ready: lane.Request,
    moved: Mapping[str, str],
    cleaned: str,
    leftover: Optional[dict[str, Any]],
    opened: store.Store,
) -> dict[str, Any]:
    """取り下げの記録（`returned`・`release_leftover`・`release_ready` のクローズ）を 1 つのトランザクションで書く。

    クローズの理由には、片付けた対象（PR・ブランチ・記録の HEAD）と片付けの結果 `cleaned` を載せ、何を消したかを計画の履歴に残す。
    `_settling` が排他の中で `ready` が開いていることを確かめた後なので、計画を読み直さずにクローズの事象を書く。"""
    with _settling(spec, ready.key, opened) as got:
        if got is None:
            return shared.moved_on("観測の後にまとめたリリースの進みが変わった")
        conn, view, rows = got
        shared.return_requests(conn, spec["plan_id"], view, rows, moved)
        _close_waiting(conn, spec["plan_id"], view)
        out: dict[str, Any] = {"ok": True, "step": "withdraw"}
        if leftover is not None:
            reason = f"取り下げたリリースのブランチを削除できない: {leftover['reason']}"
            out["request"] = table.open_request(conn, spec["plan_id"], leftover, reason, shared.ACTOR)
        body = ready.body
        target = f"版上げの PR #{body.get('pr')}・ブランチ {body.get('branch')}（記録の HEAD {body.get('recorded_head')}）"
        closed = f"スプリントの PR の HEAD が動いたので質問を取り下げた。片付けの対象: {target}。結果: {cleaned}"
        table._append(conn, spec["plan_id"], table._close_request(ready.key, closed, shared.ACTOR))
    return out


def _recorded_answer(request: lane.Request) -> Optional[str]:
    """リクエストに記録した回答の語。記録が無ければ None。"""
    return request.answer["result"] if request.answer is not None else None


def _finish_release(spec: Mapping[str, Any], ready: lane.Request, step: str, leftover: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """`release_ready` を閉じる。`leftover`（削除できないブランチ）があれば、同じトランザクションで `release_leftover` を開く。"""
    with _settling(spec, ready.key) as got:
        if got is None:
            return shared.moved_on("観測の後にまとめたリリースの進みが変わった")
        conn, view, _rows = got
        _close_waiting(conn, spec["plan_id"], view)
        out: dict[str, Any] = {"ok": True, "step": step}
        if leftover is not None:
            reason = f"承認されなかったリリースのブランチを削除できない: {leftover['reason']}"
            out["request"] = table.open_request(conn, spec["plan_id"], leftover, reason, shared.ACTOR)
        table.close_request(conn, spec["plan_id"], ready.key, "まとめたリリースの結果を記録した", actor=shared.ACTOR)
    return out


def _leftover_of(ready: lane.Request, reason: str, ports: shared.Ports) -> dict[str, Any]:
    """削除できなかったブランチを知らせる `release_leftover` の中身（却下の片付けと、質問の取り下げが共有する）。"""
    kept = {k: ready.body.get(k) for k in ("batch", "pr", "branch", "recorded_head")}
    return {
        "kind": shared.RELEASE_LEFTOVER,
        "ready": ready.key,
        "current_head": ports.branch_head(str(ready.body.get("branch"))),
        "reason": reason,
        **kept,
    }


def _cleanup_rejected(spec: Mapping[str, Any], ready: lane.Request, ports: shared.Ports) -> dict[str, Any]:
    done, reason = shared.cleanup_bump(ready.body, ports)
    if done:
        return _finish_release(spec, ready, shared.CLEANUP)
    return _finish_release(spec, ready, shared.CLEANUP, _leftover_of(ready, reason, ports))


def _close_released(spec: Mapping[str, Any], ready: lane.Request, ports: shared.Ports) -> dict[str, Any]:
    """出し終えた版上げを片付けて `release_ready` を閉じる。

    `strict` の squash で閉じた PR のブランチは GitHub が消さないので、ここで消す。条件に当たらず残る場合も止めない。
    開いたままの PR は閉じない。
    """
    got = ports.pull(int(ready.body["pr"]))
    if got is not None and got["state"] != shared.PR_OPEN:
        done, reason = shared.cleanup_bump(ready.body, ports)
        if not done:
            ra.log.warning("出し終えた版上げのブランチを残す", extra={"ready": ready.key, "reason": reason})
    return _finish_release(spec, ready, "close")


def _is_bundle(ready: lane.Request) -> bool:
    """承認の対象がまとめの PR（上げるユニットが無いまとめ）か。ブランチ名で決める。"""
    return branch_strategy.is_bundle_branch(str(ready.body.get("branch")))


def _settle_seen(ready: lane.Request, view: lane.PlanView, to_record: bool, ports: shared.Ports) -> dict[str, Any]:
    """承認の質問の間と承認の後の観測（`next_settle` の `seen`）と、そろった結果の記録の材料 `released`・読んだ承認の対象の PR `pull`
    （記録の判定が読み直さずに使う）・止まりの中身（`prs`・`run_url`）。外を読むのは要る分だけで、承認で結果の記録が残る間だけ読む。

    起動の状態と後処理は、起動の記録と CD の実行の一覧から `dispatch_state` が決める（実行を PR より先に読む。逆の順では、読む間に
    実行が終わって PR が入ると、入らずに終わったと読み違える）。結び付けた最後の実行が取り消されていれば、取り消した主体を読む。
    本番へ入ったかは `landing` が決め、マージ済みの PR はマージのコミットが本番ブランチから辿れるかを読む。PR とキューに入っているかは
    GraphQL の 1 回の照会（`queued_pull`）で同時に読む（別々に読むと、間にキューが入れた PR を未反映と読み違える）。除外の
    イベントは、`not_landed` の候補（開いたまま・キューに無い・実行が終わったか起動未成立）でだけ、再開の前の起動でだけ読む。
    承認がまだ有効かは、ほかに人へ戻す理由が無い、開いた PR の実行し直しの候補でだけ、CD と同じ判定（`approval_lapsed`）で読む。HEAD が
    同じでも、承認に固定したマージ先・設定のバージョン・マージ主体が変われば CD は断るので、同じ承認で実行し直さずに止める（r1-8）。
    閉じた PR は閉じたことで止まりが決まるので読まない（r4-8）。読むのは実行し直し 1 回につき 1 回である。
    記録の材料は、版上げの PR ではリリース記録、まとめの PR では PR が入ったコミットの代表のユニットのバージョンで、本番へ入ったときだけ読む。
    `moved` は、本番へ入っておらず、マージを起動していないか実行し直しの候補（`not_landed`）の間だけ、組み立てに載せたスプリントの PR だけを
    HEAD を読む照会（`pull_heads`）で読んで照らす（I6。世代の開始の記録が `prs` を持たなければ何も読まない）。
    """
    answer = _recorded_answer(ready)
    dispatched = ready.dispatched
    obs = _observe_merge(ready, ports) if answer == shared.APPROVED and to_record else _UNOBSERVED
    linked, got, landed = obs.linked, obs.pull, obs.landed
    released = _released_of(ready, ports) if landed == LANDED else None
    moved: dict[str, str] = {}
    pinned = _pinned_numbers(_started_of(view, ready))
    # 前のバージョンの起動が再開を待つ間は、HEAD を比べた結果を使わない（止まりを選ぶ）ので読まない（r9-5）
    checkable = landed != LANDED and (dispatched is None or landed == NOT_LANDED) and linked.state != UNLINKED
    if pinned and to_record and checkable and answer in (None, shared.APPROVED):
        moved = moved_heads(view.requests, list(ready.body["batch"]), pinned, ports.pull_heads(sorted(pinned)))
    batch = [k for k in ready.body["batch"] if k in view.requests]
    opened = got is not None and got["state"] == shared.PR_OPEN
    stale = opened and got["head"] != ready.body.get("recorded_head")
    candidate = opened and landed == NOT_LANDED and linked.state in (DONE, UNSENT) and not obs.dequeued and obs.cancelled is None
    lapse = None
    if not stale and candidate and attempts_of(dispatched) < attempt_limit():
        lapse = ports.approval_lapsed(int(ready.body["pr"]))
    return {
        "open": True,
        "answer": answer,
        ra.DISPATCHED: dispatched is not None,
        "landed": landed,
        "recordable": released is not None,
        "run_state": linked.state,
        "post_done": linked.post_done,
        "cancelled_run": obs.cancelled,
        "unreachable": obs.unreachable,
        "to_record": to_record,
        "moved": moved,
        "stale": stale or lapse is not None,
        "lapse": lapse,
        "dequeued": obs.dequeued,
        "closed": got is not None and got["state"] == shared.PR_CLOSED and landed != LANDED,
        "entered": got is not None and got["state"] != shared.PR_OPEN,
        "attempts": attempts_of(dispatched),
        "limit": attempt_limit(),
        "released": released,
        "pull": got,
        "prs": shared.numbers_of_all(view.requests, batch),
        "run_url": linked.run_url,
    }


class _Observed(NamedTuple):
    """承認の後のマージの観測。`pull` は反映のコミットを足した承認の対象の PR、`dequeued` は起動の後の除外、`cancelled` は人か
    確かめられない主体が取り消した実行の id（無ければ None）、`landed` は `landing` の語。`unreachable` は、起動の前後と起動の記録の形（識別子の有無）によらず、
    承認の対象の PR が本番へ入らずに開いていない（本番の外へのマージ・人が閉じた）こと（PR 5319 の r1-5）。再開しても入らないので、再開（`--resume-run 0`）を
    受けず（`cancelled` は None）、理由と組み直しを案内する（r10-1）。"""

    linked: Linked
    pull: Optional[Mapping[str, Any]]
    dequeued: bool
    cancelled: Optional[int]
    landed: str
    unreachable: bool = False


# 承認の後のマージを観測しない間（質問の間・却下・結果の記録の後）の値
_UNOBSERVED = _Observed(Linked(None, None, False), None, False, None, UNKNOWN)


def _observe_merge(ready: lane.Request, ports: shared.Ports) -> _Observed:
    """承認され結果の記録が残る間の、マージの起動・実行・PR・キューの観測（`_settle_seen` の説明の順で読む）。"""
    dispatched = ready.dispatched
    number = int(ready.body["pr"])
    # 止まりを閉じて再開した起動の記録は、前の起動の除外を人が確かめた後なので、それでは止めない。取り消された実行は、閉じるときに
    # その実行の id を指定した（`RESUMED_RUN`）ときだけ再開を受ける（知らせを閉じるだけで、人が取り消した CD を起動し直さない。r3-5）
    resumed = dispatched is not None and bool(dispatched.get(RESUMED))
    linked, cancelled = _observe_run(dispatched, number, ports) if dispatched is not None else (Linked(None, None, False), None)
    queued, dequeued = None, None
    raw = ports.queued_pull(number)
    got = _with_landing(raw, number, ports)
    if got is not None and got["state"] == shared.PR_OPEN and dispatched is not None and linked.state != RUNNING:
        queued = bool(got["queued"])
        if not queued and not resumed and linked.state != UNLINKED:
            dequeued = ports.dequeued_after(number, str(dispatched["at"]))
    landed = landing(got, linked.state, queued, dequeued)
    # 本番へ入らないまま開いていない PR（人が閉じた・本番の外へマージされた）は、起動の記録と識別子の有無によらず、待たずに止める。
    # 起動の前に閉じた PR へは起動せず、本番の外へのマージは実行が終わっても反映しない（PR 5319 の r1-5）
    if got is not None and got["state"] != shared.PR_OPEN and landed != LANDED:
        return _Observed(linked, got, bool(dequeued), None, landed, unreachable=True)
    return _Observed(linked, got, bool(dequeued), cancelled, landed)


def _observe_run(dispatched: Mapping[str, Any], number: int, ports: shared.Ports) -> tuple[Linked, Optional[int]]:
    """起動の記録が残る間の、CD の実行と取り消しの観測。`Linked` と、止める理由になる取り消された実行の id（無ければ None）を返す。"""
    # 識別子の無い記録は、明示の再開の後だけ実行の一覧を読む（実行を結び付けず、終わっていない実行が残るかだけを見る）。
    # 再開の後も、一覧への反映の上限を過ぎるまでは一覧の中身によらず待つので読まない（r10-3）
    late = ports.overdue(str(dispatched["at"]))
    reads = dispatch_id(dispatched) is not None or (dispatched.get(RESUMED_RUN) == UNKNOWN_RUN and late)
    runs = ports.cd_runs(int(dispatched["after"])) if reads else []
    linked = dispatch_state(dispatched, runs, number, late)
    # 運用上の停止（時間の上限・ランナーの停止）だけを一時的な失敗として実行し直し、人か確かめられない取り消しは止める
    run = linked.cancelled
    if linked.state == UNLINKED:
        # 特定できない実行は、取り消した主体を読めない。明示の再開（`--resume-run 0`）まで止める
        return linked, run
    if run is not None and dispatched.get(RESUMED_RUN) != run and ports.cancel_cause(run) != OPERATIONAL:
        return linked, run
    return linked, None


def _with_landing(got: Optional[Mapping[str, Any]], number: int, ports: shared.Ports) -> Optional[Mapping[str, Any]]:
    """承認の対象の PR に、反映のコミット（`landing_commit`）を足す。マージ済みなら本番ブランチから辿れるマージのコミット、閉じた PR は
    `strict` の squash で本番へ入れたと確かめたときだけ HEAD（squash のコミットの木は PR の HEAD の木と同じ）。人が閉じた PR・開いた PR・
    本番ブランチから辿れないマージは None（本番ブランチの外へのマージは `unknown` で、`_observe_merge` が `unreachable` として止める）。"""
    if got is None:
        return None
    if got["state"] == shared.PR_MERGED:
        # マージのコミット（返さない応答では、その祖先の HEAD）が本番ブランチから辿れるときだけ本番へ入った（別のブランチへのマージを除く）
        commit = got.get("merge_commit") or got["head"]
        return {**got, "landing_commit": commit if ports.on_production(str(commit)) else None}
    squashed = got["state"] == shared.PR_CLOSED and ports.squash_landed(number)
    return {**got, "landing_commit": got["head"] if squashed else None}


def _released_of(ready: lane.Request, ports: shared.Ports) -> Optional[Mapping[str, Any]]:
    """開いていない承認の対象の PR の、結果の記録の材料。本番へ入っていないか、記録がそろっていなければ None。

    `strict` の squash で本番へ入れた PR は、マージ済みにならず閉じる。本番へ入ったかは、どちらの PR も `records --landed` の読みが確かめる。"""
    number = int(ready.body["pr"])
    if not _is_bundle(ready):
        return ports.release_record(number)
    got = ports.bundle_landed(number)
    return None if got is None else {"version": got["version"], "release": None, "bundle": number, DELIVERY: got.get(DELIVERY)}


def _waiting_body(ready: lane.Request, step: str, detail: str) -> dict[str, Any]:
    return {"kind": shared.RELEASE_WAITING, "batch": list(ready.body["batch"]), "step": step, "reason": detail, "ready": ready.key}


def give_up_settle(spec: Mapping[str, Any], ready: str, failure: Mapping[str, Any]) -> dict[str, Any]:
    """失敗が続いた承認の後の手を `release_waiting` で知らせる。進みは変えず、実行し直しは続ける（マージと記録は実行し直せる）。"""
    request = shared.plan_view(spec).requests.get(ready)
    if request is None:
        return shared.moved_on("まとめたリリースの承認の質問が無い")
    step, detail = failure.get("step"), failure.get("detail")
    reason = f"承認の後のまとめたリリースが失敗し続けている（{step}）: {detail}。実行し直しは続けるので、直れば自動で進む"
    key = _open_settling(spec, ready, _waiting_body(request, str(step), str(detail)), reason)
    return shared.told("waiting", key, SETTLE_MOVED)


def advance_settle(spec: Mapping[str, Any], ready: str, ports: shared.Ports) -> dict[str, Any]:
    """回答を記録したまとめたリリース（`release_ready` のキー `ready`）を、`next_settle` の 1 つだけ進める（質問の取り下げ・マージの
    起動と実行し直し・待ち・止まり・結果の記録・クローズ・却下の後の片付け）。

    計画が動いていない・進みが回答の後でない・`ready` が違うときは何もせずに `stale` を返す。外への呼び出しの失敗
    （`shared.PortError`）は、何も書かずに `{"ok": False, "step": …, "detail": …}` を返す（次の観測で実行し直す）。
    """
    view = shared.plan_view(spec)
    if not _can_settle(view, ready):
        return shared.moved_on("承認の後の手を進める進みでない")
    request = view.requests[ready]
    unrecorded = _without_result(view, request.body["batch"])
    step = shared.SETTLE
    try:
        seen = _settle_seen(request, view, bool(unrecorded), ports)
        step = next_settle(seen)
        if step == "withdraw":
            return _withdraw_question(spec, request, seen["moved"], ports)
        if step == shared.MERGE:
            if not ra.takes_dispatch(ports.workflow_inputs()):
                return _merge_stuck(spec, request, UNBOUND_WORKFLOW, seen)
            return _dispatch_merge(spec, request, request.dispatched, ports)
        if step == "record":
            return _record(spec, request, _recorded_results(request, view, seen, ports))
        if step == "close":
            return _close_released(spec, request, ports)
        if step == shared.CLEANUP:
            return _cleanup_rejected(spec, request, ports)
        if step == "stuck":
            return _merge_stuck(spec, request, _stuck_reason(seen), seen)
        return {"ok": True, "step": step}
    except shared.PortError as exc:
        return {"ok": False, "step": step, "detail": str(exc)}
