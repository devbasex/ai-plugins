"""レーンのリリースのリクエスト（リリース承認ゲート。`ndf.progress.gate` の部品）。

リクエストは外のオーガナイザーの下ならファイル（`external`）、計画のステートマシンのレーンならリクエストの事象（`plan.open_request`）で出し、
リクエストへの回答を承認ゲートの回答（`organizer`）として書く。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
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
    presented_id,
    read_presented,
    release_request_of,
    request_id,
    sprint_issues,
    waiting,
)
from ndf.progress.plan import external

# 外のオーガナイザーの回答 → 承認ゲートの回答


def _request_fields(v: run.View, q: Question, lane_name: Optional[str]) -> dict[str, Any]:
    issues = sprint_issues(v)
    return {
        "id": request_id(q),
        "lane": lane_name,
        "prs": [q.pr] if q.pr is not None else [],
        "issues": issues,
        "sprint_state": v.machine_id,
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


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

    呼び手は開き直し・回答と共有する排他（`store.approval_lock`）を、提示を書く前から持つ（`present`）。持った後の質問と
    提示が `q` と違えば出さない（読んだ後に開き直しが確定すると、取り下げた後のリクエストを出してしまう）。
    """
    if q.gate != RELEASE_GATE:
        return None
    with store.transaction(st) as conn:
        # 事象が増えたときだけ履歴を読み直す
        if store.last_seq(conn, v.machine_id) != v.events[-1].seq:
            v = run.view(conn, v.machine_id)
    # 手で終えた回答待ちは手で行ったデプロイを閉じるためのものなので、まとめたリリースのリクエストを出さない
    if run.step_progress(v, q.stage).held_finish is not None or requests.current_request(v, st.root) != request_id(q):
        return None
    return _record_and_send(st, v, q, env)


def _record_and_send(st: store.Store, v: run.View, q: Question, env: Mapping[str, str]) -> Optional[dict[str, Any]]:
    """出すと決めた後の `request_release`。見た対象を残し、発行を記録してから出し先へ出す。"""
    seen = _seen_path(st.root, q)
    if not seen.exists():
        seen.parent.mkdir(parents=True, exist_ok=True)
        seen.write_text(json.dumps(q.target.as_dict()) + "\n", encoding="utf-8")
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
    body = external.request_body(_request_fields(v, q, env.get("NDF_ORGANIZER_LANE")), version)
    sent = requests.Sent("file", body, external.request_path(root, request_id(q)))
    requests.record_issued(st, v, q, sent)
    path, created = external.write_request(root, body)
    _record_created(st, v, q, sent, external.file_identity(path) if created else None)
    return {"kind": "file", "id": request_id(q), "path": str(path)}


# 作成の記録の追記に失敗したリクエストの、ファイルを見分ける値を残すファイル名の末尾（承認資料の隣に置く）
UNRECORDED_SUFFIX = ".created.json"


def _record_created(st: store.Store, v: run.View, q: Question, sent: requests.Sent, made: Optional[dict[str, int]]) -> None:
    """NDF が新しく作ったファイル（`made` はその見分ける値）を「作った」と記録する。

    先にある同じ中身のファイルは利用者が置いたコピーかもしれないので、記録しない。追記に失敗しても、ファイルは公開済みなので
    出せたことにする。見分ける値をファイルに残して警告し、次の表示でリクエストがそのままなら追記だけをやり直して、そのファイルを消す。"""
    pending = _seen_path(st.root, q).with_name(presented_id(q) + UNRECORDED_SUFFIX)
    if made is None and pending.exists() and sent.path is not None:
        held = json.loads(pending.read_text(encoding="utf-8"))
        made = held if held == external.file_identity(sent.path) else None
    if made is None:
        return
    try:
        requests.record_issued(st, v, q, sent, created=True, identity=made)
    except (store.Conflict, durable.StoreStopped, sa.exc.SQLAlchemyError) as exc:
        pending.write_text(json.dumps(made) + "\n", encoding="utf-8")
        st.warnings.append(
            f"リリースのリクエストは出したが、作成の記録を追記できなかった（次に承認の質問を表示すると追記し直す）: {type(exc).__name__}"
        )
        return
    pending.unlink(missing_ok=True)


def _open_request(st: store.Store, q: Question, plan_id: str, name: str, body: dict[str, Any]) -> str:
    """計画のステートマシンへリクエストの事象を書き、リクエストのキーを返す。"""
    with store.transaction(st) as conn:
        _close_earlier(conn, plan_id, q)
        return plan.open_request(conn, plan_id, body, f"レーン {name} のリリースのリクエスト", run.ACTOR)


def _close_earlier(conn: Any, plan_id: str, q: Question) -> None:
    """同じ質問の、出し直す前の提示へのリクエストで回答の無いものを閉じる（古い資料への回答を新しい提示に使わない）。"""
    view, _ = lane.read_plan(conn, plan_id)
    prefix, now = f"{RELEASE_KIND}-{q.id}", request_id(q)
    for r in view.requests.values():
        ident = r.body.get("id")
        if r.body.get("kind") != RELEASE_KIND or not isinstance(ident, str) or ident == now or not ident.startswith(prefix):
            continue
        if r.closed is None and r.release is None:
            plan.close_request(conn, plan_id, r.key, "待ちの間に承認の対象が変わり、資料を出し直した", run.ACTOR)


def _organizer_reply(st: store.Store, q: Question, env: Mapping[str, str]) -> Optional[dict[str, Any]]:
    """リクエストへの回答（外のオーガナイザーのファイルか、計画のステートマシンのまとめたリリースの回答）。無ければ None。"""
    root = external.organizer_dir(env)
    if root is not None:
        return external.read_answer(root, request_id(q))
    with store.transaction(st) as conn:
        found = release_request_of(conn, q)
    if found is None:
        return None
    held = found[2]
    return dict(held.release) if held is not None and held.release is not None else None


# まとめたリリースの回答のキー → スプリントの文脈のキー（デプロイの出力）
RELEASED_OUTPUTS = {"version": PRODUCT_VERSION, "release": "release_pr"}
# 回答に残せるバージョンの保存先の種類（`ndf lanes release` が記録し、外のオーガナイザーは回答のファイルに書ける）
RELEASE_STORES = STORE_KINDS


def _recorded_where(reply: Mapping[str, Any]) -> tuple[Optional[str], Optional[dict[str, Any]]]:
    """オーガナイザーがリリース記録に残した、バージョンの保存先の種類と本番の届け先の 1 行（#4513）。

    レーンが回答を受け取る時点の設定で決め直さない（その間に設定が変わると、リリースしていない届け先を記録する）。種類が 3 つの語の
    どれでもなければ記録されていないもの（None）とする。届け先は、種類が `none` で、本番に届く行（`production_delivery` の
    `production_delivery` と同じ `on_production_channel` の条件）で、文脈の `delivery` の形に合うとき（同じモジュールの
    `fits_context`）だけ返す。外のオーガナイザーがベースブランチ向けの行を書いても、リリースの実績にしない。
    """
    kind = reply.get("store")
    known = kind if kind in RELEASE_STORES else None
    row = reply.get("delivery")
    production = production_merge.on_production_channel(row)
    if known != store_kind_of(False) or not production or not isinstance(row, Mapping) or not production_delivery.fits_context(row):
        return known, None
    return known, dict(row)


def _released(reply: Mapping[str, Any], row: Optional[dict[str, Any]]) -> dict[str, Any]:
    """承認した回答が持つバージョンとリリース記録の PR（文脈の `product_version`・`release_pr`）。後の工程（閉じ・リリース後テスト）は
    文脈から読み、リリースの PR を探さない（#2783）。値の無いキーは書かない。承認した回答にだけ呼ぶ（承認しない回答の出力は空で、
    `take_reply` が決める）。

    オーガナイザーがリリース記録に残した届け先 `row`（`_recorded_where` が返したもの）があれば `delivery` として足す（バージョン番号を
    持たないリポジトリで、本番に届く行が 1 つに決まったときだけ残る）。デプロイの工程はこの記録だけから `delivery` を返し、worker を起動しない（#4513）。
    """
    out: dict[str, Any] = {name: str(reply[key]) for key, name in RELEASED_OUTPUTS.items() if reply.get(key)}
    if row is not None:
        out[DELIVERY] = row
    return out


def take_reply(
    st: store.Store, machine_id: str, env: Mapping[str, str], observe: Observe = no_observe, post: Post = no_post
) -> Optional[dict[str, Any]]:
    """リリース承認ゲートが待つリクエストに回答があれば、承認ゲートの回答（`organizer`）として書く。書いた結果を返す。

    見た対象はリクエストを出したときの対象で、その後に PR の head が変わっていれば回答は断られる（今の対象との検証は `answer`）。
    読むのは今の提示へのリクエストの回答だけで、資料を出し直す前のリクエストへの回答は読まない。
    """
    q = waiting(run.read(st, machine_id))
    if q is None or q.gate != RELEASE_GATE:
        return None
    q = _as_presented(st.root, q)
    reply = _organizer_reply(st, q, env)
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
        store_kind, row = _recorded_where(reply)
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
