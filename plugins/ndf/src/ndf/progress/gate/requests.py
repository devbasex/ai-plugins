"""出したリリースのリクエストの記録と取り下げ（`ndf.progress.gate` の部品。#4520 の決定 9）。

記録はステートマシンの事象 `request_issued` で持つ。開き直しは、開き直す工程のリクエストを取り下げる: 計画の
ステートマシンへ出した分は事象で閉じ、外のオーガナイザーへ書いたファイルは、NDF が作ったと確かめられ中身が記録と
一致し、作った後に置き直されていないものだけを消す。取り下げをファイルの有無で見分けられない分は、`current_request` でリクエストの ID の有効性を確かめる。
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import tempfile
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Optional

from ndf.progress import command, lane, model, plan, run, store
from ndf.progress.gate.asking import (
    RELEASE_GATE,
    RELEASE_KIND,
    Question,
    material_path,
    private_temp,
    read_presented,
    request_id,
    waiting,
)
from ndf.progress.plan import external
from ndf.progress.run_view import ANSWERED, MATERIAL_DIR, REQUEST_ISSUED

# 承認資料の隣に置く、リクエストを出したときに見た対象のファイル名の末尾
SEEN_SUFFIX = ".seen.json"
# DB へ追記できなかった作成の記録を残すファイル名の末尾（承認資料と同じ場所に置く）
CREATED_SUFFIX = ".created.json"
# 取り下げでリクエストのファイルを移す一時ディレクトリの名前の先頭
ASIDE_PREFIX = ".withdraw-"
# 取り下げの対象の工程と承認ゲート
Gates = Collection[tuple[str, str]]


@dataclass(frozen=True)
class Sent:
    """出すリクエスト 1 件の出し先と中身。`sink` は `file`・`plan`・`none` で、`path` はファイルのときだけ持つ。"""

    sink: str
    body: Mapping[str, Any]
    path: Optional[Path] = None


@dataclass(frozen=True)
class Issued:
    """出したリクエスト 1 件の記録。`path` はファイルで出したときだけ持ち、`created` は NDF が新しく作った記録。

    `identity` は作った直後のファイルを見分ける値（`external.file_identity`）で、`created` の記録だけが持つ。"""

    stage: str
    ident: str
    path: Optional[Path]
    body: Mapping[str, Any]
    created: bool
    identity: Optional[Mapping[str, int]] = None


def record_issued(
    st: store.Store, v: run.View, q: Question, sent: Sent, created: bool = False, identity: Optional[Mapping[str, int]] = None
) -> None:
    """事象 `request_issued` を追記する。同じ ID・発行先・`created`・`identity` の組は 2 度書かない。追記がぶつかれば打ち直す。

    `v` に記録があれば、トランザクションを開かない（同じ質問を表示し直すたびに履歴を読み直さない）。"""
    ident = request_id(q)
    where = None if sent.path is None else str(sent.path)
    payload = {
        "stage": q.stage,
        "gate_id": q.id,
        "id": ident,
        "sink": sent.sink,
        "path": where,
        "body": dict(sent.body),
        "created": created,
        "identity": None if identity is None else dict(identity),
    }
    key = f"{REQUEST_ISSUED}:{v.machine_id}:{ident}:{where}:{created}"
    if identity is not None:
        # 回収された後に作り直したファイルは、新しい見分ける値を記録する
        key += f":{identity['ino']}:{identity['ctime_ns']}"
    if any(ev.draft.dedupe_key == key for ev in v.events):
        return
    draft = model.EventDraft(REQUEST_ISSUED, run.ACTOR, None, payload=payload, dedupe_key=key, rev=v.rev)
    attempts = command.append_attempts()
    for attempt in range(1, attempts + 1):
        try:
            with store.transaction(st) as conn:
                store.append_events(conn, v.machine_id, [draft], store.last_seq(conn, v.machine_id))
            return
        except store.Conflict:
            if attempt == attempts:
                raise


def issued(v: run.View, stages: Collection[str]) -> list[Issued]:
    """指定の工程が、その工程の直近の開き直しより後に出したリクエストの記録を古い順に返す（前の分は取り下げ済み）。"""
    since = {stage: v.last_reopened(stage) for stage in stages}
    out = []
    for ev in v.events:
        if ev.draft.kind != REQUEST_ISSUED:
            continue
        p = run.event_payload(ev)
        if p.get("stage") in since and ev.seq > since[p["stage"]]:
            path = None if p["path"] is None else Path(p["path"])
            out.append(Issued(str(p["stage"]), str(p["id"]), path, p["body"], p["created"] is True, p.get("identity")))
    return out


def _created_path(work: Path, ident: str, path: Path) -> Path:
    """リクエストの ID と発行先ごとの、作成の記録のファイル（`work` はステートマシンの作業の保存先）。"""
    return work / MATERIAL_DIR / f"{ident}-{hashlib.sha256(str(path).encode()).hexdigest()[:12]}{CREATED_SUFFIX}"


def keep_created(work: Path, ident: str, path: Path, body: Mapping[str, Any], identity: Mapping[str, int]) -> None:
    """DB へ追記できなかった作成の記録（発行した `body` と、そのとき取った `identity` の組）をファイルに残す。書けなければ `OSError`。

    本文も残すのは、同じ ID を再発行すると DB の事象にある本文が前の発行のものになりうるためである。

    一時ファイルから差し替えるので、途中で止まっても書きかけは残らない。取り下げ（`withdraw_files`）が読んで消す。"""
    target = _created_path(work, ident, path)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    kept = {"body": dict(body), "identity": dict(identity)}
    with private_temp(target.parent, json.dumps(kept, ensure_ascii=False) + "\n") as tmp:
        os.replace(tmp, target)


def _with_kept(work: Path, r: Issued) -> list[Issued]:
    """記録 `r` に、ファイルに残した作成の記録があれば足して返す。読めないか形式の違うファイルは作成の証拠に使わない。"""
    if r.path is None:
        return [r]
    try:
        held = json.loads(_created_path(work, r.ident, r.path).read_text(encoding="utf-8"))
        body, identity = held["body"], held["identity"]
    except (OSError, ValueError, KeyError, TypeError):
        # 無いか読めない記録は、作ったと確かめられないものとして扱う
        return [r]
    if not isinstance(body, dict) or not isinstance(identity, dict):
        return [r]
    return [r, replace(r, created=True, body=body, identity=identity)]


def withdraw_files(records: Sequence[Issued], work: Path) -> list[str]:
    """NDF が作ったと確かめられ、中身が記録と一致するリクエストのファイルを消し、残したものと無いものを警告にする。

    同じパスへ置き直されたファイル（作った直後の `identity` と違う）は、中身が同じでも消さない。利用者が置いたかもしれない。

    DB へ追記できなかった作成の記録は `work`（ステートマシンの作業の保存先）のファイルから足し、扱い終えた分のファイルを消す。

    前の取り下げが途中で止まって移した先に残ったファイル（`_resume_moved`）は、先に片付ける。

    リクエストのファイルを消せないか、移したファイルを元のパスへ戻せなければ `model.Refused`（呼び手は何も記録しない。
    打ち直すと残りを扱う）。作成の記録の
    ファイルを消せないだけなら、パスを警告にして続ける（リクエストは扱い終えている）。"""
    files: dict[Path, list[Issued]] = {}
    for r in records:
        if r.path is not None:
            files.setdefault(r.path, []).extend(_with_kept(work, r))
    warnings = []
    for path, held in files.items():
        removed, resumed = _resume_moved(path, held)
        warnings.extend(resumed)
        # 前の取り下げの残りを消し終え、元のパスにも何も無ければ、無いことは知らせない
        left = None if removed and not path.exists() else _withdraw_path(path, held)
        if left is not None:
            warnings.append(left)
        for ident in {r.ident for r in held}:
            kept = _created_path(work, ident, path)
            try:
                kept.unlink(missing_ok=True)
            except OSError as exc:
                warnings.append(f"作成の記録のファイルを消せなかった（{type(exc).__name__}）: {kept}")
    return warnings


def _what(path: Path, held: Sequence[Issued]) -> str:
    return f"リクエスト {held[-1].ident}（{path}）"


def _aside_prefix(path: Path) -> str:
    """`path` のファイルを移す一時ディレクトリの名前の先頭。移す前に名前で元のファイルを残すので、止まっても辿れる。"""
    return f"{ASIDE_PREFIX}{path.name}-"


def _resume_moved(path: Path, held: Sequence[Issued]) -> tuple[bool, list[str]]:
    """前の取り下げが移した後に止まった（プロセスの停止か削除の失敗）ファイルを片付け、（消したか, 警告）を返す。

    移した先のファイルは作成の記録 `held` と照らし、NDF が作ったものは消す（消せなければ `model.Refused`）。違うものは
    元のパスへ戻す（戻せなければ `model.Refused`）。空の一時ディレクトリは消す。名前が同じでも実ディレクトリでないものは
    取り下げが作ったものではないので触らない。"""
    removed, warnings = False, []
    for aside in sorted(path.parent.glob(f"{glob.escape(_aside_prefix(path))}*")):
        if aside.is_symlink() or not aside.is_dir():
            continue
        taken = aside / path.name
        if taken.exists():
            found = external.read_request(taken)
            made = [r.identity for r in held if r.created and external.matches_request(found, r.body)]
            got = external.file_identity(taken)
            if any(_same_moved(got, identity) for identity in made):
                _unlink_moved(taken, _what(path, held))
                removed = True
            else:
                warnings.append(_put_back(taken, path, _what(path, held)))
        if not any(aside.iterdir()):
            aside.rmdir()
    return removed, warnings


def _same_moved(got: Optional[Mapping[str, int]], checked: Optional[Mapping[str, int]]) -> bool:
    """移したファイルが照らしたものと同じか。移すと状態の更新時刻が変わるので、inode と中身の更新時刻を比べる。"""
    return got is not None and checked is not None and (got["ino"], got["mtime_ns"]) == (checked["ino"], checked["mtime_ns"])


def _unlink_moved(taken: Path, what: str) -> None:
    """移した先のファイルを消す。消せなければ `model.Refused`（開き直さないので作成の記録が残り、打ち直すと消し直す）。"""
    try:
        taken.unlink()
    except OSError as exc:
        raise model.Refused(f"{what} を移した先 {taken} から消せないので、開き直さない（打ち直すと残りを消す）: {exc}") from None


def _put_back(taken: Path, path: Path, what: str) -> str:
    """照らしたものと違うファイルを元のパスへ戻し、警告を返す。

    戻せなければ `model.Refused`。開き直しを記録するとこの発行先は扱われなくなり、ファイルが移した先に残り続ける。"""
    try:
        # 戻した直後に止まった分は同じ実体なので、移した先の名前を外すだけでよい
        if not (path.exists() and path.samefile(taken)):
            # ハードリンクは、元のパスに別のファイルがあれば置き換えずに失敗する
            os.link(taken, path)
        taken.unlink()
    except OSError as exc:
        raise model.Refused(
            f"{what} の照らしたものと違うファイルを元のパスへ戻せないので、開き直さない"
            f"（ファイルは {taken} に残した。元のパスを空けるか、このファイルを移してから打ち直す）: {exc}"
        ) from None
    return f"{what} は未取り下げ: 照らした後に置き直されたか変えられたので消していない"


def _withdraw_path(path: Path, held: Sequence[Issued]) -> Optional[str]:
    """発行先 1 件の記録 `held` を照らし、NDF が作ったままのファイルを消す。残したか無ければ警告を返す。移せなければ `model.Refused`。"""
    what = _what(path, held)
    made = [r for r in held if r.created]
    gone = f"{what} のファイルが無い（取り下げ済みか、回収されたか、別の機械で出した）"
    if not path.exists():
        return gone
    if not made:
        return f"{what} は未取り下げ: NDF が作ったと確かめられないので消していない"
    # 本文と見分ける値は、同じ発行の記録の組で照らす
    found = external.read_request(path)
    same = [r for r in made if external.matches_request(found, r.body)]
    if not same:
        return f"{what} は未取り下げ: 中身が出したときと違うので消していない"
    now = external.file_identity(path)
    if now is None or all(r.identity != now for r in same):
        return f"{what} は未取り下げ: 出した後に置き直されたか変えられたので消していない"
    return _remove_checked(path, what, gone, now)


def _remove_checked(path: Path, what: str, gone: str, checked: Mapping[str, int]) -> Optional[str]:
    """照らしたファイル（`checked`）だけを消す。残したか無ければ警告を返し、移せないか、消すことも戻すことも
    できなければ `model.Refused`。

    照らした後で同じパスへ別のファイルが置かれうるので、パスを直接は消さない。専用の一時ディレクトリへ移し、移した実体が
    照らしたものと同じときだけ消す。移した後に止まった分は、打ち直しの `_resume_moved` が片付ける。"""
    aside = None
    try:
        aside = Path(tempfile.mkdtemp(prefix=_aside_prefix(path), dir=path.parent))
        taken = path.rename(aside / path.name)
    except OSError as exc:
        if aside is not None:
            aside.rmdir()
        if isinstance(exc, FileNotFoundError):
            return gone
        raise model.Refused(f"{what} を消せないので、開き直さない（打ち直すと残りを消す）: {exc}") from None
    left = None
    if _same_moved(external.file_identity(taken), checked):
        _unlink_moved(taken, what)
    else:
        left = _put_back(taken, path, what)
    # 移した先に残したファイルがあれば、ディレクトリも残す
    if not any(aside.iterdir()):
        aside.rmdir()
    return left


def unrecorded_requests(v: run.View, gates: Gates, root: Path, env: Mapping[str, str], known: Collection[str] = ()) -> list[str]:
    """記録の無い改修前のリクエストを、見た対象のファイル（`.seen.json`）から探して警告にする（消さない）。

    `known` は計画のステートマシンにあるリクエストの ID（計画の事象で閉じるので、警告しない）。"""
    recorded = {*known, *(r.ident for r in issued(v, [stage for stage, _ in gates]))}
    organizer = external.organizer_dir(env)
    idents = [ident for stage, gate in gates if gate == RELEASE_GATE for ident in _seen_idents(v, stage, root)]
    return [_unrecorded_warning(ident, organizer) for ident in idents if ident not in recorded]


def _seen_idents(v: run.View, stage: str, root: Path) -> list[str]:
    """直近の開き直しより後に回答したか、今待っている質問の、見た対象のファイルがあるリクエストの ID。"""
    since = v.last_reopened(stage)
    asked = [run.event_payload(e).get("gate_id") for e in v.row_events(stage) if e.seq > since and e.draft.kind == ANSWERED]
    now = waiting(v)
    if now is not None and now.stage == stage:
        asked.append(now.id)
    out: list[str] = []
    for qid in dict.fromkeys(str(i) for i in asked if i):
        folder = material_path(root, Question(qid, v.machine_id, stage, "", RELEASE_GATE, ())).parent
        seen = sorted(folder.glob(f"{qid}*{SEEN_SUFFIX}"))
        out.extend(f"{RELEASE_KIND}-{p.name.removesuffix(SEEN_SUFFIX)}" for p in seen)
    return out


def _unrecorded_warning(ident: str, organizer: Optional[Path]) -> str:
    path = None if organizer is None else external.request_path(organizer, ident)
    where = f"（{path}）" if path is not None and path.exists() else ""
    return f"リクエスト {ident}{where} は発行先の記録が無いので消していない。ファイルで出していれば、消すかを決める"


# スプリントを持つレーンの計画の ID と、このステートマシンのリリースのリクエスト
PlanRequests = tuple[Optional[str], list[lane.Request]]


def plan_requests(conn: Any, machine_id: str, gates: Gates) -> PlanRequests:
    """開き直す承認ゲート `gates` で取り下げうる、計画のリクエストを探す。

    リリース承認ゲートが無ければ探さずに（None, 空）。レーンの外でも（None, 空）。"""
    if not any(gate == RELEASE_GATE for _, gate in gates):
        return None, []
    found = lane.sprint_row(conn, machine_id)
    if found is None:
        return None, []
    view, _ = lane.read_plan(conn, found[0])
    ours = [r for r in view.requests.values() if r.body.get("kind") == RELEASE_KIND and r.body.get("sprint_state") == machine_id]
    return found[0], ours


def close_plan_requests(conn: Any, v: run.View, gates: Gates, found: PlanRequests) -> None:
    """開き直すリリース承認ゲートの、開いている計画のリクエストを閉じる（開き直しと同じトランザクション）。

    `found` は同じトランザクションで `plan_requests` が返した値。"""
    plan_id, ours = found
    if plan_id is None:
        return
    names = {stage for stage, gate in gates if gate == RELEASE_GATE}
    # 開き直さない工程が出したと記録にあるリクエストは残す
    others = [s.name for s in v.snap.stages if s.name not in names]
    kept = {r.ident for r in issued(v, others)}
    for r in ours:
        if r.closed is None and r.release is None and r.body.get("id") not in kept:
            plan.close_request(conn, plan_id, r.key, "承認ゲートの工程を開き直した", run.ACTOR)


def current_request(v: run.View, root: Path) -> Optional[str]:
    """今待っているリリース承認の質問と、提示した対象から作るリクエストの ID。待っていなければ None。"""
    q = waiting(v)
    if q is None or q.gate != RELEASE_GATE:
        return None
    return request_id(replace(q, target=read_presented(root, q)))
