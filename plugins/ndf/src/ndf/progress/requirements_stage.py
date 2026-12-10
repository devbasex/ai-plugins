"""文脈の `run` と、要求と受け入れ条件の工程の出力の記録（#4735 の決定 2・3・4）。

`run` は 1 回の作業（ステートマシン）を指す 12 桁の値で、受け入れ条件の確認の表を実行ごとに分けるのに使う。
新しいステートマシンは ID の SHA-256 の先頭 12 桁を文脈に持ち、`--carry` は引き継ぎ元の値をコピーする。
値を持たない旧いステートマシンは、読むときに ID から同じ式で導く。

要求の工程の作業（worker）は要求仕様書のパスの一覧を返す。工程の出力を照らすところ（工程を流すプラン・
`ndf progress new --requirements`・`finish`・`check`）は、規約で照らす前に `checked_output` を通す。対象の Issue ごとにパスがあることを
確かめ、メインディレクトリ（設計の決定 3 の書き先）のファイルを読み、パスと内容の SHA-256 の組にする。担当はハッシュを書かない。
ファイルを読む前に出力の全体を変換の前の規約（`workflow/stage-io.schema.json` の `requirements-given`。共通の項目の `steps`・`summary` と、
要求仕様書のパスの文字列の並び）で照らし、合わなければ読まない。変換した後は `outputs` だけを `stage-outputs`（パスと SHA-256 の組）で照らす。
共通の項目は変換の前の 1 回だけ照らす。

要求仕様書の移送（`ndf progress move-requirements`。設計の「要求仕様書の移送」）は、記録したパスごとにメインディレクトリの要求仕様書を
worktree へ移す。記録と照らすことと書き込みと片付けを 1 つのコマンドで行うのは、その間に同じ Issue の別の試行が同じパスを書き直し、
別の内容を移すか失うためである。順は設計の表のとおりで、1 退避先（`issues/` の中の所有者だけのディレクトリ）へ名前ごと移す、
2 退避したファイルを検査を通して読み SHA-256 を記録と照らす、3 違えば元の名前へ上書きせずに戻して止まる、4 一致すれば読んだ
バイト列を worktree へ書く（未コミットの別の内容があれば戻して止まる）、5 退避したファイルを読み直して消す、6 元が追跡ファイルなら
メインディレクトリのそのパスをコミット済みの内容へ戻す（既存のファイルは上書きしない）。進捗はパスと SHA-256 の組ごとに事象
`requirements_move` として追記し、打ち直しは `resume_step` の表で再開する。同じ移送の二重の起動は、実行とパスの組ごとのファイルロック
（Git の共通ディレクトリの直下）で 1 つに限る。`command` がこのモジュールを読み込むので、ステートマシンは `store` で直に読み書きし、
サブコマンドは `ndf.progress.gate.entry.progress_main` が振り分ける（`reread` と同じ）。
"""

from __future__ import annotations

import argparse
import contextlib
import enum
import fcntl
import functools
import hashlib
import os
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, NoReturn, Optional

from filelock import FileLock, Timeout

from ndf.adapters.git import Git, GitError
from ndf.contracts import internal, result, worker_paths
from ndf.adapters import git_layout
from ndf.core import durable, issue_docs, places, requirements_docs
from ndf.core.requirements_decide import DIGEST_CHARS, RequirementsError
from ndf.progress import definition, model, requirements_stage_legacy, stages, store
from ndf.progress import requirements_stash as stashing
from ndf.progress.requirements_stash import NO_RENAME, UNLINKING, MoveStopped
from ndf.progress.settings_roots import settings_root

STAGE = "要求と受け入れ条件"  # 出力に要求仕様書のパスを持つ工程（工程表の行名）
DOCS = internal.REQUIREMENTS_DOCS  # 要求仕様書のパスと SHA-256 の組を持つ文脈のキー
RUN = "run"  # 1 回の作業を指す 12 桁の値を持つ文脈のキー
TOOL = __package__.rpartition(".")[2]  # 結果 JSON の tool の名前（サブコマンド ndf progress）
# 変換の前の出力の全体の規約（steps・summary と、要求仕様書のパスの文字列の並び。SHA-256 は持たない）。ファイルを読む前に照らす
GIVEN = definition.URI_ROOT + "workflow/stage-io.schema.json#/$defs/requirements-given"
# 変換した後に outputs だけを照らす規約（共通の項目は GIVEN で照らし済み）
OUTPUTS = definition.URI_ROOT + "workflow/stage-io.schema.json#/$defs/stage-outputs"


def run_mark(machine_id: str) -> str:
    """ステートマシンの ID から導く文脈の `run`（SHA-256 の先頭 12 桁）。"""
    return hashlib.sha256(machine_id.encode()).hexdigest()[:DIGEST_CHARS]


def context_run(context: Mapping[str, Any], machine_id: str) -> str:
    """文脈の `run`。値を持たない旧いステートマシンは ID から導く。"""
    found = context.get(RUN)
    return found if isinstance(found, str) else run_mark(machine_id)


@functools.cache
def requirements_root(cwd: Path) -> Path:
    """`cwd` のリポジトリのメインディレクトリ。求められなければ `GitError`。

    `--show-toplevel` の位置（`settings_root`。`roots_once` の中なら設定を読む経路と 1 回の起動を共有する）から、メインディレクトリの
    判定と候補の選び方を `ndf.adapters.git_layout.main_of` に任せる。共通管理ディレクトリの親が同じ Git 管理領域に属さない linked worktree
    （サブモジュールや、管理領域を別の場所に置いたリポジトリ）だけ、`configured_main` で `core.worktree` を読む（起動 1 回）。
    `git worktree list` の先頭は共通管理ディレクトリから `/.git` を除いた値なので、`--separate-git-dir` やサブモジュールでは
    メインディレクトリを指さない（一覧は取らない）。同じ `cwd` には 1 プロセスで 1 回だけ求める。
    """
    top = settings_root(cwd)
    found = git_layout.main_of(top, git_layout.configured_main)
    if found is None:
        raise GitError(f"{cwd} のメインディレクトリを、同じ Git 管理領域に属すると確かめられない")
    return found


def recorded_docs(root: Path, issues: Sequence[int], paths: Sequence[str]) -> list[dict[str, str]]:
    """要求の工程の出力のパスを読み、Issue の順のパスと SHA-256 の組にする。

    対象の Issue の要求仕様書でないパス・対象の Issue のうちパスが無いもの・読めないファイルがあれば
    `WorkflowDefError`（`invalid`。工程の出力の規約の誤りと同じ扱い）で止める。"""
    wanted = list(dict.fromkeys(issue_docs.requirements_path(n) for n in issues))
    errs = [f"{DOCS}: 対象の Issue の要求仕様書でないパス {p}" for p in paths if p not in wanted]
    errs += [f"{DOCS}: 要求仕様書のパスが無い: {p}" for p in wanted if p not in paths]
    if errs:
        raise definition.WorkflowDefError(errs)
    try:
        found = requirements_docs.worktree_candidates(root, frozenset(issues))
    except RequirementsError as exc:
        raise definition.WorkflowDefError([f"{DOCS}: 要求仕様書を読めない: {exc}"]) from None
    unread = [p for p in wanted if p not in found]
    if unread:
        raise definition.WorkflowDefError([f"{DOCS}: 要求仕様書を読めない: {p}" for p in unread])
    return [{"path": p, "sha256": hashlib.sha256(found[p]).hexdigest()} for p in wanted]


def carries_docs(stage: stages.StageDef, output: Any) -> bool:
    """`output` が要求の工程の出力で、`outputs` に `requirements_docs` を持つか（変換するのはこのときだけ）。"""
    return stage.name == STAGE and isinstance(output, Mapping) and isinstance(output.get("outputs"), Mapping) and DOCS in output["outputs"]


def converted(output: Mapping[str, Any], cwd: Path, issues: Sequence[int]) -> tuple[dict[str, Any], list[str]]:
    """要求の工程の出力（`carries_docs` が真のもの）の `outputs` のうち、`requirements_docs` をパスと SHA-256 の組にしたものと、誤りの一覧。

    ファイルを読む前に出力の全体を変換の前の規約（`GIVEN`。共通の項目の `steps`・`summary` を含む）で照らし、合わなければ
    メインディレクトリを求めず、ファイルも読まない。形の誤り・パスの欠け・読めないファイルは誤りを返し、値を空の並びにする
    （変換した後に `outputs` を照らすところが、同じ誤りを形の違いとして重ねないため）。
    要求仕様書は `cwd` のメインディレクトリ（`requirements_root`）から読み、この工程の出力のときだけ git を打つ。"""
    outputs = output["outputs"]
    given = definition.validate_io(GIVEN, output)
    if given:
        return {**outputs, DOCS: []}, [f"変換の前の出力（requirements-given）: {e}" for e in given]
    try:
        root = requirements_root(cwd)
    except (GitError, OSError) as exc:
        return {**outputs, DOCS: []}, [f"{DOCS}: メインディレクトリを求められない: {exc}"]
    try:
        return {**outputs, DOCS: recorded_docs(root, issues, outputs[DOCS])}, []
    except definition.WorkflowDefError as exc:
        return {**outputs, DOCS: []}, exc.errors


def checked_output(
    stage: stages.StageDef, output: Any, cwd: Path, issues: Sequence[int], *, handwritten: bool = False, no_release: bool = False
) -> tuple[Any, list[str], list[tuple[str, Optional[str]]]]:
    """工程の出力を照らし、（照らした出力, 誤り, 欠けたキーと取り場所の組）を返す。

    要求の工程の `requirements_docs` を持つ出力は `converted` に通し（共通の項目はそこで 1 回照らす）、変換した後は
    `outputs` だけを `OUTPUTS` で照らす。ほかの出力は工程の出力の規約で照らす。`cwd` はメインディレクトリを求める位置
    （リポジトリの中）、`issues` は対象の Issue（どちらも要求の工程のときだけ使う）。`handwritten` と `no_release` は
    `definition.check_stage_output` へそのまま渡す。"""
    if not carries_docs(stage, output):
        found, missing = definition.check_stage_output(stage, output, handwritten=handwritten, no_release=no_release)
        return output, found, missing
    outputs, errs = converted(output, cwd, issues)
    output = {**output, "outputs": outputs}
    found, missing = definition.check_stage_output(stage, output, OUTPUTS, handwritten=handwritten, no_release=no_release)
    return output, errs + found, missing


def creation_finish(
    snap: stages.Snapshot, path: str, output: Any, cwd: Path, issues: Sequence[int]
) -> tuple[list[tuple[str, str]], dict[str, Any]]:
    """`--requirements` の出力（`path` から読んだ `output`）を `checked_output` で確かめ、終了のマーカーを付ける工程の一覧と
    文脈へ足す `requirements_docs` を返す。

    その工程を持たないモードでは別の工程へマーカーを付けず、引数の誤りとして断る。"""
    found = [s for s in snap.stages if s.name == STAGE]
    if not found:
        raise definition.WorkflowDefError([f"--requirements: モード {snap.mode} に要求と受け入れ条件の工程が無い"])
    stage = found[0]
    checked, errs, _ = checked_output(stage, output, cwd, issues)
    if errs:
        raise definition.WorkflowDefError([f"{stage.name} の出力が規約に合わない: {e}" for e in errs])
    return [(stage.name, path)], {DOCS: checked["outputs"][DOCS]}


def finish_requirements(
    rev: int, events: list[model.Event], done: model.EventDraft, draft: Optional[model.EventDraft], created: Mapping[str, Any]
) -> list[model.EventDraft]:
    """要求の工程への `finish` が書く事象。未完了なら終了のマーカー（`done`）と出力の記録（`draft`）を書く。

    完了済みなら出力の記録だけを書き、文脈（作成の時点の値 `created` に記録を重ねたもの）が既に同じ値なら何も書かない
    （同じ `finish` の打ち直しで記録を増やさない）。"""
    row = model.fold(events, rev).get(STAGE)
    outputs = [draft] if draft is not None else []
    if row is None or row.state != model.rules()[("sprint", done.kind)].state:
        return [done, *outputs]
    context = stages.compose_context(created, stages.recorded_outputs(events, rev))
    if draft is not None and draft.payload is not None and all(context.get(k) == v for k, v in draft.payload["outputs"].items()):
        return []
    return outputs


# --- 要求仕様書の移送（`ndf progress move-requirements`） ------------------------------------------------

ACTION = "move-requirements"
MOVE_EVENT = "requirements_move"  # 移送の進捗の事象（contracts/workflow/progress.json）
STASH_PREFIX = ".ndf-move-"  # 退避先のディレクトリの名前の頭（後ろにステートマシンの ID の SHA-256 の先頭 12 桁とファイル名）
# 移送先の既存のファイルを置き換える間だけ退ける名前の頭（後ろに呼び出しごとの乱数とファイル名。`_replace_checked`）
REPLACED_PREFIX = ".ndf-replaced-"
# linked worktree の管理領域に置く、登録ごとの識別子のファイル。`git worktree remove`・`prune` が管理領域ごと消すので、
# 同じパスに作り直した worktree は別の値を持つ（パスや inode は作り直しの後も同じ値になりうる）
REGISTRATION = "ndf-registration"
# 移送の途中の失敗のうち、書く前なら退避ファイルを元の名前へ戻し、書いた後なら残した場所を知らせて止まるもの。
# 進捗の追記の失敗（DB の競合・接続できない・番号のぶつかりの再試行の使い切り）も含む
_FAILURES = (worker_paths.EntryError, OSError, UnicodeDecodeError, GitError, model.Refused, durable.StoreStopped, store.Conflict)


class MoveStep(enum.Enum):
    """移送の進捗（事象 `requirements_move` の `step`）。"""

    STASHED = "stashed"
    WRITTEN = "written"
    DONE = "done"


class _Halt(Exception):
    """書いた後（順 5・6）に、記録と照らして止まるときの停止理由。`_run_from` が本文の場所を照らして `MoveStopped` にする。"""


class MoveInvalid(Exception):
    """`--to` が移送先に使えない（`invalid`）。ファイルを何も変える前に上げる。"""


@dataclass(frozen=True)
class MoveTarget:
    """1 回の `move-requirements` の移送先とメインディレクトリ。

    `worktree_id` は移送先の識別子（パスと、管理領域に置いた登録ごとの値 `REGISTRATION`）で、進捗に記録し、再開と完了の判定を
    移送した worktree に結び付ける（同じパスに作り直した worktree を、移送を終えた場所と取り違えない）。git はここでは、メインディレクトリの
    コミット済みの内容をまとめて読む `cat-file` を 1 回と、移送先に記録と違う同名のファイルがあるときの `cat-file --filters` を、
    そのパスを置き換える直前に 1 回ずつ打つ（`checked_out`）。
    """

    main_dir: Path
    common: Path  # Git の共通ディレクトリ（ロックの保存先）
    worktree: Path
    worktree_id: str
    paths: tuple[str, ...]

    @functools.cached_property
    def committed(self) -> dict[str, Optional[bytes]]:
        """メインディレクトリの HEAD の各パスの blob（コミットが無いか追跡していなければ None）。"""
        return dict(zip(self.paths, Git(self.main_dir).blobs(*(f"HEAD:{p}" for p in self.paths))))

    def checked_out(self, path: str) -> Optional[bytes]:
        """移送先の HEAD の `path` をチェックアウトしたときのバイト列（`Git.checkout_bytes`）。HEAD に無ければ None。

        既存のファイルをこのバイト列と比べ、同じときだけ置き換える。`git status` は `assume-unchanged` などの追跡のフラグが付いた
        ファイルの編集を表示しないので使わない。バイト列はコミットから作り直せるので、置き換えても本文は失われない（PR 5371 の r13-2）。
        改行の変換を当てるので、変えていない旧版は同じと見る。結果を持ち越さない。前のパスを移す間に利用者が後のパスへ保存した
        編集を、古い結果で「変更なし」と見ないため（PR 5371 の r12-1）。"""
        return Git(self.worktree).checkout_bytes(f"HEAD:{path}")


def move_target(main_dir: Path, to: Path, paths: Sequence[str]) -> MoveTarget:
    """`--to` を、メインディレクトリと同じ Git 管理領域に登録した linked worktree の根と確かめて移送先にする。違えば `MoveInvalid`。

    `.git` の中のファイルだけを読む（git を起動しない）。`--to` の `.git` が指す管理領域の共通管理ディレクトリがメインディレクトリと
    同じで、その管理領域の `gitdir` が `--to` の `.git` を指し返すことを見る（登録していないディレクトリ・別のリポジトリ・
    worktree の中のサブディレクトリを断る）。識別子は `_registration_id` が管理領域から読む（無ければ作る）。"""
    worktree = to.resolve()
    if worktree == main_dir:
        raise MoveInvalid(f"--to がメインディレクトリ {main_dir} を指す")
    main, found = git_layout.layout_of(main_dir), git_layout.layout_of(worktree)
    if main is None:
        raise GitError(f"{main_dir} の Git 管理領域を読めない")
    if found is None or found.gitdir == found.common or found.common != main.common or not _links_back(found.gitdir, worktree):
        raise MoveInvalid(f"--to {worktree} は、{main_dir} と同じ Git 管理領域に登録した worktree の根でない")
    return MoveTarget(main_dir, main.common, worktree, f"{worktree}#{_registration_id(found.gitdir)}", tuple(paths))


def _links_back(gitdir: Path, worktree: Path) -> bool:
    """linked worktree の管理領域 `gitdir` の `gitdir` ファイルが `worktree` の `.git` を指すか（その worktree を登録しているか）。

    相対の値（`worktree.useRelativePaths`）は、Git と同じく管理領域を起点に解く。`gitdir` ファイルが無ければ登録していない（偽）。
    ほかの読み取りの失敗（権限など）は登録を確かめられないので、`OSError`・`UnicodeDecodeError` のまま上げる（`precondition`）。"""
    try:
        recorded = (gitdir / "gitdir").read_text(encoding="utf-8").strip()
    except FileNotFoundError:  # noqa: NDF401 ファイル: 管理領域に gitdir が無ければ、その worktree は登録していない
        return False
    return Path(os.path.realpath(gitdir / recorded)) == Path(os.path.realpath(worktree / ".git"))


def _registration_id(gitdir: Path) -> str:
    """linked worktree の管理領域 `gitdir` に置いた、登録ごとの識別子。無ければ乱数で作る。

    別の名前に書き終えてから `os.link`（既にあれば失敗する）で置くので、同時に作っても中身の無いファイルを読まず、先に置いた値を使う。
    下書きは作った時点から、失敗しても消すものとして扱う（書き込みの途中で失敗しても、次の回は別の名前を作るので残すと回収されない）。"""
    marker = gitdir / REGISTRATION
    if not marker.exists():
        mark = uuid.uuid4().hex
        draft = gitdir / f"{REGISTRATION}.{mark}"
        try:
            draft.write_text(mark, encoding="utf-8")
            with contextlib.suppress(FileExistsError):  # noqa: NDF402 ファイル: 先に置いた値を下で読む
                os.link(draft, marker)
        finally:
            with contextlib.suppress(FileNotFoundError):  # noqa: NDF402 ファイル: 作る前に失敗していれば消すものが無い
                draft.unlink()
    found = marker.read_text(encoding="utf-8").strip()
    if not found:
        raise GitError(f"{marker} に worktree の登録の識別子が無い")
    return found


@dataclass(frozen=True)
class _Place:
    """1 つのパスの移送で使う場所。`main` はメインディレクトリの親、`stash` は退避先の開いたディレクトリ。"""

    st: store.Store
    machine_id: str
    path: str
    sha256: str
    target: MoveTarget
    main: worker_paths.WorkDir
    stash: worker_paths.WorkDir

    @property
    def where(self) -> str:
        """ファイルのある場所（メインディレクトリと移送先の相対パス）。記録のパス（`path`）を新しい形へ対応付けたもの。"""
        return issue_docs.current_path(self.path)

    @property
    def name(self) -> str:
        return PurePosixPath(self.where).name


def resume_step(last: Optional[MoveStep], stashed: bool) -> int:
    """最後の進捗と退避ファイルの有無から再開する順（0 は何もしない）。元の名前が退避ファイルと同じ inode を指さないときに呼ぶ。"""
    if last is MoveStep.DONE:
        return 0
    if last is MoveStep.WRITTEN:
        return 5 if stashed else 6
    return 2 if stashed else 1


def lock_path(main_dir: Path, machine_id: str, path: str) -> Path:
    """実行とパスの組ごとのロックのファイル（保存先の表の行 `ndf-locks`。`.git` の下には置かない）。

    保存先を求められない・用意できなければ `places.PlaceError`。"""
    mark = hashlib.sha256(f"{machine_id}\0{path}".encode()).hexdigest()[:16]
    return places.prepare_locks(main_dir) / f"move-{mark}.lock"


@contextlib.contextmanager
def _worktree_dir(worktree: Path, path: str, *, create: bool) -> Iterator[Optional[worker_paths.WorkDir]]:
    """移送先の根を開き、`path` の親の各要素をその記述子からリンクをたどらずに開く（`create` なら無ければ作る）。

    要素がリンクなら `EntryUnsafe`（worktree の外へ書かない）。`create` が偽で要素が無ければ None。"""
    with contextlib.ExitStack() as stack:
        wd: Optional[worker_paths.WorkDir] = stack.enter_context(worker_paths.open_workdir(worktree))
        for part in PurePosixPath(path).parent.parts:
            assert wd is not None
            if not create and stashing.inode_of(wd, part) is None:
                wd = None
                break
            wd = stack.enter_context(worker_paths.open_subdir(wd, part, create=create))
        yield wd


def _last_step(st: store.Store, machine_id: str, path: str, sha256: str) -> tuple[Optional[MoveStep], Optional[str]]:
    """パスと SHA-256 の組の最後の進捗と、その進捗を書いたときの移送先の識別子。

    記録のパスは旧い形のまま残るので、記録のパスと問い合わせのパスをどちらも `current_path` で新しい形へ対応付けて照らす
    （要求の工程の後に `migrate` で移しても、移送済みの記録を見つけられる。#5300 の決定 3）。
    """
    with store.transaction(st) as conn:
        events = store.read_events(conn, machine_id)
    asked = (issue_docs.current_path(path), sha256)
    found = [
        e.draft.payload
        for e in events
        if e.draft.kind == MOVE_EVENT
        and e.draft.payload
        and (issue_docs.current_path(e.draft.payload["path"]), e.draft.payload["sha256"]) == asked
    ]
    return (MoveStep(found[-1]["step"]), found[-1].get("worktree")) if found else (None, None)


def _record_move(place: _Place, step: MoveStep) -> None:
    """進捗をステートマシンの事象（ステートマシン全体の事象）として、移送先の識別子と一緒に追記する。"""

    def write(conn: Any) -> list[int]:
        rev, _ = store.read_definition(conn, place.machine_id)
        events = store.read_events(conn, place.machine_id)
        payload = {"path": place.path, "sha256": place.sha256, "step": step.value, "worktree": place.target.worktree_id}
        draft = model.EventDraft(MOVE_EVENT, store.ACTOR, payload=payload, rev=rev)
        return store.append_events(conn, place.machine_id, [draft], events[-1].seq if events else 0)

    store.retrying_transaction(place.st, write)


def _stash_original(place: _Place) -> None:
    """順 1: 元のファイルを、記録のときと同じ検査（`trusted`）に通してから、退避先へ 1 回の名前の変更で移す（既に退避ファイルが
    あれば `FileExistsError`）。

    元の名前と退避ファイルを同じファイルが指す状態を作らない。読んだ後に元の名前が別のファイルへ替わっていれば、移したのはその
    ファイルであり、順 2 で SHA-256 が記録と合わずに元の名前へ戻す（PR 5371 の r9-5）。"""
    if worker_paths.read_bytes(place.main, place.name, trusted=True) is None:
        raise MoveStopped(place.path, "メインディレクトリに元のファイルが無い")
    try:
        stashing.rename_without_overwrite(place.main, place.name, place.stash, place.name)
    except FileNotFoundError:
        raise MoveStopped(place.path, "メインディレクトリに元のファイルが無い") from None
    except stashing.NoAtomicRename:
        raise MoveStopped(place.path, NO_RENAME) from None
    _record_move(place, MoveStep.STASHED)


def _read_checked(wd: worker_paths.WorkDir, name: str) -> Optional[bytes]:
    """`wd` の `name` を、記録のときと同じ検査で読む。無ければ None。

    `wd` から根までをほかの利用者が差し替えられないことを確かめ（`check_unshared`）、`read_held` で読む。祖先をたどり直すのは、
    まだ確かめていない記述子（新しく開いた移送先）を読むときと、復旧の案内にパスを返す場所を照らすとき（`_holds_record`）だけである。
    案内したパスは利用者が開き直すので、案内する時点の連鎖を確かめ直す。"""
    worker_paths.check_unshared(wd)
    return stashing.read_held(wd, name)


def _holds_record(wd: worker_paths.WorkDir, name: str, sha256: str) -> bool:
    """`wd` の `name` に記録した内容（SHA-256 が同じバイト列）があるか。読めなければ偽。"""
    try:
        return stashing.sha256_matches(_read_checked(wd, name), sha256)
    except _FAILURES:  # noqa: NDF401 ファイル: 読めない場所は本文を保持していると確かめられないので候補から外す
        return False


def _held_at(place: _Place) -> Optional[Path]:
    """本文が残っている場所。退避ファイル、元の名前を外す途中の名前、元の名前の順に、記録した内容があるかを照らして探す。

    名前があるだけでは選ばない（順 6 で元の名前へ戻したコミット済みの旧版を、本文の場所と取り違えない）。どれにも無ければ None。"""
    for wd, name in ((place.stash, place.name), (place.stash, place.name + UNLINKING), (place.main, place.name)):
        if _holds_record(wd, name, place.sha256):
            return wd.path / name
    return None


def _written_at(place: _Place) -> Optional[Path]:
    """移送先の同じパスに記録した内容があると確かめられれば、そのパス。無いか読めなければ None。"""
    try:
        return place.target.worktree / place.where if _written_here(place) else None
    except _FAILURES:  # noqa: NDF401 ファイル: 読めない場所は本文を保持していると確かめられないので案内しない
        return None


def _return_stash(place: _Place, why: str) -> NoReturn:
    """`unstash` で元の名前へ戻して止まる。戻す途中で失敗すれば、本文が残っている場所を `kept` に書いて止まる。"""
    try:
        stashing.unstash(place, why)
    except _FAILURES as exc:
        kept = _held_at(place) or place.stash.path / place.name
        raise MoveStopped(place.path, f"{why}。元の名前へ戻せない: {exc}", kept) from exc


def _stash_verified(place: _Place) -> Optional[bytes]:
    """退避ファイルを記録のときと同じ検査（`trusted`）を通して読み、記録の SHA-256 と同じならそのバイト列。違えば None。"""
    data = stashing.read_held(place.stash, place.name)
    return data if stashing.sha256_matches(data, place.sha256) else None


def _written_here(place: _Place) -> bool:
    """移送先の同じパスに、記録した内容があるか。親は `_worktree_dir` で開き、`_read_checked` で読む（復旧先の探索でも同じ）。"""
    with _worktree_dir(place.target.worktree, place.where, create=False) as wd:
        return wd is not None and stashing.sha256_matches(_read_checked(wd, place.name), place.sha256)


def _write_worktree(place: _Place, data: bytes) -> Optional[Path]:
    """順 4: 記録と照らしたバイト列を worktree へ書く。未コミットの別の内容があれば書かずに戻して止まる。

    親は worktree の根の記述子からリンクをたどらずに開く。開いたら、既存のファイルを読む前に 1 回、親から根までをほかの利用者が
    差し替えられないことを確かめ（`check_unshared`。外れれば書かずに戻して止まる）、書き込みにも同じ記述子を使う。
    既存のファイルは種類とオーナーを開く前に確かめる。
    新しい本文は所有者だけが読める権限で書き、置き換える旧ファイルのアクセス権を引き継がない（移送元より読める人を広げない）。

    同じパスが空いていれば排他的に作る（確かめた後に利用者が作ったファイルを上書きしない）。既存のファイルは `_replace_checked` で、
    検査したファイルを退けてから置き換える（PR 5371 の r12-1）。退けたファイルを残したときは、その場所を返す（r13-1）。"""
    kept = None
    with _worktree_dir(place.target.worktree, place.where, create=True) as wd:
        assert wd is not None
        worker_paths.check_unshared(wd)
        current = stashing.read_held(wd, place.name)
        if current is None:
            if not worker_paths.create_file(wd, place.name, data, owner_only=True):
                _return_stash(place, f"作業場所 {place.target.worktree} の同じパスに、書く間に別のファイルができた")
        elif current != data:
            kept = _replace_checked(place, wd, current, data)
    _record_move(place, MoveStep.WRITTEN)
    return kept


def _replace_checked(place: _Place, wd: worker_paths.WorkDir, current: bytes, data: bytes) -> Optional[Path]:
    """移送先の既存のファイル（読んだ内容 `current`）を、コミットから作り直せると確かめたファイルに限って `data` へ置き換える。

    置き換える直前に、`current` が移送先の HEAD をチェックアウトしたバイト列と同じことを確かめる（`MoveTarget.checked_out`）。
    次に、既存のファイルを同じディレクトリの退避用の名前へ上書きしない名前の変更で退け、退けたファイルが確かめた `current` と
    同じことを確かめてから、空いた名前へ新しい本文を排他的に作る。確かめた後に利用者が保存していれば、退けたファイルを元の名前へ
    戻して止まり、元の名前も埋まっていれば退けた場所を知らせる。置く前に名前が埋まったときは、退けたファイルを残して
    その場所を知らせて止まる（PR 5371 の r14-2）。
    新しい本文を置いた後は `_drop_set_aside` で片付け、残したときはその場所を返す（PR 5371 の r13-1）。"""
    worktree = place.target.worktree
    if place.target.checked_out(place.where) != current:
        _return_stash(
            place, f"作業場所 {worktree} の同じパスに、コミット済みの内容と違うファイル（未コミットの変更か追跡していないファイル）がある"
        )
    aside = f"{REPLACED_PREFIX}{uuid.uuid4().hex}-{place.name}"
    try:
        stashing.rename_without_overwrite(wd, place.name, wd, aside)
    except FileNotFoundError:
        _return_stash(place, f"作業場所 {worktree} の同じパスのファイルが、確かめる間に消えた")
    except stashing.NoAtomicRename:
        _return_stash(place, f"作業場所 {worktree} では上書きしない名前の変更を使えないので、既存のファイルを置き換えない")
    try:
        same = stashing.read_held(wd, aside) == current
    except _FAILURES:  # 退けたファイルを確かめられなければ、書き換えられたときと同じく元の名前へ戻す
        same = False
    if not same:
        why = f"作業場所 {worktree} の同じパスのファイルが確かめる間に書き換えられた"
        try:
            stashing.rename_without_overwrite(wd, aside, wd, place.name)
        except FileExistsError:
            _return_stash(place, f"{why}。書き換えたファイルを {wd.path / aside} に残した")
        _return_stash(place, why)
    try:
        created = worker_paths.create_file(wd, place.name, data, owner_only=True)
    except BaseException:
        # 作れなければ、退けたファイルを空いた元の名前へ上書きせずに戻してから上げ直す（移送先のファイルを退けた名前のまま残さない）
        with contextlib.suppress(OSError, stashing.NoAtomicRename):  # noqa: NDF402 ファイル: 元の名前が埋まっていれば退けたファイルを残し、元の失敗を上げる
            stashing.rename_without_overwrite(wd, aside, wd, place.name)
        raise
    if not created:
        # 退けたファイルには、開いていたエディタが保存した編集が入っているかもしれないので消さずに残す（PR 5371 の r14-2）
        _return_stash(
            place, f"作業場所 {worktree} の同じパスに、書く間に別のファイルができた。置き換える前のファイルを {wd.path / aside} に残した"
        )
    return _drop_set_aside(wd, aside, current)


def _drop_set_aside(wd: worker_paths.WorkDir, aside: str, current: bytes) -> Optional[Path]:
    """新しい本文を置いた後に、退けたファイル `aside` を消す。消すのは、ほかに開いている記述子が無く、本文が置き換える前に
    確かめた `current` のままだと確かめられたときだけである。

    利用者のエディタが置き換える前から開いていた記述子で保存すると、その内容は退けたファイルへ書かれる。そこで Linux の書き込み
    リース（`F_SETLEASE`）を取り、取れたとき（ほかのプロセスもこのプロセスも、ほかに開いていない）にリースを持ったまま本文を
    読み直し、`current` と同じときだけ消す（保存して閉じた後でもリースは取れるので、本文も照らす。PR 5371 の r14-1）。
    リースを使えない OS・ファイルシステム、開いている記述子があるとき、本文が変わっていたときは消さずに残し、その場所を返す
    （呼び手が利用者へ知らせる。PR 5371 の r13-1）。"""
    kept = wd.path / aside
    setlease = getattr(fcntl, "F_SETLEASE", None)
    if setlease is None:
        return kept
    try:
        fd = os.open(aside, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=wd.fd)
    except OSError:  # 開けなければ、ほかに開いている記述子が無いと確かめられないので残す
        return kept
    try:
        fcntl.fcntl(fd, setlease, fcntl.F_WRLCK)
        if not stashing.same_inode(os.fstat(fd), stashing.inode_of(wd, aside)) or _pread_all(fd) != current:
            return kept
        os.unlink(aside, dir_fd=wd.fd)
    except OSError:  # リースを取れない（開いている記述子がある・未対応）か消せなければ残す
        return kept
    finally:
        os.close(fd)  # 閉じるとリースも外れる
    return None


def _pread_all(fd: int) -> bytes:
    """開いた記述子 `fd` の本文を先頭から終わりまで読む。"""
    chunks = []
    offset = 0
    while chunk := os.pread(fd, 1 << 16, offset):
        chunks.append(chunk)
        offset += len(chunk)
    return b"".join(chunks)


def _drop_stash(place: _Place) -> None:
    """順 5: 退避ファイルを読み直し、記録と同じで、移送先に記録した内容が残っていれば消す。"""
    if _stash_verified(place) is None:
        _return_stash(place, "退避したファイルが書いた後に変わった")
    if not _written_here(place):
        raise _Halt(f"作業場所 {place.target.worktree} の内容が記録と違う。退避したファイルは消さない")
    worker_paths.remove_file(place.stash, place.name)


def _restore_main(place: _Place) -> None:
    """順 6: 元が追跡ファイルなら、空いた元の名前にコミット済みの内容を作る。同じ内容があれば戻し終えたものとする。

    元が未追跡なら、元の名前に記録した内容が残っていない（退避を終えた）ことを確かめてから完了を記録する。"""
    blob = place.target.committed[place.where]
    if blob is None:
        if _main_holds_record(place):
            raise _Halt("元の名前に移す前の要求仕様書が残っている。完了にしない")
    elif not worker_paths.create_file(place.main, place.name, blob):
        if stashing.read_held(place.main, place.name) != blob:
            raise _Halt("元の名前に別の内容のファイルができている。戻さない")
    _record_move(place, MoveStep.DONE)


def _run_from(place: _Place, step: int) -> Optional[Path]:
    """設計の順 `step` から順 6 までを進める。

    書き終える前（順 1〜4）の失敗は、退避ファイルを元の名前へ上書きせずに戻して止まる。書いた後（順 5・6）の失敗と停止（`_Halt`）は、
    どちらも記録した内容があると確かめた場所（退避ファイル・元の名前・移送先のファイル）を知らせて止まる。どこにも確かめられなければ、
    所在を確かめられなかったと知らせる（どちらも `MoveStopped`）。移送先で置き換えた旧いファイルを残したときは、その場所を返す。"""
    set_aside = None
    if step <= 4:
        try:
            if step <= 1:
                _stash_original(place)
            data = _stash_verified(place)
            if data is None:
                _return_stash(place, "記録した SHA-256 と内容が違う（要求の工程の完了の後に書き直された）")
            set_aside = _write_worktree(place, data)
        except _FAILURES as exc:
            if stashing.inode_of(place.stash, place.name) is None and stashing.inode_of(place.stash, place.name + UNLINKING) is None:
                raise MoveStopped(place.path, f"移す前に止まった: {exc}") from exc
            _return_stash(place, f"作業場所へ書き終える前に止まった: {exc}")
    try:
        if step <= 5:
            _drop_stash(place)
        _restore_main(place)
    except (*_FAILURES, _Halt) as exc:
        kept = _held_at(place) or _written_at(place)
        lost = "" if kept is not None else "。記録した内容の所在を確かめられなかった"
        why = str(exc) if isinstance(exc, _Halt) else f"作業場所へ書いた後に止まった: {exc}"
        raise MoveStopped(place.path, f"{why}{lost}", kept) from exc
    return set_aside


def _continue_move(place: _Place, last: Optional[MoveStep], moved_to: Optional[str]) -> Optional[Path]:
    """退避の途中の状態を片付け、`resume_step` の順から進める。「書いた」からの再開は `_written_resume` で決め直す。

    上書きしない名前の変更を試すのは、残っている処理が名前の変更を使うときだけである（PR 5371 の r10-2・r12-3）。片付けが要る状態
    （`.unlinking` が残っているか、元の名前が退避ファイルと同じ inode）なら片付けの前に試し、ほかは順 1〜4 から進めるときだけ試す。
    順 5・6 だけが残っていれば（移送先に記録した内容があり、退避ファイルが記録と同じか消し終えている）、名前の変更を使わずに
    退避ファイルを消し、元の追跡ファイルを戻して完了を記録する。順 5 で退避ファイルが記録と違えば `_return_stash` が名前の変更を
    使うが、使えなければ何も変えずに退避ファイルの場所を知らせて止まる。"""
    held = stashing.inode_of(place.stash, place.name)
    if stashing.inode_of(place.stash, place.name + UNLINKING) is not None or (
        held is not None and stashing.same_inode(stashing.inode_of(place.main, place.name), held)
    ):
        stashing.require_atomic_rename(place)
        stashing.settle_unlinking(place)
        stashing.detach_original(place)
    stashed = stashing.inode_of(place.stash, place.name) is not None
    if last is MoveStep.WRITTEN:
        last = _written_resume(place, moved_to, stashed)
    step = resume_step(last, stashed)
    if 0 < step <= 4:
        stashing.require_atomic_rename(place)
    return _run_from(place, step)


def _written_resume(place: _Place, moved_to: Optional[str], stashed: bool) -> Optional[MoveStep]:
    """最後の進捗が「書いた」のときに `resume_step` へ渡す進捗。

    退避ファイルがあれば、書いた先が今の移送先でそこに記録した内容があるときだけ「書いた」から続け、ほかは退避ファイルから
    書き直す（「退避した」）。退避ファイルが無く、元の名前に記録した内容があれば、移送先を見ずに順 1 から移し直す（進捗なし）。
    別の移送先への書き直しに失敗して `_return_stash` が本文を戻した後でも、前の移送先には同じ本文が残っているので、先に移送先を
    見ると元の名前の本文を退避しないまま順 6 へ進んでしまう。どちらでもなく、今の移送先に記録した内容があるときだけ「書いた」から続ける。"""
    written = moved_to == place.target.worktree_id
    if stashed:
        return MoveStep.WRITTEN if written and _written_here(place) else MoveStep.STASHED
    if _main_holds_record(place):
        return None
    if written and _written_here(place):
        return MoveStep.WRITTEN
    raise MoveStopped(place.path, f"作業場所 {place.target.worktree} に記録した内容が無く、退避したファイルも元のファイルも無い")


def _main_holds_record(place: _Place) -> bool:
    """メインディレクトリの元の名前に、記録した内容があるか。"""
    return stashing.sha256_matches(stashing.read_held(place.main, place.name), place.sha256)


def _stash_name(machine_id: str, path: str) -> str:
    """パス `path` のファイルの退避先のディレクトリの名前（`path` の親に置く）。"""
    return f"{STASH_PREFIX}{run_mark(machine_id)}-{PurePosixPath(path).name}"


def move_one(st: store.Store, machine_id: str, target: MoveTarget, entry: Mapping[str, str]) -> dict[str, Any]:
    """1 つのパスを順 1〜6 で移す。ロックは進捗を読む前に取り、終わるまで持つ。取れなければ `filelock.Timeout`。

    完了の判定と「書いた」からの再開は、その進捗を書いたときの移送先が `target` と同じときだけ使う。完了済みで移送先が違えば止まる。
    「書いた」の後に移送先が替わったか記録した内容が無くなっていれば、退避ファイルか元の名前に戻した本文から移し直す（`_written_resume`）。"""
    path, sha256 = entry["path"], entry["sha256"]
    item = {"path": path, "sha256": sha256, "moved": False}
    with FileLock(str(lock_path(target.main_dir, machine_id, path)), timeout=0):
        last, moved_to = _last_step(st, machine_id, path, sha256)
        if last is MoveStep.DONE:
            if moved_to != target.worktree_id:
                raise MoveStopped(path, f"別の作業場所（{moved_to}）へ移し終えている。{target.worktree} へは移していない")
            return item
        # 読む元と書く先は、記録のパスを新しい形へ対応付けたパス（記録のパスと SHA-256 は、完了の判定と事象の値としてそのまま残す）
        where = PurePosixPath(issue_docs.current_path(path))
        stash_name = f"{STASH_PREFIX}{run_mark(machine_id)}-{where.name}"
        if where != PurePosixPath(path):
            requirements_stage_legacy.adopt_legacy_stash(target.main_dir, path, sha256, _stash_name(machine_id, path), stash_name)
        with worker_paths.open_workdir(target.main_dir / where.parent) as main:
            worker_paths.check_unshared(main)  # 記録のときと同じく、ほかの利用者が差し替えられる名前を退避しない
            place_at = functools.partial(_Place, st, machine_id, path, sha256, target, main)
            set_aside = _move_from(main, stash_name, place_at, last, moved_to)
    return {**item, "moved": True, **({"set_aside": str(set_aside)} if set_aside is not None else {})}


def _move_from(
    main: worker_paths.WorkDir,
    stash_name: str,
    place_at: Callable[[worker_paths.WorkDir], _Place],
    last: Optional[MoveStep],
    moved_to: Optional[str],
) -> Optional[Path]:
    """退避先を開いて移送を続け、抜けるときに退避先が空なら消す（止まった場合も、退避ファイルを残していなければ消す）。

    `place_at` は開いた退避先から 1 つのパスの移送の場所を作る。移送先で置き換えた旧いファイルを残したときは、その場所を返す。"""
    opened, kept = False, None
    try:
        with stashing.stash_dir(main, stash_name) as stash:
            opened = True
            kept = _continue_move(place_at(stash), last, moved_to)
    finally:
        if opened:
            with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 空でない退避先（残したファイル）は消さない
                os.rmdir(stash_name, dir_fd=main.fd)
    return kept


def _machine_context(st: store.Store, machine_id: str) -> dict[str, Any]:
    """スプリントの文脈（作成の時点の値に、最新の改訂で工程が書いた出力を重ねたもの）。

    ステートマシンが無いか、完了か中止で進捗を書けなければ、ファイルを変える前に `model.Refused`。"""
    with store.transaction(st) as conn:
        meta = store.read_machine(conn, machine_id)
        if meta is None:
            raise model.Refused(f"ステートマシン {machine_id} は無い")
        rev, saved = store.read_definition(conn, machine_id)
        events = store.read_events(conn, machine_id)
    whole = model.table_state(meta["level"], events)
    if whole is not None and model.is_terminal(whole):
        raise model.Refused(f"ステートマシン {machine_id} は{model.label(whole)}で、要求仕様書を移せない")
    return stages.compose_context(internal.read_record(internal.STAGE_SNAPSHOT, saved)["context"], stages.recorded_outputs(events, rev))


def move_requirements(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
    """`ndf progress move-requirements <ID> --to <worktree>` のエントリポイント。"""
    context = _machine_context(st, a.machine_id)
    docs = context[DOCS] if DOCS in context else []
    metrics: dict[str, Any] = {"machine_id": a.machine_id}
    if not docs:
        return result.result(TOOL, result.OK, "移す要求仕様書の記録が無い", items=[], metrics={**metrics, "moved": 0})
    try:
        # 読み書きは記録のパスを新しい形へ対応付けたパスで行う（`move_one`）。`committed` の対象には、対応付けたパスに加えて
        # 記録のパスのままのものも含める
        recorded = [d["path"] for d in docs]
        target = move_target(requirements_root(cwd), a.to, list(dict.fromkeys([*recorded, *map(issue_docs.current_path, recorded)])))
    except MoveInvalid as exc:
        return result.stopped(TOOL, "invalid", str(exc))
    except (GitError, OSError, UnicodeDecodeError) as exc:  # 管理領域の登録や識別子のファイルを読み書きできない
        return result.stopped(TOOL, "precondition", f"移送先の登録か登録の識別子を確かめられない: {exc}", metrics=metrics)
    items = []
    try:
        for doc in docs:
            items.append(move_one(st, a.machine_id, target, doc))
    except Timeout:
        return result.stopped(TOOL, "store_in_use", "同じ要求仕様書の移送が動いている", items=items, metrics=metrics)
    except MoveStopped as exc:
        kept = {"kept": str(exc.kept)} if exc.kept is not None else {}
        return result.stopped(TOOL, "precondition", str(exc), items=[*items, {"path": exc.path, **kept}], metrics=metrics)
    except (worker_paths.EntryError, GitError, UnicodeDecodeError, OSError) as exc:
        return result.stopped(TOOL, "precondition", f"要求仕様書を移せない: {exc}", items=items, metrics=metrics)
    moved = sum(1 for i in items if i["moved"])
    left = [i["set_aside"] for i in items if "set_aside" in i]
    # 置き換えた旧いファイルを、開いている記述子があるかリースを使えないために残したときは、利用者が確かめて消せるよう場所を知らせる
    note = f"。置き換えた旧いファイルを、開いている記述子から保存された編集を失わないよう残した: {', '.join(left)}" if left else ""
    return result.result(TOOL, result.OK, f"要求仕様書を {moved} 件移した{note}", items=items, metrics={**metrics, "moved": moved})


def add_parser(ap: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """`move-requirements` の引数（ステートマシンの ID と `--to`）を足して返す。"""
    ap.add_argument("machine_id", help="要求の工程の出力を記録したスプリントのステートマシンの ID")
    ap.add_argument(
        "--to", type=Path, required=True, help="移す先の worktree（メインディレクトリと同じ Git 管理領域に登録した worktree の根）"
    )
    return ap
