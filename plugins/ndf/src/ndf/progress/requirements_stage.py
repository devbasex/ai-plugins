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
import functools
import hashlib
import os
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, NoReturn, Optional

from filelock import FileLock, Timeout

from ndf.adapters.git import Git, GitError
from ndf.contracts import internal, result, worker_paths
from ndf.adapters import git_layout
from ndf.core import issue_docs, requirements_docs
from ndf.core.requirements_decide import DIGEST_CHARS, RequirementsError
from ndf.progress import definition, model, stages, store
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
    stage: stages.StageDef, output: Any, cwd: Path, issues: Sequence[int]
) -> tuple[Any, list[str], list[tuple[str, Optional[str]]]]:
    """工程の出力を照らし、（照らした出力, 誤り, 欠けたキーと取り場所の組）を返す。

    要求の工程の `requirements_docs` を持つ出力は `converted` に通し（共通の項目はそこで 1 回照らす）、変換した後は
    `outputs` だけを `OUTPUTS` で照らす。ほかの出力は工程の出力の規約で照らす。`cwd` はメインディレクトリを求める位置
    （リポジトリの中）、`issues` は対象の Issue（どちらも要求の工程のときだけ使う）。"""
    if not carries_docs(stage, output):
        found, missing = definition.check_stage_output(stage, output)
        return output, found, missing
    outputs, errs = converted(output, cwd, issues)
    output = {**output, "outputs": outputs}
    found, missing = definition.check_stage_output(stage, output, OUTPUTS)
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
UNLINKING = ".unlinking"  # 元の名前を外すときに一度移す名前の接尾辞（退避先と同じディレクトリ）


class MoveStep(enum.Enum):
    """移送の進捗（事象 `requirements_move` の `step`）。"""

    STASHED = "stashed"
    WRITTEN = "written"
    DONE = "done"


class MoveStopped(Exception):
    """移さずに止まった（`precondition`）。`kept` は利用者が見る場所（退避先に残したファイルなど）。"""

    def __init__(self, path: str, reason: str, kept: Optional[Path] = None) -> None:
        super().__init__(f"{path}: {reason}" + (f"（{kept} に残した）" if kept is not None else ""))
        self.path = path
        self.kept = kept


@dataclass(frozen=True)
class _Place:
    """1 つのパスの移送で使う場所。`main` はメインディレクトリの親、`stash` は退避先の開いたディレクトリ。"""

    st: store.Store
    machine_id: str
    path: str
    sha256: str
    main_dir: Path
    worktree: Path
    main: worker_paths.WorkDir
    stash: worker_paths.WorkDir

    @property
    def name(self) -> str:
        return PurePosixPath(self.path).name


def resume_step(last: Optional[MoveStep], stashed: bool) -> int:
    """最後の進捗と退避ファイルの有無から再開する順（0 は何もしない）。元の名前が退避ファイルと同じ inode を指さないときに呼ぶ。"""
    if last is MoveStep.DONE:
        return 0
    if last is MoveStep.WRITTEN:
        return 5 if stashed else 6
    return 2 if stashed else 1


def lock_path(main_dir: Path, machine_id: str, path: str) -> Path:
    """実行とパスの組ごとのロックのファイル（Git の共通ディレクトリの直下）。"""
    mark = hashlib.sha256(f"{machine_id}\0{path}".encode()).hexdigest()[:16]
    return Git(main_dir).common_dir() / f"ndf-move-{mark}.lock"


def _inode_of(wd: worker_paths.WorkDir, name: str) -> Optional[os.stat_result]:
    try:
        return os.stat(name, dir_fd=wd.fd, follow_symlinks=False)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 名前が無いことを None で返す
        return None


def _same_inode(a: Optional[os.stat_result], b: Optional[os.stat_result]) -> bool:
    return a is not None and b is not None and (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


@contextlib.contextmanager
def _stash_dir(main: worker_paths.WorkDir, name: str) -> Iterator[worker_paths.WorkDir]:
    """退避先のディレクトリ（所有者だけが入れる）を、無ければ作って開く。ほかの利用者に権限があれば `EntryUnsafe`。"""
    with contextlib.suppress(FileExistsError):  # noqa: NDF402 ファイル: 前の回が作った退避先を開いて下で確かめる
        os.mkdir(name, 0o700, dir_fd=main.fd)
    with worker_paths.open_subdir(main, name) as stash:
        if os.fstat(stash.fd).st_mode & 0o077:
            raise worker_paths.EntryUnsafe(str(stash.path), "foreign")
        yield stash


def _last_step(st: store.Store, machine_id: str, path: str, sha256: str) -> Optional[MoveStep]:
    with store.transaction(st) as conn:
        events = store.read_events(conn, machine_id)
    steps = [
        e.draft.payload["step"]
        for e in events
        if e.draft.kind == MOVE_EVENT and e.draft.payload and (e.draft.payload["path"], e.draft.payload["sha256"]) == (path, sha256)
    ]
    return MoveStep(steps[-1]) if steps else None


def _record_move(place: _Place, step: MoveStep) -> None:
    """進捗をステートマシンの事象（ステートマシン全体の事象）として追記する。"""

    def write(conn: Any) -> list[int]:
        rev, _ = store.read_definition(conn, place.machine_id)
        events = store.read_events(conn, place.machine_id)
        payload = {"path": place.path, "sha256": place.sha256, "step": step.value}
        draft = model.EventDraft(MOVE_EVENT, store.ACTOR, payload=payload, rev=rev)
        return store.append_events(conn, place.machine_id, [draft], events[-1].seq if events else 0)

    store.retrying_transaction(place.st, write)


def _settle_unlinking(place: _Place) -> None:
    """前の回が元の名前を `.unlinking` へ移した直後に中断していれば、確かめて片付ける。

    退避ファイルと同じ inode なら消す。違えば元の名前へ上書きせずに戻して止まる（埋まっていれば `.unlinking` を残して止まる）。"""
    unlinking = place.name + UNLINKING
    moved = _inode_of(place.stash, unlinking)
    if moved is None:
        return
    if _same_inode(moved, _inode_of(place.stash, place.name)):
        os.unlink(unlinking, dir_fd=place.stash.fd)
        return
    try:
        os.link(unlinking, place.name, src_dir_fd=place.stash.fd, dst_dir_fd=place.main.fd, follow_symlinks=False)
    except FileExistsError:
        raise MoveStopped(
            place.path, "外した元の名前が別のファイルで、元の名前も埋まっていて戻せない", place.stash.path / unlinking
        ) from None
    os.unlink(unlinking, dir_fd=place.stash.fd)
    raise MoveStopped(place.path, "退避の途中で元の名前が別のファイルに替わった。元の名前へ戻した")


def _finish_stash(place: _Place) -> None:
    """元の名前と退避ファイルが同じ inode を指す状態から、元の名前を `.unlinking` 経由で安全に外す。"""
    os.rename(place.name, place.name + UNLINKING, src_dir_fd=place.main.fd, dst_dir_fd=place.stash.fd)
    _settle_unlinking(place)


def _stash_original(place: _Place) -> None:
    """順 1: 元のファイルを退避先へ名前ごと移す（既に退避ファイルがあれば失敗する方法で）。"""
    if worker_paths.entry_state(place.main, place.name) is None:
        raise MoveStopped(place.path, "メインディレクトリに元のファイルが無い")
    try:
        os.link(place.name, place.name, src_dir_fd=place.main.fd, dst_dir_fd=place.stash.fd, follow_symlinks=False)
    except FileNotFoundError:
        raise MoveStopped(place.path, "メインディレクトリに元のファイルが無い") from None
    _finish_stash(place)
    _record_move(place, MoveStep.STASHED)


def _unstash(place: _Place, why: str) -> NoReturn:
    """退避ファイルを元の名前へ上書きせずに戻して止まる（順 3）。元の名前が埋まっていれば退避先に残す。"""
    try:
        os.link(place.name, place.name, src_dir_fd=place.stash.fd, dst_dir_fd=place.main.fd, follow_symlinks=False)
    except FileExistsError:
        raise MoveStopped(place.path, f"{why}。元の名前に別のファイルがあるので戻さない", place.stash.path / place.name) from None
    os.unlink(place.name, dir_fd=place.stash.fd)
    raise MoveStopped(place.path, f"{why}。元の名前へ戻した")


def _stash_verified(place: _Place) -> Optional[bytes]:
    """退避ファイルを検査を通して読み、記録の SHA-256 と同じならそのバイト列。違えば None。"""
    data = worker_paths.read_bytes(place.stash, place.name, owned=True)
    return data if data is not None and hashlib.sha256(data).hexdigest() == place.sha256 else None


def _committed(root: Path, path: str) -> Optional[bytes]:
    """`root` の HEAD のコミットの `path` のバイト列。コミットが無いか追跡していなければ None。"""
    git = Git(root)
    commit = git.commit_or_none("HEAD")
    return git.blobs(f"{commit}:{path}")[0] if commit is not None else None


def _write_worktree(place: _Place, data: bytes) -> None:
    """順 4: 記録と照らしたバイト列を worktree へ書く。未コミットの別の内容があれば書かずに戻して止まる。"""
    parent = place.worktree / PurePosixPath(place.path).parent
    with worker_paths.open_or_create(parent) as wd:
        current = worker_paths.read_bytes(wd, place.name)
        if current is not None and current not in (data, _committed(place.worktree, place.path)):
            _unstash(place, f"作業場所 {place.worktree} の同じパスに未コミットの別の内容がある")
        if current != data:
            worker_paths.write_file(wd, place.name, data.decode("utf-8"))
    _record_move(place, MoveStep.WRITTEN)


def _drop_stash(place: _Place) -> None:
    """順 5: 退避ファイルを読み直し、記録と同じなら消す。違えば戻して止まる。"""
    if _stash_verified(place) is None:
        _unstash(place, "退避したファイルが書いた後に変わった")
    worker_paths.remove_file(place.stash, place.name)


def _restore_main(place: _Place) -> None:
    """順 6: 元が追跡ファイルなら、空いた元の名前にコミット済みの内容を作る。同じ内容があれば戻し終えたものとする。"""
    blob = _committed(place.main_dir, place.path)
    if blob is not None and not worker_paths.create_file(place.main, place.name, blob):
        if worker_paths.read_bytes(place.main, place.name) != blob:
            raise MoveStopped(place.path, "元の名前に別の内容のファイルができている。戻さない", place.main.path / place.name)
    _record_move(place, MoveStep.DONE)


def _run_from(place: _Place, step: int) -> None:
    """設計の順 `step` から順 6 までを進める。"""
    if step <= 1:
        _stash_original(place)
    if step <= 4:
        data = _stash_verified(place)
        if data is None:
            _unstash(place, "記録した SHA-256 と内容が違う（要求の工程の完了の後に書き直された）")
        _write_worktree(place, data)
    if step <= 5:
        _drop_stash(place)
    _restore_main(place)


def move_one(st: store.Store, machine_id: str, main_dir: Path, worktree: Path, entry: Mapping[str, str]) -> dict[str, Any]:
    """1 つのパスを順 1〜6 で移す。ロックは進捗を読む前に取り、終わるまで持つ。取れなければ `filelock.Timeout`。"""
    path, sha256 = entry["path"], entry["sha256"]
    item = {"path": path, "sha256": sha256, "moved": False}
    with FileLock(str(lock_path(main_dir, machine_id, path)), timeout=0):
        last = _last_step(st, machine_id, path, sha256)
        if last is MoveStep.DONE:
            return item
        name = PurePosixPath(path).name
        stash_name = f"{STASH_PREFIX}{run_mark(machine_id)}-{name}"
        with worker_paths.open_workdir(main_dir / PurePosixPath(path).parent) as main, _stash_dir(main, stash_name) as stash:
            place = _Place(st, machine_id, path, sha256, main_dir, worktree, main, stash)
            _settle_unlinking(place)
            if _same_inode(_inode_of(main, name), _inode_of(stash, name)):
                _finish_stash(place)
            _run_from(place, resume_step(last, _inode_of(stash, name) is not None))
        with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 空でない退避先（残したファイル）は消さない
            os.rmdir(main_dir / PurePosixPath(path).parent / stash_name)
    return {**item, "moved": True}


def _machine_context(st: store.Store, machine_id: str) -> dict[str, Any]:
    """スプリントの文脈（作成の時点の値に、最新の改訂で工程が書いた出力を重ねたもの）。ステートマシンが無ければ `model.Refused`。"""
    with store.transaction(st) as conn:
        if store.read_machine(conn, machine_id) is None:
            raise model.Refused(f"ステートマシン {machine_id} は無い")
        rev, saved = store.read_definition(conn, machine_id)
        events = store.read_events(conn, machine_id)
    return stages.compose_context(internal.read_record("stage-snapshot", saved)["context"], stages.recorded_outputs(events, rev))


def move_requirements(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
    """`ndf progress move-requirements <ID> --to <worktree>` のエントリポイント。"""
    context = _machine_context(st, a.machine_id)
    docs = context[DOCS] if DOCS in context else []
    metrics: dict[str, Any] = {"machine_id": a.machine_id}
    if not docs:
        return result.result(TOOL, result.OK, "移す要求仕様書の記録が無い", items=[], metrics={**metrics, "moved": 0})
    main_dir = requirements_root(cwd)
    worktree = a.to.resolve()
    if worktree == main_dir:
        return result.stopped(TOOL, "invalid", f"--to がメインディレクトリ {main_dir} を指す")
    items = []
    try:
        for doc in docs:
            items.append(move_one(st, a.machine_id, main_dir, worktree, doc))
    except Timeout:
        return result.stopped(TOOL, "store_in_use", "同じ要求仕様書の移送が動いている", items=items, metrics=metrics)
    except MoveStopped as exc:
        kept = {"kept": str(exc.kept)} if exc.kept is not None else {}
        return result.stopped(TOOL, "precondition", str(exc), items=[*items, {"path": exc.path, **kept}], metrics=metrics)
    except (worker_paths.EntryError, GitError, UnicodeDecodeError) as exc:
        return result.stopped(TOOL, "precondition", f"要求仕様書を移せない: {exc}", items=items, metrics=metrics)
    moved = sum(1 for i in items if i["moved"])
    return result.result(TOOL, result.OK, f"要求仕様書を {moved} 件移した", items=items, metrics={**metrics, "moved": moved})


def add_parser(ap: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """`move-requirements` の引数（ステートマシンの ID と `--to`）を足して返す。"""
    ap.add_argument("machine_id", help="要求の工程の出力を記録したスプリントのステートマシンの ID")
    ap.add_argument("--to", type=Path, required=True, help="移す先の worktree")
    return ap
