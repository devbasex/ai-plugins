"""レーンのリリースのリクエスト（リリース承認ゲート。`ndf.progress.gate` の部品）。

リクエストは外のオーガナイザーの下ならファイル（`external`）、計画のステートマシンのレーンならリクエストの事象（`plan.open_request`）で出し、
リクエストへの回答を承認ゲートの回答（`organizer`）として書く。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

import sqlalchemy as sa

from ndf.contracts.worker_kinds import DELIVERY, PRODUCT_VERSION, STORE_KINDS, store_kind_of
from ndf.core import durable, production_delivery, production_merge
from ndf.progress import lane, model, plan, run, store
from ndf.progress.gate import requests
from ndf.progress.gate.answering import Answer, Observe, Post, answer, no_observe, no_post
from ndf.progress.gate.asking import (
    ORGANIZER_ANSWERS,
    RELEASE_GATE,
    RELEASE_KIND,
    Question,
    Target,
    material_path,
    plan_request,
    presented_id,
    read_presented,
    release_request_of,
    request_id,
    showing,
    sprint_issues,
    waiting,
)
from ndf.progress.plan import external
from ndf.progress.plan import release_assemble as ra
from ndf.progress.run_view import RELEASE_BUNDLE, RELEASE_PR

# 外のオーガナイザーの回答 → 承認ゲートの回答


def _request_fields(v: run.View, q: Question, lane_name: Optional[str]) -> dict[str, Any]:
    """リクエストの中身。PR と提示した対象の HEAD がそろえば `heads`（PR の番号 → HEAD）を足す（#5119 の I2。
    耐久ワークフローが組み立ての前に PR の今の HEAD と照らす）。HEAD が無ければ書かない（`heads` の無いリクエストとして扱われる）。"""
    issues = sprint_issues(v)
    fields: dict[str, Any] = {
        "id": request_id(q),
        "lane": lane_name,
        "prs": [q.pr] if q.pr is not None else [],
        "issues": issues,
        "sprint_state": v.machine_id,
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    if q.pr is not None and q.target.head:
        fields["heads"] = {str(q.pr): q.target.head}
    return fields


def _seen_path(root: Path, q: Question) -> Path:
    """リクエストを出したときに見た対象の保存先（提示ごと。`q.target` は提示した承認の対象）。"""
    return material_path(root, q).with_name(presented_id(q) + requests.SEEN_SUFFIX)


def _as_presented(root: Path, q: Question) -> Question:
    """待っている質問に、提示した承認の対象（`read_presented`）を持たせる（リクエストの ID と見た対象を提示ごとに分ける）。"""
    return replace(q, target=read_presented(root, q))


def request_release(st: store.Store, v: run.View, q: Question, env: Mapping[str, str]) -> Optional[dict[str, Any]]:
    """リリース承認ゲートの待ちで、レーンのリリースのリクエストを出す（同じ質問には 1 回だけ）。出した先を返す。

    外のオーガナイザーの下（`NDF_ORGANIZER_DIR`）なら `requests/<id>.json`（`external.write_request`）、計画のステートマシンの
    レーンならリクエストの事象（`plan.open_request`）。どちらでもなければ出さない（人が `ndf answer` で回答する）。
    リクエストを出したときに見た対象は承認資料の隣に残し、回答を書くときの見た対象にする。`q.target` は提示した承認の
    対象（`present` が `write_material` の後に渡す）で、リクエストの ID と見た対象の保存先は提示ごとに分かれる。
    出す前に事象 `request_issued` を追記し（開き直しの取り下げが読む。`requests`）、出し先が無くても記録する。
    手で終えた回答待ちでは出さない。

    呼び手は開き直し・回答と共有する排他（`store.approval_lock`）を持ち、`v` はその排他の中で最新と確かめた記録を渡す
    （`showing`。読んだ後に開き直しが確定した質問では呼ばれない）。ここでは事象の番号を問い合わせ直さない。
    提示が `q` と違えば出さない。
    """
    if q.gate != RELEASE_GATE:
        return None
    if not _issuable(st, v, q):
        return None
    return _record_and_send(st, v, q, env)


def _issuable(st: store.Store, v: run.View, q: Question) -> bool:
    """提示した質問 `q` へリクエストを出してよいか（今の提示へのリクエストで、手で終えた回答待ちでない）。"""
    # 手で終えた回答待ちは手で行ったデプロイを閉じるためのものなので、まとめたリリースのリクエストを出さない
    return run.step_progress(v, q.stage).held_finish is None and requests.current_request(v, st.root) == request_id(q)


def _keep_seen(root: Path, q: Question) -> None:
    """リクエストを出したときに見た対象を承認資料の隣に残す（回答を書くときの見た対象。提示ごとに 1 回だけ書く）。"""
    seen = _seen_path(root, q)
    if not seen.exists():
        seen.parent.mkdir(parents=True, exist_ok=True)
        seen.write_text(json.dumps(q.target.as_dict()) + "\n", encoding="utf-8")


def _record_and_send(st: store.Store, v: run.View, q: Question, env: Mapping[str, str]) -> Optional[dict[str, Any]]:
    """出すと決めた後の `request_release`。見た対象を残し、発行を記録してから出し先へ出す。"""
    _keep_seen(st.root, q)
    root = external.organizer_dir(env)
    if root is not None:
        return _file_request(st, v, q, env, root)
    with store.transaction(st) as conn:
        found = release_request_of(conn, q)
    if found is None:
        requests.record_issued(st, v, q, requests.Sent("none", _request_fields(v, q, None)))
        return None
    plan_id, name, held = found
    body = dict(held.body) if held is not None else {**_request_fields(v, q, name), "kind": RELEASE_KIND}
    requests.record_issued(st, v, q, requests.Sent("plan", body))
    key = held.key if held is not None else _open_request(st, q, plan_id, name, body)
    return {"kind": "plan", "id": request_id(q), "plan": plan_id, "request": key}


def _file_request(st: store.Store, v: run.View, q: Question, env: Mapping[str, str], root: Path) -> dict[str, Any]:
    """外のオーガナイザーの下のリクエストのファイルを書き、出した先を返す。バージョンは `NDF_VERSION`、無ければプラグインのバージョン。"""
    version = env["NDF_VERSION"] if env.get("NDF_VERSION") else lane.ndf_version()
    if version is None:
        raise model.Refused("NDF のバージョンが読めず、リリースのリクエストの ndf_version を書けない")
    # 外のオーガナイザーの交換の表に `heads` は無く、ファイルでは returned も受けないので載せない
    fields = {k: val for k, val in _request_fields(v, q, env.get("NDF_ORGANIZER_LANE")).items() if k != "heads"}
    body = external.request_body(fields, version)
    sent = requests.Sent("file", body, external.request_path(root, request_id(q)))
    requests.record_issued(st, v, q, sent)
    path, created = external.write_request(root, body)
    # 新しく作れたときだけ「作った」と記録する（先にある同じ中身のファイルは、利用者が置いたコピーかもしれない）
    if created:
        try:
            requests.record_issued(st, v, q, sent, created=True)
        except (store.Conflict, durable.StoreStopped, sa.exc.SQLAlchemyError) as exc:
            # ファイルは公開済みなので、出せたと返す
            st.warnings.append(
                f"リリースのリクエストは出したが、DB へ作成の記録を追記できなかった（{type(exc).__name__}）。"
                f"開き直してもこのファイルは自動で消さない: {path}"
            )
    return {"kind": "file", "id": request_id(q), "path": str(path)}


def _open_request(st: store.Store, q: Question, plan_id: str, name: str, body: dict[str, Any]) -> str:
    """計画のステートマシンへリクエストの事象を書き、リクエストのキーを返す。"""
    with store.transaction(st) as conn:
        _close_earlier(conn, plan_id, q)
        return plan.open_request(conn, plan_id, body, f"レーン {name} のリリースのリクエスト", run.ACTOR)


def _close_earlier(conn: Any, plan_id: str, q: Question) -> None:
    """同じ質問の、出し直す前の提示へのリクエストで、回答の無いものと `returned` を受けて開いたままのものを閉じる
    （古い資料への回答を新しい提示に使わない）。

    `returned` は、`_reissue` が提示を書き換えた後・計画へ書く前に止まると、古い提示の ID のリクエストに開いたまま残る。
    次の観測は新しい提示の ID で探すので `_reissue` は打ち直されず、ここで閉じる（#5119。閉じないと計画を終えられない）。"""
    view, _ = lane.read_plan(conn, plan_id)
    prefix, now = f"{RELEASE_KIND}-{q.id}", request_id(q)
    for r in view.requests.values():
        ident = r.body.get("id")
        if r.body.get("kind") != RELEASE_KIND or not isinstance(ident, str) or ident == now or not ident.startswith(prefix):
            continue
        if r.closed is not None:
            continue
        if r.release is None:
            plan.close_request(conn, plan_id, r.key, "待ちの間に承認の対象が変わり、資料を出し直した", run.ACTOR)
        elif r.release.get("result") == plan.RETURNED:
            _close_returned(conn, plan_id, r.key, r.release)


def _close_returned(conn: Any, plan_id: str, key: str, release: Mapping[str, Any]) -> str:
    """`returned` の回答 `release` を受けたリクエスト `key` を、出し直しの理由を添えて閉じ、その理由を返す
    （`_reissue` と `_close_earlier` が共有する）。"""
    why = str(release["reason"]) if release.get("reason") else "耐久ワークフローが出し直しを求めた"
    plan.close_request(conn, plan_id, key, f"出し直す（{why}）", run.ACTOR)
    return why


def _organizer_reply(st: store.Store, q: Question, env: Mapping[str, str]) -> Optional[dict[str, Any]]:
    """リクエストへの回答（外のオーガナイザーのファイルか、計画のステートマシンのまとめたリリースの回答）。無ければ None。

    計画の結果の記録（`release_recorded`）は、リクエストが開いたままでも回答として返す。耐久ワークフローはレーンが受け取った
    記録の後に閉じるためである（#4304 の I1）。結果が `returned`（出し直し）の記録も返す。
    """
    root = external.organizer_dir(env)
    if root is not None:
        return external.read_answer(root, request_id(q))
    with store.transaction(st) as conn:
        found = release_request_of(conn, q)
    if found is None:
        return None
    held = found[2]
    return dict(held.release) if held is not None and held.release is not None else None


def _reissue(st: store.Store, q: Question, env: Mapping[str, str], observe: Observe) -> Optional[dict[str, Any]]:
    """`returned` を受けたリクエストを閉じ、今の対象で提示を更新してから、その提示のリクエストを開く（#5119 の I2）。

    `returned` は PR の HEAD が動いたときに届くので、保存済みの提示（`q.target`）のまま出し直さない。提示は `present` と同じ
    `showing`（`observe` で今の対象を読み、承認資料と提示を書き直す）で更新し、更新した提示で発行の条件（`_issuable`）を確かめる。
    閉じる記録と開く記録は、計画の排他（`lane.lock_plan`）を取ってから今の試行を読み直した同じトランザクションで書く。
    同じレーンを同時に観測しても、後の観測は閉じた `returned` を読み直さない。計画へ書く前に落ちればどちらも書かれない。
    提示が変わっていなければ次の観測が同じ `returned` を読んで打ち直し、変わっていれば次の発行（`request_release`）が
    新しい提示のリクエストを開き、`_close_earlier` が古い提示の `returned` を閉じる。

    計画のステートマシンのレーンだけで行う（外のオーガナイザーのファイルは `returned` を書かない）。出し直す対象が無いか、
    提示の書き換えが回答・開き直し・別の表示と重なったときは何も書かずに None。
    """
    if external.organizer_dir(env) is not None:
        return None
    v = run.read(st, q.machine_id)
    with showing(st, v, q, observe) as shown:
        if shown is None:
            return None
        now, _path = shown
        if not _issuable(st, v, now):
            return None
        _keep_seen(st.root, now)
        ident = request_id(now)
        with store.transaction(st) as conn:
            found = lane.sprint_row(conn, q.machine_id)
            if found is None:
                return None
            plan_id, name, _row = found
            lane.lock_plan(conn, plan_id)
            view, _ = lane.read_plan(conn, plan_id)
            held = plan_request(view, request_id(q))
            if held is None or held.closed is not None or held.release is None or held.release.get("result") != plan.RETURNED:
                return None
            why = _close_returned(conn, plan_id, held.key, held.release)
            # 更新した提示のリクエストが先に開いていれば（同じ ID なら今閉じたもの）、もう 1 本開かない
            live = plan_request(view, ident) if ident != request_id(q) else None
            body = dict(live.body) if live is not None else {**_request_fields(v, now, name), "kind": RELEASE_KIND}
            key = (
                live.key
                if live is not None
                else plan.open_request(conn, plan_id, body, f"レーン {name} のリリースのリクエスト（出し直し）", run.ACTOR)
            )
        requests.record_issued(st, v, now, requests.Sent("plan", body))
    return {
        "status": "ok",
        "summary": f"リリースのリクエスト {held.key} は出し直しを求められた（{why}）。今の提示で {key} を出し直した",
        "kind": "plan",
        "id": ident,
        "plan": plan_id,
        "request": key,
        "returned": held.key,
    }


# まとめたリリースの回答のキー → スプリントの文脈のキー（デプロイの出力）
RELEASED_OUTPUTS = {"version": PRODUCT_VERSION, "release": RELEASE_PR, "bundle": RELEASE_BUNDLE}
# 回答に残せるバージョンの保存先の種類（`ndf lanes release` が記録し、外のオーガナイザーは回答のファイルに書ける）
RELEASE_STORES = STORE_KINDS


def _recorded_where(reply: Mapping[str, Any], verified: bool = False) -> tuple[Optional[str], Optional[dict[str, Any]]]:
    """オーガナイザーがリリース記録に残した、バージョンの保存先の種類と本番の届け先の 1 行（#4513）。

    レーンが回答を受け取る時点の設定で決め直さない（その間に設定が変わると、リリースしていない届け先を記録する）。種類が 3 つの語の
    どれでもなければ記録されていないもの（None）とする。届け先は、種類が `none`（まとめの PR で入った回答は `versioned` も。ただし自動の行だけ）で、本番に届く行（`production_delivery` の
    `production_delivery` と同じ `on_production_channel` の条件）で、文脈の `delivery` の形に合うとき（同じモジュールの
    `fits_context`）だけ返す。外のオーガナイザーがベースブランチ向けの行を書いても、リリースの実績にしない。

    まとめの PR で入った回答の行が `branch` を明示していれば、反映を確かめた行（`verified`）のときだけ返す。計画は
    `records --landed` が確かめた PR のマージ先で行を選ぶ（`production_delivery.automatic_delivery`）ので、回答を読む時点の設定は
    読み直さない。外のオーガナイザーの回答のファイルの行は、同じ `records --landed` の届け先と一致したときだけ確かめた行とする
    （`_landed_on`）。
    """
    kind = reply.get("store")
    known = kind if kind in RELEASE_STORES else None
    row = reply.get("delivery")
    on_production = production_merge.on_production_channel(row)
    # まとめの PR で入った回答（`bundle`。#5119）は worker を起動しないので、種類が `none` 以外でも記録した届け先を使う。ただし届いたと
    # 言えるのはマージで届く自動の行だけ（手動の行は、まとめの PR が入っても利用者へ届いていない）
    bundle = bool(reply.get("bundle"))
    carried = known == store_kind_of(False) or (known in RELEASE_STORES and known != store_kind_of(None) and bundle)
    if bundle and not production_merge.automatic_row(row):
        return known, None
    if bundle and isinstance(row, Mapping) and row.get("branch") is not None and not verified:
        return known, None
    if not carried or not on_production or not isinstance(row, Mapping) or not production_delivery.fits_context(row):
        return known, None
    return known, dict(row)


def _released(reply: Mapping[str, Any], row: Optional[dict[str, Any]]) -> dict[str, Any]:
    """承認した回答が持つバージョンとリリース記録の PR（文脈の `product_version`・`release_pr`）。後の工程（閉じ・リリース後テスト）は
    文脈から読み、リリースの PR を探さない（#2783）。まとめの PR で入った回答は、リリース記録の PR の代わりにまとめの PR の番号
    （文脈の `release_bundle`）を持つ（#5119）。値の無いキーは書かない。承認した回答にだけ呼ぶ（承認しない回答の出力は空で、
    `take_reply` が決める）。

    オーガナイザーがリリース記録に残した届け先 `row`（`_recorded_where` が返したもの）があれば `delivery` として足す（バージョン番号を
    持たないリポジトリで、本番に届く行が 1 つに決まったときだけ残る）。デプロイの工程はこの記録だけから `delivery` を返し、worker を起動しない（#4513）。
    """
    out: dict[str, Any] = {name: str(reply[key]) for key, name in RELEASED_OUTPUTS.items() if reply.get(key)}
    if row is not None:
        out[DELIVERY] = row
    return out


# まとめの PR の番号 → `records --landed` が確かめた、入ったコミットの本番の自動の届け先を持つ結果（入っていなければ None）
Landed = Callable[[int], Optional[Mapping[str, Any]]]


def _landed_on(reply: Mapping[str, Any], landed: Optional[Landed]) -> bool:
    """外のオーガナイザーの回答の、まとめの PR の `branch` を明示した届け先が、`records --landed` が確かめた届け先と一致するか。

    回答のファイルの中の値どうしでなく、まとめの PR が本番へ入ったコミットの設定から選んだ行（`landed`）と照らす。照らす行が無い・
    読めないときは確かめていないものとし、届け先を残さない（利用者が手で終える案内に戻る）。読むのは承認した回答の、まとめの PR の
    `branch` を明示した行だけで、ほかの回答では読まない。"""
    row = reply.get("delivery")
    if landed is None or not reply.get("bundle") or not isinstance(row, Mapping) or row.get("branch") is None:
        return False
    try:
        got = landed(int(reply["bundle"]))
    except ra.PortError:  # noqa: NDF401 外部コマンド: 反映を確かめられなければ届け先を残さず、手で終える案内に倒す
        return False
    return got is not None and got.get(DELIVERY) == dict(row)


def take_reply(
    st: store.Store,
    machine_id: str,
    env: Mapping[str, str],
    observe: Observe = no_observe,
    post: Post = no_post,
    landed: Optional[Landed] = None,
) -> Optional[dict[str, Any]]:
    """リリース承認ゲートが待つリクエストに回答があれば、承認ゲートの回答（`organizer`）として書く。書いた結果を返す。

    見た対象はリクエストを出したときの対象で、その後に PR の head が変わっていれば回答は断られる（今の対象との検証は `answer`）。
    読むのは今の提示へのリクエストの回答だけで、資料を出し直す前のリクエストへの回答は読まない。
    回答が耐久ワークフローの `returned` なら、承認ゲートへ回答を書かずに、`observe` で提示を今の対象へ更新してリクエストを
    出し直す（`_reissue`。#5119）。`landed` は外のオーガナイザーの回答の届け先を照らす `records --landed` の読み（`_landed_on`）。
    """
    q = waiting(run.read(st, machine_id))
    if q is None or q.gate != RELEASE_GATE:
        return None
    q = _as_presented(st.root, q)
    reply = _organizer_reply(st, q, env)
    if reply is not None and reply.get("result") == plan.RETURNED:
        return _reissue(st, q, env, observe)
    if reply is None or reply.get("result") not in ORGANIZER_ANSWERS:
        return None
    value = ORGANIZER_ANSWERS[str(reply["result"])]
    if value not in q.choices:
        return None
    seen_file = _seen_path(st.root, q)
    seen = json.loads(seen_file.read_text(encoding="utf-8")) if seen_file.exists() else None
    reason = str(reply["reason"]) if reply.get("reason") else f"オーガナイザーのリリースの回答（{reply['result']}）"
    target = Target.from_dict(seen)
    # 承認のときだけ、回答の種類と届け先を 1 回解釈し、出力と release_store の両方に使う
    store_kind: Optional[str] = None
    outputs: dict[str, Any] = {}
    if value == run.APPROVED:
        # 計画のステートマシンの記録は反映を確かめた値で、外のオーガナイザーの回答のファイルは `records --landed` で照らす
        verified = external.organizer_dir(env) is None or _landed_on(reply, landed)
        store_kind, row = _recorded_where(reply, verified=verified)
        outputs = _released(reply, row)
    given = Answer(
        q.id,
        value,
        reason,
        "organizer",
        f"organizer:{request_id(q)}",
        seen=target,
        outputs=outputs,
        release_store=store_kind,
    )
    return answer(st, machine_id, given, observe, post)
