"""移行の 2 つ目のコミット（参照の書き換え）と、その手元への反映（#5300 の決定 3。詳細設計の issues_cmd の commit_moves・apply_moves）。

1 つ目のコミット（名前の変更だけ）のツリーから、用語集の `pending_source`・用語集の設定の対象パス・`glossary.render` の生成先・
移動で指し先が変わる Markdown の相対リンクの書き換えを決め、それだけを載せるコミットを作る。期待する書き換えは
`expected_rewrites` の 1 か所で求め、作った直後の確かめ（`check_migration_commits`）も同じ関数で求め直して一致を見る。
利用者のインデックスと worktree には、元の中身のままのファイルだけへ書き換えを入れ、利用者の変更があるファイルは触らずに残す。
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import os
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import markdown
from ndf.adapters.git import FULL_TREE, REGULAR_MODES, SURROGATE, Git
from ndf.domains.records import glossary, issues_decide
from ndf.domains.records import glossary_decide as gd
from ndf.domains.records.issues_files import file_bytes, relative_inside
from ndf.domains.records.issues_replace import replace_verified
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
    if m.pairs or m.linked:  # 移す組が無ければ（設定だけの書き換え）リンクを直す文書は無いので、Markdown を読まない
        out.update({p: body for p, body in _link_rewrites(m, tree).items() if p not in out})
    odd = sorted(p for p in out if p in tree and tree[p][0] not in REGULAR_MODES)
    if odd:
        raise ScanError("precondition", f"書き換える {', '.join(odd)} が通常のファイルでない（シンボリックリンクなど）。何も書かずに止める")
    return out


def _link_rewrites(m: Migration, tree: Mapping[str, tuple[str, str]]) -> dict[str, bytes]:
    """1 つ目のコミットの Markdown のうち、移動の組で相対リンクを直す文書の パス → 後の中身。"""
    docs = _blob_map(m.git, {p: f"{m.renamed}:{p}" for p, (mode, _) in tree.items() if p.endswith(".md") and mode in REGULAR_MODES})
    # UTF-8 でないバイトも、リンクの外はそのまま往復させる
    texts = {p: body.decode("utf-8", SURROGATE) for p, body in docs.items()}
    got = issues_decide.link_rewrites(texts, (*m.pairs, *m.linked), _link_existing(m), code_lines=markdown.code_lines)
    return {p: text.encode("utf-8", SURROGATE) for p, text in got.items()}


def _link_existing(m: Migration) -> set[str]:
    """リンクの指し先として解決できる、移す前のファイル（移行の前のコミットのツリーと、追跡していない文書の移し元）。"""
    return set(_commit_files(m.git, m.head)) | {s for s, _ in m.linked}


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
    return _tree_faults(m, files, commit)


def raw_diff(git: Git, old: str, new: str) -> list[tuple[str, str, tuple[str, str], tuple[str, str]]]:
    """2 つのコミットの差分（名前の変更を検出しない）の（状態, パス, 前の（モード, blob）, 後の（モード, blob））。"""
    raw = git.diff_between(old, new, "--raw", "-z", "--no-renames", "--no-abbrev").split("\0")
    out = []
    for meta, path in zip(raw[0::2], raw[1::2]):
        old_mode, new_mode, old_sha, new_sha, status = meta.lstrip(":").split(" ")
        out.append((status, path, (old_mode, old_sha), (new_mode, new_sha)))
    return out


def _tree_faults(m: Migration, files: Mapping[str, bytes], commit: str) -> list[str]:
    """`commit` の 1 つ目のコミットからの差分が、`files` を置いた差分と同じかを、オブジェクトを書かずに照らす（`--dry-run` でも使う）。

    期待する blob の ID は `hash-object`（`-w` なし）で求め、実際の差分は `diff-tree` の各エントリのモードと blob で見る。"""
    paths = sorted(files)
    modes = _commit_files(m.git, m.renamed)
    expected: dict[str, tuple[str, str]] = {}
    for path, blob in zip(paths, blob_ids(m.git, [files[p] for p in paths], write=False)):
        mode, old = modes[path] if path in modes else (_NEW_FILE_MODE, "")
        if blob != old:
            expected[path] = (mode, blob)
    actual = {path: ("", "") if status == "D" else after for status, path, _, after in raw_diff(m.git, m.renamed, commit)}
    return [f"期待する書き換えと違う: {p}" for p in sorted(set(expected) | set(actual)) if expected.get(p) != actual.get(p)]


# --- 手元への反映 --------------------------------------------------------------------------------------------

Publish = Callable[[Path, bytes, bytes], None]
# 利用者のバージョンの中身を、コミットの書き換えと同じ規則で直す関数（パス, 1 つ目のコミットの中身, 書き換えた後の中身, 利用者のバージョンの中身 →
# 直した中身。同じ規則で直せないファイルなら None）
Relink = Callable[[str, bytes, bytes, bytes], Optional[bytes]]


@dataclasses.dataclass(frozen=True)
class IndexSnapshot:
    """利用者のインデックスを読んだときの中身（`before`）と、その写しを読み書きする git。

    エントリの照らし合わせも書き換えも写しの上で行い、`publish` で読んだときのままのときだけ置く。照らしたバージョンと置くバージョンが同じに
    なるので、照らした後に利用者がステージした変更を上書きしない。"""

    index: Path
    before: bytes
    path: Path
    git: Git

    def entries(self, paths: Sequence[str]) -> dict[str, tuple[str, str, str]]:
        """写しの `paths` の パス → （モード, blob, ステージ）。"""
        return _index_blobs(self.git, paths)

    def apply(self, info: bytes, publish: Publish) -> None:
        """写しに `update-index --index-info` の行 `info` を当て、読んだときのままなら利用者のインデックスへ置く。"""
        self.git.run_bytes("update-index", "-z", "--add", "--index-info", stdin=info)
        publish(self.index, self.before, self.path.read_bytes())


@contextlib.contextmanager
def index_snapshot(git: Git) -> Iterator[IndexSnapshot]:
    """利用者のインデックスを 1 回だけ読み、その写しを読み書きする `IndexSnapshot`。抜けるときに写しを消す。"""
    index = user_index(git)
    before = index.read_bytes()
    scratch_path = index.with_name(f"{index.name}.ndf-migrate.{os.getpid()}")
    try:
        scratch_path.write_bytes(before)
        yield IndexSnapshot(index, before, scratch_path, scratch_index(git, scratch_path))
    finally:
        scratch_path.unlink(missing_ok=True)


def _index_blobs(git: Git, paths: Sequence[str]) -> dict[str, tuple[str, str, str]]:
    """インデックスの `paths` の パス → （モード, blob, ステージ）。"""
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


def reflect_index(git: Git, rewrites: Mapping[str, Rewrite], publish: Publish, relink: Optional[Relink] = None) -> list[dict[str, str]]:
    """利用者のインデックスで、エントリが 1 つ目のコミットの blob のままのファイルを書き換えた後の blob にする。

    既に書き換えた後の blob のエントリは何もしない（もう一度実行しても重ねない）。利用者がステージした別の中身は、`relink` が
    同じ規則で直せる（相対リンクと用語集の `pending_source` だけの書き換え）ときは、そのステージしたバージョンの旧い値の残る箇所だけを直す。
    直せないもの・追跡から外したファイル・未解決の競合は触らずに `user_changed` で返す。エントリは 1 回だけ読んだ写しで照らし、
    同じ写しへ書いて読んだときのままのときだけ置く（`index_snapshot`）。"""
    if not rewrites:
        return []
    with index_snapshot(git) as snap:
        entries = snap.entries(sorted(rewrites))
        lines = {p: _index_line(p, rw, entries.get(p)) for p, rw in sorted(rewrites.items())}
        if relink is not None:
            lines.update(_relinked_lines(git, rewrites, entries, [p for p, line in lines.items() if line is None], relink))
        info = b"".join(line for line in lines.values() if line)
        if info:
            snap.apply(info, publish)
    return [{"path": p, "reason": USER_CHANGED} for p, line in lines.items() if line is None]


def _relinked_lines(
    git: Git,
    rewrites: Mapping[str, Rewrite],
    entries: Mapping[str, tuple[str, str, str]],
    paths: Sequence[str],
    relink: Relink,
) -> dict[str, Optional[bytes]]:
    """利用者がステージした別のバージョンを `relink` で直すインデックスの行（直せない・旧い値が残っていなければ None）。blob は 1 回で読み書きする。"""
    wanted = [p for p in paths if p in entries and entries[p][2] == "0" and rewrites[p].old and rewrites[p].new]
    if not wanted:
        return {}
    got = git.blobs(*(sha for p in wanted for sha in (rewrites[p].old, rewrites[p].new, entries[p][1])))
    fixed: dict[str, bytes] = {}
    for i, p in enumerate(wanted):
        old, new, here = got[3 * i : 3 * i + 3]
        cand = relink(p, old, new, here) if old is not None and new is not None and here is not None else None
        if cand is not None and cand != here:  # 旧い値が残っていなければ直さずに `user_changed` で返す
            fixed[p] = cand
    blobs = dict(zip(fixed, write_blobs(git, list(fixed.values()))))
    out: dict[str, Optional[bytes]] = {p: None for p in wanted if p not in fixed}
    out.update({p: f"{entries[p][0]} {blobs[p]}\t{p}\0".encode() for p in blobs})
    return out


def write_blobs(git: Git, bodies: Sequence[bytes]) -> list[str]:
    """本文をオブジェクトとして書き、blob の ID を返す（もう一度実行しても同じ本文を書けるように、移す前に書く）。"""
    return blob_ids(git, bodies, write=True)


def blob_ids(git: Git, bodies: Sequence[bytes], *, write: bool, filters: bool = True) -> list[str]:
    """本文の blob の ID を、git の 1 回の起動でまとめて求める。`write` のときだけオブジェクトとして書く（`--dry-run` では書かない）。
    `filters` が偽ならパスごとのフィルターも改行の変換も当てず、本文のバイト列をそのまま blob にする。"""
    if not bodies:
        return []
    with tempfile.TemporaryDirectory() as td:
        names = []
        for i, body in enumerate(bodies):
            path = Path(td) / f"body-{i}"
            path.write_bytes(body)
            names.append(str(path))
        flags = (*(("-w",) if write else ()), *(() if filters else ("--no-filters",)))
        return git.run_bytes("hash-object", *flags, "--stdin-paths", stdin="\n".join(names).encode()).decode().split()


def user_index(git: Git) -> Path:
    """利用者のインデックスのファイルの絶対パス。"""
    return Path(git.run("rev-parse", "--path-format=absolute", "--git-path", "index").strip())


def reverted(rewrites: Mapping[str, Rewrite]) -> dict[str, Rewrite]:
    """書き換えを逆に当てる組（戻しで、インデックスの書き換えを 1 つ目のコミットの blob へ戻す）。"""
    return {p: Rewrite(rw.mode, rw.new, rw.old) for p, rw in rewrites.items()}


def relinker(m: Migration) -> Relink:
    """利用者のバージョン（インデックスか worktree の、コミットと違う中身）を、コミットと同じ規則で直す関数。

    コミットの書き換えが相対リンクだけ（Markdown）か、用語集の `pending_source` だけ（JSON）のファイルに限り、利用者のバージョンの旧い値の
    残る箇所を直す。どちらの規則で 1 つ目のコミットの中身を直してもコミットの中身にならないファイル（設定の対象パス・用語集の生成先）は
    None（利用者のバージョンを触らない。設定は個別の承認の値とファイル全体で照らす）。"""
    pairs = (*m.pairs, *m.linked)
    existing: list[set[str]] = []

    def links(path: str, body: bytes) -> bytes:
        if not existing:
            existing.append(_link_existing(m))
        text = body.decode("utf-8", SURROGATE)
        got = issues_decide.link_rewrites({path: text}, pairs, existing[0], code_lines=markdown.code_lines)
        return got[path].encode("utf-8", SURROGATE) if path in got else body

    def relink(path: str, old: bytes, new: bytes, here: bytes) -> Optional[bytes]:
        if path.endswith(".md") and links(path, old) == new:
            return links(path, here)
        moved = _pending_moves(old, new)
        if moved and _repointed(old, moved) == new:
            return _repointed(here, moved)
        return None

    return relink


def _terms_of(body: bytes) -> Optional[tuple[dict[str, Any], list[Any]]]:
    try:
        g = json.loads(body)
    except ValueError:  # noqa: NDF401 利用者の入力: JSON として読めない利用者のバージョンは書き換えず、利用者の変更として残す
        return None
    terms = g.get("terms") if isinstance(g, dict) else None
    return (g, terms) if isinstance(terms, list) else None


def _pending_moves(old: bytes, new: bytes) -> dict[str, str]:
    """用語集の 2 つのバージョンの、語ごとの `pending_source` の書き換え（旧い値 → 新しい値）。読めなければ空。"""
    a, b = _terms_of(old), _terms_of(new)
    if a is None or b is None or len(a[1]) != len(b[1]):
        return {}
    out: dict[str, str] = {}
    for x, y in zip(a[1], b[1]):
        px = x.get("pending_source") if isinstance(x, dict) else None
        py = y.get("pending_source") if isinstance(y, dict) else None
        if isinstance(px, str) and isinstance(py, str) and px != py:
            out[px] = py
    return out


def _repointed(body: bytes, moved: Mapping[str, str]) -> Optional[bytes]:
    """用語集の `pending_source` のうち `moved` の旧い値だけを新しい値にした中身。直すものが無ければ元のまま、読めなければ None。"""
    got = _terms_of(body)
    if got is None:
        return None
    g, terms = got
    new_terms = [
        {**t, "pending_source": moved[t["pending_source"]]}
        if isinstance(t, dict) and isinstance(t.get("pending_source"), str) and t["pending_source"] in moved
        else t
        for t in terms
    ]
    return _json_bytes({**g, "terms": new_terms}) if new_terms != terms else body


def source_changes(before: bytes, after: bytes) -> list[dict[str, Any]]:
    """用語集の SSOT の書き換えで変わる語ごとの `pending_source`（承認する人に見せる）。"""
    old, new = json.loads(before)["terms"], json.loads(after)["terms"]  # 書き換えを求めた側が、どちらも語の並びと確かめている
    return [
        {"term": a.get("term"), "before": a.get("pending_source"), "after": b.get("pending_source")}
        for a, b in zip(old, new)
        if isinstance(a, dict) and isinstance(b, dict) and a.get("pending_source") != b.get("pending_source")
    ]


def _reflect_file(root: Path, path: str, rw: Rewrite, old: Optional[bytes], new: bytes, relink: Optional[Relink]) -> bool:
    """worktree の 1 ファイルへ書き換えを入れる。入れた・入れ終えていれば真、利用者の変更があって触らなければ偽。

    書く直前に、確かめた中身のファイルのままかを見てから置き換える（`replace_verified`。途中のリンクはたどらない）。"""
    here = file_bytes(root, path)
    if here is None:
        # 無い（利用者が消した・まだ無い生成先）か、リンクなど通常のファイルでない。無かった生成先だけを作る
        return not rw.old and replace_verified(root, path, None, new)
    if here == new:
        return True
    if old is not None and here == old:
        return replace_verified(root, path, _sha(old), new)
    cand = relink(path, old, new, here) if relink is not None and old is not None else None
    # 旧い値が残っていない（直す箇所が無い）利用者のバージョンは触らずに `user_changed` で返す（詳細設計の「参照のファイルの反映」）
    return cand is not None and cand != here and replace_verified(root, path, _sha(here), cand)


def reflect_worktree(
    root: Path, git: Git, commits: tuple[str, str], rewrites: Mapping[str, Rewrite], relink: Optional[Relink] = None
) -> list[dict[str, str]]:
    """worktree で、1 つ目のコミットの中身のままのファイルを書き換えた後の中身にする。

    既に書き換えた後の中身なら何もしない。利用者が編集したファイルは、`relink` が同じ規則で直せるときだけ、そのバージョンの旧い値の
    残る箇所を直す。直せない・消した・シンボリックリンクなどに置き換えたファイルは触らずに `user_changed` で返す（無かった生成先は
    作る）。中身は blob のバイト列で比べ、改行を変換した worktree のファイルも利用者の変更として扱う（推測で書き換えない）。"""
    renamed, commit = commits
    names = {**{f"n:{p}": f"{commit}:{p}" for p in rewrites}, **{f"o:{p}": f"{renamed}:{p}" for p, rw in rewrites.items() if rw.old}}
    blobs = _blob_map(git, names)
    left: list[dict[str, str]] = []
    for path, rw in sorted(rewrites.items()):
        new = blobs.get(f"n:{path}")
        if new is None:
            raise ScanError("precondition", f"書き換えた後の {path} をコミット {commit} から読めない")
        if not _reflect_file(root, path, rw, blobs.get(f"o:{path}"), new, relink):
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
    追跡していない設定を書き換える中身（書き換える前の SHA-256, 後の中身）、`rows` は書き換えずに残す行。`approval` は書いてよい
    根拠にした操作 `settings` の一覧の行（一覧の識別子, 一覧のファイルの SHA-256, 行の番号）で、承認ゲートを根拠にしたときは None。
    呼び手は書き終えるまで、この行を拒否の記録と排他して今の承認を確かめ直す。"""

    commit: bool = False
    write: Optional[tuple[str, bytes]] = None
    rows: tuple[dict[str, str], ...] = ()
    approval: Optional[tuple[str, str, int]] = None


def unapproved_plan(rel: str) -> SettingsPlan:
    """承認を確かめられず、設定を書き換えずに `settings_unapproved` の行で残す計画。"""
    return SettingsPlan(rows=({"path": rel, "reason": SETTINGS_UNAPPROVED},))


def settings_plan(
    root: Path,
    head: str,
    *,
    in_main: bool,
    with_settings: bool,
    gate: bool,
    approved: Optional[Callable[[Path, str], Optional[tuple[str, str, int]]]],
) -> SettingsPlan:
    """設定 `.ndf/glossary.json` の対象パスの旧い形の glob を、どう書き換えるかを決める（決定 3。分類と書く直前の確かめで同じ条件）。

    `HEAD` にある設定は 2 つ目のコミットで書き換える。`gate`（スプリントの PR の承認ゲートで人が差分を見ると確かめられた）なら
    個別の承認なしで、そうでなければ操作 `settings` の一覧への今の承認と `HEAD` のバージョンの SHA-256 が合うときだけ。メインディレクトリでは
    コミットを作らないので扱わない。`HEAD` に無い設定（追跡していない設定）は、承認とworktreeのバージョンの SHA-256 が合うときだけ書き換える
    （`gate` は使わない）。書き換えてよいのに `with_settings` が無ければ `with_settings`、承認が無ければ `settings_unapproved` の行で残す。
    `approved` は今の承認がある一覧の行を返す関数で、その行を計画の `approval` に載せる（書く直前に呼び手が排他して確かめ直す）。"""
    rel = settings_rel_of(root)
    at_head = _settings_at(Git(root), head, rel)
    tracked = at_head is not None
    data = at_head if tracked else _plain_file(root, rel)
    if data is None or renewed(data) is None or (tracked and in_main):
        return SettingsPlan()
    by_gate = tracked and gate
    approval = approved(root, _sha(data)) if not by_gate and approved is not None else None
    if not by_gate and approval is None:
        return unapproved_plan(rel)
    if not with_settings:
        return SettingsPlan(rows=({"path": rel, "reason": WITH_SETTINGS},))
    if tracked:
        return SettingsPlan(commit=True, approval=approval)
    return SettingsPlan(write=(_sha(data), _renewed_or_fail(data)), approval=approval)


def _renewed_or_fail(data: bytes) -> bytes:
    got = renewed(data)
    if got is None:
        raise ScanError("precondition", "用語集の設定に書き換える旧い形の glob が無い")
    return got


def settings_rel_of(root: Path) -> str:
    return glossary.settings_file(root).relative_to(root).as_posix()


def _plain_file(root: Path, rel: str) -> Optional[bytes]:
    return file_bytes(root, rel)


def write_settings(root: Path, git: Git, plan: SettingsPlan, publish: Publish) -> list[dict[str, str]]:
    """追跡していない設定を、書く直前に今の中身の SHA-256 が承認した「書き換える前」と同じと確かめてから書き換える。

    違えば書かずに `settings_unapproved` で残す。worktree のファイルは、確かめた中身のままのときだけ置き換える（`replace_verified`）。
    インデックスにステージしたバージョン（`HEAD` に無い追加）は、承認したバージョンと同じ中身のときだけ書き換えた後の blob にし、
    違えば触らずに `user_changed` で残す。インデックスは 1 回だけ読んだ写しで照らし、同じ写しへ書いて読んだときのままのときだけ置く。"""
    assert plan.write is not None
    rel = settings_rel_of(root)
    before, after = plan.write
    data = _plain_file(root, rel)
    if data is None or _sha(data) != before or not replace_verified(root, rel, before, after):
        return [{"path": rel, "reason": SETTINGS_UNAPPROVED}]
    with index_snapshot(git) as snap:
        staged = snap.entries([rel]).get(rel)
        if staged is None:
            return []
        old_blob, blob = write_blobs(git, [data, after])
        if staged[1] != old_blob or staged[2] != "0":
            return [{"path": rel, "reason": USER_CHANGED}]
        snap.apply(f"{staged[0]} {blob}\t{rel}\0".encode(), publish)
    return []
