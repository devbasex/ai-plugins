"""移行の 2 つ目のコミット（参照の書き換え）と、その手元への反映（#5300 の決定 3。詳細設計の issues_cmd の commit_moves・apply_moves）。

1 つ目のコミット（名前の変更だけ）のツリーから、用語集の `pending_source`・用語集の設定の対象パス・`glossary.render` の生成先・
移動で指し先が変わる Markdown の相対リンクの書き換えを決め、それだけを載せるコミットを作る。期待する書き換えは
`expected_rewrites` の 1 か所で求め、作った直後の確かめ（`check_migration_commits`）も同じ関数で求め直して一致を見る。
利用者のインデックスと worktree には、元の中身のままのファイルだけへ書き換えを入れ、利用者の変更があるファイルは触らずに残す。
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.git import FULL_TREE, REGULAR_MODES, SURROGATE, Git
from ndf.domains.records import glossary, issues_decide
from ndf.domains.records import glossary_decide as gd
from ndf.domains.records.issues_files import file_bytes, relative_inside
from ndf.domains.records.issues_decide import GlossaryRef, MovedFile
from ndf.domains.records.issues_scan import ScanError

_REWRITE_MESSAGE = "Refactor: issues/ の文書を移した後の参照（用語集の保存元・対象パス・相対リンク）を新しいパスへ直す"
USER_CHANGED, SETTINGS_UNAPPROVED, WITH_SETTINGS = "user_changed", "settings_unapproved", "with_settings"
_NEW_FILE_MODE = REGULAR_MODES[0]

Pair = tuple[str, str]


@dataclasses.dataclass(frozen=True)
class Rewrite:
    """2 つ目のコミットで書き換えた 1 ファイル。`old` は 1 つ目のコミットの blob（無かったファイルは空）、`new` は書き換えた後の blob。"""

    mode: str
    old: str
    new: str


@dataclasses.dataclass(frozen=True)
class Migration:
    """書き換えを求める元。`head` は移行の前のコミット、`renamed` は名前の変更だけの 1 つ目のコミット、`pairs` は移動の組。

    `extra` は `pairs` のほかに用語集の参照を直す移したファイル（移し先の中身を同じと確かめ済み。移行の記録に残るので、
    求め直しても同じ値になる）。`linked` は `pairs` のほかに、追跡している文書の相対リンクの指し先を直す組（追跡していない文書の移動）。"""

    git: Git
    head: str
    renamed: str
    pairs: tuple[Pair, ...]
    extra: tuple[MovedFile, ...] = ()
    linked: tuple[Pair, ...] = ()


def scratch_index(git: Git, index: Path) -> Git:
    """利用者のインデックスの代わりに `index` を読み書きする git。"""
    return dataclasses.replace(git, env={"GIT_INDEX_FILE": str(index)})


def _json_bytes(data: Any) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _commit_files(git: Git, commit: str) -> dict[str, tuple[str, str]]:
    """コミットのツリーのファイルの パス → （モード, blob）。git の起動は 1 回。"""
    out: dict[str, tuple[str, str]] = {}
    for rec in git.run_bytes("ls-tree", "-r", "-z", FULL_TREE, commit).split(b"\0"):
        if b"\t" in rec:
            meta, path = rec.split(b"\t", 1)
            mode, kind, sha = meta.decode().split(" ")
            if kind == "blob":
                out[os.fsdecode(path)] = (mode, sha)
    return out


def _blob_map(git: Git, names: Mapping[str, str]) -> dict[str, bytes]:
    """名前 → `<コミット>:<パス>` の blob をまとめて読む（git の起動は 1 回）。無いものは含めない。"""
    keys = list(names)
    got = git.blobs(*(names[k] for k in keys)) if keys else []
    return {k: v for k, v in zip(keys, got) if v is not None}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _checked_rel(rel: str, what: str) -> str:
    if not relative_inside(rel):
        raise ScanError("precondition", f"{what} {rel!r} がリポジトリの中の相対パスでない。何も書かずに止める")
    return rel


def _loaded_json(data: Optional[bytes], what: str) -> Any:
    try:
        return json.loads(data or b"")
    except ValueError as exc:
        raise ScanError("precondition", f"{what}を JSON として読めない: {exc}") from None


def _settings_paths(parsed: Any) -> Optional[list[Any]]:
    check = parsed.get("check") if isinstance(parsed, dict) else None
    paths = check.get("paths") if isinstance(check, dict) else None
    return paths if isinstance(paths, list) else None


def _renewed_settings(parsed: Any) -> Optional[bytes]:
    """設定の対象パスの旧い形の glob を新しい形にした設定の中身。書き換えるものが無ければ None。"""
    paths = _settings_paths(parsed)
    if paths is None:
        return None
    renewed = issues_decide.new_globs(paths)
    return _json_bytes({**parsed, "check": {**parsed["check"], "paths": renewed}}) if renewed != paths else None


def _glossary_rewrites(m: Migration, tree: Mapping[str, tuple[str, str]], settings_rel: str, settings: bool) -> dict[str, bytes]:
    """用語集の保存元・生成先・設定の書き換え（パス → 後の中身）。設定か保存元がツリーに無ければ、その分は空。"""
    if settings_rel not in tree:
        return {}
    parsed = _loaded_json(_blob_map(m.git, {"s": f"{m.renamed}:{settings_rel}"}).get("s"), "用語集の設定")
    try:
        lay = glossary.layout_from_settings(parsed)
    except glossary.GlossaryError as exc:
        raise ScanError("precondition", f"用語集の設定を読めない: {exc}") from None
    renewed = _renewed_settings(parsed) if settings else None
    out: dict[str, bytes] = {settings_rel: renewed} if renewed is not None else {}
    source = _checked_rel(lay.source, "用語集の source")
    if source not in tree:
        return out
    names = {
        "g": f"{m.renamed}:{source}",
        **{f"h:{s}": f"{m.head}:{s}" for s, _ in m.pairs},
        **{f"r:{t}": f"{m.renamed}:{t}" for _, t in m.pairs},
    }
    blobs = _blob_map(m.git, names)
    g = _loaded_json(blobs.get("g"), "用語集")
    terms = g.get("terms") if isinstance(g, dict) else None
    if not isinstance(terms, list):
        return out
    refs = [
        GlossaryRef(str(t["term"]), t["pending_source"]) for t in terms if isinstance(t, dict) and isinstance(t.get("pending_source"), str)
    ]
    moved = [MovedFile(s, t, _sha(blobs[f"h:{s}"])) for s, t in m.pairs if f"h:{s}" in blobs] + list(m.extra)
    present = {t: _sha(blobs[f"r:{t}"]) for _, t in m.pairs if f"r:{t}" in blobs} | {e.target: e.sha256 for e in m.extra}
    new_paths = issues_decide.ref_rewrites(refs, moved, present)
    new_terms = [_moved_term(t, new_paths, {**{e.source: e.target for e in m.extra}, **dict(m.pairs)}) for t in terms]
    if new_terms == terms:
        return out
    new_g = {**g, "terms": new_terms}
    out[source] = _json_bytes(new_g)
    try:
        before, after = gd.render_files(g, lay), gd.render_files(new_g, lay)
    except gd.RenderError:
        return out  # 上限を超える用語集は生成先を作れない（`render --check` が別に知らせる）。保存元の書き換えだけを載せる
    out.update({_checked_rel(p, "用語集の生成先"): text.encode("utf-8") for p, text in after.items() if before.get(p) != text})
    return out


def untracked_source_rewrite(root: Path, git: Git, head: str, moved: Mapping[str, str]) -> Optional[tuple[str, bytes, bytes]]:
    """`HEAD` に無い用語集の SSOT の `pending_source` を `moved`（同じ文書と確かめた 旧いパス → 新しいパス）で直す書き換え
    （パス, 今の中身, 後の中身）。コミットに載らず承認ゲートで人に見えないので、書く前に人の承認が必要である（決定 3。C3）。

    SSOT が `HEAD` にある・読めない・直す参照が無いときは None。生成先の本文は `pending_source` を持たないので書き換えない。"""
    try:
        source = glossary.layout(root).source
        if not relative_inside(source) or git.tree_entries(head, source):
            return None
        data = file_bytes(root, source)
        g = json.loads(data) if data is not None else None
    except (glossary.GlossaryError, OSError, ValueError):  # noqa: NDF401 利用者の入力: 読めない設定と用語集は書き換えず、参照は残す行になる
        return None
    terms = g.get("terms") if isinstance(g, dict) else None
    if data is None or not isinstance(terms, list):
        return None
    new_terms = [
        {**t, "pending_source": moved[t["pending_source"]]}
        if isinstance(t, dict) and isinstance(t.get("pending_source"), str) and t["pending_source"] in moved
        else t
        for t in terms
    ]
    return (source, data, _json_bytes({**g, "terms": new_terms})) if new_terms != terms else None


def _moved_term(term: Any, new_paths: Mapping[str, str], by_source: Mapping[str, str]) -> Any:
    """語の `pending_source` を、同じ文書だと確かめた移し先へ書き換えた語（当たらなければ元のまま）。"""
    if not isinstance(term, dict):
        return term
    old = term.get("pending_source")
    if not isinstance(old, str) or old not in by_source or new_paths.get(str(term.get("term"))) != by_source[old]:
        return term
    return {**term, "pending_source": by_source[old]}


def expected_rewrites(m: Migration, *, settings: bool, settings_rel: str) -> dict[str, bytes]:
    """1 つ目のコミットと移動の組から、2 つ目のコミットで書き換えるファイル（パス → 後の中身）を求める。

    書き先がツリーでシンボリックリンクなど通常のファイルでなければ `ScanError`（`precondition`。何も書かない）。"""
    tree = _commit_files(m.git, m.renamed)
    out = _glossary_rewrites(m, tree, settings_rel, settings)
    docs = _blob_map(m.git, {p: f"{m.renamed}:{p}" for p, (mode, _) in tree.items() if p.endswith(".md") and mode in REGULAR_MODES})
    # UTF-8 でないバイトも、リンクの外はそのまま往復させる
    texts = {p: body.decode("utf-8", SURROGATE) for p, body in docs.items()}
    existing = set(_commit_files(m.git, m.head)) | {s for s, _ in m.linked}
    for path, text in issues_decide.link_rewrites(texts, (*m.pairs, *m.linked), existing).items():
        out.setdefault(path, text.encode("utf-8", SURROGATE))
    odd = sorted(p for p in out if p in tree and tree[p][0] not in REGULAR_MODES)
    if odd:
        raise ScanError("precondition", f"書き換える {', '.join(odd)} が通常のファイルでない（シンボリックリンクなど）。何も書かずに止める")
    return out


def _write_tree(m: Migration, files: Mapping[str, bytes]) -> tuple[str, dict[str, Rewrite]]:
    """1 つ目のコミットのツリーに `files` を置いたツリーを、利用者のインデックスを使わずに作る。（ツリー, 書き換えたファイル）を返す。"""
    paths = sorted(files)
    modes = _commit_files(m.git, m.renamed)
    with tempfile.TemporaryDirectory() as td:
        bodies = []
        for i, path in enumerate(paths):
            body = Path(td) / f"body-{i}"
            body.write_bytes(files[path])
            bodies.append(str(body))
        blobs = m.git.run_bytes("hash-object", "-w", "--stdin-paths", stdin="\n".join(bodies).encode()).decode().split() if paths else []
        rewrites = {p: Rewrite(*(modes[p] if p in modes else (_NEW_FILE_MODE, "")), blob) for p, blob in zip(paths, blobs)}
        scratch = scratch_index(m.git, Path(td) / "index")
        scratch.run_bytes("read-tree", m.renamed)
        info = b"".join(f"{rw.mode} {rw.new}\t{p}\0".encode() for p, rw in rewrites.items())
        if info:
            scratch.run_bytes("update-index", "-z", "--add", "--index-info", stdin=info)
        return scratch.run_bytes("write-tree").decode().strip(), rewrites


def commit_rewrites(m: Migration, *, settings: bool, settings_rel: str) -> tuple[str, dict[str, Rewrite]]:
    """1 つ目のコミットの上に、参照の書き換えだけのコミットを作る。書き換えが無ければ 1 つ目のコミットをそのまま返す。ブランチは進めない。"""
    files = expected_rewrites(m, settings=settings, settings_rel=settings_rel)
    if not files:
        return m.renamed, {}
    tree, rewrites = _write_tree(m, files)
    return m.git.run_bytes("commit-tree", tree, "-p", m.renamed, "-m", _REWRITE_MESSAGE).decode().strip(), rewrites


def check_migration_commits(m: Migration, commit: str, *, settings: bool, settings_rel: str) -> list[str]:
    """2 つ目のコミット `commit` を、1 つ目のツリーと移動の組から求め直した書き換えと照らし、外れた点を返す（一致すれば空）。

    書き換えの許可範囲を許すだけでなく、期待するツリーとの一致を見る（無関係なリンク先や生成文書の変更を通さない）。"""
    files = expected_rewrites(m, settings=settings, settings_rel=settings_rel)
    if commit == m.renamed:
        return [f"書き換えるはずのファイルがコミットに無い: {', '.join(sorted(files))}"] if files else []
    if m.git.run("rev-parse", f"{commit}^@").split() != [m.renamed]:
        return [f"{commit} の親が 1 つ目のコミット {m.renamed} だけでない"]
    expected, _ = _write_tree(m, files)
    actual = m.git.run("rev-parse", f"{commit}^{{tree}}").strip()
    if expected == actual:
        return []
    differ = m.git.diff_between(expected, actual, "--name-only", "-z").split("\0")
    return [f"期待する書き換えと違う: {p}" for p in differ if p]


# --- 手元への反映 --------------------------------------------------------------------------------------------


def _index_blobs(git: Git, paths: Sequence[str]) -> dict[str, tuple[str, str, str]]:
    """利用者のインデックスの `paths` の パス → （モード, blob, ステージ）。"""
    out: dict[str, tuple[str, str, str]] = {}
    if not paths:
        return out
    raw = git.run_bytes("ls-files", "-s", "-z", "--", *(f":(literal){p}" for p in paths))
    for rec in raw.split(b"\0"):
        if b"\t" in rec:
            meta, path = rec.split(b"\t", 1)
            mode, sha, stage = meta.decode().split(" ")
            out[os.fsdecode(path)] = (mode, sha, stage)
    return out


def _index_line(path: str, rw: Rewrite, got: Optional[tuple[str, str, str]]) -> Optional[bytes]:
    """インデックスへ当てる 1 行。既に書き換えた後なら空、利用者の変更があれば None。書き換えた後が無ければエントリを消す行。"""
    if (got is None and not rw.new) or (got is not None and got[1] == rw.new and got[2] == "0"):
        return b""
    if (got is None and not rw.old) or (got is not None and got[1] == rw.old and got[2] == "0"):
        entry = f"{rw.mode} {rw.new}" if rw.new else f"0 {'0' * len(rw.old)}"
        return f"{entry}\t{path}\0".encode()
    return None


def reflect_index(git: Git, rewrites: Mapping[str, Rewrite], publish: Callable[[Path, bytes, bytes], None]) -> list[dict[str, str]]:
    """利用者のインデックスで、エントリが 1 つ目のコミットの blob のままのファイルだけを書き換えた後の blob にする。

    既に書き換えた後の blob のエントリは何もしない（もう一度実行しても重ねない）。利用者がステージした別の中身・追跡から外した
    ファイル・未解決の競合は触らずに `user_changed` で返す。`publish` は `index.lock` を取って読んだときのままなら置く関数。"""
    entries = _index_blobs(git, sorted(rewrites))
    lines = {p: _index_line(p, rw, entries.get(p)) for p, rw in sorted(rewrites.items())}
    info = b"".join(line for line in lines.values() if line)
    if info:
        update_user_index(git, info, publish)
    return [{"path": p, "reason": USER_CHANGED} for p, line in lines.items() if line is None]


def write_blobs(git: Git, bodies: Sequence[bytes]) -> list[str]:
    """本文をオブジェクトとして書き、blob の ID を返す（もう一度実行しても同じ本文を書けるように、移す前に書く）。"""
    if not bodies:
        return []
    with tempfile.TemporaryDirectory() as td:
        names = []
        for i, body in enumerate(bodies):
            path = Path(td) / f"body-{i}"
            path.write_bytes(body)
            names.append(str(path))
        return git.run_bytes("hash-object", "-w", "--stdin-paths", stdin="\n".join(names).encode()).decode().split()


def user_index(git: Git) -> Path:
    """利用者のインデックスのファイルの絶対パス。"""
    return Path(git.run("rev-parse", "--path-format=absolute", "--git-path", "index").strip())


def update_user_index(git: Git, info: bytes, publish: Callable[[Path, bytes, bytes], None], before: Optional[bytes] = None) -> None:
    """利用者のインデックスに `update-index --index-info` の行 `info` を当てる。読んだ中身（`before`。無ければここで読む）の写しへ当て、
    `publish` が `index.lock` を取って読んだときのままのときだけ置く（利用者のインデックスを直接書き換えない）。"""
    index = user_index(git)
    held = index.read_bytes() if before is None else before
    scratch_path = index.with_name(f"{index.name}.ndf-migrate.{os.getpid()}")
    try:
        scratch_path.write_bytes(held)
        scratch_index(git, scratch_path).run_bytes("update-index", "-z", "--add", "--index-info", stdin=info)
        publish(index, held, scratch_path.read_bytes())
    finally:
        scratch_path.unlink(missing_ok=True)


def reverted(rewrites: Mapping[str, Rewrite]) -> dict[str, Rewrite]:
    """書き換えを逆に当てる組（戻しで、インデックスの書き換えを 1 つ目のコミットの blob へ戻す）。"""
    return {p: Rewrite(rw.mode, rw.new, rw.old) for p, rw in rewrites.items()}


def write_over(path: Path, body: bytes) -> None:
    """同じディレクトリの一時のファイルに書いてから名前を変えて置き換える（モードは元のファイルのまま）。"""
    mode = path.stat().st_mode & 0o7777
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.ndf-refs.")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(body)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _reflect_file(target: Path, rw: Rewrite, old: Optional[bytes], new: bytes) -> bool:
    """worktree の 1 ファイルへ書き換えを入れる。入れた・入れ終えていれば真、利用者の変更があって触らなければ偽。"""
    if not os.path.lexists(target):
        if rw.old:
            return False  # 利用者が消した
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(new)
        return True
    if target.is_symlink() or not target.is_file():
        return False
    here = target.read_bytes()
    if here == new:
        return True
    if old is None or here != old:
        return False
    write_over(target, new)
    return True


def reflect_worktree(root: Path, git: Git, commits: tuple[str, str], rewrites: Mapping[str, Rewrite]) -> list[dict[str, str]]:
    """worktree で、1 つ目のコミットの中身のままのファイルだけを書き換えた後の中身にする。

    既に書き換えた後の中身なら何もしない。利用者が編集した・消した・シンボリックリンクなどに置き換えたファイルは触らずに
    `user_changed` で返す（無かった生成先は作る）。中身は blob のバイト列で比べ、改行を変換した worktree のファイルも利用者の
    変更として残す（推測で書き換えない）。"""
    renamed, commit = commits
    names = {**{f"n:{p}": f"{commit}:{p}" for p in rewrites}, **{f"o:{p}": f"{renamed}:{p}" for p, rw in rewrites.items() if rw.old}}
    blobs = _blob_map(git, names)
    resolved = root.resolve()
    left: list[dict[str, str]] = []
    for path, rw in sorted(rewrites.items()):
        new = blobs.get(f"n:{path}")
        if new is None:
            raise ScanError("precondition", f"書き換えた後の {path} をコミット {commit} から読めない")
        target = root / path
        inside = target.parent.resolve().is_relative_to(resolved)
        if not (inside and _reflect_file(target, rw, blobs.get(f"o:{path}"), new)):
            left.append({"path": path, "reason": USER_CHANGED})
    return left


def _settings_at(git: Git, head: str, settings_rel: str) -> Optional[bytes]:
    return _blob_map(git, {"s": f"{head}:{settings_rel}"}).get("s")


def settings_sha(git: Git, head: str, settings_rel: str) -> Optional[str]:
    """`head` のバージョンの設定の SHA-256（承認した「書き換える前」と照らす値）。無ければ None。"""
    got = _settings_at(git, head, settings_rel)
    return _sha(got) if got is not None else None


def legacy_globs_in(git: Git, head: str, settings_rel: str) -> bool:
    """`head` のバージョンの設定の対象パスに、移行が新しい形へ置き換える旧い形の glob があるか。設定が無ければ偽。"""
    got = _settings_at(git, head, settings_rel)
    return got is not None and renewed(got) is not None


def renewed(data: bytes) -> Optional[bytes]:
    """設定の中身の対象パスの旧い形の glob を新しい形にした中身（2 つ目のコミットと同じ書き方）。書き換えるものが無ければ None。"""
    return _renewed_settings(_loaded_json(data, "用語集の設定"))


@dataclasses.dataclass(frozen=True)
class SettingsPlan:
    """設定の対象パスの書き換えの決め方。`commit` は 2 つ目のコミットに載せる（追跡している設定）、`write` はworktreeの
    追跡していない設定を書き換える中身（書き換える前の SHA-256, 後の中身）、`rows` は書き換えずに残す行。"""

    commit: bool = False
    write: Optional[tuple[str, bytes]] = None
    rows: tuple[dict[str, str], ...] = ()


def settings_plan(
    root: Path, head: str, *, in_main: bool, with_settings: bool, gate: bool, approved: Optional[Callable[[Path, str], bool]]
) -> SettingsPlan:
    """設定 `.ndf/glossary.json` の対象パスの旧い形の glob を、どう書き換えるかを決める（決定 3。分類と書く直前の確かめで同じ条件）。

    `HEAD` にある設定は 2 つ目のコミットで書き換える。`gate`（スプリントの PR の承認ゲートで人が差分を見ると確かめられた）なら
    個別の承認なしで、そうでなければ操作 `settings` の一覧への今の承認と `HEAD` のバージョンの SHA-256 が合うときだけ。メインディレクトリでは
    コミットを作らないので扱わない。`HEAD` に無い設定（追跡していない設定）は、承認とworktreeのバージョンの SHA-256 が合うときだけ書き換える
    （`gate` は使わない）。書き換えてよいのに `with_settings` が無ければ `with_settings`、承認が無ければ `settings_unapproved` の行で残す。"""
    rel = settings_rel_of(root)
    at_head = _settings_at(Git(root), head, rel)
    tracked = at_head is not None
    data = at_head if tracked else _plain_file(root, rel)
    if data is None or renewed(data) is None or (tracked and in_main):
        return SettingsPlan()
    ready = (tracked and gate) or (approved is not None and approved(root, _sha(data)))
    if not ready:
        return SettingsPlan(rows=({"path": rel, "reason": SETTINGS_UNAPPROVED},))
    if not with_settings:
        return SettingsPlan(rows=({"path": rel, "reason": WITH_SETTINGS},))
    return SettingsPlan(commit=True) if tracked else SettingsPlan(write=(_sha(data), _renewed_or_fail(data)))


def _renewed_or_fail(data: bytes) -> bytes:
    got = renewed(data)
    if got is None:
        raise ScanError("precondition", "用語集の設定に書き換える旧い形の glob が無い")
    return got


def settings_rel_of(root: Path) -> str:
    return glossary.settings_file(root).relative_to(root).as_posix()


def _plain_file(root: Path, rel: str) -> Optional[bytes]:
    return file_bytes(root, rel)


def write_settings(root: Path, git: Git, plan: SettingsPlan) -> list[dict[str, str]]:
    """追跡していない設定を、書く直前に今の中身の SHA-256 が承認した「書き換える前」と同じと確かめてから書き換える。

    違えば書かずに `settings_unapproved` で残す。インデックスにステージしたバージョン（`HEAD` に無い追加）は、承認したバージョンと同じ中身のとき
    だけ書き換えた後の blob にし、違えば触らずに `user_changed` で残す。"""
    assert plan.write is not None
    rel = settings_rel_of(root)
    before, after = plan.write
    data = _plain_file(root, rel)
    if data is None or _sha(data) != before:
        return [{"path": rel, "reason": SETTINGS_UNAPPROVED}]
    entries = _index_blobs(git, [rel])
    staged = entries.get(rel)
    write_over(root / rel, after)
    if staged is None:
        return []
    old_blob, blob = write_blobs(git, [data, after])
    if staged[1] != old_blob or staged[2] != "0":
        return [{"path": rel, "reason": USER_CHANGED}]
    git.run("update-index", "--cacheinfo", f"{staged[0]},{blob},{rel}")
    return []
