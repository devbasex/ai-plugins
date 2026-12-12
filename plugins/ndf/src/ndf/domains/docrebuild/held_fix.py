"""欠けで止まる確認の記録と詳細のファイルを NDF の状態の保存先に置き、直しを公開する前に検査する（#5392 の決定 1 の手順 1・2、決定 2・4）。

利用者もファイルを置ける確認の `--state-dir` には置かない。NDF だけが書く場所に置くので、その中のファイルは NDF が作ったものとして
書き直し、消してよい（承認資料のコピー（`reading-materials`）と同じ）。PR とゲートごとのディレクトリに分け、今の確認に関係するものだけを開く。
読み書きは、ほかの利用者が差し替えられないと確かめて開いたディレクトリに対して行う。名前の形は表 ndf-files（`reading-hold`・`reading-outside`・
`reading-bundle`）だけが持つ。例外の文には絶対パスを載せない（停止の理由は工程の記録に残り、共有される）。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple, Optional

from ndf.adapters import git
from ndf.adapters.git_isolated import object_store_env
from ndf.contracts import facts, worker_paths
from ndf.domains.docrebuild import drive
from ndf.domains.docrebuild.identifiers import new_identifiers
from ndf.progress.gate import records

RECORD, OUTSIDE = "reading-hold", "reading-outside"
# 公開前の検査で保留にした種類（`Hold.kind`）
MASKED, NEW_IDENTIFIER = "masked", "new_identifier"
# CRLF の無い文書の中身も変えうる Git 属性。ほかの属性と設定（`text`・`eol`・`core.autocrlf`）は CRLF を LF にするだけである
_REWRITING = frozenset(("filter", "ident", "working-tree-encoding"))


class HeldScope(NamedTuple):
    """ファイルを置くディレクトリを決める組。リポジトリ（owner/name）・ゲート・PR の番号。"""

    repo: str
    gate: str
    pr: int


class Hold(NamedTuple):
    """公開前の検査で保留にした検査の種類と、当たった文書の相対パス。"""

    kind: str
    paths: tuple[str, ...]


@dataclass(frozen=True)
class CheckRecord:
    """確認の記録。`worktree` は確認を起動した作業場所の絶対パス、`index` は候補のパスのインデックスの行（`git ls-files -s`）。

    `withdrawn` は、この記録から再レビュー待ちの行を補わないマーカー（決定 3 の手順 3b）。"""

    check: str
    gate: str
    pr: int
    head: str
    worktree: str
    fixable: tuple[str, ...]
    candidates: tuple[str, ...]
    index: tuple[str, ...] = ()
    hold: Optional[Hold] = None
    withdrawn: bool = False


class Outside(NamedTuple):
    """詳細のファイルの中身。書いた確認の id・ゲート・PR の番号・作業場所の絶対パスと、範囲の外の変更のパス。"""

    check: str
    gate: str
    pr: int
    worktree: str
    paths: tuple[str, ...]


def _held_name(file_id: str, scope: HeldScope, check: str) -> PurePosixPath:
    """種類 `file_id` のファイルの、NDF の状態の保存先からの相対名。"""
    name = facts.value("ndf-files", file_id, "path").replace("<repo>", scope.repo.replace("/", "__"))
    return PurePosixPath(name.replace("<gate>", scope.gate).replace("<n>", str(scope.pr)).replace("<id>", check))


def _state_root() -> Path:
    """NDF の状態の保存先（リンクをたどった実体のパス）。"""
    return Path(os.path.realpath(records.mvv_state_dir()))


class _InsideWorktree(OSError):
    """書き込み先が Git の worktree の中にある。文は絶対パスを持たないので、そのまま停止の理由に載せてよい。"""


def _refuse_worktree(wd: worker_paths.WorkDir) -> None:
    """開いたディレクトリ `wd` が worktree の中なら `_InsideWorktree`。パスでなく、開いた記述子の今の祖先を調べる。"""
    if worker_paths.found_above(wd, ".git"):
        raise _InsideWorktree("NDF の状態の保存先が Git の worktree の中にある。環境変数 NDF_MVV_STATE_DIR で worktree の外を指定する")


@contextlib.contextmanager
def _pathless() -> Iterator[None]:
    """読み書きの失敗を、絶対パスを載せない `OSError` に変える（停止の理由は共有される）。"""
    try:
        yield
    except worker_paths.EntryError as exc:  # 例外の文は絶対パスを持つことがあるので、種類だけを載せる
        kind = exc.kind if isinstance(exc, worker_paths.EntryUnsafe) else type(exc).__name__
        raise OSError(f"NDF の状態の保存先にある確認の記録か詳細のファイルを、安全に読み書きできない（{kind}）") from None
    except _InsideWorktree:
        raise
    except OSError as exc:
        raise OSError(f"確認の記録か詳細のファイルを読み書きできない: {exc.strerror or type(exc).__name__}") from None


@contextlib.contextmanager
def _open_held_dir(parts: Sequence[str], *, create: bool) -> Iterator[Optional[worker_paths.WorkDir]]:
    """NDF の状態の保存先の下の `parts` を、ほかの利用者が差し替えられないと確かめて開く。`create` でなく、無ければ None。

    `create`（書くとき）は、開いたディレクトリごとに、その下へ何かを作る前に worktree の外かを確かめる。非公開のパスを持つファイルを、
    `git add -A` でコミットされうる場所へ書かないため。どのリポジトリの worktree でも断る。"""
    root = _state_root()
    with _pathless(), contextlib.ExitStack() as stack:
        if not create and not root.joinpath(*parts).is_dir():
            yield None
            return
        wd = stack.enter_context(worker_paths.open_or_create(root))
        for part in parts:
            if create:
                _refuse_worktree(wd)
            wd = stack.enter_context(worker_paths.open_subdir(wd, part, create=create))
        worker_paths.check_unshared(wd)  # `wd.path` が今も開いたディレクトリを指すことも、ここで確かめる
        if create:  # 祖先をほかの利用者が差し替えられないと確かめた後に調べる
            _refuse_worktree(wd)
        yield wd


def _write_held(file_id: str, scope: HeldScope, check: str, value: Mapping[str, Any]) -> None:
    """所有者だけが読めるファイルに書く（同じ名前があれば置き換える）。保存先が worktree の中なら、書かずに `OSError`。"""
    name = _held_name(file_id, scope, check)
    with _open_held_dir(name.parts[:-1], create=True) as wd:
        if wd is not None:
            worker_paths.write_file(wd, name.name, json.dumps(value, ensure_ascii=False, indent=2) + "\n", owner_only=True)


def _held_bytes(file_id: str, scope: HeldScope, check: str) -> Optional[bytes]:
    """ファイルの中身。無ければ None。リンクと、ほかの利用者が書けるファイルは読まずに `OSError`。"""
    name = _held_name(file_id, scope, check)
    with _open_held_dir(name.parts[:-1], create=False) as wd:
        return None if wd is None else worker_paths.read_bytes(wd, name.name, trusted=True)


def _held_checks(file_id: str, scope: HeldScope) -> list[str]:
    """PR とゲートが `scope` のディレクトリで、種類 `file_id` のファイルがある確認の id（書いた順）。

    id の形でない名前は数えない（返した id は共有される）。"""
    name = _held_name(file_id, scope, "")
    found: list[tuple[int, str]] = []
    with _open_held_dir(name.parts[:-1], create=False) as wd:
        if wd is None:
            return []
        fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=wd.fd)  # `wd.fd` は列挙に使えないことがある
        try:
            checks = [check for check in os.listdir(fd) if drive.CHECK_ID.fullmatch(check)]
        finally:
            os.close(fd)
        for check in checks:
            with contextlib.suppress(FileNotFoundError):  # noqa: NDF402 ファイル: この種類のファイルの無い確認
                found.append((os.stat(f"{check}/{name.name}", dir_fd=wd.fd, follow_symlinks=False).st_mtime_ns, check))
    return [check for _, check in sorted(found)]


def write_check_record(repo: str, rec: CheckRecord) -> None:
    """確認の記録を書く（書き直しは置き換え）。"""
    value = {**asdict(rec), "hold": None if rec.hold is None else rec.hold._asdict()}
    _write_held(RECORD, HeldScope(repo, rec.gate, rec.pr), rec.check, value)


def read_check_record(scope: HeldScope, check: str) -> Optional[CheckRecord]:
    """確認の id の記録。無いか、形が違えば None（形の違う記録の id は `broken_records` が返す）。"""
    data = _held_bytes(RECORD, scope, check)
    return None if data is None else _parse_record_bytes(data, check)


def _parse_record_bytes(data: bytes, check: str) -> Optional[CheckRecord]:
    """記録の中身。形が違うか、別の確認のものなら None。"""
    try:
        return _parse_check(json.loads(data), check)
    except (ValueError, KeyError, TypeError):  # noqa: NDF401 ファイル: 形の違う記録は無いものとして扱う
        return None


def _parse_check(raw: Any, check: str) -> CheckRecord:
    """読んだ JSON から記録を組む。欄が無い・型が違う・別の確認の記録なら `KeyError`・`TypeError`・`ValueError`。"""
    if raw["check"] != check:
        raise ValueError("別の確認の記録")
    hold = raw["hold"]
    return CheckRecord(
        check,
        _exact(raw["gate"], str),
        _exact(raw["pr"], int),
        _exact(raw["head"], str),
        _exact(raw["worktree"], str),
        _exact_texts(raw["fixable"]),
        _exact_texts(raw["candidates"]),
        _exact_texts(raw["index"]),
        None if hold is None else Hold(_exact(hold["kind"], str), _exact_texts(hold["paths"])),
        _exact(raw["withdrawn"], bool),
    )


def _exact(value: Any, kind: type) -> Any:
    if type(value) is not kind:
        raise TypeError(f"{kind.__name__} でない")
    return value


def _exact_texts(value: Any) -> tuple[str, ...]:
    return tuple(_exact(v, str) for v in _exact(value, list))


def records_for(scope: HeldScope) -> list[CheckRecord]:
    """PR とゲートが `scope` の記録を、書いた順に返す。形の違う記録は除く。"""
    found = (read_check_record(scope, check) for check in _held_checks(RECORD, scope))
    return [r for r in found if r is not None]


def broken_records(scope: HeldScope) -> list[str]:
    """PR とゲートが `scope` の記録のうち、形が違って使わないものの確認の id。"""
    return [check for check in _held_checks(RECORD, scope) if read_check_record(scope, check) is None]


def outside_name(scope: HeldScope, check: str) -> str:
    """確認 `check` の詳細のファイルの、NDF の状態の保存先からの相対名。"""
    return str(_held_name(OUTSIDE, scope, check))


def write_outside(repo: str, found: Outside) -> str:
    """範囲の外のパスを詳細のファイルに書き、NDF の状態の保存先からの相対名を返す。"""
    scope = HeldScope(repo, found.gate, found.pr)
    _write_held(OUTSIDE, scope, found.check, found._asdict())
    return outside_name(scope, found.check)


def _read_outside(scope: HeldScope, check: str) -> Optional[Outside]:
    """詳細のファイルの中身。無いか、形が違うか、別の確認のものなら None。"""
    try:
        raw = json.loads(_held_bytes(OUTSIDE, scope, check) or b"")
        if raw["check"] != check:
            return None
        return Outside(check, _exact(raw["gate"], str), _exact(raw["pr"], int), _exact(raw["worktree"], str), _exact_texts(raw["paths"]))
    except (ValueError, KeyError, TypeError):  # noqa: NDF401 ファイル: 形の違う詳細のファイルは指さない
        return None


def outside_ref(scope: HeldScope, worktree: str) -> Optional[Outside]:
    """PR とゲートが `scope` で、作業場所が `worktree` の確認が最後に書いた詳細のファイルの中身。無ければ None。

    確認の id は詳細のファイル自身から読む（確認の記録を書けずに止まった回でも、書いた確認を指す）。"""
    found = (_read_outside(scope, check) for check in reversed(_held_checks(OUTSIDE, scope)))
    return next((f for f in found if f is not None and f.worktree == worktree), None)


def _regular_bytes(root: worker_paths.WorkDir, path: str) -> bytes:
    """作業場所の根 `root` からの相対パス `path` の中身。途中のディレクトリも末尾もリンクをたどらず、通常のファイルだけを読む。

    確認の途中で候補か親のディレクトリがリンクに差し替わっても、作業場所の外のファイルを読まない。例外の文は絶対パスを持たない。"""
    *parents, name = PurePosixPath(path).parts
    try:
        with contextlib.ExitStack() as stack:
            wd = root
            for parent in parents:
                wd = stack.enter_context(worker_paths.open_existing_subdir(wd, parent))
            data = worker_paths.read_bytes(wd, name)
    except (worker_paths.EntryError, OSError) as exc:
        kind = exc.kind if isinstance(exc, worker_paths.EntryUnsafe) else type(exc).__name__
        raise drive.Precondition(f"公開前の検査にかける文書を、作業場所の中の通常のファイルとして読めない: {path}（{kind}）") from None
    if data is None:
        raise drive.Precondition(f"公開前の検査にかける文書が無い: {path}")
    return data


def _lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def _held_by_checks(
    contents: Mapping[str, bytes], before: Mapping[str, Optional[bytes]], known: Sequence[str], guard: Callable[[Sequence[str]], list[str]]
) -> Optional[Hold]:
    """候補の中身 `contents` を 2 つの検査に通す。`before` はパスごとの head の中身（無ければ None）。当たれば保留。

    伏せる値は中身の全体を、新しい識別子は head に無い行を調べる。"""
    texts = [data.decode("utf-8", "replace") for data in contents.values()]
    masked = tuple(path for path, text, safe in zip(contents, texts, guard(texts), strict=True) if safe != text)
    if masked:
        return Hold(MASKED, masked)
    hits = []
    for path, text in zip(contents, texts, strict=True):
        had = set((before[path] or b"").decode("utf-8", "replace").splitlines())
        if new_identifiers([line for line in text.splitlines() if line not in had], known):
            hits.append(path)
    return Hold(NEW_IDENTIFIER, tuple(hits)) if hits else None


def _written_files(directory: Path, contents: Iterable[bytes]) -> list[str]:
    """`contents` を `directory`（作る）の下のファイルへ順に書き、その絶対パスを返す。"""
    directory.mkdir()
    paths = []
    for i, data in enumerate(contents):
        (directory / str(i)).write_bytes(data)
        paths.append(str(directory / str(i)))
    return paths


def _unconverted_id(data: bytes, like: str) -> str:
    """変換せずに `data` を blob にしたときの id。`like` と同じ長さのハッシュ（SHA-1 か SHA-256）で求める。"""
    algorithm = hashlib.sha256 if len(like) == 64 else hashlib.sha1
    return algorithm(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def _converted(top: git.Git, shared: Path, tmp: Path, raw: Mapping[str, bytes]) -> dict[str, tuple[str, bytes]]:
    """`git add` の変換で中身が変わる文書の、変換後の（blob の id、中身）。blob は `tmp` の下の一時のオブジェクトストアに作る。

    変換は、属性を引くパスを添えて 1 件ずつ当てる（別のパスへ写してまとめると、写し先のパスに当たる属性が効く）。git の起動を減らす
    ため、CRLF の無い文書が 2 件以上あれば属性を 1 回で読み、変換しても変わらない文書を省く。1 件なら、読む代わりに変換する。"""
    plain = [path for path, data in raw.items() if b"\r\n" not in data]
    if len(plain) > 1:
        same = {path for path, names in drive.attributes(top, plain).items() if not names & _REWRITING}
        raw = {path: data for path, data in raw.items() if path not in same}
    if not raw:
        return {}
    objects = tmp / "objects"
    objects.mkdir()
    env = object_store_env(objects, shared.resolve())
    isolated = replace(top, env=env if top.env is None else {**top.env, **env})
    ids = {path: drive.converted_blob(isolated, path, data) for path, data in raw.items()}
    ids = {path: blob for path, blob in ids.items() if blob != _unconverted_id(raw[path], blob)}
    if not ids:
        return {}
    made = {path: (blob, data) for (path, blob), data in zip(ids.items(), isolated.blobs(*ids.values()), strict=True) if data is not None}
    if len(made) != len(ids):
        raise drive.Precondition("検査する中身を一時のオブジェクトストアから読めない")
    return made


def public_check(
    g: git.Git,
    scratch: Path,
    candidates: Sequence[str],
    head: str,
    known: Sequence[str],
    guard: Callable[[Sequence[str]], list[str]],
) -> tuple[dict[str, str], Optional[Hold]]:
    """候補の今の中身を、公開してよいか検査する。通れば（パスごとの blob、None）、保留なら（空、保留）。

    作業ファイルは 1 回だけ、リンクをたどらずに読み、そのバイト列を先に検査する。clean フィルタには、Git LFS のように中身を別の
    ストアへ写してポインタを返すものがあり、フィルタを起動した後では、写った中身を検査も隔離もできないためである。通ったら、同じ
    バイト列に通常の `git add` と同じ変換（clean フィルタ・改行・属性）を当て（`_converted`）、中身が変わった文書は変換後も検査する。共有のストアへ書くのは通った後だけである（保留した値を、作業場所の外に残さない）。
    """
    if not candidates:
        return {}, None
    if any("\n" in path for path in candidates):
        raise drive.Precondition("改行を含む名前の文書は、公開前の検査にかけられない")
    found = g.run("rev-parse", "--path-format=absolute", "--show-toplevel", "--git-path", "objects")
    root, shared = (Path(line) for line in found.removesuffix("\n").rsplit("\n", 1))
    top = replace(g, cwd=root)
    with worker_paths.open_resolved(root) as wd:
        raw = {path: _regular_bytes(wd, path) for path in candidates}
    before = dict(zip(candidates, top.blobs(*(f"{head}:{path}" for path in candidates)), strict=True))
    hold = _held_by_checks({path: _lf(data) for path, data in raw.items()}, before, known, guard)
    if hold is not None:
        return {}, hold
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="public-check-", dir=scratch.resolve()) as tmp:
        made = _converted(top, shared, Path(tmp), raw)
        changed = {path: data for path, (_, data) in made.items() if _lf(data) != _lf(raw[path])}
        hold = _held_by_checks(changed, before, known, guard) if changed else None
        if hold is not None:
            return {}, hold
        contents = [made[path][1] if path in made else data for path, data in raw.items()]
        ids = dict(zip(raw, drive.written_blobs(top, _written_files(Path(tmp, "files"), contents), "--no-filters"), strict=True))
        if any(ids[path] != blob for path, (blob, _) in made.items()):
            raise drive.Precondition("検査した中身と同じ blob を書けなかった。もう一度打つ")
        return ids, None
