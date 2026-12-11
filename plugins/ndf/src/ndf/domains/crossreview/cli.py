"""サブコマンド `cross-review`。どの命令も結果 JSON を 1 行出して終える。

    ndf cross-review target-repo [--repo R] [--state-dir D --pr N]       # 対象のリポジトリ（#1707）
    ndf cross-review head --pr N [--repo R]                        # PR の head（依存の欠けは deps_missing。#2447）
    ndf cross-review lock <worktree> --pr N [--tool T]             # 作った直後の lock（#3106）
    ndf cross-review check-worktree <worktree>                     # 管理情報の確かめ（#3109）
    ndf cross-review sync <worktree> --branch B                    # 流し直しの初めの origin への同期（#2440）
    ndf cross-review push-fix <worktree> --branch B [--commit C]   # 修正の push。拒まれたら 1 回だけマージする（#2440）
    ndf cross-review release <worktree> --repo-dir D               # NDF の lock だけを外して片付ける（#3106）
    ndf cross-review state-file [--state-dir D] --pr N [--current M]            # 巻き直しの後の番号から元の状態ファイル（#2770）
    ndf cross-review fix-gate [--state-dir D] --pr N [--findings F]  # ラウンドの前の修正の記録の要否（#2770）
    ndf cross-review merge-fix [--state-dir D] --pr N --file F [--findings F] # 修正の結果を状態ファイルへ読み込む（#2770）
    ndf cross-review review-scope <worktree> [--state-dir D] --pr N --purpose P --base B [--reviewer R ...]   # レビューの範囲（#3181）
    ndf cross-review finish --summary F [--findings F2]            # 終わり方から結果（#2370・#2444）
    ndf cross-review run (--pr N | --pr-base B3) [--state-dir D] --base B [--worktree W] [--branch B2] [--purpose P]
        [--reviewer R ...] [--max-rounds N] [--gate-rejections K] [--round-pool NAME] [--findings F] [--reviewed-out F3]
        [--repo R] [--stop-on-hold] [--reviewed-pr-out F4] [--follow-base]
                                                                   # 収束ループを 1 回の起動で回して終わり方から結果。指摘のスレッドと記録を PR へ書く（#3939）
    ndf cross-review report [--state-dir D] --pr N [--repo R]       # 状態ファイルから指摘のスレッドと記録を PR へ書く（#3939）

`--state-dir` を省くと、状態の保存先は保存先の表の行 `cross-review-state` の下の `<所有者>/<リポジトリ>/pr-<元の番号>/`
（`store.layout_for`。#4850）。状態を読み書きするコマンド（`run`・`report`・`state-file`・`fix-gate`・`merge-fix`）は、
入り口で PR の状態のロックを取り（`store.state_lock`）、進みを復元できない状態ファイルを退避した理由を `warnings` に載せる。

状態ファイルの形: `{"pr": 元の番号, "current_pr": 今の番号, "target_repo": "<所有者>/<リポジトリ>",
"rounds": [{"round": n, "verdict": ..., "head": <SHA>, "fix": {...}}], "reviewed_sections": [...]}`。
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import os
import re
from collections.abc import Iterator, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, ContextManager, NamedTuple, Optional, TypeVar

from ndf import cli, identity
from ndf.adapters import agents, git, run_log
from ndf.contracts import result, writing
from ndf.core import places, route
from ndf.core.converge import participants, sprint_pr, worktree
from ndf.domains.crossreview import (
    cli_args,
    cli_report,
    drive,
    fixer,
    fixgate_decide,
    leftover,
    leftover_decide,
    local_scope,
    migration,
    outputs,
    push,
    repo,
    report_decide,
    reviewed_pr,
    round_ci,
    scope_decide,
    store,
    threads,
)
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview.settings import (
    DriveStopped,
    ReviewSettings,
    RunConfig,
    legacy_max_rounds,
    outside_checkout,
    read_settings,
)

TOOL = cli.tool_of(__name__)
# PR の head を読むアダプター（依存の欠けを import の時点で見分ける。#2447）
GITHUB_MODULE = "ndf.adapters.github"
# `gh` が対象のリポジトリとして読む環境変数
GH_REPO_ENV = identity.env_name("gh-repo")
# 相手役と修正担当の起動（テストは偽物に差し替える）
LAUNCH: fixer.Launcher = agents.run_agent

T = TypeVar("T")


def _redacted(texts: Sequence[str]) -> list[str]:
    """書き先の公開範囲を知らないときの伏せ字（秘密だけ。`run_log.redact`）。"""
    return [str(run_log.redact(t)) for t in texts]


class Hub(NamedTuple):
    """PR へ書く口と読む口。`comment(PR, 本文, 前に書いたコメントの URL)` は前のコメントがあれば書き換え、無ければ足して URL を返す。
    `reader` は PR のコメントとスレッドを読む口（#3941）。`threads` と `reader` は同じ PR に同じ口を返す（読んだスレッドの
    一覧を書く側で使い回す。PR 3944 の r6-8）。`clean` は書き先に応じた伏せ字（値の並びを 1 回で受ける。記録のコメントの
    末尾の一覧の値を JSON にする前に通す。PR 3944 の r6-4）。`publishing` は同じ PR の公開のロック（`write_gate.pr_lock`。
    同じ PR へ並んだ公開が同じ指摘を二重に書かない。#4016 の不変条件 I4）。`leftovers` は直さずに残した指摘を起票する口を
    作る（無ければ起票しない。#3780）。`closed` は PR が閉じているかを読む（読めなければ None。古い状態の掃除が使う）。
    `pick(head のブランチ, マージ先)` は接続先のリポジトリの開いた PR を選ぶ（無ければ選べない。#4716）。"""

    comment: Callable[[int, str, Optional[str]], str]
    threads: Callable[[int], threads.Port]
    reader: Callable[[int], threads.Reader]
    clean: Callable[[Sequence[str]], Sequence[str]] = _redacted
    publishing: Callable[[int], ContextManager[Any]] = lambda pr: contextlib.nullcontext()
    leftovers: Optional[Callable[[int], leftover.Port]] = None
    repo: str = ""  # 接続先のリポジトリ（`<所有者>/<リポジトリ>`）
    ci: Optional[Callable[[], round_ci.CiPort]] = None  # CI を読む口を作る（無ければ CI を読まない。#4850 の決定 7）
    closed: Optional[Callable[[int], Optional[bool]]] = None
    pick: Optional[Callable[[str, str], int | sprint_pr.Unpicked]] = None


def _github_hub(repo_arg: Optional[str], state_repo: Optional[str], cwd: Path) -> Hub:
    """対象のリポジトリ（`repo.resolve_target_repo` の順で決める）の GitHub へ書く口。書く本文は `publish.Publisher` を通す。"""
    slug = repo.resolve_target_repo(repo_arg, state_repo, cwd).slug
    gh = load_github()
    from ndf.adapters import publish, write_gate

    # 書き込みの順番と二次レート制限の待ちの終わりを、マシンの 1 つの記録で共有する（#4016）
    gate = write_gate.machine_gate()
    hub = gh.GitHub(slug, gh.client(gate=gate), gate=gate)
    publisher = publish.Publisher(hub)
    ports: dict[int, threads.GitHubPort] = {}

    def comment(pr: int, body: str, previous: Optional[str]) -> str:
        cid = report_decide.comment_id(previous)
        if cid is None:
            return str(threads.patient(lambda: publisher.comment(pr, body), gh.GitHubError, block=gate.block).url)
        (safe,), _ = publisher.guarded(body)
        path = f"/repos/{slug}/issues/comments/{cid}"
        patched = threads.patient(lambda: hub.rest("PATCH", path, {"body": safe}), gh.GitHubError, block=gate.block)
        return str(patched["html_url"])

    def port(pr: int) -> threads.GitHubPort:
        # PR ごとに 1 つの口を使い回す（読んだスレッドの一覧を resolve で取り直さない。PR 3944 の r6-8）
        if pr not in ports:
            ports[pr] = threads.GitHubPort(hub, publisher, pr, gh.GitHubError, block=gate.block)
        return ports[pr]

    def clean(texts: Sequence[str]) -> list[str]:
        return [str(t) for t in publisher.guarded(*texts)[0]] if texts else []

    def publishing(pr: int) -> ContextManager[Any]:
        return write_gate.pr_lock(slug, pr)

    def leftovers(pr: int) -> leftover.Port:
        # 利用者の読み取りはスレッドの書き手の確認と同じ `GitHub.viewer` を使う（1 回だけ読む）
        return leftover.GitHubIssues(hub, publisher, gh.GitHubError, hub.viewer, block=gate.block)

    def closed(pr: int) -> Optional[bool]:
        try:
            return bool(hub.pull(pr).state != "open")
        except gh.GitHubError:  # noqa: NDF401 ネットワーク: 読めない PR の保存先は消さず、保持の日数の後に読み直す
            return None

    def pick(branch: str, pr_base: str) -> int | sprint_pr.Unpicked:
        # 口を作るのと同じ GitHub の部品で選ぶ（口の外で別の部品を作らない。#4716）
        return sprint_pr.pick(hub, branch, pr_base)

    return Hub(comment, port, port, clean, publishing, leftovers, slug, lambda: round_ci.GitHubCi(hub, cwd), closed, pick)


# PR へ書く口を作る（テストは偽物に差し替える。#3939）
HUB: Callable[[Optional[str], Optional[str], Path], Hub] = _github_hub


# 打っているコマンドのすべての結果に足す outputs。打ち直しや後のレビューをまたいで outputs を重ねる読み手に、前の回の値が
# 残らないようにする。`run` は止まる結果にも `outputs.signed_off`・`outputs.tests` を載せ、記録が無ければ null（#4850）。
# `run --follow-base` は `outputs.reviewed` も載せる（#3702）
_ALWAYS_OUTPUTS: ContextVar[dict[str, Any]] = ContextVar("crossreview_always_outputs")
# 打っているコマンドのすべての結果に足す注意（状態を開いたときの退避・番号の更新の続き。止まる結果にも載せる。#4850 の決定 12）
_ALWAYS_WARNINGS: ContextVar[tuple[str, ...]] = ContextVar("crossreview_always_warnings", default=())


def _add_always_warnings(warnings: Sequence[str]) -> None:
    """打っているコマンドのすべての結果に載せる注意へ足す。"""
    _ALWAYS_WARNINGS.set((*_ALWAYS_WARNINGS.get(), *warnings))


def _with_always(optional: dict[str, Any]) -> dict[str, Any]:
    outputs = {**_ALWAYS_OUTPUTS.get({}), **(optional["outputs"] if "outputs" in optional else {})}
    if outputs:
        optional = {**optional, "outputs": outputs}
    given = optional["warnings"] if optional.get("warnings") is not None else ()
    warnings = list(dict.fromkeys([*_ALWAYS_WARNINGS.get(), *given]))
    return {**optional, "warnings": warnings} if warnings else optional


def _ok(summary: str, items: Optional[list[dict[str, Any]]] = None, **optional: Any) -> int:
    return result.emit(result.result(TOOL, result.OK, summary, items, **_with_always(optional)))


def _stop(kind: str, detail: str, **extra: Any) -> int:
    return result.emit(result.stopped(TOOL, kind, detail, **_with_always(extra)))


# --- 対象のリポジトリと PR の head --------------------------------------------------------


def _state_repo(args: argparse.Namespace) -> Optional[str]:
    if args.state_dir is None or args.pr is None:
        return None
    return store.state_repo(store.resolve(store.layout_for(Path(args.state_dir), "", Path()), args.pr))


def cmd_repo(args: argparse.Namespace) -> int:
    try:
        target = repo.resolve_target_repo(args.repo, _state_repo(args), Path.cwd())
    except repo.RepoUnresolved as exc:
        return _stop("precondition", str(exc))
    return _ok(f"対象のリポジトリ {target.slug}（{target.source}）", [{"kind": "repo", "slug": target.slug, "source": target.source}])


def load_github() -> Any:
    """GitHub のアダプターを読む。依存が欠けていれば `ImportError` をそのまま返す（head を読めないと言い換えない）。"""
    return importlib.import_module(GITHUB_MODULE)


def cmd_head(args: argparse.Namespace) -> int:
    try:
        gh = load_github()
    except ImportError as exc:
        missing = exc.name if exc.name else str(exc)
        return _stop("deps_missing", f"依存の仮想環境に {missing} が無い（PR の head は読んでいない）: {exc}")
    try:
        slug = repo.resolve_target_repo(args.repo, None, Path.cwd()).slug
    except repo.RepoUnresolved as exc:
        return _stop("precondition", str(exc))
    try:
        pull = gh.GitHub(slug, gh.client()).pull(args.pr)
    except gh.GitHubError as exc:
        return _stop("transient" if exc.unreached else "precondition", f"PR #{args.pr} の head を読めない: {exc}")
    return _ok(
        f"PR #{args.pr} の head {pull.head_sha}", [{"kind": "pr", "number": args.pr, "head": pull.head_sha, "branch": pull.head_ref}]
    )


# --- worktree --------------------------------------------------------------------------


def _unregistered(exc: worktree.WorktreeUnregistered, path: str) -> int:
    """管理情報の無い worktree（`path` は結果に載せる worktree のパス）で止まった結果を出す。"""
    return _stop("precondition", str(exc), items=[{"kind": "worktree", "path": path, "points_to": str(exc.points_to)}])


def _registered(path: str) -> Optional[int]:
    """管理情報が無ければ止まった結果の終了コード。あれば None。"""
    try:
        worktree.registration(Path(path))
    except worktree.WorktreeUnregistered as exc:
        return _unregistered(exc, path)
    return None


def cmd_check_worktree(args: argparse.Namespace) -> int:
    stopped = _registered(args.worktree)
    return stopped if stopped is not None else _ok(f"worktree の管理情報がある: {args.worktree}")


def cmd_lock(args: argparse.Namespace) -> int:
    wt = Path(args.worktree)
    try:
        reason = worktree.lock_review_worktree(git.Git(wt), wt, args.tool, args.pr)
    except worktree.LockFailed as exc:
        return _stop("precondition", str(exc))
    return _ok(f"worktree を lock した（{reason}）", [{"kind": "worktree", "path": args.worktree, "locked": reason}])


def cmd_release(args: argparse.Namespace) -> int:
    wt = Path(args.worktree)
    done = worktree.release(git.Git(Path(args.repo_dir)), wt)
    if not done.removed:
        return _stop("refused", f"worktree を外さない: {done.reason}", items=[{"kind": "worktree", "path": args.worktree}])
    return _ok(f"worktree を外した: {args.worktree}")


def cmd_sync(args: argparse.Namespace) -> int:
    stopped = _registered(args.worktree)
    if stopped is not None:
        return stopped
    try:
        got = worktree.sync_worktree(git.Git(Path(args.worktree)), args.branch)
    except worktree.SyncRefused as exc:
        return _stop("precondition", str(exc))
    item = {"kind": "sync", **got._asdict(), "conflicts": list(got.conflicts)}
    if got.conflicts:
        return _stop("precondition", worktree.conflict_detail(got), items=[item])
    return _ok(f"origin の先頭 {got.after} へ合わせ、自分のコミット {got.replayed} 件を載せ直した", [item])


def cmd_push_fix(args: argparse.Namespace) -> int:
    stopped = _registered(args.worktree)
    if stopped is not None:
        return stopped
    got = push.push_fix(git.Git(Path(args.worktree)), args.branch, args.commit)
    item = {"kind": "push", **got._asdict(), "conflicts": list(got.conflicts)}
    if got.ok:
        return _ok(f"修正を送った（マージ {'あり' if got.rebased else '無し'}）: {got.head}", [item])
    if got.reason == push.REJECTED_TWICE:
        return _stop("transient", "マージした後の送り直しも拒まれた（マージの間に別の push が入った）", items=[item])
    if got.reason == push.DIVERGED:
        again = result.command(TOOL, "sync", args.worktree, "--branch", args.branch)
        return _stop("precondition", f"マージで衝突したので取り消した: {', '.join(got.conflicts)}", items=[item], next=again)
    return _stop("precondition", f"報告された修正のコミット {args.commit} が HEAD の祖先でない", items=[item])


# --- 状態ファイル -----------------------------------------------------------------------


def _ref_item(ref: store.StateRef) -> dict[str, Any]:
    return {"kind": "state", "origin_pr": ref.origin_pr, "current_pr": ref.current_pr, "path": str(ref.path)}


class LayoutUnresolved(Exception):
    """`--state-dir` を省いた起動で、状態の保存先の根（メインディレクトリ）を決められない。"""


class Session(NamedTuple):
    """入り口が取った状態のロックの文脈と、ロックの下で開いた状態。"""

    layout: store.Layout
    held: store.Held
    opened: store.Opened


def _layout(
    args: argparse.Namespace, main: Optional[Path] = None, cwd: Optional[Path] = None, target: Optional[repo.RepoTarget] = None
) -> store.Layout:
    """引数の `--state-dir`・`--repo`・作業場所の origin から状態の保存先の配置を決める。`--state-dir` を渡されたらその値を使う。
    `target` は呼び手が決めた対象のリポジトリ（無ければここで `repo.resolve_target_repo` で決める）。
    対象のリポジトリが決まらなければ `repo.RepoUnresolved`、メインディレクトリを決められなければ `LayoutUnresolved`。"""
    if args.state_dir:
        return store.layout_for(Path(args.state_dir).absolute(), "", Path())
    where = cwd if cwd is not None else Path.cwd()
    slug = (target if target is not None else repo.resolve_target_repo(args.repo, None, where)).slug
    try:
        if main is None:
            main = places.main_dir(where)
        # 追跡しない保存先なので、作るときに中へ `.gitignore` を置く（#4244）
        places.prepare("cross-review-state", main)
    except (places.PlaceError, OSError) as exc:
        raise LayoutUnresolved(f"{where} のメインディレクトリを決められず、状態の保存先を決められない: {exc}。--state-dir を渡す") from exc
    return store.layout_for(None, slug, main)


@contextlib.contextmanager
def _open_session(layout: store.Layout, pr: int, command: str, max_rounds: int) -> Iterator[Session]:
    """状態のロックを取り、11.0.54 までの状態を移してから状態を開く。移行と開いたときの注意をすべての結果へ載せ、抜けるときに
    ロックを外す。`max_rounds` は移す判定待ちのラウンドの種類を決める。"""
    with store.state_lock(layout, pr, command) as held:
        moved = migration.migrate_legacy(held, layout, pr, max_rounds)
        opened = store.open_state(held, layout, pr)
        _add_always_warnings((*moved.warnings, *opened.warnings))
        yield Session(layout, held, opened)


def _state_session(args: argparse.Namespace, command: str) -> ContextManager[Session]:
    """`report`・`merge-fix`・`fix-gate`・`state-file` の始めにロックを取って状態を開く。"""
    return _open_session(_layout(args), args.pr, command, legacy_max_rounds(False))


def _state_args(args: argparse.Namespace) -> list[str]:
    """次のコマンドへ引き継ぐ保存先の引数（渡されたものだけ）。"""
    return [*(("--state-dir", args.state_dir) if args.state_dir else ()), *(("--repo", args.repo) if args.repo else ())]


def _rewind(session: Session, current: int) -> store.StateRef:
    """巻き直しの後の今の番号を書く。"""
    ref = session.opened.ref
    if current != ref.current_pr and ref.path.is_file():
        # 番号を変える前に、オーナーの無い旧形式の記録を巻き直しの前の PR に結び付ける（新しい PR のものにしない。PR 3944 の r5-2）
        data = store.read_state(ref)
        if report_decide.bind_pr(data, ref.current_pr, ref.origin_pr):
            store.write_locked(session.held, ref, data)
    return store.record_current(session.held, session.layout, ref, current)


def cmd_state(args: argparse.Namespace) -> int:
    with _state_session(args, "state-file") as session:
        ref = session.opened.ref if args.current is None else _rewind(session, args.current)
        fix = store.fix_result_path(ref.path.parent, ref)
    return _ok(
        f"状態ファイル {ref.path.name}（元の番号 {ref.origin_pr}・今の番号 {ref.current_pr}）",
        [_ref_item(ref), {"kind": "fix_result", "path": str(fix)}],
    )


def cmd_fix_gate(args: argparse.Namespace) -> int:
    with _state_session(args, "fix-gate") as session:
        ref = session.opened.ref
        last = store.last_round(session.opened.data)
        pending = store.pending_fix_result(ref.path.parent, ref)
    round_no = last.get("round", 0)  # noqa: NDF502 ファイル: ラウンドの記録が無ければ 0 ラウンド目
    gate = fixgate_decide.require_fix_for_changes(round_no, last.get("verdict"), last.get("fix"), str(pending) if pending else None)
    if gate.kind == fixgate_decide.STOP:
        return _stop("work_stopped", str(gate.reason), items=[_ref_item(ref)])
    if gate.kind == fixgate_decide.INGEST:
        handed = ("--findings", args.findings) if args.findings else ()
        again = result.command(TOOL, "merge-fix", *_state_args(args), "--pr", str(args.pr), "--file", str(gate.pending), *handed)
        return _ok(
            f"修正の記録は無いが結果ファイルが残っている: {gate.pending}",
            [_ref_item(ref), {"kind": "ingest", "path": gate.pending}],
            next=again,
        )
    return _ok("次のラウンドへ進める", [_ref_item(ref)])


def cmd_ingest(args: argparse.Namespace) -> int:
    """`run` と同じマージ（ジャーナルへ反映し、結果ファイルを移す）を `fixer.merge_fix` で行う。"""
    with _state_session(args, "merge-fix") as session:
        ref = session.opened.ref
        try:
            round_no = fixer.merge_fix(ref.path.parent, ref.origin_pr, Path(args.file), _handed(args.findings))
        except (store.FixResultMismatch, ValueError) as exc:
            return _stop("invalid", str(exc))
        ref = store.state_pr(ref.path.parent, ref.origin_pr)
    return _ok(f"修正の結果を round {round_no} へマージした: {args.file}", [_ref_item(ref)])


# --- 範囲と終わり方 ---------------------------------------------------------------------


def _every_section(purpose: str) -> bool:
    """セクションを詳細レビューへ必ず通す PR か（設計のプランのテンプレートの purpose。#3181）。"""
    return purpose == route.templates()["design"].purpose


def cmd_scope(args: argparse.Namespace) -> int:
    # 読むだけなのでロックを取らない（#4850）
    ref = store.resolve(_layout(args), args.pr)
    data = store.read_state(ref)
    rounds = store.list_of(data, store.ROUNDS)
    wt = Path(args.worktree)
    # `run` と同じ担当の指定と既定・重点・単位の指示で決める（担当を足した打ち直しで `run` と違う範囲を返さない。重点か単位の
    # 指示を変えた打ち直しは、設計の PR なら全差分。PR 3944 の r3-4・r4-3、#4369・#3780）
    resolved = _or_stop(lambda: _resolve(wt, args.reviewer, defaults=False))
    if isinstance(resolved, int):
        return resolved
    got, warnings = local_scope.decide(wt, args.base, lambda: _every_section(args.purpose), data, resolved)
    item = {"kind": "scope", "scope": got.kind, "base": got.base, "unreviewed": list(got.unreviewed)}
    summary = f"round {len(rounds) + 1} の範囲は {got.kind}（詳細レビューを通らないセクション {len(got.unreviewed)} 件）"
    return _ok(summary, [item], **({"warnings": warnings} if warnings else {}))


def _handed(path: Optional[str]) -> tuple[fin.Handed, ...]:
    if path is None:
        return ()
    return fin.as_handed(store.list_of(store.read_object(Path(path)), "items"))


def _review(path: str) -> fin.Review:
    return fin.as_review(store.read_object(Path(path)))


def _emit_verdict(verdict: fin.Verdict, mvv: Optional[dict[str, Any]] = None, review: Optional[fin.Review] = None, **extra: Any) -> int:
    """終わり方の結果を出す。outputs の gaps は欠けを後のステップ（CI）の後まで引き継ぐ（空なら前の欠けを消す）。結果 JSON の最上位の
    gaps は incomplete だけが持てるので、ほかの理由で止まったときの欠けは outputs にだけ載せる。指摘の本文や理由を含む値は、結果を
    集めるログへ秘密を写さないよう、ここで伏せる。`mvv` は outputs の mvv（自由記述を伏せ終えたもの。承認済みの MVV が無ければ None）。
    `review` の責了とテストの記録は outputs の `signed_off`・`tests` にする（`report_decide.result_outputs`。#4850）。"""
    # 記録の欠けの注意は駆動の注意と同じ文なので 1 つにする
    warnings = list(dict.fromkeys([*extra.pop("warnings", ()), *verdict.warnings]))
    summary, decisions, gaps, warnings = run_log.redact([verdict.summary, verdict.decisions, verdict.gaps, warnings])
    done = {} if review is None else run_log.redact(report_decide.result_outputs(review.signed_off, review.tests))
    outputs = {"gaps": gaps, **({"mvv": mvv} if mvv is not None else {}), **done}
    shared = {"decisions": decisions, "warnings": warnings, "outputs": outputs, **extra}
    if verdict.status == fin.OK:
        return _ok(summary, **shared)
    return _stop(str(verdict.kind), summary, gaps=gaps if verdict.kind == "incomplete" else None, **shared)


def cmd_finish(args: argparse.Namespace) -> int:
    try:
        review = _review(args.summary)
        verdict = fin.finish(review, _handed(args.findings))
    except ValueError as exc:
        return _stop("invalid", str(exc))
    return _emit_verdict(verdict, review=review)


def _branch_of(wt: Path) -> str:
    return git.Git(wt).run("rev-parse", "--abbrev-ref", "HEAD").strip()


class PolicyUnresolved(Exception):
    """ランタイムの設定（認可）の保存先を決められない（前提の欠け。どの担当も起動する前に precondition で止める）。"""


class Policy(NamedTuple):
    """実行者のメインディレクトリと、その `.ndf/runtimes.json` の `allowed`（設定が無ければ None。制限しない）。"""

    main: Path
    allowed: Optional[frozenset[str]]


def _policy(wt: Path) -> Policy:
    """メインディレクトリと `allowed`（#3941）。メインディレクトリは 1 回の起動で 1 回だけ求め、レビューの設定もここから読む
    （PR 3944 の r4-4）。管理情報の無い worktree は `worktree.WorktreeUnregistered`。保存先（メインディレクトリ）を決められなければ、
    設定の無いときと分けて `PolicyUnresolved`（認可を外したまま担当を起動しない。PR 3944 の r2-7）。`wt` がメインディレクトリ
    そのものでも `PolicyUnresolved`（同期が設定を書き換える。PR 3944 の r5-1）。"""
    worktree.registration(wt)
    try:
        # 主 worktree は共通ディレクトリの親とみなさずに求める（PR 3944 の r6-2）
        main = places.main_dir(wt)
        same = main.resolve() == wt.resolve()
    except (places.PlaceError, OSError) as exc:
        raise PolicyUnresolved(f"{wt} のメインディレクトリを決められず、ランタイムの設定（allowed）を読めない: {exc}") from exc
    if same:
        # 同期が PR のコミットの `.ndf/review.json`・`.ndf/runtimes.json` をメインディレクトリへ写すため、打ち直すと PR の
        # 作成者の設定を実行者の設定として読む。ほかに信頼できる設定元が無いので同期の前に止める（PR 3944 の r5-1）
        raise PolicyUnresolved(
            f"{wt} はリポジトリのメインディレクトリそのもので、同期が PR の設定で書き換えるため実行者の設定（allowed・重点）を"
            "読む場所にできない。メインディレクトリから PR の head ブランチの worktree を作り、--worktree に渡す"
        )
    return Policy(main, participants.declared_allowed(main))


def _reviewers(requested: Optional[list[str]], policy: Policy) -> participants.Seats:
    """今回の席（`--reviewer` の名指しと、メインディレクトリの `allowed` の中の既定。足りない席は claude で埋める。#3955）。
    `run` と `review-scope` が同じに決める。"""
    return participants.review_seats(requested if requested else (), policy.allowed)  # noqa: NDF501 利用者の入力: --reviewer の無い呼び出しは既定の担当に任せる


class Resolved(NamedTuple):
    """実行者の設定から決まる値（`run` と `review-scope` が同じに決める。PR 3944 の r3-4・r4-3）。"""

    policy: Policy
    seats: participants.Seats
    settings: ReviewSettings
    unit: str


def _resolve(wt: Path, requested: Optional[list[str]], defaults: bool = True) -> Resolved:
    """メインディレクトリと `allowed`、今回の相手役、レビューの設定、レビューの単位の指示を求める。`defaults` が偽なら、
    書かれていない上限を既定で埋めない（上限を使わない `review-scope`。PR 5156 の r1-5）。"""
    policy = _policy(wt)
    seats = _reviewers(requested, policy)
    # 同期の前に読む（`--worktree` がメインディレクトリそのものでも、PR のコミットの設定を実行者の設定にしない。PR 3944 の r4-1）
    return Resolved(policy, seats, read_settings(policy.main, wt, defaults), _unit_text())


def _unit_text() -> str:
    """`NDF_UNIT_FILE` が指すレビューの単位の指示の中身。変数が無ければ空。読めなければ `ValueError`（範囲なしでレビューしない）。"""
    path = os.environ.get("NDF_UNIT_FILE")
    if not path:
        return ""
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"NDF_UNIT_FILE のレビューの単位の指示 {path} を読めない: {exc}") from exc


def _run_config(args: argparse.Namespace) -> RunConfig:
    # 子へ渡すパスの基準を打った場所の cwd にそろえる（相対の --state-dir と別の --worktree で基準が割れない）
    wt = _worktree_of(args)
    got = _resolve(wt, args.reviewer)
    every_section = _every_section(args.purpose)
    return RunConfig(
        worktree=wt,
        branch=args.branch or _branch_of(wt),
        base=args.base,
        pr=args.pr,
        # 仮の値。`_ready` が保存先の配置から決めた PR の保存先へ置き換える（#4850）
        state_dir=Path(args.state_dir).absolute() if args.state_dir else wt,
        every_section=every_section,
        reviewers=got.seats.names,
        may_fill=got.seats.may_fill,
        prefilled=tuple(scope_decide.Filled(s, None, str(got.seats.reason)) for s in got.seats.added),
        max_rounds=_normal_rounds(got.settings, every_section) if args.max_rounds is None else args.max_rounds,
        # 延長ラウンドは --max-rounds の有無によらず設定の値（書かれなければ既定。#5120）
        extension_rounds=int(got.settings.limits.extension_rounds),
        handed=_handed(args.findings),
        main=got.policy.main,
        settings=got.settings,
        unit=got.unit,
        # 比較元を返す起動も、マージ先を読んだ PR がレビューした HEAD の PR だと確かめる（PR 4638 の r1-7）
        check_pr=args.reviewed_pr_out is not None or args.follow_base,
        follow_base=args.follow_base,
        gate_rejections=_gate_rejections(args.gate_rejections),
        round_pool=_round_pool(args.round_pool),
    )


def _normal_rounds(given: ReviewSettings, every_section: bool) -> int:
    """`--max-rounds` を省いたときの通常ラウンドの上限（設計 PR は `design_rounds`、ほかは `code_rounds`。#5120）。"""
    return int(given.limits.design_rounds if every_section else given.limits.code_rounds)


def _gate_rejections(value: int) -> int:
    if value < 0:
        raise ValueError(f"--gate-rejections は 0 以上の整数（{value} を渡された）")
    return value


_POOL_NAME = re.compile(r"[A-Za-z0-9._-]{1,64}")


def _round_pool(value: Optional[str]) -> str:
    """`--round-pool` の名前（省略は既定の区分 `""`）。"""
    if value is None:
        return ""
    if not _POOL_NAME.fullmatch(value):
        raise ValueError(f"--round-pool は半角英数字・`.`・`-`・`_` の 1〜64 文字（{value!r} を渡された）")
    return value


def _or_stop(resolve: Callable[[], T]) -> T | int:
    """`_resolve` を呼ぶ `resolve` の値。決められなければ、止まった結果を出した終了コードを返す（`run` と `review-scope` で共有する）。"""
    try:
        return resolve()
    except ValueError as exc:
        # 相手役の名指しの誤り・ランタイムの設定の外の名前（participants.UnknownParticipant）、足すべき内容の形の誤り、
        # レビューの設定の形の誤り（criteria_decide.ReviewDeclInvalid）、読めない単位の指示（_unit_text）
        return _stop("invalid", str(exc))
    except (participants.FixerNotAllowed, PolicyUnresolved) as exc:
        # 修正担当を起動してよいと設定されていない・認可の設定の保存先を決められない（前提の欠け）。どの担当も起動する前に
        # 止める（PR 3944 の r1-4・r2-7）
        return _stop("precondition", str(exc))
    except worktree.WorktreeUnregistered as exc:
        return _unregistered(exc, str(exc.worktree))


def cmd_report(args: argparse.Namespace) -> int:
    """状態ファイルの記録（ラウンド・修正・指摘）を PR へコメントする。消える前の状態ファイルから書き足すのに使う。"""
    with _state_session(args, "report") as session:
        ref, data = session.opened.ref, session.opened.data
        try:
            url, notes = cli_report._post_report(
                session.held,
                ref.path.parent,
                report_decide.final_of(data),
                None,
                lambda: HUB(args.repo, store.repo_of(data), Path.cwd()),
                cli_report.Filer(cli_report._main_of_cwd, args.repo, manual=True),
            )
        except cli_report.ReportFailed as exc:
            return _stop("precondition", str(exc))
    return _ok(f"PR #{args.pr} へ cross-review の記録を書いた: {url}", [{"kind": "comment", "number": args.pr, "url": url}], warnings=notes)


def _ready(args: argparse.Namespace, stack: contextlib.ExitStack) -> tuple[RunConfig, Optional[str], Session] | int:
    """起動の前の準備（設定・保存先の検査・状態のロック・状態の対象のリポジトリ）。止めるなら結果を出した終了コードを返す。
    返す設定の `state_dir` は PR の保存先、`pr` は元の番号に置き換える。ロックは `stack` が閉じるまで持つ。"""
    cfg = _or_stop(lambda: _run_config(args))
    if isinstance(cfg, int):
        return cfg
    target = None if args.state_dir else repo.resolve_target_repo(args.repo, None, cfg.worktree)
    layout = _layout(args, cfg.main, cfg.worktree, target)
    try:
        # 保存先の検査は状態を最初に読む前に（worktree の中の状態ファイルやリンク先を開かない。PR 3944 の r8-2）。PR の保存先・
        # 番号の対応・ロックはすべて配置の根の下にあるので、根を確かめる（#4850）
        checked = outside_checkout(replace(cfg, state_dir=layout.base))
    except DriveStopped as exc:
        return _stop(exc.kind, str(exc))
    layout = layout._replace(base=checked.state_dir)
    # 移行には設定も新規のレビューの既定も含まない旧い上限を渡す（--max-rounds はこれまでどおり。#5120）
    legacy = legacy_max_rounds(cfg.every_section) if args.max_rounds is None else args.max_rounds
    session = stack.enter_context(_open_session(layout, args.pr, "run", legacy))
    _sweep(layout, cfg.worktree)
    ref = session.opened.ref
    state_repo = store.repo_of(session.opened.data)
    fetched = fetched_repo(target, lambda: _remote_repo(cfg.worktree))
    cfg = replace(checked, state_dir=ref.path.parent, pr=ref.origin_pr, fetched_repo=fetched)
    return cfg, state_repo, session


def fetched_repo(target: Optional[repo.RepoTarget], remote_repo: Callable[[], Optional[str]]) -> Optional[str]:
    """作業場所のリモートの `<所有者>/<リポジトリ>`（取得元）を、`run` の中で 1 回だけ決める（#5582 の 4）。レビュー対象の口
    （`HUB`。`--repo` も状態ファイルの対象も無いとき）と取得元の確かめ（`reviewed_pr.check_base_source`）は、この値を使い、
    リモートを読み直さない。

    保存先の配置をリモートから決めていれば（`target` の出所が `repo.REMOTE`）その値を使う。それ以外は `remote_repo` で
    1 回読む（`--base` は必須で、取得元の確かめはどの `run` でも行うので、読む回数は確かめの時点で読むのと変わらない）。
    GitHub のリポジトリと決められなければ None。"""
    if target is not None and target.source == repo.REMOTE:
        return target.slug
    return remote_repo()


def _remote_repo(worktree_: Path) -> Optional[str]:
    """作業場所のリモート（`Git.remote`）の `<所有者>/<リポジトリ>`。GitHub のリポジトリと決められなければ None。"""
    try:
        return git.Git(worktree_).remote_repo()
    except git.GitError:  # noqa: NDF401 外部コマンド: 決められなければ、取得元の確かめと口を作るときに同じ理由で止まる
        return None


def _sweep(layout: store.Layout, worktree_: Path) -> None:
    """同じリポジトリの古い状態の保存先を消し、消せなかった注意を結果へ載せる（#4850 の決定 1）。PR の口は照会が要るときだけ作る。"""
    made: list[Hub] = []

    def closed(pr: int) -> Optional[bool]:
        try:
            if not made:
                made.append(HUB(layout.slug, None, worktree_))
            probe = made[0].closed
            return probe(pr) if probe is not None else None
        except Exception:  # noqa: BLE001,NDF401 ネットワーク: PR の口を作れなければ消さない（掃除でレビューを止めない）
            return None

    _add_always_warnings(store.sweep(layout, datetime.now(timezone.utc), closed))


def _begin_run(args: argparse.Namespace) -> Optional[int]:
    """`--reviewed-out`・`--reviewed-pr-out` の前の起動が書いた出力を空に戻し（`outputs.check` で全部を確かめてから `outputs.clear_previous`）、`--repo` の対象のリポジトリを
    子の `gh` へ渡す。`--repo` の形が違うか、出力先が重なるか、出力先に書けなければ、止まった結果を出した終了コードを返す
    （書かれないと分かっている出力のために、レビューの token と時間を使わない。#3702）。"""
    try:
        # 区分名の誤りは、出力先を片付ける前に前提の欠けとして止める（何も書かない）
        _round_pool(args.round_pool)
    except ValueError as exc:
        return _stop("precondition", str(exc))
    paths = _output_paths(args)
    shared = outputs.shared(paths)
    if args.findings and shared is None and outputs.same_file(args.findings, paths):
        # 入力の指摘を読む前に片付けで消してしまう（PR 4638 の C4）
        return _stop("invalid", f"入力 --findings {args.findings} を出力先にも渡している")
    if shared is not None:
        # 後に書く値が先の値を上書きし、承認と照らすのに要る HEAD か PR が失われる。消す前に止める（PR 4638 の r1-3）
        return _stop(
            "invalid",
            f"出力先 {shared} を --reviewed-out と --reviewed-pr-out の両方に渡しているか、別の出力の記録"
            f"（.<名前>.ndf-output.json）と同じパスにしている",
        )
    try:
        # 起動できない打ち方では何も消さないよう、出力を片付ける前に確かめる（PR 4638 の C4）。`--pr-base` は `--repo` が無くても
        # 照会するリポジトリを作業場所のリモートから決める（PR を選んだのと同じリポジトリへ書く。#4716）
        given = args.repo is not None or args.pr_base is not None
        slug = repo.resolve_target_repo(args.repo, None, _worktree_of(args)).slug if given else None
    except repo.RepoUnresolved as exc:
        return _stop("invalid", str(exc))
    # 出力先をすべて確かめてから、前の起動の出力を片付ける
    stopped = outputs.settle([Path(p) for p in paths])
    if stopped is not None:
        return _stop("precondition", stopped)
    if slug is not None:
        args.repo = slug
        os.environ[GH_REPO_ENV] = slug
    return None


def _worktree_of(args: argparse.Namespace) -> Path:
    """`run` の作業場所（`--worktree`、無ければ打った場所）。子へ渡すパスの基準を打った場所の cwd にそろえる。"""
    return (Path(args.worktree) if args.worktree else Path.cwd()).absolute()


def _picked_pull(args: argparse.Namespace) -> tuple[Optional[int], Optional[Hub]]:
    """`--pr-base` なら書き込みの口を作り、その口で開いた PR を選んで `args.pr` に入れ、口を返す（#4716）。

    `--pr` なら照会せず `(None, None)` を返す。選べなければ相手役を起動せず、`precondition` の結果を出した終了コードを返す。
    状態の保存先とロックは PR の番号で決まるので、`_ready` の前に呼ぶ。
    """
    if args.pr_base is None:
        return None, None
    wt = _worktree_of(args)
    try:
        hub = HUB(args.repo, None, wt)
    except load_github().GitHubError as exc:
        # 未処理の例外で終わらせず、設計で約束した precondition の結果にそろえる
        unpicked = sprint_pr.unauthenticated(args.repo, exc)
        return _stop("precondition", unpicked.detail, summary=unpicked.summary), None
    got = hub.pick(args.branch or _branch_of(wt), args.pr_base) if hub.pick is not None else None
    if not isinstance(got, int):
        unpicked = got or sprint_pr.Unpicked(f"{hub.repo} の PR を選ぶ口が無い", "PR を選ぶ口が無い")
        return _stop("precondition", unpicked.detail, summary=unpicked.summary), None
    args.pr = got
    return None, hub


def _output_paths(args: argparse.Namespace) -> list[str]:
    return [p for p in (args.reviewed_out, args.reviewed_pr_out) if p]


def _write_reviewed(args: argparse.Namespace, got: drive.Outcome) -> Optional[int]:
    """レビューした HEAD があれば `--reviewed-out` へ書く。その HEAD を head に持つと確かめた PR を読めていれば
    `--reviewed-pr-out` へ続けて書く。書けなければ、止まった結果を出した終了コードを返す。"""
    if not args.reviewed_out or got.reviewed_head is None:
        return None
    try:
        outputs.write_recorded(Path(args.reviewed_out), got.reviewed_head + "\n")
    except OSError as exc:
        return _stop("precondition", f"レビューした HEAD を {args.reviewed_out} へ書けない: {exc}")
    if args.reviewed_pr_out and got.reviewed_pr is not None:
        try:
            outputs.write_recorded(Path(args.reviewed_pr_out), f"{got.reviewed_pr}\n")
        except OSError as exc:
            return _stop("precondition", f"読んだ PR を {args.reviewed_pr_out} へ書けない: {exc}")
    return None


def cmd_run(args: argparse.Namespace) -> int:
    """収束ループを回して終わり方から結果を出す（`{{review}}` が打つ 1 本）。

    `--reviewed-out` を渡せば、今回の起動で相手役の全員が読めた最後のラウンドの HEAD をそのファイルへ書く（#3879。一部が
    読めなかったラウンドの HEAD は書かない。PR 3944 の r2-3）。最後のラウンドの
    修正のコミットはレビューを経ていないため、作業場所の HEAD でなくこの値を「レビューした HEAD」にする。前の起動が書いた出力は始めに空に戻す（空のファイルはそのまま使い、NDF が書いたと確かめられない中身のあるファイルは変えずに止まる。`outputs.check`・`outputs.clear_previous`）ので、
    書けなかった起動の後に前の起動の値が残らない。

    単位の経路の引数（#4369）: `--repo` は作業場所のリモートより優先する対象のリポジトリで、子の `gh` にも `GH_REPO` で渡す。
    状態ファイルの対象（`target_repo`）と違えば、状態を書く前に `precondition` で止まる（#3780）。`--stop-on-hold` は人の判断を待つ指摘が残れば incomplete にする。`--reviewed-pr-out` は
    `--reviewed-out` を書くときに、実際に読めた PR を `<所有者>/<リポジトリ>#<番号>` で書く（始めに消す）。書くのは、レビューした
    HEAD が読んだ head か、この起動がその PR の head のリポジトリのブランチへ送った修正のコミットのときだけである。この引数を
    渡した起動と、状態にまだ対象のリポジトリが無い起動は、始めに PR を読めないか head が取得した先頭と違えば、相手役を
    起動せずに `precondition` で止まる（同じコマンドを打ち直して再開する）。

    `--follow-base`（#3702）の起動は、`--base` でなく PR の今のマージ先を取得して比較元にし、マージ先が前のラウンドと違えば
    新しいマージ先との全差分を読ませる。マージ先を読めなければ、相手役を起動せずに `precondition` で止まる。`--reviewed-pr-out`
    と同じく読んだ PR を確かめる（PR 4638 の r1-7）。すべての結果の `outputs.reviewed` に `{repo, pr, head, base}` を載せ、
    決まらなければ null を載せる。すべての結果の `outputs.signed_off`（責了でなければ null）と `outputs.tests`（テストの記録が
    無ければ null）も載せる（#4850）。
    """
    refused = _begin_run(args)
    if refused is not None:
        return refused
    refused, picked = _picked_pull(args)
    if refused is not None:
        return refused
    with contextlib.ExitStack() as stack:
        ready = _ready(args, stack)
        if isinstance(ready, int):
            return ready
        return _run_locked(args, *ready, picked)


def _run_locked(args: argparse.Namespace, cfg: RunConfig, state_repo: Optional[str], session: Session, picked: Optional[Hub]) -> int:
    """状態のロックを持ったまま、収束ループを回して記録を書き、結果を出す。"""
    if args.repo and state_repo and args.repo.casefold() != state_repo.casefold():
        # 公開できないレビューに費用を使わず、別の PR の指摘とラウンドを状態へ混ぜない（#3780）
        return _stop(
            "precondition",
            f"--repo の {args.repo} と状態ファイルの対象 {state_repo} が違う。別のリポジトリのレビューは別の --state-dir を指定する",
        )
    # PR を選ぶのに作った口があれば引き継ぐ（`args.repo` が入っているので書き込み先は変わらない。#4716）
    made: list[Hub] = [picked] if picked is not None else []

    def hub_once() -> Hub:
        # 読む口と書く口で同じクライアントを使う（`gh auth token` の起動などの認証を 1 回の run で 1 回にする）
        if not made:
            # 対象は `--repo`・状態ファイル・準備で読んだ作業場所のリモートの順（リモートを読み直さない。#5582 の 4）
            made.append(HUB(args.repo, state_repo or cfg.fetched_repo, cfg.worktree))
        return made[0]

    got = _drive_or_stop(cfg, hub_once)
    if isinstance(got, int):
        return got
    if args.follow_base:
        reviewed = reviewed_pr.output(got.reviewed_head, got.reviewed_base, got.reviewed_pr)
        _ALWAYS_OUTPUTS.set({**_ALWAYS_OUTPUTS.get({}), "reviewed": reviewed})
    verdict = fin.finish(got.review, cfg.handed, record_failed=got.mvv_record_failed, stop_on_hold=args.stop_on_hold)
    refused = _write_reviewed(args, got)
    if refused is not None:
        return refused
    items, warnings = _report(session.held, cfg, got, hub_once, args.repo, args.state_dir)
    verdict = _with_leftovers(verdict, items, store.read_state(store.state_pr(cfg.state_dir, cfg.pr)))
    metrics = {"rounds": got.review.rounds, "findings": len(got.review.findings)}
    return _emit_verdict(verdict, got.mvv, got.review, items=items, metrics=metrics, warnings=warnings, process=list(got.process))


def _ci_port(hub: Hub) -> Optional[round_ci.CiPort]:
    """PR の口の CI を読む口（無ければ None）。"""
    return hub.ci() if hub.ci is not None else None


def _drive_or_stop(cfg: RunConfig, hub_once: Callable[[], Hub]) -> drive.Outcome | int:
    """収束ループを回す。止まったら結果を出した終了コードを返す。"""
    try:
        return drive.drive(
            cfg, LAUNCH, lambda pr: hub_once().reader(pr), lambda texts: hub_once().clean(texts), ci_for=lambda: _ci_port(hub_once())
        )
    except worktree.WorktreeUnregistered as exc:
        return _unregistered(exc, str(exc.worktree))
    except worktree.SyncRefused as exc:
        return _stop("precondition", str(exc))
    except DriveStopped as exc:
        return _stop(exc.kind, str(exc))
    except writing.CriteriaBroken as exc:
        # 文書の基準の本文を読めない（指示を作る前。#4285）
        return _stop("invalid", str(exc))


def _reusable_record(reused: bool, data: Mapping[str, Any], now: str, filer: cli_report.Filer) -> tuple[bool, Optional[str]]:
    """公開済みの記録を再利用できるかと、再利用するときに注意へ足す起票の見送りの理由。"""
    previous = data.get(report_decide.COMMENT_KEY)
    if not (reused and isinstance(previous, str) and data.get(report_decide.PUBLISHED_KEY) == now):
        return False, None
    return _without_refiling(data, filer)


def _without_refiling(data: Mapping[str, Any], filer: cli_report.Filer) -> tuple[bool, Optional[str]]:
    """公開済みの記録を、起票の打ち直しのために公開し直さずに使えるかと、起票の見送りの理由。"""
    # 起票に失敗するか起票を見送った指摘があれば、同じ状態でも公開し直して起票を打ち直す。今も同じ理由か同じ設定
    # （起票先が GitHub でない）で見送るだけなら、公開済みの記録を使う。リモートの確認は、起票先の設定が github で、
    # 前回の見送りが設定によるものでないときだけにする（ほかは公開の中で確認する。#3780）
    rows = leftover.candidates(data)
    if not (rows or leftover.unrecorded_urls(data)):
        return True, None
    if leftover.SKIPPED not in data:
        # 起票の記録へ書けていない URL があれば、行に失敗が無くても公開し直して書き直す
        return not (leftover.unrecorded_urls(data) or any(leftover_decide.Filed.ERROR in row for row in rows)), None
    skipped = data[leftover.SKIPPED]
    main = filer.locate()
    primary, note = leftover.primary_of(main)
    if primary not in leftover.FILING:
        return note == skipped, skipped
    # 設定が変わって起票できるようになった打ち直しは、確認せずに公開し直す
    return skipped not in (None, leftover.UNDECLARED) and cli_report._filing_target(data, main)[1] == skipped, skipped


def _retry_report(state_dir: Optional[str], repo_arg: Optional[str], state_repo: Optional[str], pr: int) -> str:
    """記録を書けなかった `run` の後に打つ `report` のコマンド。`run` と同じ配置（同じロックと番号の対応）を指すよう、
    渡された `--state-dir` はそのまま使い、省いた起動では `--repo` で既定の配置を指す。`cfg.state_dir`（PR の保存先）を
    `--state-dir` に渡すと、PR の保存先を根にした別の配置になり、`run` とロックを取り合わない（PR 4918 の r1-1）。"""
    if state_dir:
        where = f"--state-dir {state_dir}"
    else:
        slug = repo_arg or state_repo
        where = f"--repo {slug}" if slug else ""
    return " ".join(part for part in ("ndf cross-review report", where, f"--pr {pr}") if part)


def _report(
    held: store.Held,
    cfg: RunConfig,
    got: drive.Outcome,
    hub_of: Callable[[], Hub],
    repo_arg: Optional[str] = None,
    args_state_dir: Optional[str] = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """結果の items（指摘と記録のコメント）と注意。記録を PR へ書く。前回の収束を返した起動は、今の PR へ今と同じ状態の
    記録を公開できていれば書き直さない（PR 3944 の r2-10・r3-2。URL があるだけでは、最新のラウンドの公開に失敗した後の
    古い記録かもしれない）。"""
    items: list[dict[str, Any]] = [{"kind": "finding", "id": f.id, "outcome": f.outcome} for f in got.review.findings]
    items += report_decide.test_items(got.review.tests)
    warnings = list(got.warnings)
    ref = store.state_pr(cfg.state_dir, cfg.pr)
    data = store.read_state(ref)
    report_decide.bind_pr(data, ref.current_pr, ref.origin_pr)
    previous = data.get(report_decide.COMMENT_KEY)
    # 今回の注意で比べる（状態ファイルへ残せなかった失敗も、前に載せた注意と違えば書き直す）
    now = report_decide.published_state(ref.current_pr, data, got.review.final, cli_report._mvv_notices(warnings))
    filer = cli_report.Filer(lambda: cfg.main, repo_arg)
    published, skipped = _reusable_record(got.reused, data, now, filer)
    if published:
        items.append({"kind": "comment", "number": ref.current_pr, "url": previous})
        return items, warnings + ([skipped] if skipped else [])
    try:
        # 状態ファイルは消える作業場所にあるため、記録を PR へ残す。書けなくても終わり方は変えず、注意に残す（#3939）
        url, notes = cli_report._post_report(held, cfg.state_dir, got.review.final, got.warnings, hub_of, filer)
        items.append({"kind": "comment", "number": ref.current_pr, "url": url})
        warnings += notes
    except cli_report.ReportFailed as exc:
        # 対象の無い状態は report も公開しないので、打ち直しを案内しない
        retry = f"（{_retry_report(args_state_dir, repo_arg, store.repo_of(data), cfg.pr)} で書き足す）" if store.repo_of(data) else ""
        warnings.append(f"{exc}{retry}")
    return items, warnings


def _with_leftovers(verdict: fin.Verdict, items: list[dict[str, Any]], data: Mapping[str, Any]) -> fin.Verdict:
    """直さずに残した指摘の残し方を結果の `items` に足し、要約の行と MVV の判断を足した終わり方を返す。起票の URL は公開が行に
    書くので、記録の公開（`_report`）の後に呼ぶ。"""
    rows = {str(r.get("id")): r for r in store.list_of(data, store.FINDINGS) if isinstance(r, Mapping)}
    comment_url = next((i["url"] for i in items if i["kind"] == "comment"), None)
    for item in items:
        if item["kind"] == "finding" and item["id"] in rows:
            item.update(leftover_decide.result_fields(rows[item["id"]], comment_url))
    line = leftover_decide.summary_line(list(rows.values()))
    if line is None:
        return verdict
    decided = (*verdict.decisions, *leftover_decide.decisions(list(rows.values()), comment_url))
    return verdict._replace(summary=f"{verdict.summary}。{line}", decisions=decided)


# --- 命令の振り分け ----------------------------------------------------------------------


HANDLERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "target-repo": cmd_repo,
    "head": cmd_head,
    "lock": cmd_lock,
    "check-worktree": cmd_check_worktree,
    "release": cmd_release,
    "sync": cmd_sync,
    "push-fix": cmd_push_fix,
    "state-file": cmd_state,
    "fix-gate": cmd_fix_gate,
    "merge-fix": cmd_ingest,
    "review-scope": cmd_scope,
    "finish": cmd_finish,
    "run": cmd_run,
    "report": cmd_report,
}


def main(argv: list[str]) -> int:
    args = cli_args.review_parser(TOOL).parse_args(argv)
    runs = args.command == "run"
    always: dict[str, Any] = {"signed_off": None, "tests": None} if runs else {}
    token = _ALWAYS_OUTPUTS.set({**always, "reviewed": None} if runs and args.follow_base else always)
    noted = _ALWAYS_WARNINGS.set(())
    try:
        return HANDLERS[args.command](args)
    except store.StateBroken as exc:
        return _stop("invalid", str(exc))
    except (store.StateUnavailable, LayoutUnresolved) as exc:
        # 状態のロックが取れない・状態を開けない・保存先を決められない（何も書かずに止まる。打ち直せば続きから。#4850）
        return _stop("precondition", str(exc))
    except repo.RepoUnresolved as exc:
        return _stop("invalid", str(exc))
    except git.GitError as exc:
        return _stop("precondition", f"git の操作が失敗した: {exc}")
    finally:
        _ALWAYS_WARNINGS.reset(noted)
        _ALWAYS_OUTPUTS.reset(token)
