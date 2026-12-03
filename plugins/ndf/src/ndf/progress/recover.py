"""延長枠切れで止まった工程の続け方（#5120 の受け入れ条件 12）。

- `recovery_metrics`: 止まった工程の結果（`ndf progress next`・`wait`）に載せる `metrics.recovery`。対象の停止かを、テンプレートと
  欠けだけで先に決め（`run_failed.recovery_target`）、対象のときだけプランの記録・元の clone の設定・レビューの起動形式を読む
- `recover`: `ndf progress recover` の本体。確かめる → 回答を記録する → 設定を書き換える（`extend` だけ）→ 工程を動かす → 返す、の
  順に進み、済んだ処理は事象（`recovery_answered`・`recovery_applying`・`recovery_applied`・理由の文）から読んで飛ばす
- `settings_state`・`write_extension_rounds`: 元の clone の `.ndf/review.json` の状態と、`limits.extension_rounds` の書き換え

工程を動かす操作（`retry`・開き直し・中止）は上の層（`ndf.progress.gate.finishing`）が持つので、呼び手が `moves` で渡す。
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Optional

from ndf import contracts
from ndf.adapters import git_parse
from ndf.contracts import result
from ndf.core import durable_locks, places, route
from ndf.progress import approval_decide, command, invoke, model, plan_runs, run_failed, stages, store
from ndf.progress.folding import Recovery, recovery_records, step_location, step_progress
from ndf.progress.run_view import (
    CONDUCTOR,
    DISABLED,
    FAILED,
    FINISHED,
    RECOVERY_ANSWERED,
    RECOVERY_APPLIED,
    RECOVERY_APPLYING,
    View,
    event_payload,
    last_event,
    migrated_order,
    work_root,
)

TOOL = run_failed.TOOL
# 開き直しで進みが記録されていない工程の状態
PENDING = model.rules()[("sprint", "created")].state
# 元の clone の `.ndf/review.json` の状態（`settings_state`）。書けるのは無いか有効なときだけ
ABSENT, WRITABLE, LINKED, LEGACY, INVALID = "absent", "writable", "linked", "legacy", "invalid"
SETTABLE = (ABSENT, WRITABLE)
# 設定の形（表 ndf-files の行 review のスキーマ）と、書き換えを 1 つずつにするロックのファイル（保存先の根の下）
REVIEW_SCHEMA = "schemas/ndf-settings/review.schema.json"
LOCK_NAME = "review-settings.lock"
# 設定が無いときに作る中身（version 1 は重点 `focus` を必須にするので、空の重点を置く）
NEW_SETTINGS: dict[str, Any] = dict(version=1, focus=[])
# 予備延長枠の基本の大きさのキー（`limits` の下）と、旧版のキー
EXTENSION_KEY, LEGACY_KEY = "extension_rounds", "rounds"
# 工程を動かす操作（`argparse.Namespace`・打った場所・保存先 → 結果 JSON）
Move = Callable[[argparse.Namespace, Path, store.Store], dict[str, Any]]
Read = Callable[[Path], Optional[bytes]]


# --- 元の clone の設定 ----------------------------------------------------------------------------


def review_path(main: Path) -> Path:
    """元の clone の `.ndf/review.json`（表 ndf-files の行 review）。"""
    return main / places.file_relpath("review")


def settings_state(main: Path) -> str:
    """元の clone の `.ndf/review.json` の状態。`linked`（`.ndf` か `review.json` がリンク）・`absent`・`legacy`（`limits` に旧版の
    `rounds`）・`invalid`（読めない・JSON でない・ほかの形の誤り）・`writable` のどれか。

    `legacy` と `invalid` を分けるのは、`ndf settings migrate` が効くのが `legacy` だけだからである（JSON として読めない設定では
    移行のコマンドも止まる）。"""
    path = review_path(main)
    if path.parent.is_symlink() or path.is_symlink():
        return LINKED
    if not path.exists():
        return ABSENT
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return INVALID
    held = doc.get("limits") if isinstance(doc, dict) else None
    if isinstance(held, dict) and LEGACY_KEY in held:
        return LEGACY
    return INVALID if contracts.schema_errors(doc, REVIEW_SCHEMA) else WRITABLE


def blocked_detail(main: Path, state: str) -> str:
    """書けない設定で A の回答を断る文（記録の前の確かめと、書き換えの再開で同じ文を返す）。"""
    path = review_path(main)
    if state == LINKED:
        return (
            f"元の clone の {path.parent} か {path} がシンボリックリンクで、書き換えても読まれない。実体にしてから同じ recover を打ち直す"
        )
    if state == LEGACY:
        return (
            f"{path} の limits.rounds は廃止した。ndf settings migrate --root {main} で示された差分を確かめ、示された --apply <差分のハッシュ> を"
            "付けて打ち直して適用してから、同じ recover を打ち直す"
        )
    return f"{path} を読めないか形が違う。JSON として読める正しい形に直してから、同じ recover を打ち直す"


def _raw(path: Path) -> Optional[bytes]:
    try:
        return path.read_bytes()
    except FileNotFoundError:  # noqa: NDF401 ファイル: 設定が無いことを None で返し、書き換えが空の重点の設定を作る
        return None


def _settings_doc(raw: Optional[bytes]) -> tuple[dict[str, Any], Optional[int]]:
    """設定の中身と、今の `limits.extension_rounds`（整数値でなければ None）。無いファイルは空の重点だけの設定（`NEW_SETTINGS`）。"""
    doc = json.loads(raw) if raw is not None else dict(NEW_SETTINGS)
    if not isinstance(doc, dict):
        raise ValueError("設定が JSON のオブジェクトでない")
    held = doc.get("limits") if isinstance(doc.get("limits"), dict) else {}
    value = held.get(EXTENSION_KEY)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return doc, value if isinstance(value, int) and not isinstance(value, bool) else None


def _temp(path: Path, doc: Mapping[str, Any]) -> Path:
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    return Path(name)


def write_extension_rounds(
    main: Path,
    value: int,
    lock: Path,
    *,
    on_replace: Optional[Callable[[Optional[int], int], None]] = None,
    read: Read = _raw,
) -> tuple[Optional[int], int]:
    """元の clone の `limits.extension_rounds` を、今の値より大きいときだけ `value` にし、（前の値, 後の値）を返す。

    書かなかったときは読んだ値を前と後の両方に入れる。ファイルが無ければ `NEW_SETTINGS` で作り、`limits` の外の設定項目と `limits` の
    ほかのキーを保つ。`recover` どうしは `lock` の排他で読み取りから置き換えまでを 1 つずつにする。手での編集はロックを取らない
    ので、一時ファイルを書いた後、置き換えの直前に読み直し、変わっていれば最新の内容で判定し直す。`on_replace` は置き換えの直前に
    （前の値, 後の値）で呼ぶ（事象 `recovery_applying` を書く口）。"""
    path = review_path(main)
    path.parent.mkdir(parents=True, exist_ok=True)
    with durable_locks.exclusive_lock(lock):
        raw = read(path)
        while True:
            doc, current = _settings_doc(raw)
            if current is not None and current >= value:
                return current, current
            held = doc["limits"] if isinstance(doc.get("limits"), dict) else {}
            tmp = _temp(path, {**doc, "limits": {**held, EXTENSION_KEY: value}})
            latest = read(path)
            if latest != raw:
                tmp.unlink()
                raw = latest
                continue
            if on_replace is not None:
                on_replace(current, value)
            os.replace(tmp, path)
            return current, value


# --- 止まった工程の結果に載せる続け方 ----------------------------------------------------------------


def clone_root(root: Path) -> Optional[Path]:
    """保存先の根から求めた元の clone（主 worktree）。求められなければ None。"""
    try:
        return places.main_dir(root)
    except places.PlaceError:  # noqa: NDF401 外部コマンド: git で主 worktree を求められなければ、設定を書けないものとして A を載せない
        return None


def machine_repo(st: store.Store, machine_id: str) -> Optional[str]:
    """ステートマシンの記録の `repo`（作成の時のリモートの URL）。"""
    with store.transaction(st) as conn:
        meta = store.read_machine(conn, machine_id)
    return str(meta["repo"]) if meta is not None and meta["repo"] else None


def restart_of(work_dir: Path) -> run_failed.Restart:
    """打ち直しの再開点（`invoke.plan_start` と同じ規則）。前の回の記録が無いか読めなければ `known` が偽。"""
    try:
        record, _ = plan_runs.previous(work_dir)
        return run_failed.Restart(True, invoke.plan_start(work_dir)) if record is not None else run_failed.Restart(False)
    except (OSError, ValueError, KeyError, contracts.ContractError, route.RouteError):
        return run_failed.Restart(False)


def _plan_step(s: stages.StageDef, step: Any) -> Optional[stages.StepDef]:
    """止まったステップのうち、プランを呼ぶもの（テンプレートの名前を `with.plan` に持つ）。"""
    found = next((st for st in s.steps if st.id == step), None)
    return found if found is not None and invoke.kind_of(found) == invoke.PLAN and isinstance(found.args.get("plan"), str) else None


def earlier_stages(v: View, s: stages.StageDef) -> dict[str, list[str]]:
    """止まった工程より前に終了した工程 → 開き直す工程（その工程と、それより後ろで進みが記録された工程）。"""
    names = [x.name for x in v.snap.stages]
    rows = v.rows
    out: dict[str, list[str]] = {}
    for i, name in enumerate(names[: names.index(s.name)]):
        if name in rows and rows[name].state == FINISHED:
            out[name] = [n for n in names[i:] if n in rows and rows[n].state not in (PENDING, DISABLED)]
    return out


def review_pr_url(v: View, s: stages.StageDef, repo: Optional[str]) -> str:
    """レビューの対象の PR の URL。番号は設計承認ゲートの対象の PR と同じ規則（`approval_decide.gate_pr`）で取る。"""
    number = approval_decide.gate_pr(v.context(), s, step_progress(v, s.name).done, approval_decide.DESIGN_GATE, by_hand=False)
    url = approval_decide.pr_url(git_parse.repo_of_url(repo) if repo else None, number)
    return url if url is not None else ""


def recovery_metrics(
    v: View, s: stages.StageDef, ev: model.Event, gaps: list[dict[str, str]], st: store.Store, *, writable: Optional[bool] = None
) -> Optional[dict[str, Any]]:
    """失敗の事象 `ev` で止まった工程 `s` の `metrics.recovery`。対象の停止でなければ None（何も読まない）。

    `writable` を渡すと、元の clone の設定を読まずにその値を `settings_writable` にする（`recover` が組み直すとき）。"""
    step = _plan_step(s, event_payload(ev).get("step"))
    if step is None or not run_failed.recovery_target(step.args["plan"], gaps):
        return None
    work_dir = work_root(st.root, v.machine_id) / s.id / step_location(step.id, step_progress(v, s.name))
    main = clone_root(st.root)
    settable = writable if writable is not None else main is not None and settings_state(main) in SETTABLE
    by_default = main is not None and invoke.review_by_default(main)
    earlier = earlier_stages(v, s)
    stop = run_failed.Stop(v.machine_id, s.name, ev.seq, step.args["plan"], gaps, restart_of(work_dir), settable, by_default, earlier)
    out = run_failed.recovery_of(stop)
    out["pr"] = review_pr_url(v, s, machine_repo(st, v.machine_id))
    answered = recovery_records(v.stage_events(s.name), ev.seq).answered
    if answered is not None:
        out["pending"] = run_failed.pending_command(v.machine_id, s.name, answered)
    return out


# --- ndf progress recover ------------------------------------------------------------------


class _Stop(Exception):
    """何も書かずに断る（停止理由の種類と文）。"""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind, self.detail = kind, detail


def _view_of(st: store.Store, machine_id: str) -> View:
    with store.transaction(st) as conn:
        rev, raw, snap, events = command.read_current(conn, machine_id)
    return View(machine_id, rev, migrated_order(snap, events), raw, events)


def _append(st: store.Store, machine_id: str, kind: str, stage: str, payload: dict[str, Any]) -> None:
    command._append(st, machine_id, lambda rev, _snap, _events: [model.EventDraft(kind, CONDUCTOR, stage, payload=payload, rev=rev)])


def _int_value(text: Optional[str]) -> Optional[int]:
    return int(text) if text is not None and text.isdigit() else None


def _answer_text(answered: Mapping[str, Any]) -> str:
    keys = ("choice", "value", "to", "by", "via")
    return " ".join(f"{k}={answered[k]}" for k in keys if answered.get(k) is not None)


def _same_answer(answered: Mapping[str, Any], a: argparse.Namespace) -> None:
    """記録済みの回答と今回の引数を比べる。`extend` で `--value` を省いた引数は記録した値で埋めて比べる。違えば `_Stop`。"""
    value = answered.get("value") if a.value is None else _int_value(a.value)
    if (a.choice, value, a.to) != (answered.get("choice"), answered.get("value"), answered.get("to")):
        raise _Stop("precondition", f"停止 {a.stop} には回答が記録済み（{_answer_text(answered)}）。違う回答は受けない")


def _checked_answer(v: View, s: stages.StageDef, a: argparse.Namespace, st: store.Store) -> dict[str, Any]:
    """記録の無い停止への回答を確かめ、記録する中身を返す。満たさなければ何も書かずに `_Stop`。"""
    ev = last_event(v.row_events(s.name), FAILED)
    if s.name not in v.rows or v.rows[s.name].state != "failed" or ev is None or ev.seq != a.stop:
        now = f"（今の停止は事象 {ev.seq}）" if ev is not None and s.name in v.rows and v.rows[s.name].state == "failed" else ""
        raise _Stop("precondition", f"--stop {a.stop} は工程 {s.name} の今の停止でない{now}")
    p = event_payload(ev)
    gaps = run_failed.failed_gaps(p["cause"] if isinstance(p.get("cause"), dict) else {}, p.get("step"), p.get("gaps"))
    rec = recovery_metrics(v, s, ev, gaps, st, writable=True)
    picked = [c for c in rec["choices"] if c["choice"] == a.choice] if rec is not None else []
    if not picked:
        raise _Stop("invalid", f"工程 {s.name} の停止 {a.stop} の選択肢に {a.choice} は無い")
    if (a.to is not None) != (a.choice == run_failed.REOPEN) or (a.to is not None and a.to not in [c["to"] for c in picked]):
        raise _Stop("invalid", f"--to は reopen で、選択肢に載せた戻し先（{'・'.join(c['to'] for c in picked if 'to' in c)}）から選ぶ")
    value = None
    if a.choice == run_failed.EXTEND:
        assert rec is not None
        value = rec["recommended"] if a.value is None else _int_value(a.value)
        if value is None or value < rec["required"]:
            raise _Stop("invalid", f"--value は {rec['required']} 以上の整数にする（続けるのに要る limits.extension_rounds）")
        _require_settable(st)
    elif a.value is not None:
        raise _Stop("invalid", "--value は extend だけが受ける")
    keys = {"answer": a.answer, "by": a.by, "via": a.via, "answer_id": a.answer_id}
    return {"stop": a.stop, "choice": a.choice, "value": value, "to": a.to, **keys}


def _require_settable(st: store.Store) -> Path:
    main = clone_root(st.root)
    if main is None:
        raise _Stop("precondition", "元の clone を求められない")
    state = settings_state(main)
    if state not in SETTABLE:
        raise _Stop("invalid", blocked_detail(main, state))
    return main


def _apply(st: store.Store, machine_id: str, stage: str, answered: Mapping[str, Any], rec: Recovery) -> None:
    """設定を書き換える処理（`extend` だけ）。`recovery_applying` だけが残る再開は、前の置き換えを確定したものとして記録しない。"""
    if rec.applied is not None:
        return
    main = _require_settable(st)
    stop, value, path = answered["stop"], int(answered["value"]), str(review_path(main))
    lock = st.root / LOCK_NAME

    def applying(before: Optional[int], after: int) -> None:
        _append(st, machine_id, RECOVERY_APPLYING, stage, {"stop": stop, "path": path, "before": before, "after": after})

    try:
        before, after = write_extension_rounds(main, value, lock, on_replace=None if rec.applying is not None else applying)
    except (OSError, ValueError) as exc:
        raise _Stop("precondition", f"{path} を書き換えられない（打ち直すと書き換えから続く）: {exc}") from None
    applied: dict[str, Any] = {"stop": stop, "path": path, "before": before, "after": after, "confirmed": before != after}
    if rec.applying is not None and before == after:
        applied = {**applied, **dict(before=rec.applying["before"], after=rec.applying["after"], observed=before)}
    _append(st, machine_id, RECOVERY_APPLIED, stage, applied)


def _move_args(machine_id: str, stage: str, answered: Mapping[str, Any], reason: str) -> argparse.Namespace:
    if answered["choice"] == run_failed.CANCEL:
        return argparse.Namespace(machine_id=machine_id, reason=reason)
    later, target = ("reopen", answered["to"]) if answered["choice"] == run_failed.REOPEN else (None, stage)
    return argparse.Namespace(machine_id=machine_id, stage=target, reason=reason, later=later, carry=False)


def _recovered(machine_id: str, stage: str, answered: Mapping[str, Any]) -> dict[str, Any]:
    summary = f"工程 {stage} の停止 {answered['stop']} への回答（{_answer_text(answered)}）を記録して実行した。続きは next で流す"
    return result.result(
        TOOL, result.OK, summary, metrics={"machine_id": machine_id, "stage": stage}, next=run_failed.cmd("next", machine_id)
    )


def run_recover(st: store.Store, a: argparse.Namespace, cwd: Path, moves: Mapping[str, Move]) -> dict[str, Any]:
    """`ndf progress recover`。済んだ処理は事象から読んで飛ばし、同じ回答の再送には 1 回目と同じ成功の結果を返す。"""
    try:
        v = _view_of(st, a.machine_id)
        s = v.snap.stage(a.stage)
        rec = recovery_records(v.stage_events(s.name), a.stop)
        if rec.answered is not None:
            _same_answer(rec.answered, a)
            answered = rec.answered
        else:
            answered = _checked_answer(v, s, a, st)
            _append(st, a.machine_id, RECOVERY_ANSWERED, s.name, answered)
        if answered["choice"] == run_failed.EXTEND:
            _apply(st, a.machine_id, s.name, answered, rec)
    except _Stop as stop:
        return result.stopped(TOOL, stop.kind, stop.detail)
    reason = run_failed.recovery_reason(answered["stop"], answered["choice"], answered.get("value"), answered["by"], answered["via"])
    if not any(ev.draft.reason == reason for ev in _view_of(st, a.machine_id).events):
        moved = moves[answered["choice"]](_move_args(a.machine_id, s.name, answered, reason), cwd, st)
        if moved.get("status") != result.OK:
            return moved
    return _recovered(a.machine_id, s.name, answered)


def add_parser(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    """`recover` の引数。受けるのは `ndf.progress.gate.finishing`。"""
    p = sub.add_parser(
        "recover", help="延長枠切れで止まった工程への続け方の回答を記録して実行する（next・wait の metrics.recovery のコマンド）"
    )
    command.add_stage_target(p, reason=False)
    p.add_argument("--stop", type=int, required=True, help="止まった工程の失敗の事象の番号（metrics.recovery.stop）")
    p.add_argument(
        "--choice", required=True, choices=run_failed.CHOICES, help="extend（上限を上げて再開）・reopen（前の工程に戻す）・cancel（中止）"
    )
    p.add_argument("--value", help="extend の limits.extension_rounds（省けば推奨の値）")
    p.add_argument("--to", help="reopen で戻す工程")
    p.add_argument("--answer", required=True, help="回答の文")
    p.add_argument("--by", required=True, help="回答した人")
    p.add_argument(
        "--via", required=True, choices=run_failed.VIAS, help="回答を受けた経路（chat: 利用者との会話、lane: レーンの質問のリクエスト）"
    )
    p.add_argument("--answer-id", dest="answer_id", help="質問のリクエストの ID（--via lane のとき）")
    command.add_cwd([p])
