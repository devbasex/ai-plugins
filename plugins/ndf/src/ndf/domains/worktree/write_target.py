"""シェルのコマンドとパッチの本文から、書き込み先を推定する（worktree の guard の判断が使う）。

対象は 4 つの形に限る: 直接の書き換え（`sed -i`）・出力の付け替え（`>`・`>>`・`&>`・`&>>`・`>|`・`>&`・`<>`）・
標準入力からの書き出し（`tee`）・複製と移動（`cp`・`mv`）。
構文木は tree-sitter-bash で作る（docs/specifications/ndf-rebuild-libraries.md の決定 14）。

**同じコマンドの中で先に実行される `cd` を反映する。** 起点（`base`）を渡すと出力は絶対パスになり、移動先を決められない
形（`cd` 単独・`cd -`・展開前の変数・条件つきの `cd`・ループや分岐の中の `cd`）の後は、相対パスの書き込み先を出さない。
起点を渡さない呼び方では字面のまま返す。展開前の変数を含む語は、どのパスを指すかを決められないので出さない。
構文を読み切れないコマンドは推定しない（`scan` は None、`shell_targets` は空を返す）。hook への結線は hook の側が持つ。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, replace
from typing import Any, Optional

from ndf.domains.hooks.context import _WORD_NODES, shell_tree, wrapper_options
from ndf.domains.hooks.strict_shell import _REDIRECTIONS
from ndf.values import filled

# 書き込み先として扱わない語
NOT_TARGET = frozenset({"", ";", "&&", "/dev/null", "/dev/stdout", "/dev/stderr"})
# 続きを実行しない語（`cd x || exit` の右辺）
NONCONT = frozenset({"exit", "return", "break", "continue"})
# 書き込む向きのリダイレクト（`>` を含む演算子）
WRITE_OPS = frozenset(op for op in _REDIRECTIONS if ">" in op)
# 本体を順に読む文の並び
SEQUENCES = frozenset({"program", "compound_statement", "do_group", "else_clause", "elif_clause", "case_item"})
# 中で cd すると、その後の現在地を決められない構文
BRANCHES = frozenset({"if_statement", "while_statement", "for_statement", "c_style_for_statement", "case_statement"})
# 語の中で部分シェルとして読む置換
SUBSTITUTIONS = frozenset({"command_substitution", "process_substitution"})
# 引用を外して読む語
WORDS = _WORD_NODES
# 構文の種類 → 読み方（`_Scan` のメソッドの名前）。表に無い種類は中の置換だけを読む
DISPATCH = {
    **dict.fromkeys(SEQUENCES, "sequence"),
    **dict.fromkeys(BRANCHES, "branch"),
    "redirected_statement": "redirected",
    "command": "plain",
    "list": "andor",
    "pipeline": "pipeline",
    "subshell": "subshell",
    "negated_command": "negated",
    "function_definition": "function",
}
SED_INPLACE = re.compile(r"-[a-zA-Z]*i([a-zA-Z]*|\..*)")
PATCH_MARKS = ("*** Update File: ", "*** Add File: ", "*** Delete File: ", "*** Move to: ")
# GNU xargs が `-n` の値として受ける数（先頭の空白と符号を許す。`strtol` と同じ）
XARGS_NUMBER = re.compile(r"\s*([+-]?\d+)")
# `cp`・`mv`（GNU coreutils）のオプションのうち、値を取るもの。短い形は同じ語の残りか次の語、長い形は `=` の後か次の語
CP_MV_SHORT_VALUES = frozenset("tS")
CP_MV_LONG_VALUES = frozenset({"--target-directory", "--suffix", "--no-preserve", "--sparse"})


# 末尾のシンボリックリンクの扱い（`normalize_path` の `last`）: たどる・たどらない（リンク自体を置き換える）・
# ディレクトリを指すときだけたどる（`mv` と `cp --remove-destination` は既存のディレクトリの中へ書き、ほかはリンクを置き換える）
FOLLOW, KEEP, INTO_DIR = "follow", "keep", "dir"


def normalize_path(path: str, cwd: str, last: str = FOLLOW) -> str:
    """絶対パスへ直す。ファイルシステムと同じく先頭から 1 要素ずつたどり、途中の実在するシンボリックリンクはその場で実体へ直す。

    `..` はそこまでの実体の親へ戻る（`docs/link/../x` の `link` が `src/cache` を指せば `src/x`）。実在しない要素は字面のまま
    つなぎ、`..` は字面で畳む（存在しないパスで `..` が残ると、前方一致の「配下か」の判定をすり抜ける。`<対象>/a/../../外`）。
    末尾の要素がリンクなら `last` に従う（`sed -i` と `mv -T` はリンク自体を置き換えるので、たどらない）。
    """
    parts = [p for p in (path if path.startswith("/") else f"{cwd}/{path}").split("/") if p not in ("", ".")]
    cur = "/"
    for k, part in enumerate(parts):
        if part == "..":
            cur = os.path.dirname(cur) or "/"
            continue
        nxt = os.path.join(cur, part)
        follow = k < len(parts) - 1 or last == FOLLOW or (last == INTO_DIR and os.path.isdir(nxt))
        cur = os.path.realpath(nxt) if follow and os.path.islink(nxt) else nxt
    return cur


def _lexical(path: str) -> str:
    """`.` と `..` を字面で畳んだ絶対パス（bash の `cd` は既定で、リンクをたどる前に `..` を畳む）。"""
    parts: list[str] = []
    for part in path.split("/"):
        if part == "..":
            parts = parts[:-1]
        elif part not in ("", "."):
            parts.append(part)
    return "/" + "/".join(parts)


def resolve(paths: list[str], base: str) -> list[str]:
    """書き込み先を、`base` を起点に実体のパスへ直す（hook の guard と `ndf worktree guard` が同じ規則で書き込み先を扱う）。"""
    return [normalize_path(p, base) for p in paths if p]


def _text(node: Any) -> str:
    return node.text.decode("utf-8", "replace")


def _unquote(node: Any) -> str:
    """語の字面（引用を外す）。展開を含む語は `$` を残し、書き込み先から外せるようにする。"""
    text = _text(node)
    if node.type == "raw_string":
        return text[1:-1]
    if node.type == "string":
        inner = text[1:-1]
        return inner if not any(c.type in ("simple_expansion", "expansion", "command_substitution") for c in node.children) else "$" + inner
    if node.type == "concatenation":
        return "".join(_unquote(c) for c in node.children)
    if node.type in ("simple_expansion", "expansion", "command_substitution"):
        return "$" + text
    return text.replace("\\", "")


@dataclass
class _Location:
    """現在地。`cwd` が `None` なら相対パスの起点を決められない。`moving` は中で cd する関数の名前。"""

    base: Optional[str]
    cwd: Optional[str]
    cds: int = 0
    moving: set[str] = field(default_factory=set)

    def copy(self) -> "_Location":
        return _Location(self.base, self.cwd, self.cds, set(self.moving))


@dataclass(frozen=True)
class _AndOr:
    """`&&`・`||` の並びを読んだ結果。"""

    cd_count: int  # 数えた cd の数
    ends_with_cd: bool  # 最後が cd か
    crossed_or: bool  # `||` を跨いだか
    conditional_cd: bool  # 条件つきの cd があったか


class _Scan:
    """構文木を bash の実行の順に読み、書き込み先を `out` へ積む。"""

    def __init__(self) -> None:
        self.out: list[str] = []
        # 並び・パイプの末尾に付いたリダイレクト（構文木は並び全体に付ける）を、最後のコマンドへ付け直す
        self.pending: dict[int, list[Any]] = {}

    def take(self, n: Any) -> list[Any]:
        return self.pending.pop(n.id) if n.id in self.pending else []

    def emit(self, value: str, st: _Location, last: str = FOLLOW) -> None:
        if value in NOT_TARGET or value.startswith(("&", "|")) or "$" in value:
            return
        if st.base is None:
            self.out.append(value)
            return
        if value == "~" or value.startswith("~/"):
            value = os.environ.get("HOME", "") + value[1:]
        elif value.startswith("~"):
            return
        if not value.startswith("/"):
            if st.cwd is None:
                return
            value = f"{st.cwd}/{value}"
        self.out.append(normalize_path(value, "/", last))

    def node(self, n: Any, st: _Location) -> None:
        getattr(self, DISPATCH[n.type] if n.type in DISPATCH else "substitutions")(n, st)

    def plain(self, n: Any, st: _Location) -> None:
        self.command(n, st, [])

    def pipeline(self, n: Any, st: _Location) -> None:
        for c in n.named_children:
            self.node(c, st.copy())

    def subshell(self, n: Any, st: _Location) -> None:
        self.sequence(n, st.copy())

    def negated(self, n: Any, st: _Location) -> None:
        for c in n.named_children:
            self.node(c, st)

    def branch(self, n: Any, st: _Location) -> None:
        """分岐とループ。中で cd したら、その後の現在地を決められない。"""
        before = st.cds
        self.substitutions(n, st)
        for c in n.named_children:
            if c.type not in WORDS:
                self.node(c, st)
        if st.cds > before:
            st.cwd = None

    def sequence(self, n: Any, st: _Location) -> None:
        for c in n.named_children:
            if c.type == "comment" or c.type in WORDS:
                continue
            nxt = c.next_sibling
            self.node(c, st.copy() if nxt is not None and nxt.type == "&" else st)

    def function(self, n: Any, st: _Location) -> None:
        name, body = n.child_by_field_name("name"), n.child_by_field_name("body")
        inner = st.copy()
        if body is not None:
            self.node(body, inner)
        if inner.cds > st.cds and name is not None:
            st.moving.add(_text(name))

    def andor(self, n: Any, st: _Location) -> None:
        if self._andor(n, st).conditional_cd:
            # 条件つきの cd（`cmd && cd x`）の後は、cd が走ったかを字面から決められない
            st.cwd = None

    def _side(self, n: Any, st: _Location) -> int:
        before = st.cds
        self.node(n, st)
        return st.cds - before

    def _andor(self, n: Any, st: _Location) -> _AndOr:
        kids = [c for c in n.children if c.type != "comment"]
        left, op, right = kids[0], kids[1].type, kids[-1]
        entry = st.cwd
        if left.type == "list":
            first = self._andor(left, st)
        else:
            first = _AndOr(self._side(left, st), _is_cd(left), False, False)
        c1 = first.cd_count
        if op == "&&":
            c2 = self._side(right, st)
            return _AndOr(c1 + c2, _is_cd(right), first.crossed_or, first.conditional_cd or bool(c2 and not first.ends_with_cd))
        fail = st.copy()
        fail.cwd = entry if c1 == 1 and first.ends_with_cd else (None if c1 else fail.cwd)
        if not first.crossed_or and _noncontinuing(right):
            self.node(right, fail)  # `|| exit` を過ぎたなら左辺は成功している
            return _AndOr(0, False, False, False)
        st.cwd = fail.cwd
        c2 = self._side(right, st)
        if c1 + c2:
            st.cwd = None
        return _AndOr(c1 + c2, _is_cd(right), True, first.conditional_cd)

    def redirected(self, n: Any, st: _Location) -> None:
        body = n.child_by_field_name("body")
        redirects = [c for c in n.named_children if c != body] + self.take(n)
        if body is not None and body.type in ("list", "pipeline"):
            last = _last_statement(body)
            self.pending[last.id] = redirects
            self.node(body, st)
            return
        if body is not None and body.type == "command":
            self.command(body, st, redirects)
            return
        self.redirects(redirects, st)  # 複合コマンドのリダイレクトは入る前の位置で開く
        if body is not None:
            self.node(body, st)

    def redirects(self, nodes: list[Any], st: _Location) -> None:
        for r in nodes:
            self.substitutions(r, st)
            if r.type == "heredoc_redirect":
                self.redirects([c for c in r.named_children if c.type == "file_redirect"], st)
                continue
            value = _redirect_target(r) if r.type == "file_redirect" else None
            if value is not None:
                self.emit(value, st)

    def substitutions(self, n: Any, st: _Location) -> None:
        """語の中のコマンド置換とプロセス置換を、部分シェルとして読む。語そのものが置換（`echo $(…)`）でも読む。"""
        stack = [(n, False)]
        while stack:
            c, arith = stack.pop()
            inner = arith or _heredoc_arithmetic(c)
            if c.type in SUBSTITUTIONS and not (inner and _text(c).startswith("$((")):
                self.sequence(c, st.copy())
            else:
                # ヒアドキュメントの本文の `$((…))` は算術展開なので、中の `>` などを読まず、中のコマンド置換だけを読む
                stack.extend((k, inner) for k in c.children)

    def command(self, n: Any, st: _Location, redirects: list[Any]) -> None:
        redirects = [*redirects, *self.take(n)]
        words: list[str] = []
        sources: list[str] = []
        for c in n.named_children:
            self.substitutions(c, st)
            target = c.named_children[0] if c.type == "command_name" and c.named_children else c
            if target.type in WORDS:
                words.append(_unquote(target))
                sources.append(_text(target))
            elif c.type == "file_redirect":
                redirects = [*redirects, c]
        for value, last in command_targets(words, sources):
            self.emit(value, st, last)
        self.redirects(redirects, st)  # リダイレクトは cd より前の位置で開く
        name = words[0] if words else ""
        if st.base is not None and name in st.moving:
            st.cwd = None
        if name == "cd" and st.base is not None:
            _apply_cd(st, words[1:])


def _redirect_target(r: Any) -> Optional[str]:
    """`file_redirect` 1 個が書き込む先の字面。書き込む向きでない・ファイル記述子の複製（`>&2`・`>&-`）なら `None`。"""
    op = next((c.type for c in r.children if not c.is_named), "")
    if op == "<" and any(c.is_error and _split_read_write(c) for c in r.children):
        op = "<>"  # 構文木は `<> f` の `>` を ERROR に割る（`_split_read_write`）
    dest = r.child_by_field_name("destination")
    if dest is None or op not in WRITE_OPS:
        return None
    value = _unquote(dest)
    if op == ">&" and (value == "-" or value.isdigit()):
        return None
    return value


def _last_statement(n: Any) -> Any:
    """並び・パイプの最後の文。"""
    while n.type in ("list", "pipeline"):
        kids = [c for c in n.named_children if c.type != "comment"]
        if not kids:
            break
        n = kids[-1]
    return n


def _is_cd(n: Any) -> bool:
    body = n.child_by_field_name("body") if n.type == "redirected_statement" else n
    name = body.child_by_field_name("name") if body is not None and body.type == "command" else None
    return name is not None and _text(name) == "cd"


def _noncontinuing(n: Any) -> bool:
    """`exit`・`return`・`break`・`continue`（か、それで終わる `{ …; }`）か。"""
    if n.type == "redirected_statement" and n.child_by_field_name("body") is not None:
        n = n.child_by_field_name("body")
    if n.type == "compound_statement":
        return any(_noncontinuing(c) for c in n.named_children)
    name = n.child_by_field_name("name") if n.type == "command" else None
    return name is not None and _text(name) in NONCONT


def _apply_cd(st: _Location, args: list[str]) -> None:
    """`cd` の引数から現在地を進める。移動先を字面から決められなければ `cwd` を `None` にする。"""
    st.cds += 1
    dest = next((a for a in args if a == "--" or not a.startswith("-")), "")
    if dest == "--":
        rest = args[args.index("--") + 1 :]
        dest = rest[0] if rest else ""
    opts = "".join(a[1:] for a in args[: args.index(dest)] if a.startswith("-") and a != "--") if dest in args else ""
    # `-P` はリンクを解決した実体へ移る。`-L`（既定）はリンクをたどる前に `..` を畳む。後に書いたほうが効く
    physical = opts.rfind("P") > opts.rfind("L")
    if not dest or "$" in dest or dest.startswith("~"):
        st.cwd = None
    elif not dest.startswith("/") and st.cwd is None:
        return
    elif physical:
        st.cwd = normalize_path(dest, st.cwd or "/")
    else:
        st.cwd = _lexical(dest if dest.startswith("/") else f"{st.cwd}/{dest}")


# `flock` のオプション（util-linux）。値を取るもの・子をシェルの文字列で受けるもの・値を取らないもの
FLOCK_VALUES = frozenset({"-w", "--wait", "--timeout", "-E", "--conflict-exit-code"})
FLOCK_SCRIPT = frozenset({"-c", "--command"})
FLOCK_FLAGS = frozenset(
    {
        "-s",
        "--shared",
        "-x",
        "-e",
        "--exclusive",
        "-u",
        "--unlock",
        "-n",
        "--nb",
        "--nonblock",
        "-o",
        "--close",
        "-F",
        "--no-fork",
        "--verbose",
    }
)
# `xargs` の置換の文字列の既定（`-i`・`--replace` に値が無いとき）
XARGS_REPLACE = "{}"


@dataclass(frozen=True)
class _Wrap:
    """外側のラッパーから子のコマンドへ引き継ぐもの。

    - `where`: `env -C` の移動先（入れ子の `env` の分を実行の順につなぐ。空は元の位置、None は入力で決まり分からない）
    - `appended`: 入力を引数の末尾に足す `xargs` の下か（末尾の引数で決まる `cp`・`mv` の書き込み先は分からない）
    - `replace`: 置換のモードの `xargs` の置換の文字列（それを含む語は入力で決まる）
    """

    where: Optional[str] = ""
    appended: bool = False
    replace: tuple[str, ...] = ()

    def by_input(self, value: str) -> bool:
        """`xargs` の入力で決まる語か。"""
        return any(r in value for r in self.replace)

    def chdir(self, value: str) -> "_Wrap":
        """`env -C <value>` で移った後。"""
        if self.by_input(value):
            return replace(self, where=None)
        if value.startswith("/"):
            return replace(self, where=value)
        if self.where is None:
            return self  # 分からない位置からの相対の移動先も分からない
        if not self.where:
            return replace(self, where=value)
        return replace(self, where=f"{self.where.rstrip('/')}/{value}")


def command_targets(words: list[str], sources: Optional[list[str]] = None) -> list[tuple[str, str]]:
    """1 つのコマンドの語の並びから、`tee`・`sed -i`・`cp`・`mv` の書き込み先を語の順に並べる。

    返すのは（正規化の前の字面, 末尾のリンクの扱い。`normalize_path` の `last`）の並び。`words` は引用を外した値、
    `sources` は構文木の字面（省くと `words`）。実行するコマンドの名前は、先頭のラッパー（`env`・`timeout`・`xargs` ほか。
    `hooks.context` の表と解析）と `flock <ロックファイル>` を外した最初の語で決める。引数に現れた `tee` などはコマンドとして
    読まない（`rg -n tee README.md` は書き込まない）。`env -C <dir>` の後の相対パスは `<dir>` から解く（外側のリダイレクトは
    元の位置のまま）。
    """
    return _targets(tuple(words), tuple(sources if sources is not None else words), _Wrap())


def _invocations(applied: list[tuple[str, str, str]]) -> list[tuple[str, list[tuple[str, str]]]]:
    """`wrapper_options` が読んだオプションを、ラッパーの呼び出しごとに（名前, [(オプション, 値)…]）へ分ける。"""
    out: list[tuple[str, list[tuple[str, str]]]] = []
    for name, flag, value in applied:
        if not flag:
            out.append((name, []))
        elif out:
            out[-1][1].append((flag, value))
    return out


def _targets(words: tuple[str, ...], sources: tuple[str, ...], wrap: _Wrap) -> list[tuple[str, str]]:
    argv, src, applied = wrapper_options(words, sources)
    if not argv:
        return []
    wrap = _wrapped(applied, wrap)
    name, args = os.path.basename(argv[0]), list(argv[1:])
    if name == "flock":
        child = _flock_child(args)
        return _targets(tuple(args[child:]), tuple(src[1 + child :]), wrap) if child else []
    found = [(f, last) for f, last in _command_targets(name, args, wrap) if not wrap.by_input(f)]
    if wrap.where is None:
        return [(f, last) for f, last in found if f.startswith(("/", "~"))]  # 移動先が分からなければ絶対パスだけ
    if not wrap.where:
        return found
    return [(f if not f or f.startswith(("/", "~")) else f"{wrap.where.rstrip('/')}/{f}", last) for f, last in found]


def _wrapped(applied: list[tuple[str, str, str]], wrap: _Wrap) -> _Wrap:
    """外したラッパー（`xargs`・`env -C`）が書き込み先の読み方を変える分を、`wrap` に重ねる。"""
    for name, opts in _invocations(applied):
        if name == "xargs":
            mode = _xargs_replace(opts)
            wrap = replace(wrap, appended=wrap.appended or mode is None, replace=wrap.replace + ((mode,) if mode else ()))
        elif name == "env":
            dirs = [v for f, v in opts if f in ("-C", "--chdir")]
            if dirs:
                wrap = wrap.chdir(dirs[-1])  # 1 回の env では最後の -C だけが効く
    return wrap


def _command_targets(name: str, args: list[str], wrap: _Wrap) -> list[tuple[str, str]]:
    """書き込むコマンド（`tee`・`sed -i`・`cp`・`mv`）の、（書き込み先, リンクの扱い）。ほかのコマンドは空。"""
    if name == "tee":
        return [(a, FOLLOW) for a in args if not a.startswith("-")]
    if name == "sed":
        last = FOLLOW if "--follow-symlinks" in args else KEEP  # GNU sed -i はリンク自体を置き換える
        return [(f, last) for f in sed_inplace_files(args)]
    if name not in ("cp", "mv"):
        return []
    parsed = cp_mv_args(args)
    if wrap.appended and parsed.target_dir is None:
        return []  # 書き込み先は最後の引数で、xargs が入力を末尾に足す
    # `mv` と `cp --remove-destination` は既存のリンクを置き換える（ディレクトリを指すリンクなら、その中へ書く）。
    # ほかの `cp` は既存のリンクの先へ書く
    if name == "mv" or parsed.remove_destination:
        return [(parsed.destination, KEEP if parsed.no_target_dir else INTO_DIR)]
    return [(parsed.destination, FOLLOW)]


def _xargs_replace(opts: list[tuple[str, str]]) -> Optional[str]:
    """1 回の `xargs` の置換の文字列。置換のモードでなければ（入力を末尾に足すなら）None。

    GNU xargs は `-I`・`-i`・`--replace` と `-L`・`-l`・`--max-lines`・`-n`・`--max-args` のうち後に書いたものに従う。
    ただし置換の後の `-n 1` は置換をやめない。`-n` の値は数として読む（`-n01`・`-n+1` も 1）。
    """
    mode: Optional[str] = None
    for flag, value in opts:
        if flag == "-I":
            mode = value if filled(value) else None
        elif flag in ("-i", "--replace"):
            mode = value or XARGS_REPLACE
        elif flag in ("-L", "-l", "--max-lines") or (flag in ("-n", "--max-args") and _xargs_number(value) != 1):
            mode = None
    return mode


def _xargs_number(value: str) -> Optional[int]:
    """GNU xargs が読む `-n` の値。数でなければ None。"""
    m = XARGS_NUMBER.fullmatch(value)
    return int(m.group(1)) if m else None


def _flock_child(args: list[str]) -> int:
    """`flock [オプション] <ロックファイル> <コマンド>…` の子のコマンドの位置（引数の添字）。

    子が無い・シェルの文字列（`-c`）で受ける・読めないオプションなら 0。短いオプションはまとめた形（`-nw 5`）も読む。
    """
    k = 0
    while k < len(args) and args[k].startswith("-") and args[k] != "-":
        word = args[k]
        k += 1
        if word == "--":
            break
        took = _flock_option(word, args[k] if k < len(args) else None)
        if took is None:
            return 0
        k += took
    return k + 1 if k + 1 < len(args) else 0


def _flock_option(word: str, following: Optional[str]) -> Optional[int]:
    """`flock` のオプション 1 語が、後ろから取る語の数（0 か 1）。子をシェルの文字列で受ける・知らない・値が無ければ None。"""
    if word.startswith("--"):
        name, eq, _ = word.partition("=")
        if name in FLOCK_SCRIPT:
            return None
        if name in FLOCK_VALUES:
            return 0 if eq else (1 if following is not None else None)
        return 0 if name in FLOCK_FLAGS and not eq else None
    for j, ch in enumerate(word[1:], start=2):
        flag = "-" + ch
        if flag in FLOCK_SCRIPT:
            return None
        if flag in FLOCK_VALUES:
            return 0 if word[j:] else (1 if following is not None else None)
        if flag not in FLOCK_FLAGS:
            return None
    return 0


def _sed_kind(a: str) -> str:
    """sed の引数 1 つの種類: `inplace`・`script_next`（次の語が台本）・`script`・`flag`・`operand`。"""
    if a == "--in-place" or a.startswith("--in-place="):
        return "inplace"
    if a in ("-e", "-f", "--expression", "--file"):
        return "script_next"
    if a.startswith(("--expression=", "--file=", "-e", "-f")):
        return "script"
    if a.startswith("-"):
        return "inplace" if SED_INPLACE.fullmatch(a) else "flag"
    return "operand"


def sed_inplace_files(args: list[str]) -> list[str]:
    """`sed -i` が書き換えるファイル（台本の後の被演算子）。`-i` が無ければ空。"""
    inplace, script_seen, skip, files = False, False, False, []
    for a in args:
        kind = "skipped" if skip else _sed_kind(a)
        skip = kind == "script_next"
        inplace = inplace or kind == "inplace"
        if kind == "operand" and script_seen:
            files.append(a)
        script_seen = script_seen or kind in ("script_next", "script", "operand")
    return files if inplace else []


@dataclass(frozen=True)
class CpMvArgs:
    """`cp`・`mv` の引数を 1 度だけ読んだ結果（`cp_mv_args`）。"""

    operands: tuple[str, ...]
    target_dir: Optional[str]  # `-t`・`--target-directory` の値。無ければ None（値の語が無ければ空）
    no_target_dir: bool  # `-T`・`--no-target-directory`
    remove_destination: bool  # `--remove-destination`（既存の書き込み先を消してから作る）

    @property
    def destination(self) -> str:
        """書き込み先。`-t` の値があればそれ、無ければ最後の被演算子。"""
        if self.target_dir:
            return self.target_dir
        return self.operands[-1] if self.operands else ""


def cp_mv_args(args: list[str]) -> CpMvArgs:
    """`cp`・`mv` の引数を GNU の getopt と同じ順に読む。短いオプションの連結（`-vt <d>`）と `--` の後の被演算子を扱う。"""
    operands: list[str] = []
    tdir: Optional[str] = None
    no_dir = remove = ended = False
    k = 0
    while k < len(args):
        a = args[k]
        k += 1
        if ended or a == "-" or not a.startswith("-"):
            operands.append(a)
            continue
        if a == "--":
            ended = True
            continue
        if a.startswith("--"):
            name, eq, value = a.partition("=")
            if name in CP_MV_LONG_VALUES and not eq:
                value, k = (args[k], k + 1) if k < len(args) else ("", k)
            tdir = value if name == "--target-directory" else tdir
            no_dir = no_dir or name == "--no-target-directory"
            remove = remove or name == "--remove-destination"
            continue
        tdir, short_no_dir, k = _cp_mv_short(a, args, k, tdir)
        no_dir = no_dir or short_no_dir
    return CpMvArgs(tuple(operands), tdir, no_dir, remove)


def _cp_mv_short(word: str, args: list[str], k: int, tdir: Optional[str]) -> tuple[Optional[str], bool, int]:
    """短いオプションの連結 `word` を読む。（書き込み先のディレクトリ, `-T` があったか, 次に読む引数の位置）。"""
    no_dir = False
    for j, ch in enumerate(word[1:], start=2):
        if ch in CP_MV_SHORT_VALUES:  # 値は同じ語の残りか、次の語
            value = word[j:]
            if not value:
                value, k = (args[k], k + 1) if k < len(args) else ("", k)
            return (value if ch == "t" else tdir), no_dir, k
        no_dir = no_dir or ch == "T"
    return tdir, no_dir, k


def _split_read_write(n: Any) -> bool:
    """`<>` を割った ERROR か（tree-sitter-bash は `<>` を演算子として読まない）。

    `<` と `>` が続いているときだけ当たる（`< >` は bash も読めない）。被演算子が空白の後にあれば `<` の後ろの `>` だけが ERROR になり（`_redirect_target` が `<>` と読み直す）、密着していれば
    `<` だけが ERROR になって、すぐ後ろに `>` のリダイレクトが続く（書き込み先はそのリダイレクトから出る）。
    """
    text, prev, nxt = _text(n), n.prev_sibling, n.next_sibling
    if text == ">" and prev is not None and prev.type == "<" and prev.end_byte == n.start_byte:
        return n.parent is not None and n.parent.type == "file_redirect"
    return text == "<" and nxt is not None and nxt.type == "file_redirect" and nxt.start_byte == n.end_byte and _text(nxt).startswith(">")


def _heredoc_arithmetic(n: Any) -> bool:
    """ヒアドキュメントの本文の `$((…))`（構文木はコマンド置換と読むが算術展開で、中の ERROR は読み違いである）。"""
    return n.type == "command_substitution" and n.parent is not None and n.parent.type == "heredoc_body" and _text(n).startswith("$((")


def _unparsed_nodes(root: Any) -> bool:
    """構文木に、読み直せない ERROR か欠けた字句があるか。`<>` の割れとヒアドキュメントの本文の `$((…))` は数えない。"""
    if not root.has_error:
        return False
    stack = [root]
    while stack:
        n = stack.pop()
        if _heredoc_arithmetic(n):
            continue
        if n.is_missing or (n.is_error and not _split_read_write(n)):
            return True
        stack.extend(c for c in n.children if c.has_error or c.is_missing)
    return False


def scan(command: str, base: str = "") -> Optional[list[str]]:
    """シェルのコマンドの書き込み先（実行の順。重複あり）。構文を読み切れなければ None（書き込まないコマンドの空と区別する）。

    構文木は `hooks.context.shell_tree` で作り（同じ文は先の guard と同じ構文木を使う）、読み切れるかの判定と書き込み先の
    推定の両方に使う。`base` を渡すと絶対パスで返す。
    """
    if not command:
        return []
    root = shell_tree(command).root_node  # 先の guard（`ctx.shell` ほか）が作った構文木を使う
    if _unparsed_nodes(root):
        return None
    walk = _Scan()
    walk.node(root, _Location(base if base else None, base if base else None))  # noqa: NDF501 利用者の入力: 起点の無いコマンドは保存先を決めない
    return walk.out


def shell_targets(command: str, base: str = "") -> list[str]:
    """シェルのコマンドの書き込み先（`scan` と同じ）。読み切れなければ空。"""
    found = scan(command, base)
    return found if found is not None else []


def patch_targets(patch: str) -> list[str]:
    """`apply_patch` の本文（`*** Update File: <パス>` ほかの行）の書き込み先。"""
    out = []
    for line in patch.splitlines():
        mark = next((m for m in PATCH_MARKS if line.startswith(m)), None)
        target = line[len(mark) :].strip() if mark is not None else ""
        if target:
            out.append(target)
    return out
