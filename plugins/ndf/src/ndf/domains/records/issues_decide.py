"""閉じた Issue の文書の判定（#5300 の決定 4。詳細設計の issues_decide）。

走査したファイルを Issue のディレクトリにまとめ、各 Issue の開閉から、名前のすべての番号が閉じたディレクトリ（`stale_docs`）と、
開閉を読めなかった番号を持つディレクトリ（`unreadable`）、旧い形のファイルと参照（`legacy_layout`・`legacy_reference`）の行にする。
ファイルと GitHub には触れない。`items` の `category` の値の SSOT は `records.result.schema.json`。
"""

from __future__ import annotations

import fnmatch
import hashlib
import hmac
import json
import posixpath
import re
import sys
from collections import Counter, deque
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from re import _constants as sre  # noqa: PLC2701  # 標準の正規表現の構文木を読む（glob と旧い形の規則を同じ定義から組む）
from re import _parser as sre_parser  # noqa: PLC2701
from dataclasses import dataclass, field, fields
from enum import StrEnum, auto
from typing import Any, Optional

from ndf.contracts import result
from ndf.core import issue_docs


@dataclass(frozen=True)
class FileSeen:
    """走査した 1 ファイル。`tracked` は Git のインデックスにあるか。"""

    path: str
    in_head: bool
    in_index: bool
    in_worktree: bool
    sha256: Optional[str] = None
    glossary_terms: tuple[str, ...] = ()

    @property
    def tracked(self) -> bool:
        return self.in_index


@dataclass(frozen=True)
class Move:
    """追跡している旧い形のファイル 1 つの移動。`index` はインデックスのエントリを付け替える、`worktree` はworktreeのファイルを移す。"""

    source: str
    target: str
    index: bool
    worktree: bool


@dataclass(frozen=True)
class MigrateRecord:
    """移行の進み具合の記録。

    `head` は移行の前の `HEAD`、`commit` は作った名前の変更のコミット、`unmovable` は上書きしない名前の変更を使えずに残したファイル。
    `root` は移す作業場所の根、`ref` は移す対象のブランチの ref（detached HEAD なら `HEAD`）。もう一度実行するときは、両方を今の作業場所と照らす。
    `inodes` はworktreeで移す元のファイルの（デバイス, i ノード）で、移す前に書く。戻すときは、移し先にこの i ノードのファイルが
    あるときだけ戻す（利用者が移し先へ置いた別のファイルを戻さない）。`created` はこの移行が `mkdir` で作った Issue のディレクトリの
    名前と（デバイス, i ノード）で、戻すときに消すのは、その名前が今も同じディレクトリのときだけである（移行の前からあった・
    利用者が間に作ったディレクトリを残す）。`staging` は、これから作る Issue のディレクトリの名前 → `issues/` の直下に作る一時の名前で、
    作る前に書く（作った後・本来の名前へ移す前に止まっても、次の実行が一時のディレクトリと `created` をそろえられるようにする）。`indexed` は利用者のインデックスで実際に新しいパスへ
    付け替えた組の旧いパスで、worktreeで移すのと、戻すときにインデックスを逆に付け替えるのは、この組だけである。
    `renamed` は名前の変更だけの 1 つ目のコミットで、`commit` が参照の書き換えの 2 つ目のコミットのとき親になる（書き換えが無ければ
    `commit` と同じ。移す文書が無く設定だけを書き換えるときは `head` と同じ）。`rewritten` は 2 つ目のコミットで書き換えたファイルの
    パス → （モード, 1 つ目のコミットの blob, 書き換えた後の blob）、`settings` は 2 つ目のコミットに設定の対象パスの書き換えを載せたか。
    `untracked` は承認済みの一覧から移す `HEAD` に無い文書で、移す前に書く。`extra` は 2 つ目のコミットで用語集の参照を直す、
    `moves` のほかの移したファイル（移し元, 移し先, 移し先の中身の SHA-256）で、`untracked` と、前の移行で移して中身が同じと確かめた
    ものである。`linked` は相対リンクの指し先を直す `moves` のほかの組（`untracked` の組）。`history` はこの作業場所で移し終えた
    ファイルの（移し元, 移し先, 移し終えたときの移し先の中身の SHA-256）で、次の移行へ引き継ぐ（参照の書き換えだけが残ったときの直しに使う）。
    `carried` は前の実行が先に移し終え、参照を直すコミットへまだ引き渡していない文書で、新しい組を移し始める前の記録に書く
    （移す処理には渡さない。引き渡す前に、移し終えたままかを確かめ直す）。
    `legacy` は参照の書き換えより前のバージョンの NDF が書いた記録で、そのコミットは名前の変更だけである（もう一度実行するときに参照の書き換えを求めない）。
    `rewrite_base` は、1 つ目のコミットが送り先に届いた後で、2 つ目のコミットだけが rebase で作り直されたときの、その親である。
    空でなければ 2 つ目のコミットは `renamed` ではなくこの親の上の参照の書き換えとして照らす（同期が作り直しを確かめて書く）。
    """

    head: str
    commit: str
    stage: str
    moves: tuple[Move, ...] = ()
    unmovable: Mapping[str, str] = field(default_factory=dict)
    root: str = ""
    ref: str = ""
    inodes: Mapping[str, tuple[int, int]] = field(default_factory=dict)
    created: Mapping[str, tuple[int, int]] = field(default_factory=dict)
    staging: Mapping[str, str] = field(default_factory=dict)
    indexed: tuple[str, ...] = ()
    renamed: str = ""
    rewritten: Mapping[str, tuple[str, str, str]] = field(default_factory=dict)
    settings: bool = False
    untracked: tuple["UntrackedMove", ...] = ()
    extra: tuple[tuple[str, str, str], ...] = ()
    linked: tuple[tuple[str, str], ...] = ()
    history: tuple[tuple[str, str, str], ...] = ()
    legacy: bool = False
    carried: tuple["UntrackedMove", ...] = ()
    rewrite_base: str = ""


@dataclass(frozen=True)
class UntrackedMove:
    """承認済みの一覧から移す、`HEAD` に無い旧い形の文書 1 つ（追跡していないファイルかステージした追加）。

    `before`・`after` はworktreeのバージョンの元とリンクを直した後の SHA-256（worktreeに無ければ None）、`after_blob` は直した後の
    本文の blob。`index_*` はインデックスのバージョン（ステージしていなければ None）で、`index_blob` は元の blob、`index_after_blob` は
    直した後の blob、`index_mode` はエントリのモード。移す前に記録へ書き、もう一度実行するときはバージョンごとに今の中身と照らして続ける。
    `list_id`・`list_sha256`・`row` は、移す根拠にした承認済みの一覧の識別子・一覧のファイルの SHA-256・行の番号である。もう一度実行する
    ときも、書く直前にこの行の今の承認と拒否を確かめる（記録にある組だからといって承認済みとしない）。`before_blob` は、リンクを直す
    worktree のバージョンの、直す前の本文の blob（直さなければ None）。依存先が移らずに止めるとき、直し終えたバージョンを承認した移行前のバージョンへ
    戻すために使う。"""

    source: str
    target: str
    before: Optional[str] = None
    after: Optional[str] = None
    after_blob: Optional[str] = None
    index_before: Optional[str] = None
    index_after: Optional[str] = None
    index_blob: Optional[str] = None
    index_after_blob: Optional[str] = None
    index_mode: Optional[str] = None
    list_id: Optional[str] = None
    list_sha256: Optional[str] = None
    row: Optional[int] = None
    before_blob: Optional[str] = None

    @property
    def approval(self) -> Optional[tuple[str, str, int]]:
        """移す根拠にした一覧の行（一覧の識別子, 一覧のファイルの SHA-256, 行の番号）。無ければ None（承認が無いものとして扱う）。"""
        if self.list_id is None or self.list_sha256 is None or self.row is None:
            return None
        return (self.list_id, self.list_sha256, self.row)

    @property
    def digest(self) -> Optional[str]:
        """移した後の移し先の中身の SHA-256（worktreeのバージョンがあればそれ、無ければインデックスのバージョン）。用語集の参照を同じ文書と確かめる値。"""
        return self.after if self.before is not None else self.index_after


@dataclass(frozen=True)
class MigrationPlan:
    """旧い形のファイルの分類。`ready` はすぐ移せる、`awaiting` は人の承認待ち、`blocked` は移せない（行は `path`・`target`・`reason`）。"""

    ready: tuple[Move, ...]
    awaiting: tuple[dict[str, Any], ...]
    blocked: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class GlossaryRef:
    """用語集の語が `pending_source` に持つ文書のパス。"""

    term: str
    path: str


@dataclass(frozen=True)
class IssueDir:
    """Issue のディレクトリ（`issues/<番号の並び>`）とその中のファイル（パスの昇順）。"""

    path: str
    numbers: frozenset[int]
    entries: tuple[FileSeen, ...]


def issue_dirs(files: Sequence[FileSeen]) -> list[IssueDir]:
    """worktree にあるファイルを Issue のディレクトリごとにまとめる。ファイルを持たないディレクトリと、番号を持たない名前は含めない。"""
    prefix = issue_docs.folder() + "/"
    grouped: dict[str, list[FileSeen]] = {}
    for f in files:
        if not f.in_worktree or not f.path.startswith(prefix):
            continue
        parts = f.path.split("/")
        if len(parts) >= 3 and issue_docs.issue_dir_numbers(parts[1]):
            grouped.setdefault(parts[1], []).append(f)
    return [
        IssueDir(f"{prefix}{name}", issue_docs.issue_dir_numbers(name), tuple(sorted(found, key=lambda e: e.path)))
        for name, found in grouped.items()
    ]


def _row(root: Optional[str], **fields: Any) -> dict[str, Any]:
    return {**fields, "root": root} if root is not None else fields


def stale_items(dirs: Sequence[IssueDir], closed: Mapping[int, bool], unread: frozenset[int], root: Optional[str]) -> list[dict[str, Any]]:
    """名前のすべての番号が閉じたディレクトリを `stale_docs`、読めなかった番号を持つディレクトリを `unreadable` の行にする。

    番号が 1 つでも開いていれば行にしない（開いた Issue と共有する文書は作業中の文書）。開閉が分からない番号は読めなかった番号として扱う。
    """
    rows: list[dict[str, Any]] = []
    for d in dirs:
        numbers = sorted(d.numbers)
        if any(n in unread or n not in closed for n in numbers):
            rows.append(_row(root, category="unreadable", numbers=numbers, path=d.path))
        elif all(closed[n] for n in numbers):
            entries = [{"path": e.path, "tracked": e.tracked, "glossary_terms": list(e.glossary_terms)} for e in d.entries]
            rows.append(_row(root, category="stale_docs", numbers=numbers, path=d.path, entries=entries))
    return rows


# 文字の範囲（両端を含むコードポイントの組）の並び
_Chars = tuple[tuple[int, int], ...]
_MAX_CHAR = sys.maxunicode


def _complement(chars: _Chars) -> _Chars:
    out: list[tuple[int, int]] = []
    low = 0
    for lo, hi in sorted(chars):
        if lo > low:
            out.append((low, lo - 1))
        low = max(low, hi + 1)
    return (*out, (low, _MAX_CHAR)) if low <= _MAX_CHAR else tuple(out)


def _chars(op: Any, av: Any) -> Optional[_Chars]:
    """1 文字に当たる要素の文字の範囲。1 文字の要素でなければ None。"""
    if op is sre.LITERAL:
        return ((av, av),)
    if op is sre.NOT_LITERAL:
        return _complement(((av, av),))
    if op is sre.ANY:
        return ((0, _MAX_CHAR),)
    if op is not sre.IN:
        return None
    ranges: list[tuple[int, int]] = []
    negate = False
    for item_op, item_av in av:
        if item_op is sre.NEGATE:
            negate = True
        elif item_op is sre.LITERAL:
            ranges.append((item_av, item_av))
        elif item_op is sre.RANGE:
            ranges.append(item_av)
        else:
            raise ValueError(f"文字クラスの要素 {item_op} を扱えない")
    return _complement(tuple(ranges)) if negate else tuple(ranges)


class _Nfa:
    """正規表現の構文木から組んだ非決定性の状態遷移（Thompson の構成）。"""

    def __init__(self, pattern: str) -> None:
        self.eps: list[list[int]] = []
        self.edges: list[list[tuple[_Chars, int]]] = []
        self.start = self._state()
        self.final = self._build(sre_parser.parse(pattern), self.start)

    def _state(self) -> int:
        self.eps.append([])
        self.edges.append([])
        return len(self.eps) - 1

    def _build(self, items: Any, start: int) -> int:
        cur = start
        for op, av in items:
            cur = self._node(op, av, cur)
        return cur

    def _node(self, op: Any, av: Any, start: int) -> int:
        chars = _chars(op, av)
        if chars is not None:
            end = self._state()
            self.edges[start].append((chars, end))
            return end
        if op is sre.SUBPATTERN:
            return self._build(av[3], start)
        if op is sre.ATOMIC_GROUP:  # fnmatch.translate が速さのために使う。当たる文字列の集合は変えない
            return self._build(av, start)
        if op is sre.AT and av in (sre.AT_END_STRING, sre.AT_END):
            return start
        if op is sre.BRANCH:
            end = self._state()
            for alt in av[1]:
                self.eps[self._build(alt, start)].append(end)
            return end
        if op in (sre.MAX_REPEAT, sre.MIN_REPEAT, sre.POSSESSIVE_REPEAT):
            return self._repeat(*av, start)
        raise ValueError(f"正規表現の要素 {op} を扱えない")

    def _repeat(self, low: int, high: Any, body: Any, start: int) -> int:
        cur = start
        for _ in range(low):
            cur = self._build(body, cur)
        if high is sre.MAXREPEAT:
            loop = self._state()
            self.eps[cur].append(loop)
            self.eps[self._build(body, loop)].append(loop)
            return loop
        end = self._state()
        self.eps[cur].append(end)
        for _ in range(high - low):
            cur = self._build(body, cur)
            self.eps[cur].append(end)
        return end

    def closure(self, states: Iterable[int]) -> frozenset[int]:
        seen = set(states)
        stack = list(seen)
        while stack:
            for t in self.eps[stack.pop()]:
                if t not in seen:
                    seen.add(t)
                    stack.append(t)
        return frozenset(seen)

    def step(self, states: frozenset[int], c: int) -> frozenset[int]:
        return self.closure(t for s in states for chars, t in self.edges[s] if any(lo <= c <= hi for lo, hi in chars))


def _feed_text(nfa: _Nfa, states: frozenset[int], text: str) -> frozenset[int]:
    for ch in text:
        states = nfa.step(states, ord(ch))
    return states


def _stranded_legacy_path(glob: str) -> Optional[str]:
    """glob が当たる旧い形のパスのうち、移し先には glob が当たらないものの 1 つ。無ければ None。

    旧い形 `issues/issue-<番号の並び>-<名前>` と移し先 `issues/<番号の並び>/<名前>` に、glob を同時に当てて調べる。番号の並びと
    名前の規則は、パスを解析する側と同じ正規表現（`issue_docs.ISSUE_DIR`・`issue_docs.NAME`）から組む。文字は、どれかの範囲の
    端で区切ったセグメントごとに 1 つ（セグメントの先頭）を試せば足りる（セグメントの中の文字はどの遷移でも同じに扱われる）。"""
    g, numbers, name = _Nfa(fnmatch.translate(glob)), _Nfa(issue_docs.ISSUE_DIR.pattern), _Nfa(issue_docs.NAME)
    bounds = {0}
    for nfa in (g, numbers, name):
        bounds |= {x for edges in nfa.edges for chars, _ in edges for lo, hi in chars for x in (lo, hi + 1) if x <= _MAX_CHAR}
    alphabet = sorted(bounds)
    top = g.closure([g.start])
    # 状態は（段階、番号の並びか名前の状態、旧い形のパスでの glob の状態、移し先での glob の状態）
    first = (
        0,
        numbers.closure([numbers.start]),
        _feed_text(g, top, f"{issue_docs.folder()}/{issue_docs.PREFIX}"),
        _feed_text(g, top, f"{issue_docs.folder()}/"),
    )
    seen = {first: ""}
    queue = deque([first])
    while queue:
        key = queue.popleft()
        phase, part, old, new = key
        text = seen[key]
        nexts = []
        if phase == 0 and numbers.final in part:
            nexts.append(((1, name.closure([name.start]), _feed_text(g, old, "-"), _feed_text(g, new, "/")), text + "-"))
        if phase == 1 and name.final in part and g.final in old and g.final not in new:
            return f"{issue_docs.folder()}/{issue_docs.PREFIX}{text}"
        rule = numbers if phase == 0 else name
        for c in alphabet:
            nexts.append(((phase, rule.step(part, c), g.step(old, c), g.step(new, c)), text + chr(c)))
        for nxt, nxt_text in nexts:
            if nxt[1] and nxt[2] and nxt not in seen:
                seen[nxt] = nxt_text
                queue.append(nxt)
    return None


def _is_legacy_glob(glob: str) -> bool:
    """用語集の検査の対象パスの glob が、旧い形のファイルに当たり、その移し先に当たらないか。

    `issues/*-design.md` のように、`*` が `/` をまたいで新しい形の別のパスに当たる glob も、移した文書を拾えないので旧い形とみなす。"""
    witness = _stranded_legacy_path(glob)
    return witness is not None and issue_docs.legacy_parts(witness) is not None


def legacy_items(
    files: Sequence[FileSeen], refs: Sequence[GlossaryRef], root: Optional[str], globs: Sequence[str] = ()
) -> list[dict[str, Any]]:
    """旧い形のファイルを `legacy_layout`、用語集の旧い形の参照と対象パスの旧い形の glob を `legacy_reference` の行にする。"""
    rows: list[dict[str, Any]] = []
    for f in files:
        parts = issue_docs.legacy_parts(f.path)
        if f.in_worktree and parts is not None:
            rows.append(_row(root, category="legacy_layout", numbers=sorted(parts[0]), path=f.path))
    rows += [_row(root, category="legacy_reference", path=r.path, term=r.term) for r in refs if issue_docs.legacy_parts(r.path) is not None]
    rows += [
        _row(root, category="legacy_reference", path=g, reason="対象パスの glob が旧い形のファイルに当たる")
        for g in globs
        if _is_legacy_glob(g)
    ]
    return rows


def verdict(items: Sequence[Mapping[str, Any]], unread: frozenset[int]) -> tuple[str, Optional[str]]:
    """（状態, 停止理由）。開閉を 1 つでも読めなければ `github`、行が 1 つ以上あれば `check_failed`、それ以外は `ok`。"""
    if unread:
        return result.STOPPED, "github"
    if items:
        return result.STOPPED, "check_failed"
    return result.OK, None


# --- 用語集の参照・設定の対象パス・相対リンクの書き換え（#5300 の決定 3「移し先との衝突・途中の失敗・参照の書き換え」） ----

# 用語集の検査の対象パスで、移行が新しい形へ置き換える glob の、旧い名前の接尾辞（設定の書き換えの表）。
# 利用者が独自に書いた glob は推測で書き換えない（意図を知らずに変えると検査の対象が変わる）
_CHECKED_SUFFIXES = (issue_docs.REQUIREMENTS_SUFFIX, issue_docs.DESIGN_SUFFIX, "-design-decisions.md", issue_docs.DETAIL_SUFFIX)


def _legacy_globs() -> dict[str, str]:
    top = issue_docs.folder()
    return {f"{top}/*{suffix}": f"{top}/*/{suffix.removeprefix('-')}" for suffix in _CHECKED_SUFFIXES}


def new_globs(paths: Sequence[Any]) -> list[Any]:
    """用語集の検査の対象パスのうち、旧い形の glob と文字どおり一致するものだけを新しい形にした並び（順序と文字列でない値は保つ）。"""
    table = _legacy_globs()
    return [table[p] if isinstance(p, str) and p in table else p for p in paths]


@dataclass(frozen=True)
class MovedFile:
    """移行で移した 1 つのファイル。`sha256` は移し元の中身の SHA-256（移行の記録の組）。"""

    source: str
    target: str
    sha256: str


def ref_rewrites(refs: Sequence[GlossaryRef], pairs: Sequence[MovedFile], present: Mapping[str, str]) -> dict[str, str]:
    """用語集の参照のうち、同じ文書だと確かめられたものを 語 → 新しいパス で返す。

    参照の旧いパスを移し元に持つ組があり、判定する時点の移し先の SHA-256（`present`）が組の SHA-256 と同じときだけ書き換える。
    旧いパスが無く新しいパスがあるだけでは同じ文書だと決めない（組の無い参照は返さない）。"""
    by_source = {p.source: p for p in pairs}
    out: dict[str, str] = {}
    for ref in refs:
        moved = by_source.get(ref.path)
        if moved is not None and present.get(moved.target) == moved.sha256:
            out[ref.term] = moved.target
    return out


def verified_history(history: Sequence[tuple[str, str, str]], present: Mapping[str, str], existing: Collection[str]) -> list[MovedFile]:
    """前の移行で移したファイルのうち、移し先の今の中身の SHA-256（`present`）が移し終えたときと同じで、移し元のパスに別のファイルが
    無いもの。参照の書き換えだけが残ったときに、同じ文書だと確かめられた組だけを直すために使う。"""
    return [MovedFile(s, t, d) for s, t, d in history if present.get(t) == d and s not in existing]


def merged_history(old: Sequence[tuple[str, str, str]], new: Sequence[tuple[str, str, str]]) -> tuple[tuple[str, str, str], ...]:
    """移し終えたファイルの履歴に、今回移したものを足す（同じ移し元は今回の値にする。並びは移し元の昇順）。"""
    merged = {s: (s, t, d) for s, t, d in old}
    merged.update({s: (s, t, d) for s, t, d in new})
    return tuple(merged[k] for k in sorted(merged))


def reference_rows(
    refs: Sequence[GlossaryRef], rewritable: Mapping[str, str], present: Collection[str], *, writer: str, committed: bool
) -> list[dict[str, Any]]:
    """用語集の旧い形の参照のうち、移行が直さずに残す行（決定 3 の移行の計画の参照と書き先の分類）。

    `rewritable` は同じ文書だと確かめた 旧いパス → 新しいパス（今回移す組と、前の移行の記録の組で中身が同じもの）。直せる参照は、
    書き先（用語集の SSOT `writer`）を 2 つ目のコミットで書ける（`committed`: 追跡していて worktree）ときは行にせず、書けなければ
    書き先の承認待ち（`awaiting_approval`）にする。直せない参照のうち、旧いパスにファイルが無い（`present` に無い）ものは、
    同じ文書だと確かめられないので `unrecorded` にする。旧いパスにファイルがあるものは、そのファイルの行が扱う。"""
    rows: list[dict[str, Any]] = []
    for ref in refs:
        if issue_docs.legacy_parts(ref.path) is None:
            continue
        new = rewritable.get(ref.path)
        if new is not None and not committed:
            rows.append({"path": writer, "term": ref.term, "target": new, "reason": "awaiting_approval"})
        elif new is None and ref.path not in present:
            rows.append({"path": ref.path, "term": ref.term, "reason": "unrecorded"})
    return rows


@dataclass(frozen=True)
class RowVersions:
    """移行の一覧の行が持つ、バージョンごとの SHA-256（worktree の元と直した後、インデックスの元と直した後）。無いバージョンは None。"""

    before: Optional[str] = None
    after: Optional[str] = None
    index_before: Optional[str] = None
    index_after: Optional[str] = None


ROW_VERSIONS = tuple(f.name for f in fields(RowVersions))


def untracked_row_holds(row: Mapping[str, Any], now: Mapping[str, Optional[str]]) -> bool:
    """承認した一覧の行のバージョンごとの SHA-256（元とリンクを直した後、worktreeとインデックス）が、今求めた値とすべて同じか。"""
    return all(row.get(k) == now.get(k) for k in ROW_VERSIONS)


def settings_gate_holds(
    *,
    own_diff: bool,
    sprint_target: str,
    production: str,
    gate_ahead: bool,
    pr_known: bool,
    same_place: bool,
) -> bool:
    """移行の 2 つ目のコミットの設定の差分を、スプリントの PR の承認ゲートで人が見ると確かめられるか（決定 3）。

    承認ゲートが見る差分がスプリントの PR 自身の差分である（`own_diff`: 版上げの PR を作らずスプリントの PR が本番の PR を兼ね、
    承認の経路が承認ゲート）、スプリントの PR の
    マージ先が承認ゲートの対象の本番ブランチと同じ、承認ゲート `release` を持つ工程がまだ始まっていない（`gate_ahead`。これから
    通る承認ゲートでだけ、この差分を人が見る）、PR が記録済みか PR を作る工程がある（`pr_known`）、作業場所とブランチがスプリントのもの、
    のすべてが真のときだけ真。1 つでも欠ければ偽（個別の承認を求める）。"""
    return own_diff and sprint_target == production and gate_ahead and pr_known and same_place


# Markdown のリンク。インラインのリンク・画像 `[..](先 "題")` と、行頭の参照の定義 `[名前]: 先`。リンク先は、山括弧で囲んだ形
# （`<a b.md>`。空白を含められる）と囲まない形の両方を拾う
_INLINE_LINK = re.compile(r"(\]\()(<[^<>\n]*>|[^)\s<>]+)((?:\s+\"[^\"]*\")?\))")
_REF_DEF = re.compile(r"^( {0,3}\[[^\]]+\]:[ \t]*)(<[^<>\n]*>|\S+)", re.MULTILINE)
_CODE_SPAN = re.compile(r"(`+)(?:.+?)\1")
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
# markdown-it と同じ行の区切り（`\r\n`・`\r`・`\n`）。`str.splitlines` は改ページなども区切るので、コードの行の判定とずれる
_LINE_END = re.compile(r"(?<=\n)|(?<=\r)(?!\n)")


# パーセントエンコーディングで書かずに残す字（RFC 3986 の予約しない字と、パスの区切りの `/`）
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~/")
_PERCENT_RUN = re.compile(r"(?:%[0-9A-Fa-f]{2})+")


def _percent_decoded(path: str) -> str:
    """パーセントエンコーディングを戻したパス（続いた `%XX` を UTF-8 のバイト列として読む。読めないバイトは置き換え文字）。"""
    return _PERCENT_RUN.sub(lambda m: bytes.fromhex(m.group(0).replace("%", "")).decode("utf-8", "replace"), path)


def _percent_encoded(path: str) -> str:
    """パスを、予約しない字と `/` のほかをパーセントエンコーディングで書いた形にする。"""
    return "".join(c if c in _UNRESERVED else "".join(f"%{b:02X}" for b in c.encode("utf-8")) for c in path)


def _link_parts(link: str) -> tuple[str, str]:
    """リンク先を（パス, 後ろのクエリとアンカー）に分ける。`a.md?plain=1#背景` なら（`a.md`, `?plain=1#背景`）。"""
    cut = min((i for i in (link.find("?"), link.find("#")) if i >= 0), default=len(link))
    return link[:cut], link[cut:]


def _link_target(base: str, link: str) -> Optional[tuple[str, str]]:
    """リンクの先を（リポジトリの根からのパス, 後ろのクエリとアンカー）にする。パスはパーセントエンコーディングを戻した形で、
    ファイルと照らす。URL・クエリかアンカーだけ・絶対パス・根の外は None。"""
    path, suffix = _link_parts(link)
    if not path or _SCHEME.match(path) or path.startswith("/"):
        return None
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(base), _percent_decoded(path)))
    if joined == ".." or joined.startswith("../"):
        return None
    return joined, suffix


def _rewritten_link(
    link: str, origin: str, here: str, moved: Mapping[str, str], known: Collection[str], seen: Optional[set[str]] = None
) -> str:
    """文書 `here`（移す前は `origin`）の中の 1 つのリンク先の、移した後の書き方。変えないときは元のまま。

    パスだけを照らして書き換え、元のクエリとアンカーはそのまま後ろへ付け直す（`?plain=1#背景` など）。山括弧で囲んだリンク先は
    囲んだまま、パーセントエンコーディングで書いたリンク先はエンコードして書く。囲まない形で空白を含むパスになるときは山括弧で
    囲む（囲まないと Markdown のリンクにならない）。`seen` を渡せば、書き換えたリンクの移動後の指し先（根からのパス）を足す。"""
    angled = len(link) >= 2 and link.startswith("<") and link.endswith(">")
    raw = link[1:-1] if angled else link
    found = _link_target(origin, raw)
    if found is None or found[0] not in known:
        return link
    target, suffix = found
    if origin == here and target not in moved:
        return link  # 文書も指し先も動かない（`./x.md` などの書き方も保つ）
    pointed = moved[target] if target in moved else target
    if seen is not None:
        seen.add(pointed)
    new = posixpath.relpath(pointed, posixpath.dirname(here) or ".")
    path = _link_parts(raw)[0]
    if "%" in path:
        new = _percent_encoded(new)
    out = new + ("/" if path.endswith("/") else "") + suffix
    return f"<{out}>" if angled or any(c.isspace() for c in out) else out


def link_targets(base: str, text: str) -> set[str]:
    """`base` にある Markdown の本文の相対リンクが指す、リポジトリの根からのパスの集合（コードの中のリンクも数える。多めに当てる）。

    行は書き換え（`link_rewrites`）と同じく `\r\n`・`\r`・`\n` で分ける（単独の `\r` の後ろの参照の定義も拾う）。"""
    out: set[str] = set()
    lines = _LINE_END.split(text)
    for m in (*_INLINE_LINK.finditer(text), *(d for line in lines for d in _REF_DEF.finditer(line))):
        dest = m.group(2)
        found = _link_target(base, dest[1:-1] if dest.startswith("<") and dest.endswith(">") else dest)
        if found is not None:
            out.add(found[0])
    return out


def changed_links(before: str, after: str) -> list[tuple[str, str]]:
    """書き換える前と後の 1 行の、変わるリンク先のパスの組（承認する人に見せる。クエリとアンカーは出さない）。

    行のほかの本文と、リンク先のクエリ（認証情報を含みうる）は、承認の一覧と出力へ写さない。"""

    def dests(line: str) -> list[str]:
        found = [m.group(2) for m in _INLINE_LINK.finditer(line)] + [m.group(2) for m in _REF_DEF.finditer(line)]
        return [_link_parts(d[1:-1] if d.startswith("<") and d.endswith(">") else d)[0] for d in found]

    return [(a, b) for a, b in zip(dests(before), dests(after)) if a != b]


def _rewrite_line(line: str, rewrite: Callable[[str], str]) -> str:
    """コードの部分（インラインのコード）を除いた 1 行の、リンクの先を書き換えた行。"""
    spans = [m.span() for m in _CODE_SPAN.finditer(line)]

    def outside(pos: int) -> bool:
        return not any(a <= pos < b for a, b in spans)

    def inline(m: re.Match[str]) -> str:
        return m.group(1) + rewrite(m.group(2)) + m.group(3) if outside(m.start()) else m.group(0)

    def ref_def(m: re.Match[str]) -> str:
        return m.group(1) + rewrite(m.group(2)) if outside(m.start()) else m.group(0)

    return _REF_DEF.sub(ref_def, _INLINE_LINK.sub(inline, line))


def link_rewrites(
    docs: Mapping[str, str],
    pairs: Sequence[tuple[str, str]],
    existing: Collection[str],
    *,
    code_lines: Callable[[str], Sequence[bool]],
    pointed: Optional[dict[str, set[str]]] = None,
) -> dict[str, str]:
    """移動の組から、指し先の変わる Markdown の相対リンクを直した文書を パス → 後の本文 で返す（変わる文書だけ）。

    `docs` は移した後のパスの Markdown。移した文書の中のリンクは移す前のパスを起点に解決し、移した後のパスからの相対パスに直す。
    ほかの文書から移す前のパスを指すリンクは、移した後のパスへ向ける。指し先が `existing`（移す前のツリーのファイル）にも、
    そのファイルを持つディレクトリにも無いリンク・URL・アンカーだけのリンク・コードの中のリンクは書き換えない。
    コードブロック（囲み・インデント）の行は `code_lines`（Markdown の解析器が行ごとにコードかを返す関数）で決める。
    `pointed` を渡せば、変わる文書ごとに、書き換えたリンクの移動後の指し先（根からのパス）を パス → 集合 で入れる。"""
    if not pairs:
        return {}
    moved = dict(pairs)
    back = {new: old for old, new in pairs}
    known = frozenset(existing) | _parent_dirs(existing)
    out: dict[str, str] = {}
    for here, text in docs.items():
        origin = back[here] if here in back else here
        parts = [p for p in _LINE_END.split(text) if p]
        # 指し先は行ごとに集め、コードブロックの外で採った書き換えの分だけを `pointed` に入れる
        seen: list[set[str]] = [set() for _ in parts]
        rewritten = [
            _rewrite_line(line, lambda link, origin=origin, here=here, got=got: _rewritten_link(link, origin, here, moved, known, got))
            for line, got in zip(parts, seen)
        ]
        if rewritten == parts:
            continue  # コードブロックの中も含めて直すリンクが無ければ、文書を構文解析しない
        code = code_lines(text)
        kept = [i < len(code) and code[i] for i in range(len(parts))]
        new = "".join(line if keep else got for line, got, keep in zip(parts, rewritten, kept))
        if new != text:
            out[here] = new
            if pointed is not None:
                pointed[here] = {p for found, keep in zip(seen, kept) if not keep for p in found}
    return out


# 移行の記録の段階。`built`（コミットを作った）→ `branched`（ブランチを進めた）→ `indexed`（インデックスを付け替えた）→ `done`。
# `rolling_back` は上書きしない名前の変更を使えなくなって戻している途中
BUILT, BRANCHED, INDEXED, ROLLING_BACK, DONE = "built", "branched", "indexed", "rolling_back", "done"
_FROM_SCRATCH = ("build", "branch", "index", "worktree")


def _parent_dirs(paths: Iterable[str]) -> frozenset[str]:
    """`paths` の各パスの、途中のディレクトリのパスの集合（`a/b/c` なら `a` と `a/b`）。走査の結果から 1 回だけ作る。"""
    out: set[str] = set()
    for p in paths:
        parts = p.split("/")
        out.update("/".join(parts[:i]) for i in range(1, len(parts)))
    return frozenset(out)


def _occupied(target: str, taken: frozenset[str], parents: frozenset[str], shared: Mapping[str, int]) -> bool:
    """移し先 `target` が塞がっているか。同じパス・途中のディレクトリの名前が `taken` にあるか、`target` の下にエントリがある
    （`parents` にある）か、ほかの旧いパスと同じ移し先になるとき真。"""
    parts = target.split("/")
    ancestors = {"/".join(parts[:i]) for i in range(2, len(parts))}
    return shared[target] > 1 or target in taken or target in parents or bool(ancestors & taken)


def migration_plan(
    files: Sequence[FileSeen],
    *,
    in_main: bool,
    unmovable: Mapping[str, str],
    occupied: frozenset[str] = frozenset(),
    links: frozenset[str] = frozenset(),
    irregular: frozenset[str] = frozenset(),
) -> MigrationPlan:
    """旧い形のファイルを、すぐ移せる・承認待ち・移せないに分ける。

    `HEAD` にあるファイルだけをコミットで移す。`in_main`（メインディレクトリ）なら、`HEAD` にあるファイルは動かさず行にもしない
    （移しても未コミットの変更に留まるため）。`HEAD` に無いファイル（ステージした追加・追跡していないファイル）は承認待ち。
    移し先が決まらないファイルは `undetermined`。移し先が塞がっているものは `conflict` で、`occupied`（`HEAD`・インデックス・worktreeの
    どこかにあるパス）に移し先か途中のディレクトリの名前があるとき、複数の旧いパスが同じ移し先になるときに当たる。
    `links`（`HEAD`・インデックス・worktreeのどこかでシンボリックリンクのパス）は `symlink` で残す（相対リンクは 1 階層深い場所から
    別の先を指すため）。`irregular`（`HEAD` やインデックスでは旧いパスなのに、worktreeではファイルでもリンクでもない名前。
    利用者がディレクトリへ置き換えたなど）は `conflict` で残す。`unmovable` にあるファイルは、前の移行が上書きしない名前の変更を使えずに残したので、同じ環境でもう一度移そうとしない。
    """
    taken = frozenset({f.path for f in files if f.in_worktree} | occupied)
    parents = _parent_dirs(taken)
    candidates = [f for f in files if issue_docs.legacy_parts(f.path) is not None and not (f.in_head and in_main)]
    targets = [issue_docs.migrated_path(f.path) for f in candidates]
    shared = Counter(t for t in targets if t is not None)
    ready: list[Move] = []
    awaiting: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    for f, target in zip(candidates, targets):
        reason = _held_reason(f, target, _Taken(taken, parents, shared, irregular), links, unmovable)
        row = {"path": f.path, "target": target, "reason": reason}
        if reason is None and target is not None:
            # worktreeのファイルを動かすのは、インデックスにもworktreeにもあるファイルだけ。ステージした削除のファイルが
            # worktreeに残っていれば、コミットの後に追跡していないファイルになる
            ready.append(Move(f.path, target, index=f.in_index, worktree=f.in_index and f.in_worktree))
        else:
            (awaiting if reason == "awaiting_approval" else blocked).append(row)
    return MigrationPlan(tuple(ready), tuple(awaiting), tuple(blocked))


@dataclass(frozen=True)
class _Taken:
    """移し先と移し元が塞がっているかを決める、走査から 1 回だけ組む値。"""

    paths: frozenset[str]
    parents: frozenset[str]
    shared: Mapping[str, int]
    irregular: frozenset[str]


def _held_reason(
    f: FileSeen,
    target: Optional[str],
    taken: _Taken,
    links: frozenset[str],
    unmovable: Mapping[str, str],
) -> Optional[str]:
    """移さずに残す理由（上から先に当たったもの）。すぐ移せれば None。"""
    if target is None:
        return "undetermined"
    if f.path in taken.irregular or _occupied(target, taken.paths, taken.parents, taken.shared):
        return "conflict"
    if f.path in links:
        return "symlink"
    if not f.in_head:
        return "awaiting_approval"
    return unmovable.get(f.path)


def migrate_resume(branch: str, ref: str, record: Optional[MigrateRecord]) -> tuple[str, ...]:
    """もう一度実行して行う手順（`build`・`branch`・`index`・`worktree`・`rollback`）か、止まり（`moved_branch`）。

    `branch` はブランチが今指しているコミット、`ref` は今チェックアウトしている ref。記録の段階だけを信じず、ブランチが記録の元の
    `HEAD` と作ったコミットのどちらを指すかで決める（ブランチを進めた直後で記録を書く前に止まることがある）。同じコミットを指す
    別のブランチへ切り替えていれば、移す対象に選んだブランチではないので止まる。
    """
    if record is None:
        return _FROM_SCRATCH
    if record.stage == DONE:
        return ()
    if ref != record.ref:
        return ("moved_branch",)
    if record.stage == ROLLING_BACK:
        return ("rollback",) if branch in (record.head, record.commit) else ("moved_branch",)
    if branch == record.head and record.stage == BUILT:
        return _FROM_SCRATCH
    if branch == record.commit:
        return ("worktree",) if record.stage == INDEXED else ("index", "worktree")
    return ("moved_branch",)


# --- 人に聞く一覧と回答（#5300 の決定 5「人に聞くこと」「回答の記録と、拒否の扱い」） ---------------------------

# 片付けの行の候補の条件。Issue の番号を持つ文書は開閉と中身を移した先を、持たない文書は中身を移した先だけを確かめる
CLOSED_WITH_DESTINATION, DESTINATION_ONLY = "closed_with_destination", "destination_only"
# 回答の値と、人の回答と数える経路（`ndf progress recover` の `--via` と同じ。`lane` は質問のリクエストの ID が必要）
APPROVED, REFUSED = "approved", "refused"
VIAS, LANE = ("chat", "lane"), "lane"


@dataclass(frozen=True)
class Answer:
    """一覧への 1 つの回答（事象 `issues_answered`）。`list_sha256` は質問に添えた一覧のファイルの SHA-256、`seq` は事象の番号。"""

    list_id: str
    list_sha256: str
    value: str
    by: str
    via: Optional[str]
    answer_id: Optional[str]
    seq: int


def candidate_condition(path: str) -> str:
    """片付けの行の候補の条件をパスだけから決める。呼び手の指定は受けない。

    Issue の番号を持つパス（新しい形の Issue のディレクトリの下か、旧い形の `issue-<番号>-…`）は、作業中の Issue の文書が
    開いたまま退避されないよう必ず `closed_with_destination`。番号を持たないときだけ `destination_only`。"""
    return CLOSED_WITH_DESTINATION if issue_docs.holding_numbers(path) else DESTINATION_ONLY


def refusal_key(secret: bytes, repo: str, root: str, operation: str, path: str, sha256: str) -> str:
    """拒否のキー。組（リポジトリ・作業場所・操作・パス・SHA-256）を決まった順に並べた文字列の HMAC-SHA256。

    進捗の保存先には組でなくこの値だけを書く。秘密の値を持たない人は、パスと本文の候補から同じ値を作れない。
    区切りの字を含む値で組が入れ替わって見えないよう、JSON の配列として並べる。"""
    message = json.dumps([repo, root, operation, path, sha256], ensure_ascii=False, separators=(",", ":"))
    return hmac.new(secret, message.encode("utf-8"), hashlib.sha256).hexdigest()


def refusal_found(refusals: Collection[str], key: str) -> bool:
    """今見つけたファイルの拒否のキーが、記録した拒否にあるか。"""
    return key in refusals


def _has_route(a: Answer) -> bool:
    """利用者が実際に回答した経路で記録した回答か。`by` は名前で、判定に使わない。"""
    return a.via in VIAS and (a.via != LANE or bool(a.answer_id))


def latest_approval(answers: Sequence[Answer], list_id: str, list_sha256: str) -> Optional[Answer]:
    """一覧への、経路を持ち SHA-256 が一覧のファイルから求め直した値と合う回答のうち最新。最新が拒否なら None。

    質問の後に一覧のファイルが書き換えられたら、記録の値は人が見た値のままなので合わず、承認にならない。"""
    mine = [a for a in answers if a.list_id == list_id and a.list_sha256 == list_sha256 and _has_route(a)]
    if not mine:
        return None
    latest = max(mine, key=lambda a: a.seq)
    return latest if latest.value == APPROVED else None


def ever_approved(answers: Sequence[Answer], list_id: str, list_sha256: str) -> bool:
    """一覧のファイルの今の SHA-256 に、経路を持つ承認が一度でもあったか（後の拒否は問わない）。

    退避した文書を元へ戻すときに、戻す先を人が承認した一覧の値に結び付けるのに使う。退避の後に拒否しても戻せる。"""
    return any(a.list_id == list_id and a.list_sha256 == list_sha256 and a.value == APPROVED and _has_route(a) for a in answers)


def resent(answers: Sequence[Answer], new: Answer) -> Optional[Answer]:
    """同じ一覧に同じ回答と同じ経路（`via`・`answer_id`）の事象が既にあれば、それ（最初のもの）。再送なら記録を足さない。

    承認の後に拒否を記録してから元の承認が再送されても、書き足さないので拒否が最新のまま残る。"""
    for a in sorted(answers, key=lambda a: a.seq):
        if (a.list_id, a.value, a.via, a.answer_id) == (new.list_id, new.value, new.via, new.answer_id):
            return a
    return None


# --- 退避と完全な削除（#5300 の決定 5「追跡していないファイルの退避」「完全な削除」） ---------------------------

# 退避の記録の行の状態。`pending`（退避前）・`verified`（確認済み）・`restored`（復元済み）・`preserved`（衝突で保全）・
# `missing`（見つからない）・`purging`（削除中）・`held`（保留）・`purged`（削除済み）
PENDING, VERIFIED, RESTORED, PRESERVED = "pending", "verified", "restored", "preserved"
MISSING, PURGING, HELD, PURGED = "missing", "purging", "held", "purged"
# 完全な削除の手元の記録の種類。消す予定・消した・消したか確かめられない・見つからない・消す直前に名前が差し替わった


class JournalKind(StrEnum):
    """完全な削除の手元の記録の種類（値は名前の小文字）。"""

    PLANNED = auto()
    DONE = auto()
    UNCONFIRMED = auto()
    MISSING = auto()
    REPLACED = auto()


J_PLANNED, J_DONE, J_UNCONFIRMED, J_MISSING, J_REPLACED = tuple(JournalKind)
# これがあれば、その行の削除の記録はそろっている
J_ENDED = frozenset({J_DONE, J_UNCONFIRMED, J_MISSING})
# 消す前の条件の確かめ直しの結果。成り立つ・崩れたと確かめた・一時的に確かめられない
CHECK_OK, CHECK_BROKEN, CHECK_UNKNOWN = "ok", "broken", "unknown"
REMOVE, KEEP = "remove", "keep"


@dataclass(frozen=True)
class FileId:
    """名前が指すファイル（デバイス・i ノードの番号・リンクの数）。"""

    dev: int
    ino: int
    links: int


@dataclass(frozen=True)
class QuarantineRow:
    """退避の記録の 1 行。`index` は一覧の行の番号（一覧の識別子との組が削除の記録の識別子）。

    `file_id` は一致を確かめたときのデバイスと i ノードの番号、`purge_name` は「削除中」にするときに決めた削除用の名前（「削除中」まで
    進んだ行の目印として残す）。`approval_seq` はそのときの承認の事象の番号、`tried` は条件を一時的に確かめられなかったこと、
    `unnotified` は利用者への報告をまだ置いていないことである。`final_name` は消す直前に移す名前で、移す前に記録する
    （移した後に止まっても、再開のときにその行のファイルを名前で突き合わせられる）。
    `root` は退避したときに承認を確かめた一覧の作業場所で、戻す先をその作業場所に結び付ける。`restore_id` は元のパスへ戻す前に
    記録した、戻すファイルのデバイスと i ノードの番号である（戻した後に止まっても、元のパスのファイルがそれかを確かめられる）。
    `held_sha256` は、中身が一覧と違うと確かめたうえで退避先に残したときの、そのファイルの SHA-256 である（戻すときに、
    i ノードの番号だけでなく中身でも同じファイルかを確かめる）。`restore_name` は、元へ戻す前に確かめた文書を移しておく
    退避先の中の名前で、移す前に記録する（移した後に止まっても、次の実行がその名前で文書を見つけられる）。"""

    index: int
    path: str
    sha256: str
    state: str
    quarantine: str = ""
    file_id: Optional[tuple[int, int]] = None
    purge_name: Optional[str] = None
    approval_seq: Optional[int] = None
    reason: Optional[str] = None
    tried: bool = False
    unnotified: bool = False
    final_name: Optional[str] = None
    root: str = ""
    restore_id: Optional[tuple[int, int]] = None
    held_sha256: Optional[str] = None
    restore_name: Optional[str] = None


@dataclass(frozen=True)
class PurgePlan:
    """完全な削除の対象の行の分け方。消す行・保留にする行・確認済みのまま残す行。"""

    delete: tuple[QuarantineRow, ...]
    held: tuple[QuarantineRow, ...]
    unknown: tuple[QuarantineRow, ...]


def cleanup_resume(origin: Optional[FileId], quarantine: Optional[FileId]) -> str:
    """「退避前」の行の続け方（`move`・`preserve`・`verify`・`verify_keep_origin`・`missing`）。"""
    if quarantine is None:
        return "missing" if origin is None else "move"
    if origin is None:
        return "verify"
    same = (origin.dev, origin.ino) == (quarantine.dev, quarantine.ino)
    return "preserve" if same else "verify_keep_origin"


def purge_rows(rows: Sequence[QuarantineRow], approval: Optional[Answer], checked: Mapping[int, str]) -> PurgePlan:
    """「確認済み」と、名前が残る「削除中」の行のうち、今の承認がある行を、確かめ直しの結果で分ける。

    結果の無い行は、確かめられないものとして残す。"""
    targets = [r for r in rows if approval is not None and r.state in (VERIFIED, PURGING)]

    def of(result_: str) -> tuple[QuarantineRow, ...]:
        return tuple(r for r in targets if checked.get(r.index, CHECK_UNKNOWN) == result_)  # noqa: NDF502 利用者の入力: 結果の無い行は消さない側

    return PurgePlan(of(CHECK_OK), of(CHECK_BROKEN), of(CHECK_UNKNOWN))


def purge_resume(journal: Optional[str], quarantine: Optional[FileId], purging: Optional[FileId]) -> str:
    """「削除中」の行の続け方（`mark_purged`・`unconfirmed`・`recheck`・`rename`・`preserve`・`missing`）。

    手元の記録の最後の種類 `journal` を先に見るので、消した後に止まった行を、消していない行と取り違えない。"""
    if journal == J_DONE:
        return "mark_purged"
    if purging is not None:
        return "recheck" if quarantine is None else "preserve"
    if quarantine is not None:
        return "rename"
    return J_UNCONFIRMED if journal in (J_PLANNED, J_UNCONFIRMED) else J_MISSING


def restoring(row: QuarantineRow) -> bool:
    """戻すと記録して、まだ戻し終えていない行か（途中で止まった `issues restore`）。"""
    return row.restore_id is not None and row.state != RESTORED


def list_disposal(
    operation: str, rows: Sequence[QuarantineRow], held: Collection[int], journal: Mapping[int, str], *, recorded: bool
) -> str:
    """スプリントを完了か中止にした後の一覧の扱い（`remove`・`keep`）。

    `held` は退避先に文書が残っている行の番号、`journal` は行の番号ごとの手元の記録の最後の種類、`recorded` はそれを進捗の記録に
    写したか。戻す途中の行（`restoring`）があれば残す。「削除中」まで進んだ行が無ければ、削除の記録を求めない。最新の回答は判定に使わない。"""
    if operation != "cleanup":
        return REMOVE
    # 戻すと記録して、まだ戻し終えていない行（退避先か戻す途中の名前に文書がありうる）は、続きを打てるよう一覧ごと残す
    if held or any(restoring(r) for r in rows):
        return KEEP
    reached = [r for r in rows if r.purge_name is not None]
    if not reached:
        return REMOVE
    ended = all(journal.get(r.index) in J_ENDED for r in reached)
    return REMOVE if ended and recorded else KEEP
