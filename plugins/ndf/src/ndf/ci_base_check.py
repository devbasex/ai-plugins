"""マージ先の確かめ（`ndf ci base-check`）: ユニットのプランの 1 回の確かめ（#5231 の決定 3〜6）。

ユニットの作業場所で、マージ先を取得し直して（確かめる直前の SHA）、設定を持たない一時の保存先で merge-tree を打ち、
衝突の有無を記録する（`ci_base_record`）。衝突が無ければ、確かめたツリーでマージのコミットを作って作業場所を進める。
衝突があれば、作業場所へマージを始めて衝突を展開し、修正担当へ渡す。未コミットの変更は書き換えない。

結果の原因で次のステップを選ぶ（プランの `on_cause`）。マージのコミットを作ったか、HEAD が push されていなければ `base_merged`
（push の経路へ戻る）、衝突なら `base_conflict`、前提が無ければ `precondition`。確かめられなかったことは「衝突なし」にせず、
理由を記録に残して `ok` で進む（決定 6）。
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import time
from argparse import Namespace
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple, Optional

from filelock import Timeout

from ndf import ci_base_record as record
from ndf import cli
from ndf.adapters import git as git_mod
from ndf.adapters import git_index, git_merge, git_remote
from ndf.adapters.git import MERGE_HEAD, Git, GitError
from ndf.ci_base_record import CLEAN, CONFLICT, UNKNOWN, UP_TO_DATE, CheckField, FailField, Pair
from ndf.contracts import result
from ndf.core import places

TOOL = cli.tool_of("ndf.ci_cli")

MERGING, DIRTY, CLEAN_TREE = "merging", "dirty", "clean"
# Git が `--attr-source` を知らない（2.41 より前）ときの記録の理由。`run_check` はこの理由で、作業場所のマージでマージ先を反映する行へ進む
OLD_GIT = "Git が古く（2.41 より前）、設定を外した確かめができない"
STARTED, CONFLICTED = "started", "clash"
_IN_THE_WAY = "無視対象か追跡していないファイル・未コミットの変更を上書きするので、作業場所を進めなかった"


class Target(NamedTuple):
    """確かめの記録の書き先。`create` が偽なら、記録が無いときに書かない（一巡の呼び方。ユニットのプランの確かめは真）。"""

    path: Path
    branch: str
    create: bool = True


class Checked(NamedTuple):
    """`_checked` の結果。`tree` は、この呼び出しで merge-tree を打ち、衝突が無かったときだけ値を持つ（記録には書かない）。"""

    field: CheckField
    tree: Optional[str]
    warnings: tuple[str, ...] = ()


def add_base_check(sub: Any, hub_of: Callable[[Namespace], Any]) -> None:
    """サブコマンド `base-check` の引数（`ndf ci` の引数の表に足す）。`hub_of` は `ci_queue_check.add_queue_check` と同じ形で受ける
    （この確かめは GitHub を読まないので使わない）。"""
    b = sub.add_parser("base-check", help="ユニットのブランチへマージ先をマージできるかを確かめ、衝突が無ければマージする（#5231）")
    b.add_argument("--repo", help="<所有者>/<リポジトリ>（ユニットの PR のリポジトリ）。省けば作業場所のリモート")
    b.add_argument("--branch", required=True, help="ユニットのブランチ。作業場所の今のブランチと同じであること")
    b.add_argument("--base", required=True, help="マージ先のブランチ（スプリントブランチ）")
    b.add_argument("--remote", default=None, help="取得するリモート。省けば作業場所の設定のリモート")
    b.add_argument("--out", help="結果 JSON を書くファイル（標準出力にも同じ結果を出す）")
    b.add_argument(
        "--require-pushed",
        action="store_true",
        help=(
            "結果が ok のときに、手元の HEAD が push 済みかを確かめる。追跡参照で判断できなければ、取得するリモートで --branch の"
            "ブランチが指すコミットを照会する（リモートの既定ブランチではない）。push していなければ base_merged、照会に失敗したら"
            " precondition を返す"
        ),
    )
    b.set_defaults(run=run_check)


# --- 作業場所の状態 -------------------------------------------------------------------------------------------------


def _worktree_state(g: Git) -> str:
    """`MERGING`（`MERGE_HEAD` あり）・`DIRTY`（追跡するファイルに未コミットの変更あり）・`CLEAN_TREE`。"""
    if g.commit_or_none(MERGE_HEAD) is not None:
        return MERGING
    return DIRTY if _changed(g) else CLEAN_TREE


def _changed(g: Git) -> bool:
    """追跡するファイルに未コミットの変更があるか。"""
    return bool(g.run("status", "--porcelain", "--untracked-files=no").strip())


def _clean_as_checked(g: Git) -> bool:
    """押さえた後の index で、追跡するファイルに未コミットの変更が無いままか（終わっていないマージは `hold_branch` が見る）。"""
    try:
        return not _changed(g)
    except GitError:  # noqa: NDF401 外部コマンド: 読めなければ書き換えない（呼び手が UNKNOWN で ok にする）
        return False


def _driver_involved(g: Git, base_sha: str, unit: str) -> bool:
    """両側が変えたファイルに、作業場所の独自のドライバが使われるか。この関数は「関わらない」だけを返す（判定は後のタスクで足す）。"""
    return False


# --- 確かめと書き換え -----------------------------------------------------------------------------------------------


def _put_check(g: Git, target: Target, field: CheckField) -> tuple[str, ...]:
    """確かめの欄を書く。書けなければ理由を返す（確かめの結果は変えない）。"""
    try:
        record.put_check(target.path, target.branch, field, g, target.create)
    except (Timeout, OSError) as exc:
        return (f"確かめの記録を書けない: {exc}",)
    return ()


def _checked(g: Git, scratch: Callable[[], git_merge.Scratch], target: Target, pair: Pair, need_tree: bool) -> Checked:
    """記録の結果を再利用するか確かめ直すかを決める唯一の関数。確かめたら記録の確かめの欄へ書く。

    組が同じで `CONFLICT` は再利用する。`CLEAN` は、マージに使うツリーが必要でないときだけ再利用する。`UNKNOWN` は再利用しない。
    """
    held = record.read_base_record(target.path).check
    if held is not None and held.pair == pair and (held.result == CONFLICT or (held.result == CLEAN and not need_tree)):
        return Checked(held, None)
    tree: Optional[str] = None
    try:
        got = git_merge.merge_check(scratch(), pair.unit, pair.base)
    except git_merge.AttrSourceUnsupported:
        field = CheckField(time.time(), pair, UNKNOWN, (), OLD_GIT)
    except GitError as exc:
        field = CheckField(time.time(), pair, UNKNOWN, (), f"merge-tree を打てない: {exc}")
    else:
        field = CheckField(time.time(), pair, CONFLICT if got.conflicted else CLEAN, got.files, "")
        tree = None if got.conflicted else got.tree
    return Checked(field, tree, _put_check(g, target, field))


def _merge_clean(g: Git, tree: str, head_sha: str, base_sha: str, base: str, branch: str) -> None:
    """確かめたツリーでマージのコミット（親は確かめた HEAD とマージ先）を作り、ブランチと作業場所を進める。進めなければ `GitError`。

    ブランチ・index・worktree は `git_index.hold_branch` で押さえて進める。HEAD が確かめたブランチを指し、そのブランチが確かめた HEAD の
    ままのときだけ進み、無視対象のファイルを上書きするなら Git が断る。
    """
    made = git_index.commit_tree(g, tree, head_sha, base_sha, message=f"Merge branch '{base}' into unit")
    with git_index.hold_branch(g, branch, head_sha, made, _clean_as_checked, f"base-check: merge {base}") as hold:
        if not hold.advance(made):
            raise git_index.Unmoved(_IN_THE_WAY)


def _merge_in_worktree(g: Git, base_sha: str, head_sha: str, base: str, branch: str) -> tuple[str, tuple[str, ...]]:
    """作業場所の設定でマージしたツリー（`merge-tree`）を、`git merge --no-commit --no-ff` と同じ形で作業場所へ展開する。

    worktree と index は衝突のマーカーを入れたツリーへ進め、衝突したファイルは index にステージ 1〜3 を置き、`MERGE_HEAD` を残す。展開は
    `git_index.hold_branch` で押さえて行い、無視対象のファイルを上書きするなら Git が断る。返す値は、`STARTED`（衝突なし）か
    `CONFLICTED` と、衝突したファイル（Git がファイルを示さない衝突では空）。展開できなければ `GitError`（作業場所は変わらない。戻せ
    なかったときだけ `git_index.Unrestored`）。
    """
    merged = git_merge.merge_to_expand(g, head_sha, base_sha)
    unmerged = tuple(dict.fromkeys(os.fsdecode(entry.partition(b"\t")[2]) for entry in merged.stages))
    message = f"Merge branch '{base}' into unit"
    made = git_index.commit_tree(g, merged.tree, head_sha, message=message)
    with git_index.hold_branch(g, branch, head_sha, None, _clean_as_checked, f"base-check: start merging {base}") as hold:
        if not hold.advance(made):
            raise git_index.Unmoved(_IN_THE_WAY)
        if merged.stages:
            hold.put_conflicts(merged.stages, len(head_sha))
        hold.put(MERGE_HEAD, f"{base_sha}\n")
        hold.put("MERGE_MODE", "no-ff")
        conflicts = "".join(f"#\t{p}\n" for p in unmerged)
        hold.put("MERGE_MSG", f"{message}\n" + (f"\n# Conflicts:\n{conflicts}" if conflicts else ""))
    return (CONFLICTED if merged.conflicted else STARTED), unmerged


# --- ユニットのプランの 1 回 ----------------------------------------------------------------------------------------


class _Run:
    """`run_check` の 1 回の状態。記録へ書くときの理由と警告を集める。"""

    def __init__(self, g: Git, args: Namespace, path: Path, remote: str) -> None:
        self.g, self.args, self.path, self.warnings = g, args, path, []
        self.branch, self.base, self.remote = args.branch, args.base, remote
        self.metrics: dict[str, Any] = {"merged": False, "result": None, "pair": None, "files": [], "record": str(path)}

    def failure(self, reason: str) -> None:
        """組を得る前の失敗を、失敗の欄へ書く（確かめの欄は書かない）。"""
        self.warnings.append(reason)
        try:
            record.put_failure(self.path, self.branch, FailField(time.time(), reason))
        except (Timeout, OSError) as exc:
            self.warnings.append(f"失敗の記録を書けない: {exc}")

    def ok(self, summary: str) -> dict[str, Any]:
        return result.result(TOOL, result.OK, summary, metrics=self.metrics, warnings=self.warnings)

    def stopped(self, kind: str, detail: str) -> dict[str, Any]:
        return result.stopped(TOOL, kind, detail, metrics=self.metrics, warnings=self.warnings)


def _record_path(g: Git, repo: str, branch: str) -> Path:
    """記録のパス。保存先のフォルダを用意できなければ（読み取り専用など）、フォルダを作らないパスを返し、書くときの失敗を警告にする。"""
    try:
        return record.writable_path(g.workdir(), repo, branch)
    except OSError:  # 記録を書けなくても確かめは続ける（書く側が OSError を警告にする）
        return record.base_record_path(g.workdir(), repo, branch)


class _OutFile:
    """`--out` の書き先。出力先と同じフォルダに、この呼び出しだけが使う一時ファイルを排他的に作り（`mkstemp`）、そこから置き換える。

    作業場所を書き換える前に作るので、書けない出力先は作業場所を変えずに `precondition` で止められる。
    """

    def __init__(self, path: Path) -> None:
        if path.is_dir():
            raise IsADirectoryError(f"{path} はフォルダ")
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        self.path = path
        self.tmp: Optional[Path] = Path(name)
        self.fd: Optional[int] = fd

    def put(self, value: dict[str, Any]) -> None:
        fd, tmp = self.fd, self.tmp
        assert fd is not None and tmp is not None
        self.fd = None
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(value, ensure_ascii=False))
        os.replace(tmp, self.path)
        self.tmp = None

    def discard(self) -> tuple[str, ...]:
        """置き換えなかった一時ファイルを消す（この呼び出しで作ったファイルだけ）。消せなければ例外にせず理由を返す。"""
        fd, tmp = self.fd, self.tmp
        self.fd = self.tmp = None
        try:
            if fd is not None:
                os.close(fd)
            if tmp is not None:
                tmp.unlink(missing_ok=True)
        except OSError as exc:
            return (f"一時ファイル {tmp} を消せなかった: {exc.strerror or exc}",)
        return ()


def run_check(args: Namespace) -> dict:
    """ユニットのプランの 1 回の確かめ。結果 JSON を返す（`--out` があれば同じものをファイルへ書く）。

    作業場所を書き換えた後に `--out` を書けなくても、一時ファイルを消せなくても、結果の原因と metrics は変えずに返し、理由を
    `warnings` に足す。
    """
    g = git_mod.Git()
    if not args.out:
        return _check(g, args)
    try:
        slot = _OutFile(Path(args.out))
    except OSError as exc:
        return result.stopped(TOOL, "precondition", f"結果を {args.out} に書けない: {exc.strerror or exc}")
    try:
        out = _check(g, args)
        try:
            slot.put(out)
        except OSError as exc:
            result.add_warnings(out, f"結果を {args.out} に書けなかった: {exc.strerror or exc}")
    finally:
        left = slot.discard()
    result.add_warnings(out, *left)
    return out


def _check(g: Git, args: Namespace) -> dict:
    here = g.head_name()
    if here != args.branch:
        return result.stopped(TOOL, "precondition", f"作業場所のブランチ {here} が --branch {args.branch} と違う")
    try:
        # 取得と記録の先のリポジトリを、同じリモートから決める
        remote = args.remote or g.remote()
        path = _record_path(g, args.repo or g.remote_repo(remote), args.branch)
    except (places.PlaceError, GitError) as exc:
        return result.stopped(TOOL, "precondition", f"確かめの記録の保存先を決められない: {exc}")
    run = _Run(g, args, path, remote)
    state = _worktree_state(g)
    if state == MERGING:
        reason = "作業場所に終わっていないマージがある。`git commit` で終えるか `git merge --abort` で取り消してから再開する"
        run.failure(reason)
        return run.stopped("precondition", reason)
    try:
        pair = Pair(git_remote.fetch_ref(g, run.remote, f"refs/heads/{run.base}"), g.rev_parse("HEAD"))
    except GitError as exc:
        run.failure(f"マージ先 {run.base} の取得に失敗した: {exc}")
        return _pushed(run, run.ok("マージ先を確かめられなかった"))
    run.metrics["pair"] = {"base": pair.base, "unit": pair.unit}
    try:
        out = _judge_pair(run, state, pair)
    except GitError as exc:
        run.failure(f"マージ先との衝突を確かめられなかった: {exc}")
        out = run.ok("マージ先を確かめられなかった")
    return _pushed(run, out)


def _judge_pair(run: _Run, state: str, pair: Pair) -> dict:
    """分岐の表（作業場所の状態・マージ先が入っているか・確かめの結果）から、することと結果を決める。"""
    g = run.g
    if g.is_ancestor(pair.base, pair.unit):
        _stamp(run, CheckField(time.time(), pair, UP_TO_DATE, (), ""))
        return _left_as_is(run, UP_TO_DATE, "マージ先はマージ済み")
    with contextlib.ExitStack() as stack:
        objects = places.common_dir(g.workdir()) / "objects"

        def scratch() -> git_merge.Scratch:
            return stack.enter_context(git_merge.scratch_repo(objects, len(pair.unit)))

        checked = _checked(g, scratch, Target(run.path, run.branch), pair, state == CLEAN_TREE)
    run.warnings.extend(checked.warnings)
    field = checked.field
    run.metrics["result"], run.metrics["files"] = field.result, list(field.files)
    if field.result == UNKNOWN:
        run.warnings.append(f"マージ先との衝突を確かめられなかった: {field.reason}")
    if state != CLEAN_TREE:
        return _left_as_is(run, field.result, "未コミットの変更があるので、作業場所を書き換えなかった")
    if field.result == CLEAN and checked.tree is not None:
        if _driver_involved(g, pair.base, pair.unit):
            return _worktree_merge(run, pair, field)
        return _clean_merge(run, pair, checked.tree)
    if field.result == CONFLICT or field.reason == OLD_GIT:
        return _worktree_merge(run, pair, field)
    return _left_as_is(run, field.result, "作業場所を書き換えなかった")


def _stamp(run: _Run, field: CheckField) -> None:
    run.metrics["result"] = field.result
    run.warnings.extend(_put_check(run.g, Target(run.path, run.branch), field))


def _left_as_is(run: _Run, kind: str, summary: str) -> dict:
    """作業場所を書き換えずに返す（`ok`）。"""
    return run.ok(f"{summary}（結果: {kind}）")


def _leave_unknown(run: _Run, pair: Pair, reason: str) -> dict:
    """確かめた後にマージできなかったとき、記録の結果を `UNKNOWN` に直して `ok` で進む。"""
    _stamp(run, CheckField(time.time(), pair, UNKNOWN, (), reason))
    run.warnings.append(reason)
    return _left_as_is(run, UNKNOWN, "作業場所を書き換えずに進む")


def _not_merged(run: _Run, pair: Pair, what: str, exc: Exception) -> dict:
    """マージを作業場所へ反映できなかったときの結果。作業場所が元のままなら `ok` で進み、戻しきれなければ `precondition` で止める。

    git の標準エラーにはマージドライバやフックが出した任意の文字列（トークンなど）が入るので、NDF が書いた理由（`Unmoved`・`Unrestored`）と
    OS の理由だけを載せる。"""
    if isinstance(exc, git_index.Unrestored):
        reason = f"{what}うえ、作業場所を元へ戻しきれなかった: {exc}。`git status` で残った変更を確かめ、取り除いてから再開する"
        _stamp(run, CheckField(time.time(), pair, UNKNOWN, (), reason))
        return run.stopped("precondition", reason)
    known = exc.strerror if isinstance(exc, OSError) else str(exc) if isinstance(exc, git_index.Unmoved) else None
    return _leave_unknown(run, pair, f"{what}: {known or 'Git が失敗した。作業場所で `git merge` を打つと理由を読める'}")


def _run_after(run: _Run, what: str, *args: str) -> None:
    """`git merge` が反映の後に行う処理を打つ。`git merge` と同じく、失敗してもマージの結果は変えない（警告にする。出力は載せない）。"""
    try:
        run.g.run_bytes(*args)
    except GitError:
        run.warnings.append(f"{what}が失敗した。マージの結果は変えていない")


def _clean_merge(run: _Run, pair: Pair, tree: str) -> dict:
    try:
        _merge_clean(run.g, tree, pair.unit, pair.base, run.base, run.branch)
    except (GitError, OSError) as exc:
        return _not_merged(run, pair, "確かめたツリーのマージのコミットで作業場所を進められなかった", exc)
    _run_after(run, "`post-merge` フック", "hook", "run", "--ignore-missing", "post-merge", "--", "0")
    run.metrics["merged"] = True
    return run.stopped("base_merged", f"{run.base} をマージのコミットでマージした。push の経路へ戻る")


def _worktree_merge(run: _Run, pair: Pair, field: CheckField) -> dict:
    """作業場所の設定でマージを始める行（確かめの結果が衝突・ドライバが関わる・Git が古い）。"""
    try:
        state, found = _merge_in_worktree(run.g, pair.base, pair.unit, run.base, run.branch)
    except (GitError, OSError) as exc:
        return _not_merged(run, pair, "マージを始められなかった", exc)
    if found:
        _run_after(run, "記録した解決の再利用（`git rerere`）", "rerere")
    run.metrics["files"] = list(dict.fromkeys((*field.files, *found)))
    if state == CONFLICTED or field.result == CONFLICT:
        names = ", ".join(run.metrics["files"]) or "Git がファイルを示さない衝突（フォルダの改名など）"
        return run.stopped("base_conflict", f"{run.base} との衝突を作業場所へ展開した: {names}")
    done = run.g.attempt("commit", "-m", f"Merge branch '{run.base}' into unit")
    if done.returncode != 0:
        # 標準エラーにはフックが出した任意の文字列（トークンなど）が入るので、結果に載せない
        return run.stopped("base_conflict", "マージのコミットを作れなかった。作業場所で `git commit` を打つと、フックなどの理由を読める")
    run.metrics["merged"] = True
    return run.stopped("base_merged", f"{run.base} を作業場所のマージでマージした。push の経路へ戻る")


# --- push 済みの確かめ ----------------------------------------------------------------------------------------------


def _pushed(run: _Run, out: dict) -> dict:
    """`--require-pushed` のとき、結果が `ok` なら、手元の HEAD が push 済みかを確かめる。ほかの結果はそのまま返す。"""
    if not run.args.require_pushed or out["status"] != result.OK:
        return out
    try:
        pushed = _is_pushed(run.g, run.remote, run.branch)
    except GitError as exc:
        return run.stopped("precondition", f"{run.remote} の {run.branch} が push 済みかを確かめられない: {exc}")
    if pushed:
        return out
    return run.stopped("base_merged", f"手元の HEAD が {run.remote} の {run.branch} へ push されていない。push の経路へ戻る")


def _is_pushed(g: Git, remote: str, branch: str) -> bool:
    """手元の HEAD が push 済みか。追跡参照→リモートの HEAD→取得し直した HEAD の順に確かめ、決められなければ `GitError`。

    追跡参照は、push のステップが `ls-remote` で済んだと判定したときには進まず、作られもしない。追跡参照が無いか、HEAD を
    含まないときは、リモートの HEAD で決める。
    """
    if _head_in(g, f"refs/remotes/{remote}/{branch}"):
        return True
    tip = g.remote_head(remote, branch)
    if tip is None:
        return False
    if tip == g.rev_parse("HEAD"):
        return True
    known = _head_in(g, tip)
    if known is not None:
        return known
    # リモートの HEAD の SHA が手元に無い。取得し直した SHA で祖先判定をやり直す（偽と読まない）
    return g.is_ancestor("HEAD", git_remote.fetch_ref(g, remote, f"refs/heads/{branch}"))


def _head_in(g: Git, ref: str) -> Optional[bool]:
    """`ref` が手元の HEAD を含むか。読めなければ None（追跡参照が無い・SHA が手元に無い。偽とは読まない）。"""
    try:
        return g.is_ancestor("HEAD", ref)
    except GitError:  # noqa: NDF401 外部コマンド: 読めないことは None で呼び手へ返し、呼び手が別の確かめへ進む
        return None
