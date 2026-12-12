"""延長枠切れで止まった工程の続け方（#5120 の受け入れ条件 12）。

- `recovery_metrics`: 止まった工程の結果（`ndf progress next`・`wait`）に載せる `metrics.recovery`。対象の停止かを、テンプレートと
  欠けだけで先に決め（`run_failed.recovery_target`）、対象のときだけプランの記録・元の clone の設定・レビューの起動形式を読む
- `recover`: `ndf progress recover` の本体。held_commits の停止は `held_recover` が続ける（#4987）。確かめる → 回答を記録する → 設定を書き換える（`extend` だけ）→ 工程を動かす → 返す、の
  順に進み、済んだ処理は事象（`recovery_answered`・`recovery_applying`・`recovery_applied`・理由の文）から読んで飛ばす
- `settings_state`・`write_extension_rounds`: 元の clone の `.ndf/review.json` の状態と、`limits.extension_rounds` の書き換え

工程を動かす操作（`retry`・開き直し・中止）は上の層（`ndf.progress.gate.finishing`）が持つので、呼び手が `moves` で渡す。
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import secrets
import shutil
import stat
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any, Optional

from ndf import contracts
from ndf.adapters import git_parse
from ndf.adapters.github_pulls import pr_url
from ndf.contracts import limits, result, settings_renames, worker_paths
from ndf.contracts.worker_kinds import read_values
from ndf.core import durable_locks, places, route
from ndf.core.route import launch_scripts
from ndf.progress import approval_decide, command, invoke, model, plan_runs, run_failed, stages, store
from ndf.progress.folding import Recovery, recovery_records, step_location, step_progress
from ndf.progress.recover import held as held_recover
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
    reopen_warnings,
    work_root,
)

TOOL = run_failed.TOOL
# 開き直しで進みが記録されていない工程の状態
PENDING = model.rules()[("sprint", "created")].state
# 元の clone の `.ndf/review.json` の状態（`settings_state`）。書けるのは無いか有効で、置くディレクトリに書き込めるときだけ
ABSENT, WRITABLE, LINKED, LEGACY, INVALID, READ_ONLY = "absent", "writable", "linked", "legacy", "invalid", "read_only"
SETTABLE = (ABSENT, WRITABLE)
# 設定の形（表 ndf-files の行 review のスキーマ）と、書き換えを 1 つずつにするロックのファイル（保存先の根の下）
REVIEW_SCHEMA = "schemas/ndf-settings/review.schema.json"
LOCK_NAME = "review-settings.lock"
# 同じステートマシンへの `recover` を 1 つずつにする、進捗 DB 単位の排他のキー（`store.run_lock`。`{}` はステートマシンの ID）
RECOVER_LOCK = "{}#recover"
# held_commits の停止の git の操作全体の締め切り（contracts/limits/）と、停止ごとの隔離したリポジトリを置くディレクトリ（作業の保存先の下）
HELD_GIT = "progress.recover-git"
HELD_DIR = "held-git"
# 設定が無いときに作る中身。cross-review が読むのは version 1 だけで、version 1 は重点 `focus` を必須にするので空の重点を置く
NEW_SETTINGS: dict[str, Any] = dict(version=1, focus=[])
READ_VERSION = NEW_SETTINGS["version"]
# 予備延長枠の基本の大きさのキー（`limits` の下）と、旧版のキー
EXTENSION_KEY, LEGACY_KEY = "extension_rounds", "rounds"
# 工程を動かす操作（`argparse.Namespace`・打った場所・保存先 → 結果 JSON）
Move = Callable[[argparse.Namespace, Path, store.Store], dict[str, Any]]
# 設定のディレクトリの記述子から `review.json` の中身を読む（無ければ None）
Read = Callable[[int], Optional[bytes]]


class Blocked(Exception):
    """書き換えの直前に、設定が書けない状態（`settings_state` の値）だった。"""

    def __init__(self, state: str) -> None:
        super().__init__(state)
        self.state = state


# --- 元の clone の設定 ----------------------------------------------------------------------------


def review_path(main: Path) -> Path:
    """元の clone の `.ndf/review.json`（表 ndf-files の行 review）。"""
    return main / places.file_relpath("review")


# 設定のファイルの名前（`.ndf` の下）
REVIEW_NAME = Path(places.file_relpath("review")).name


def _limits_of(doc: Any) -> dict[str, Any]:
    """設定 `doc` の `limits` の辞書。`doc` か `limits` が辞書でなければ空の辞書（キーが無い設定と同じに扱う）。"""
    held = doc.get("limits") if isinstance(doc, dict) else None
    return held if isinstance(held, dict) else {}


def _content_state(raw: Optional[bytes]) -> str:
    """設定の中身の状態。無ければ `absent`、`limits` に旧版の `rounds` があれば `legacy`、cross-review が受け付ける形（version 1
    でスキーマに合う）なら `writable`、ほか（読めない・JSON でない・version 2 と 3・形の誤り）は `invalid`。"""
    if raw is None:
        return ABSENT
    try:
        doc = json.loads(raw)
    except ValueError:
        return INVALID
    if LEGACY_KEY in _limits_of(doc):
        return LEGACY
    version = doc.get("version") if isinstance(doc, dict) else None
    if isinstance(version, bool) or version != READ_VERSION or contracts.schema_errors(doc, REVIEW_SCHEMA):
        return INVALID
    return WRITABLE


def _writable_dir(path: Path) -> bool:
    """`path`（無ければ、あるうちで最も近い祖先）に、ファイルを作って置き換えられるか。"""
    here = path
    while not here.exists() and here != here.parent:
        here = here.parent
    return os.access(here, os.W_OK | os.X_OK)


def settings_state(main: Path) -> str:
    """元の clone の `.ndf/review.json` の状態。`linked`（`.ndf` か `review.json` がリンク）・`legacy`・`invalid`（`_content_state`）・
    `read_only`（置くディレクトリに書き込めない）・`absent`・`writable` のどれか。

    `legacy` と `invalid` を分けるのは、`ndf settings migrate` が効くのが `legacy` だけだからである（JSON として読めない設定では
    移行のコマンドも止まる）。"""
    path = review_path(main)
    if path.parent.is_symlink() or path.is_symlink():
        return LINKED
    try:
        state = _content_state(_raw(path))
    except OSError:
        return INVALID
    if state in SETTABLE and not _writable_dir(path.parent):
        return READ_ONLY
    return state


def blocked_detail(main: Path, state: str) -> str:
    """書けない設定で A の回答を断る文（記録の前の確かめと、書き換えの再開で同じ文を返す）。

    廃止したキーの移行の手順は、旧いキーで止まるほかのコマンドと同じ `settings_renames.migrate_steps` の文で案内し、ここでは
    移行の後に recover を打ち直すことだけを足す（PR #5168 のレビューの r5-2）。
    """
    path = review_path(main)
    if state == LINKED:
        return (
            f"元の clone の {path.parent} か {path} がシンボリックリンクで、書き換えても読まれない。実体にしてから同じ recover を打ち直す"
        )
    if state == LEGACY:
        return f"{path} の limits.rounds は廃止した。{settings_renames.migrate_steps(main)}。移行した後に、同じ recover を打ち直す"
    if state == READ_ONLY:
        return f"{path.parent} に書き込めず、{path} を置き換えられない。書き込めるようにしてから、同じ recover を打ち直す"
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
    held = _limits_of(doc)
    value = held.get(EXTENSION_KEY)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return doc, value if isinstance(value, int) and not isinstance(value, bool) else None


def _open_dir(folder: Path) -> int:
    """設定のディレクトリ（無ければ作る）を、リンクをたどらずに開いた記述子。リンクなら `Blocked`（`linked`）。

    以後の読み取り・一時ファイル・置き換えはこの記述子を基準に行う。ロックを待つ間に `.ndf` がリンクへ変わっても、検証した
    ディレクトリの外を書き換えないためである。"""
    folder.mkdir(parents=True, exist_ok=True)
    try:
        return os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        # リンクは O_NOFOLLOW で ELOOP になるが、O_DIRECTORY と組むと Linux は ENOTDIR を返す
        if exc.errno == errno.ELOOP or (exc.errno == errno.ENOTDIR and folder.is_symlink()):
            raise Blocked(LINKED) from None
        raise


def _read_at(dir_fd: int) -> Optional[bytes]:
    """記述子 `dir_fd` のディレクトリの `review.json`（無ければ None）。リンクなら `Blocked`（`linked`）。"""
    try:
        fd = os.open(REVIEW_NAME, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dir_fd)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 設定が無いことを None で返し、書き換えが空の重点の設定を作る
        return None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise Blocked(LINKED) from None
        raise
    with os.fdopen(fd, "rb") as f:
        return f.read()


def _temp(dir_fd: int, doc: Mapping[str, Any]) -> str:
    """記述子 `dir_fd` のディレクトリに書いた一時ファイルの名前。今の `review.json` があれば、そのアクセス権を写す。"""
    try:
        mode: Optional[int] = stat.S_IMODE(os.stat(REVIEW_NAME, dir_fd=dir_fd, follow_symlinks=False).st_mode)
    except FileNotFoundError:
        mode = None
    name = f".{REVIEW_NAME}.{secrets.token_hex(8)}"
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o666, dir_fd=dir_fd)
    try:
        if mode is not None:
            os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    except BaseException:
        os.unlink(name, dir_fd=dir_fd)
        raise
    return name


def _checked_doc(raw: Optional[bytes]) -> tuple[dict[str, Any], Optional[int]]:
    """ロックの中で読んだ中身を確かめ、書ける形でなければ `Blocked`。書けるなら `_settings_doc` の値。"""
    state = _content_state(raw)
    if state not in SETTABLE:
        raise Blocked(state)
    return _settings_doc(raw)


def write_extension_rounds(
    main: Path,
    value: int,
    lock: Path,
    *,
    on_replace: Optional[Callable[[Optional[int], int], None]] = None,
    read: Read = _read_at,
) -> tuple[Optional[int], int]:
    """元の clone の `limits.extension_rounds` を、今の値より大きいときだけ `value` にし、（前の値, 後の値）を返す。

    書かなかったときは読んだ値を前と後の両方に入れる。ファイルが無ければ `NEW_SETTINGS` で作り、`limits` の外の設定項目と `limits` の
    ほかのキーと、今のファイルのアクセス権を保つ。`recover` どうしは `lock` の排他で読み取りから置き換えまでを 1 つずつにし、
    リンク・version・形はロックの中で、置き換える対象のディレクトリを開いて確かめる（書けなければ `Blocked`）。

    `on_replace` は一時ファイルを書いた後に 1 回だけ（前の値, 後の値）で呼ぶ（事象 `recovery_applying` を書く口）。手での編集は
    ロックを取らないので、`on_replace` の後、置き換えの直前に読み直し、変わっていれば一時ファイルを捨てて最新の内容から組み直す。
    一時ファイルは、置き換えなかったときは失敗や中断でも消す。"""
    with durable_locks.exclusive_lock(lock):
        dir_fd = _open_dir(review_path(main).parent)
        try:
            return _replace_in(dir_fd, value, on_replace, read)
        finally:
            os.close(dir_fd)


def _replace_in(
    dir_fd: int, value: int, on_replace: Optional[Callable[[Optional[int], int], None]], read: Read
) -> tuple[Optional[int], int]:
    raw = read(dir_fd)
    announced = on_replace is None
    while True:
        doc, current = _checked_doc(raw)
        if current is not None and current >= value:
            return current, current
        held = _limits_of(doc)
        tmp: Optional[str] = _temp(dir_fd, {**doc, "limits": {**held, EXTENSION_KEY: value}})
        try:
            if not announced:
                assert on_replace is not None
                on_replace(current, value)
                announced = True
            latest = read(dir_fd)
            if latest != raw:
                raw = latest
                continue
            os.replace(tmp, REVIEW_NAME, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            tmp = None
            return current, value
        finally:
            if tmp is not None:
                os.unlink(tmp, dir_fd=dir_fd)


# --- 止まった工程の結果に載せる続け方 ----------------------------------------------------------------


def clone_root(root: Path) -> Optional[Path]:
    """保存先の根 `root` から求めた元の clone（主 worktree）。保存先の根は、コマンドの開始で主 worktree の下（表 locations の行
    `ndf-state`）に求めた場所なので、その相対パスを外して得る（git を打ち直さない）。形が合わなければ None（A を載せない）。"""
    rel = Path(places.relpath(places.STATE)).parts
    if root.parts[-len(rel) :] != rel:
        return None
    return root.parents[len(rel) - 1]


def machine_repo(st: store.Store, machine_id: str) -> Optional[str]:
    """ステートマシンの記録の `repo`（作成の時のリモートの URL）。"""
    with store.transaction(st) as conn:
        meta = store.read_machine(conn, machine_id)
    return str(meta["repo"]) if meta is not None and meta["repo"] else None


def restart_of(work_dir: Path) -> run_failed.Restart:
    """打ち直しの再開点（`invoke.plan_start` と同じ規則）。前の回の記録が無いか読めなければ `known` が偽。記録は 1 回だけ読む。"""
    try:
        record, done = plan_runs.previous(work_dir)
        return run_failed.Restart(True, invoke.plan_start_from(work_dir, record, done)) if record is not None else run_failed.Restart(False)
    except (OSError, ValueError, KeyError, contracts.ContractError, route.RouteError):
        return run_failed.Restart(False)


# 既定のレビューの起動の並び（`launch_scripts.review_launch`）のうち、組む時点で決まる 2 つの値の目印
_ARG0, _BASE = "\0arg0", "\0base"


def is_default_review(template: str, review: Any) -> bool:
    """差し込み `review` が、テンプレート `template` の既定の起動（設定で差し替えていない `ndf cross-review run`）か。

    工程から組んだ既定の起動は、後ろに、分けた設計 PR の head のブランチ（`--branch <ブランチ>`）と区分の引数 `--round-pool <区分の名前>` が付く（`plan_runs.pool_values`）。"""
    shape = launch_scripts.review_launch(template, _ARG0, _BASE)
    if not isinstance(review, list) or not all(isinstance(x, str) for x in review):
        return False
    head, rest = review[: len(shape)], review[len(shape) :]
    if rest[:1] == [launch_scripts.REVIEW_BRANCH_FLAG]:
        rest = rest[2:]  # 分けた設計 PR の head のブランチ（#4912）
    if len(head) != len(shape) or not (rest == [] or (len(rest) == 2 and rest[0] == plan_runs.POOL_FLAG)):
        return False
    return all(got == want or want in (_ARG0, _BASE) for got, want in zip(head, shape))


def launched_by_default(work_dir: Path, template: str) -> bool:
    """止まったプランが既定のレビューの起動を使ったか。打ち直しは保存先の `values.json` の差し込みをそのまま使うので
    （`invoke._prepared`）、工程の作業場所の設定を組み込んだその値で決める。値が無いか読めなければ偽。"""
    try:
        held = read_values(work_dir)
    except (OSError, worker_paths.EntryError):  # noqa: NDF401 ファイル: 起動の値を読めなければ既定とは確かめられないので、A を載せない
        return False
    return held is not None and held["plan"] == template and is_default_review(template, held["values"].get("review"))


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
    url = pr_url(git_parse.repo_of_url(repo) if repo else None, number)
    return url if url is not None else ""


def recovery_metrics(
    v: View,
    s: stages.StageDef,
    ev: model.Event,
    gaps: list[dict[str, str]],
    st: store.Store,
    *,
    writable: Optional[bool] = None,
) -> Optional[dict[str, Any]]:
    """失敗の事象 `ev` で止まった工程 `s` の `metrics.recovery`。対象の停止でなければ None（何も読まない）。

    `writable` を渡すと、元の clone の設定を読まずにその値を `settings_writable` にする
    （`recover` が組み直すとき）。"""
    payload = event_payload(ev)
    step = _plan_step(s, payload.get("step"))
    held = run_failed.held_of(payload)
    cause = run_failed.HELD_COMMITS if held is not None else None
    if step is None or not run_failed.recovery_target(step.args["plan"], gaps, cause):
        return None
    if held is not None:
        state = run_failed.held_state(_kinds_of(v, s.name), ev.seq)
        return run_failed.held_recovery(v.machine_id, s.name, ev.seq, _held_values(v, s, ev.seq, held, st), state)
    template = step.args["plan"]
    work_dir = work_root(st.root, v.machine_id) / s.id / step_location(step.id, step_progress(v, s.name))
    if writable is None:
        main = clone_root(st.root)
        writable = main is not None and settings_state(main) in SETTABLE
    by_default = launched_by_default(work_dir, template)
    earlier = earlier_stages(v, s)
    stop = run_failed.Stop(v.machine_id, s.name, ev.seq, template, gaps, restart_of(work_dir), writable, by_default, earlier)
    out = run_failed.recovery_of(stop)
    out["pr"] = review_pr_url(v, s, machine_repo(st, v.machine_id))
    answered = recovery_records(v.stage_events(s.name), ev.seq).answered
    if answered is not None:
        out["pending"] = run_failed.pending_command(v.machine_id, s.name, answered)
    return out


def _kinds_of(v: View, stage: str) -> list[tuple[str, dict[str, Any]]]:
    """工程の事象の（種類, payload）の並び。"""
    return [(e.draft.kind, event_payload(e)) for e in v.stage_events(stage)]


def _held_values(v: View, s: stages.StageDef, stop: int, held: Mapping[str, Any], st: store.Store) -> dict[str, Any]:
    """停止の値に、公開先（設計 PR の URL）と退避先の git ref を足したもの。"""
    backup = f"{held['branch_ref']}-held-{held['before'][:7]}-{stop}"
    return {**held, "pr": review_pr_url(v, s, machine_repo(st, v.machine_id)), "backup_ref": backup}


def checked_held(st: store.Store, machine_id: str, work_dir: Path, drafts: list[model.EventDraft]) -> list[model.EventDraft]:
    """失敗の下書きが持つ停止の値を、保存先 `work_dir` のプランの差し込みとステートマシンのリポジトリに突き合わせる。

    合わない値は記録しない（worker の報告した git ref や URL が工程のものと違えば、示した設計 PR と別の場所への承認になる）。"""

    def checked(draft: model.EventDraft) -> model.EventDraft:
        held = run_failed.held_of(draft.payload) if draft.payload else None
        if held is None:
            return draft
        try:
            found = read_values(work_dir)
        except (OSError, worker_paths.EntryError):  # ファイル: 読めない値とは突き合わせられないので、停止の値を使わない側へ倒す
            found = None
        wrong = run_failed.held_differences(held, found["values"] if found is not None else None, machine_repo(st, machine_id))
        return run_failed.without_held(draft, wrong) if wrong else draft

    return [checked(draft) for draft in drafts]


def _held_failure(v: View, s: stages.StageDef, stop: int) -> Optional[model.Event]:
    """停止 `stop` が held_commits の失敗の事象なら、その事象。再実行した後の再送も同じ事象を読む。"""
    found = (e for e in v.row_events(s.name) if e.seq == stop and e.draft.kind == FAILED)
    ev = next(found, None)
    return ev if ev is not None and run_failed.held_of(event_payload(ev)) is not None else None


def _recover_held(st: store.Store, a: argparse.Namespace, cwd: Path, move: Move, sources: Optional[held_recover.Sources]) -> dict[str, Any]:
    v = _view_of(st, a.machine_id)
    s = v.snap.stage(a.stage)
    ev = _held_failure(v, s, a.stop)
    held = run_failed.held_of(event_payload(ev)) if ev is not None else None
    if ev is None or held is None or sources is None:
        raise _Stop("precondition", f"停止 {a.stop} の held_commits の値か、承認の確かめの読み元が無い")
    folder = work_root(st.root, v.machine_id) / HELD_DIR / _stop_folder(a.stop)
    values = _held_values(v, s, a.stop, held, st)

    def moved(answered: Mapping[str, Any]) -> bool:
        return _moved(_view_of(st, a.machine_id), answered)

    def finish(answered: Mapping[str, Any]) -> dict[str, Any]:
        now = _view_of(st, a.machine_id)
        if _moved(now, answered):
            return _recovered(a.machine_id, s.name, answered)
        done = move(_move_args(a.machine_id, s.name, answered, _reason_of(answered)), cwd, st)
        return _recovered(a.machine_id, s.name, answered, done.get("warnings")) if done.get("status") == result.OK else done

    ports = held_recover.Ports(
        state=lambda: run_failed.held_state(_kinds_of(_view_of(st, a.machine_id), s.name), a.stop),
        append=lambda kind, payload: _append(st, a.machine_id, kind, s.name, payload),
        current=lambda: _current_failure(_view_of(st, a.machine_id), s, a.stop) and None,
        moved=moved,
        finish=finish,
    )
    deadline = time.monotonic() + limits.seconds(HELD_GIT)
    return held_recover.run(held_recover.Held(st, a, cwd, folder, values, ev.at.isoformat(), sources, deadline), ports)


def discard_held(st: store.Store, machine_id: str) -> None:
    """続きに使わなくなった停止の隔離したリポジトリを消す（今も工程の停止であるものは残す。#4987）。

    `recover` が動いていれば触れない（`recover` は終えた停止のものを自分で消し、残りは次に工程を動かす操作が消す）。"""
    held = work_root(st.root, machine_id) / HELD_DIR
    if not held.is_dir():
        return
    with ExitStack() as stack:
        try:
            stack.enter_context(_recover_lock(st, machine_id))
        except model.Refused:  # noqa: NDF401 ファイル: ロックを持って動いている `recover` が使っているので触れない
            return
        v = _view_of(st, machine_id)
        stops = [last_event(v.row_events(name), FAILED) for name, row in v.rows.items() if row.state == "failed"]
        live = {_stop_folder(ev.seq) for ev in stops if ev is not None}
        for left in (path for path in held.iterdir() if path.name not in live):
            _remove_isolated(st, left)


def _remove_isolated(st: store.Store, left: Path) -> None:
    """隔離したリポジトリを消す。消せなくても、工程を動かした操作は確定しているので警告だけ残す。"""
    try:
        shutil.rmtree(left)
    except OSError as exc:
        st.warnings.append(f"続きに使わない隔離したリポジトリ {left} の削除に失敗した: {exc}")


def _stop_folder(stop: int) -> str:
    return f"stop-{stop}"


# --- ndf progress recover ------------------------------------------------------------------


class _Stop(Exception):
    """何も書かずに断る（停止理由の種類と文）。"""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind, self.detail = kind, detail


def _read_view(conn: Any, machine_id: str) -> View:
    """接続から記録を読んで組んだ View。"""
    rev, raw, snap, events = command.read_current(conn, machine_id)
    return View(machine_id, rev, migrated_order(snap, events), raw, events)


def _view_of(st: store.Store, machine_id: str) -> View:
    with store.transaction(st) as conn:
        return _read_view(conn, machine_id)


def _append(st: store.Store, machine_id: str, kind: str, stage: str, payload: dict[str, Any]) -> None:
    command._append(st, machine_id, lambda rev, _snap, _events: [model.EventDraft(kind, CONDUCTOR, stage, payload=payload, rev=rev)])


def _append_answer(st: store.Store, machine_id: str, stage: str, answered: dict[str, Any]) -> None:
    """回答を記録する。同じ停止の回答が既にあれば書かない（確かめと追記を同じトランザクションで行い、停止ごとに回答を 1 つにする）。"""

    def build(rev: int, _snap: stages.Snapshot, events: list[model.Event]) -> list[model.EventDraft]:
        mine = [e for e in events if e.draft.row_key == stage]
        if recovery_records(mine, answered["stop"]).answered is not None:
            return []
        return [model.EventDraft(RECOVERY_ANSWERED, CONDUCTOR, stage, payload=answered, rev=rev)]

    command._append(st, machine_id, build)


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


def _current_failure(v: View, s: stages.StageDef, stop: int) -> model.Event:
    """工程 `s` の今の停止（失敗の事象）。`stop` と違えば、何も書かずに `_Stop`。"""
    ev = last_event(v.row_events(s.name), FAILED)
    failed = s.name in v.rows and v.rows[s.name].state == "failed"
    if not failed or ev is None or ev.seq != stop:
        now = f"（今の停止は事象 {ev.seq}）" if ev is not None and failed else ""
        raise _Stop("precondition", f"--stop {stop} は工程 {s.name} の今の停止でない{now}")
    return ev


def _checked_answer(v: View, s: stages.StageDef, a: argparse.Namespace, st: store.Store) -> dict[str, Any]:
    """記録の無い停止への回答を確かめ、記録する中身を返す。満たさなければ何も書かずに `_Stop`。

    閲覧範囲を利用者に限れない保存先（`Store.private` が偽）には回答の文を残さない。再送に必要なのは選択肢・値・戻し先だけだからである。"""
    ev = _current_failure(v, s, a.stop)
    p = event_payload(ev)
    gaps = run_failed.failed_gaps(p["cause"] if isinstance(p.get("cause"), dict) else {}, p.get("step"), p.get("gaps"))
    rec = recovery_metrics(v, s, ev, gaps, st, writable=True)
    picked = [c for c in rec["choices"] if c["choice"] == a.choice] if rec is not None else []
    if not picked:
        raise _Stop("invalid", f"工程 {s.name} の停止 {a.stop} の選択肢に {a.choice} は無い")
    if (a.to is not None) != (a.choice == run_failed.REOPEN) or (a.to is not None and a.to not in [c["to"] for c in picked]):
        raise _Stop("invalid", f"--to は reopen で、選択肢に載せた戻し先（{'・'.join(c['to'] for c in picked if 'to' in c)}）から選ぶ")
    if a.answer is None:
        raise _Stop("invalid", "--answer が要る（回答の文。記録済みの回答を続けるときだけ省ける）")
    value = None
    if a.choice == run_failed.EXTEND:
        assert rec is not None
        value = rec["recommended"] if a.value is None else _int_value(a.value)
        if value is None or value < rec["required"]:
            raise _Stop("invalid", f"--value は {rec['required']} 以上の整数にする（続けるのに要る limits.extension_rounds）")
        _require_settable(st)
    elif a.value is not None:
        raise _Stop("invalid", "--value は extend だけが受ける")
    keys = {"answer": a.answer if st.private else None, "by": a.by, "via": a.via, "answer_id": a.answer_id}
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
    except Blocked as exc:
        raise _Stop("invalid", blocked_detail(main, exc.state)) from None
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


def _recovered(machine_id: str, stage: str, answered: Mapping[str, Any], warnings: Any = None) -> dict[str, Any]:
    """成功の結果。工程を動かした操作の警告（質問の取り下げ・GitHub の進捗の同期など）を引き継ぐ。"""
    summary = f"工程 {stage} の停止 {answered['stop']} への回答（{_answer_text(answered)}）を記録して実行した。続きは next で流す"
    out = result.result(
        TOOL, result.OK, summary, metrics={"machine_id": machine_id, "stage": stage}, next=run_failed.cmd("next", machine_id)
    )
    return command.with_warnings(out, after=[str(w) for w in warnings] if isinstance(warnings, list) else [])


def _reason_of(answered: Mapping[str, Any]) -> str:
    return run_failed.recovery_reason(answered["stop"], answered["choice"], answered.get("value"), answered["by"], answered["via"])


def _replayed_warnings(v: View, answered: Mapping[str, Any], cwd: Path) -> list[str]:
    """操作が前の実行で済んでいた再送の警告。開き直しは、初回に返した警告（取り下げなかった質問の ID・ファイルの場所・理由など）を
    記録から戻す。GitHub の進捗欄は開き直しの追記の後に揃えるので、前の実行がその前に中断していれば古いまま残る。次に工程を
    終えた `next` が揃えるので、すぐ揃えるときのコマンドだけを、引数を引用して添える。"""
    if answered["choice"] != run_failed.REOPEN:
        return []
    resync = run_failed.shell(run_failed.cmd("resync", v.machine_id, "--cwd", str(cwd)))
    note = (
        "開き直しは前の実行で記録済み。GitHub の進捗欄は、前の実行が揃える前に中断していれば古いまま残り、次に工程を終えた next が揃える。"
        f"すぐ揃えるなら {resync} を打つ"
    )
    held = reopen_warnings(v.events, str(answered["to"]), _reason_of(answered))
    return [note] if held is None else [*held, note]


def _moved(v: View, answered: Mapping[str, Any]) -> bool:
    """この停止への回答の操作（工程を動かす事象）が済んでいるか。理由の文で見分ける。"""
    reason = _reason_of(answered)
    return any(ev.draft.reason == reason for ev in v.events)


def run_recover(
    st: store.Store, a: argparse.Namespace, cwd: Path, moves: Mapping[str, Move], sources: Optional[held_recover.Sources] = None
) -> dict[str, Any]:
    """`ndf progress recover`。済んだ処理は事象から読んで飛ばし、同じ回答の再送には成功の結果を返す。

    同じステートマシンへの `recover` は、確かめから工程を動かすまでを排他で 1 つずつにする。排他が使用中なら待たずに記録を読み、
    同じ回答の操作が済んでいれば成功を、まだなら未適用の停止と確かめ直すコマンドを返す（`_busy`）。操作を 2 回行わない。"""
    try:
        with ExitStack() as stack:
            try:
                stack.enter_context(_recover_lock(st, a.machine_id))
            except model.Refused:
                return _busy(st, a, cwd)
            return _recover_locked(st, a, cwd, moves, sources)
    except _Stop as stop:
        return result.stopped(TOOL, stop.kind, stop.detail)


def _again(a: argparse.Namespace, answered: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """今回と同じ回答の `recover` を打ち直すコマンド。記録済みなら記録から組み、回答の文を省く（続きは記録した選択肢から進む）。
    未記録なら今回の引数から組む。"""
    if answered is not None:
        return run_failed.pending_command(a.machine_id, a.stage, {**answered, "answer": None})
    if a.reask is not None:
        return run_failed.cmd("recover", a.machine_id, a.stage, "--stop", str(a.stop), "--reask", a.reask)
    keys = {"stop": a.stop, "choice": a.choice, "value": a.value, "to": a.to, "answer": a.answer}
    return run_failed.pending_command(a.machine_id, a.stage, {**keys, "by": a.by, "via": a.via, "answer_id": a.answer_id})


# 排他を取れなかった `recover` が記録だけを読む締め切り（contracts/limits/）
BUSY_READ = "progress.recover-read"


def _busy_view(st: store.Store, machine_id: str) -> View:
    """書き込みの排他を取らず、締め切りの中で読んだ記録。締め切りに届けば `store.StoreBusy`。"""

    return store.read_within(st, lambda conn: _read_view(conn, machine_id), time.monotonic() + limits.seconds(BUSY_READ))


def _busy(st: store.Store, a: argparse.Namespace, cwd: Path) -> dict[str, Any]:
    """排他が使用中のときの結果。待たずに記録を読み、同じ回答の操作が済んでいれば成功を返す。済んでいないか、締め切りまでに
    読めず確かめられなければ、未適用の停止（`_unapplied`）を返す。"""
    if a.reask is not None or a.choice in run_failed.HELD_CHOICES:
        return _unapplied(a, None)
    try:
        v = _busy_view(st, a.machine_id)
    except store.StoreBusy:
        return _unapplied(a, None)
    s = v.snap.stage(a.stage)
    answered = recovery_records(v.stage_events(s.name), a.stop).answered
    if answered is not None:
        _same_answer(answered, a)
        if _moved(v, answered):
            return _recovered(a.machine_id, s.name, answered, _replayed_warnings(v, answered, cwd))
    return _unapplied(a, answered)


def _unapplied(a: argparse.Namespace, answered: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """別の `recover` と重なり、この回答をまだ適用していない停止（`store_in_use`。終了コードは 0 でない）。終わったかを確かめる
    コマンドを `next` に載せる（同じ `recover` で、先の操作で済んでいれば成功を返す）。"""
    detail = (
        f"ステートマシン {a.machine_id} への別の recover が動いている（GitHub の同期を含む）ので、待たずに返す。"
        "この回答はまだ適用していない。待つ間は別の作業を進め、next の同じ recover を打ち直して終わったかを確かめる"
        "（先の操作で済んでいれば成功を返す）"
    )
    return result.stopped(TOOL, "store_in_use", detail, metrics={"machine_id": a.machine_id, "stage": a.stage}, next=_again(a, answered))


@contextmanager
def _recover_lock(st: store.Store, machine_id: str) -> Iterator[None]:
    """同じステートマシンへの `recover` を、進捗 DB 単位の排他（`store.run_lock`）で 1 つずつにする。共有の DB を使う別の clone の
    `recover` とも排他になる。取り直さず 1 回だけ試し、使用中なら `model.Refused`（PostgreSQL の接続と排他の SQL を、競合のたびに
    重ねない）。SQLite のロックのファイルはリンクをたどらずに開く（`store.run_lock`。開き直し・打ち直し・中止の排他も同じ）。"""
    with store.run_lock(st, RECOVER_LOCK.format(machine_id)):
        yield


def _recover_locked(
    st: store.Store, a: argparse.Namespace, cwd: Path, moves: Mapping[str, Move], sources: Optional[held_recover.Sources]
) -> dict[str, Any]:
    v = _view_of(st, a.machine_id)
    s = v.snap.stage(a.stage)
    if _held_failure(v, s, a.stop) is not None:
        return _recover_held(st, a, cwd, moves[run_failed.EXTEND], sources)
    if a.reask is not None or a.choice in run_failed.HELD_CHOICES:
        raise _Stop("invalid", f"停止 {a.stop} は held_commits の停止でないので、--reask と {a.choice} は受けない")
    if a.choice is None or a.by is None or a.via is None:
        raise _Stop("invalid", "--choice・--by・--via が必要")
    rec = recovery_records(v.stage_events(s.name), a.stop)
    if rec.answered is None:
        _append_answer(st, a.machine_id, s.name, _checked_answer(v, s, a, st))
        v = _view_of(st, a.machine_id)
        rec = recovery_records(v.stage_events(s.name), a.stop)
        assert rec.answered is not None
    _same_answer(rec.answered, a)
    answered = rec.answered
    if _moved(v, answered):
        return _recovered(a.machine_id, s.name, answered, _replayed_warnings(v, answered, cwd))
    # 記録の後に中断し、ほかの操作で工程が別の停止へ進んでいれば、前の停止への回答を新しい停止へ当てない
    _current_failure(v, s, a.stop)
    if answered["choice"] == run_failed.EXTEND:
        _apply(st, a.machine_id, s.name, answered, rec)
    moved = moves[answered["choice"]](_move_args(a.machine_id, s.name, answered, _reason_of(answered)), cwd, st)
    if moved.get("status") != result.OK:
        return moved
    return _recovered(a.machine_id, s.name, answered, moved.get("warnings"))


def add_parser(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    """`recover` の引数。受けるのは `ndf.progress.gate.finishing`。"""
    p = sub.add_parser(
        "recover", help="延長枠切れで止まった工程への続け方の回答を記録して実行する（next・wait の metrics.recovery のコマンド）"
    )
    command.add_stage_target(p, reason=False)
    p.add_argument("--stop", type=int, required=True, help="止まった工程の失敗の事象の番号（metrics.recovery.stop）")
    choices = (*run_failed.CHOICES, *run_failed.HELD_CHOICES)
    p.add_argument("--choice", choices=choices, help="metrics.recovery の選択肢（--reask の無い回は必要）")
    p.add_argument("--reask", choices=run_failed.HELD_OPERATIONS, help="held_commits の停止で hold の後に質問を出し直す")
    p.add_argument("--value", help="extend の limits.extension_rounds（省けば推奨の値）")
    p.add_argument("--to", help="reopen で戻す工程")
    p.add_argument("--answer", help="回答の文（初めての回答で要る。記録済みの回答を続けるときは省ける）")
    p.add_argument("--by", help="回答した人")
    p.add_argument("--via", choices=run_failed.VIAS, help="回答を受けた経路（chat: 利用者との会話、lane: レーンの質問のリクエスト）")
    p.add_argument("--answer-id", dest="answer_id", help="質問のリクエストの ID（--via lane のとき）")
    command.add_cwd([p])
