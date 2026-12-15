"""`strict` の guard が読むシェルの文の分割（区切りで分けたコマンドの語の並び）。

字句は Bash の規則で、入力の先頭から 1 回だけ走査して読む。語ごとに、区切りの演算子か、語か、リダイレクトの転送先かを
見分けて持つ（引用かエスケープした `'>'`・`';'` は語で、演算子にしない）。コマンド置換（`$(...)`・`` `...` ``）・プロセス置換
（`<(...)`・`>(...)`）と、終わりの語を引用しないヒアドキュメントの本文の置換は、Bash が実行するものだけを語の `scripts` に
持つ（単一引用符・エスケープの中は持たない）。標準ライブラリだけで書く（環境が無いときのエントリポイントも `strict` から呼ぶ）。
"""

from __future__ import annotations

import re
from typing import Iterator, List, NamedTuple, Optional, Tuple, Union

from ndf.values import DQUOTE_ESCAPABLE

# シェルの字句のうち、コマンドを区切るもの（長い順に当てる）
_SEPARATORS = ("&&", "||", ";;", "|&", ";", "|", "&", "(", ")")
# 前後のコマンドを別のシェル（サブシェル）で走らせる区切り（パイプライン・裏で走らせる `&`）
PIPES = frozenset({"|", "|&"})
BACKGROUND = "&"
# 引用の外で語を区切る字（Bash のメタ文字）。この後の `#` は語の先頭なのでコメントになる
METACHARS = frozenset(" \t\n;&|()<>")
# 語の中で、引用・エスケープ・置換・メタ文字でない字の並び（まとめて読み、走査の手間を減らす）
_PLAIN = re.compile(r"[^ \t\n;&|()<>'\"\\$`]+")
# 二重引用符の中で、閉じる `"`・エスケープ・置換でない字の並び
_DQUOTE_PLAIN = re.compile(r'[^"\\$`]+')
# 語と語の間の空白（改行は文の区切りなので別に扱う）
_BLANKS = frozenset(" \t")
# ファイル記述子の数字（全角の数字などは数えない）
_ASCII_DIGITS = frozenset("0123456789")
# リダイレクトの演算子（同じ字で始まるものは長い順）。`&` で始まるものは `&&` の後にだけ照らす
_REDIRECTIONS = ("<<<", "<<-", "<<", "<&", "<>", "<", ">>", ">&", ">|", ">", "&>>", "&>")
_HEREDOCS = frozenset({"<<", "<<-"})
# プロセス置換の始まり（語の先頭だけ）
_PROCESS_SUBSTITUTIONS = ("<(", ">(")
# 終わりの語を引用しないヒアドキュメントの本文で、バックスラッシュが外れる字
_HEREDOC_ESCAPABLE = frozenset("$`\\\n")
# バッククォートの置換の中で、バックスラッシュが外れる字
_BACKQUOTE_ESCAPABLE = frozenset("$`\\")
# ANSI-C 引用（`$'...'`）のエスケープ（8 進・16 進・Unicode の形は元の字のまま残す）。hook の context も使う
ANSI_C_ESCAPES = {
    "a": "\a",
    "b": "\b",
    "e": "\x1b",
    "E": "\x1b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "\\": "\\",
    "'": "'",
    '"': '"',
    "?": "?",
}
# 字句の種類（`_NEWLINE` は文の区切りの改行。演算子の直後の改行は数えない）
_OPERATOR, _WORD, _REDIRECT, _NEWLINE = "operator", "word", "redirect", "newline"


class Word(str):
    """語の値（引用とエスケープを外した値。置換は元の字のまま残す）と、Bash がその語で実行する置換の中のスクリプト `scripts`。"""

    scripts: Tuple[str, ...] = ()


class QuotedBackquote(str):
    """`scripts` のうち、二重引用符の中に直に書いたバッククォートの置換（`"$(...)"` の中のものは含まない）。"""


class Redirect(Word):
    """リダイレクトの転送先の語（ヒアドキュメントは終わりの語）。コマンドの引数ではないが、中の置換は実行されるので検査には渡す。

    ヒアドキュメントの `scripts` は、終わりの語を引用しないときの本文の置換である。
    """


class ShellSyntaxError(ValueError):
    """Bash が構文の誤りで実行しない入力。`operator` は転送先の語が無いリダイレクトの演算子。"""

    def __init__(self, operator: str) -> None:
        super().__init__(operator)
        self.operator = operator


class _Heredoc(NamedTuple):
    """本文を待つヒアドキュメント。終わりの語（引用を外した値）、行の先頭のタブを外すか（`<<-`）、終わりの語を引用したか、
    本文の置換を足す転送先の語。"""

    delimiter: str
    strip_tabs: bool
    quoted: bool
    token: Redirect


def parts(text: str) -> Iterator[Union[List[str], str]]:
    """コマンドの語の並びと区切りの字句（`(`・`)`・`|` など、str）を現れた順に。改行で並んだ文は、区切りを挟まない別の並び。

    語の並びには、リダイレクトの転送先を `Redirect` として含める。閉じない引用・置換は ValueError、転送先の語が無い
    リダイレクトは ShellSyntaxError。
    """
    tokens, _ = _Lexer(text).tokens(0, nested=False)
    yield from _split(tokens)


def _word_of(cls: type, value: str, scripts: List[str]) -> Word:
    word = cls(value)
    if scripts:
        word.scripts = tuple(scripts)
    return word


class _Lexer:
    """入力 1 つを先頭から 1 回だけ走査する字句の読み取り。置換の中も同じ走査の続きとして読む。"""

    def __init__(self, text: str) -> None:
        self.text = text
        self.n = len(text)
        self.pending: List[_Heredoc] = []

    def tokens(self, i: int, nested: bool) -> Tuple[List[Tuple[str, str]], int]:
        """`i` から字句（種類と値）を読む。`nested`（置換の中）なら対にならない `)` の位置で終え、その位置を返す。

        走査の位置は、いつも語の先頭か空白にある。そのため、ここで見る `#` はコメントの始まりである（`fix/tag#42` の `#` は
        語の途中なので `_word` が読む）。`case` の中のパターンの `)` では置換を閉じない。
        """
        tokens: List[Tuple[str, str]] = []
        depth = cases = 0
        while i < self.n:
            skipped = self._skipped(i, tokens)
            if skipped is not None:
                i = skipped
                continue
            if nested and self.text[i] == ")" and depth == 0 and cases == 0:
                return tokens, i
            at_start = not tokens or tokens[-1][0] in (_OPERATOR, _NEWLINE)
            i = self._next_token(i, tokens)
            depth, cases = _nesting(tokens[-1], at_start, depth, cases)
        if nested:
            raise ValueError("閉じない置換")
        return tokens, i

    def _skipped(self, i: int, tokens: List[Tuple[str, str]]) -> Optional[int]:
        """`i` の字が字句でない（行の継続・空白・改行・コメント）なら、読み飛ばした次の位置。字句の始まりなら None。

        改行は、語の後ろなら文の区切りとして `tokens` へ足し、待っているヒアドキュメントの本文を読む。
        """
        text, char = self.text, self.text[i]
        if char == "\\" and text.startswith("\n", i + 1):
            return i + 2
        if char in _BLANKS:
            return i + 1
        if char == "\n":
            if tokens and tokens[-1][0] in (_WORD, _REDIRECT):
                tokens.append((_NEWLINE, "\n"))
            return self._heredoc_bodies(i + 1)
        if char == "#":
            newline = text.find("\n", i)
            return self.n if newline < 0 else newline
        return None

    def _next_token(self, i: int, tokens: List[Tuple[str, str]]) -> int:
        """`i` から始まる字句 1 つ（リダイレクト・区切りの演算子・語）を読んで足し、終わりの次の位置を返す。"""
        text = self.text
        redirection = None if text.startswith(_PROCESS_SUBSTITUTIONS, i) else _redirection(text, i)
        if redirection is not None:
            operator, j = redirection
            start = _after_blanks(text, j)
            if start >= self.n or (text[start] in METACHARS and not text.startswith(_PROCESS_SUBSTITUTIONS, start)):
                raise ShellSyntaxError(operator)
            target, end = self._word(start, Redirect)
            if operator in _HEREDOCS:
                token = Redirect(target)  # 終わりの語の中の置換は Bash が実行しない
                quoted = any(char in text[start:end] for char in "'\"\\")
                # Bash は終わりの語を展開せず、引用を外した値で照らす（`$'EOF'` は `EOF`）
                self.pending.append(_Heredoc(str(target), operator == "<<-", quoted, token))
                tokens.append((_REDIRECT, token))
            else:
                tokens.append((_REDIRECT, target))
            return end
        separator = next((op for op in _SEPARATORS if text.startswith(op, i)), None) if text[i] in ";&|()" else None
        if separator is not None:
            tokens.append((_OPERATOR, separator))
            return i + len(separator)
        word, end = self._word(i, Word)
        tokens.append((_WORD, word))
        return end

    def _word(self, i: int, cls: type) -> Tuple[Word, int]:
        """`i` から始まる語と、終わりの次の位置（引用の外のメタ文字の手前まで）。

        単一引用符の中はそのまま、二重引用符の中は `$`・`` ` ``・`"`・`\\` の前のバックスラッシュだけを外す。バックスラッシュと
        改行は消す（行の継続）。置換は元の字のまま値に残し、中のスクリプトを `scripts` に足す。閉じない引用は ValueError。
        """
        text, n = self.text, self.n
        out: List[str] = []
        scripts: List[str] = []
        start = i
        while i < n:
            plain = _PLAIN.match(text, i)
            if plain is not None:
                out.append(plain.group())
                i = plain.end()
                continue
            if text[i] in METACHARS and not (i == start and text.startswith(_PROCESS_SUBSTITUTIONS, i)):
                break
            i = self._piece_into(i, i == start, out, scripts)
        return _word_of(cls, "".join(out), scripts), i

    def _piece_into(self, i: int, at_start: bool, out: List[str], scripts: List[str]) -> int:
        """語の中の `i` から始まる引用・エスケープ・置換の 1 つを `out`（と `scripts`）へ足し、次の位置を返す。"""
        text, char = self.text, self.text[i]
        if char == "'":
            end = text.find("'", i + 1)
            if end < 0:
                raise ValueError("閉じない引用")
            out.append(text[i + 1 : end])
            return end + 1
        if text.startswith("$'", i):
            return self._ansi_c_into(i + 2, out)
        if char == '"' or text.startswith('$"', i):
            return self._double_quoted_into(i + (1 if char == '"' else 2), out, scripts)
        if char == "\\":
            out.append("" if text.startswith("\n", i + 1) else text[i + 1 : i + 2] or "\\")
            return i + 2
        if at_start and text.startswith(_PROCESS_SUBSTITUTIONS, i):
            return self._substitution_into(i, out, scripts)
        return self._expansion_into(i, out, scripts)

    def _expansion_into(self, i: int, out: List[str], scripts: List[str]) -> int:
        """`i` の字が置換の始まりなら、置換を元の字のまま `out` へ、中のスクリプトを `scripts` へ足す。ほかは 1 字を足す。"""
        text = self.text
        if text.startswith("$((", i):
            end = self._arithmetic_end(i + 3, scripts)
        elif text.startswith("$(", i):
            return self._substitution_into(i, out, scripts)
        elif text[i] == "`":
            end = self._backquote_end(i + 1, scripts)
        else:
            end = i + 1
        out.append(text[i:end])
        return end

    def _substitution_into(self, i: int, out: List[str], scripts: List[str]) -> int:
        """`i` から始まる `$(...)`・`<(...)`・`>(...)` を元の字のまま `out` へ、中のスクリプトを `scripts` へ足し、次の位置を返す。"""
        _, close = self.tokens(i + 2, nested=True)
        scripts.append(self.text[i + 2 : close])
        out.append(self.text[i : close + 1])
        return close + 1

    def _arithmetic_end(self, i: int, scripts: List[str]) -> int:
        """算術式（`$((...))`）の閉じる `))` の次の位置。中の置換を `scripts` へ足し、算術式の全体も検査のために足す。"""
        text, n = self.text, self.n
        start, depth = i, 0
        while i < n:
            if text.startswith("))", i) and depth == 0:
                scripts.append(text[start:i])
                return i + 2
            if text[i] == ")":
                depth -= 1
                i += 1
            elif text[i] == "(":
                depth += 1
                i += 1
            elif text[i] == "\\":
                i += 2
            elif text[i] in "$`" or text[i] == '"':
                i = self._double_quoted_into(i + 1, [], scripts) if text[i] == '"' else self._expansion_into(i, [], scripts)
            else:
                i += 1
        raise ValueError("閉じない算術式")

    def _backquote_end(self, i: int, scripts: List[str]) -> int:
        """バッククォートの置換の閉じる `` ` `` の次の位置。中のスクリプト（`\\$`・`` \\` ``・`\\\\` を外した値）を `scripts` へ足す。"""
        text, n = self.text, self.n
        inner: List[str] = []
        while i < n and text[i] != "`":
            if text[i] == "\\" and i + 1 < n:
                inner.append(text[i + 1] if text[i + 1] in _BACKQUOTE_ESCAPABLE else text[i : i + 2])
                i += 2
            else:
                inner.append(text[i])
                i += 1
        if i >= n:
            raise ValueError("閉じない置換")
        scripts.append("".join(inner))
        return i + 1

    def _double_quoted_into(self, i: int, out: List[str], scripts: List[str]) -> int:
        """二重引用符の中身を `out` へ、中の置換を `scripts` へ足し、閉じる `"` の次の位置を返す。閉じなければ ValueError。"""
        text, n = self.text, self.n
        while i < n and text[i] != '"':
            plain = _DQUOTE_PLAIN.match(text, i)
            if plain is not None:
                out.append(plain.group())
                i = plain.end()
            elif text[i] == "\\" and i + 1 < n and text[i + 1] in DQUOTE_ESCAPABLE:
                out.append("" if text[i + 1] == "\n" else text[i + 1])
                i += 2
            else:
                backquote = text[i] == "`"
                i = self._expansion_into(i, out, scripts)
                if backquote:
                    scripts[-1] = QuotedBackquote(scripts[-1])
        if i >= n:
            raise ValueError("閉じない引用")
        return i + 1

    def _ansi_c_into(self, i: int, out: List[str]) -> int:
        """ANSI-C 引用（`$'...'`）の中身をエスケープを解いて `out` へ足し、閉じる `'` の次の位置を返す。閉じなければ ValueError。"""
        text, n = self.text, self.n
        while i < n and text[i] != "'":
            if text[i] == "\\" and i + 1 < n:
                escaped = text[i + 1]
                out.append(ANSI_C_ESCAPES[escaped] if escaped in ANSI_C_ESCAPES else text[i : i + 2])
                i += 2
            else:
                out.append(text[i])
                i += 1
        if i >= n:
            raise ValueError("閉じない引用")
        return i + 1

    def _heredoc_bodies(self, i: int) -> int:
        """改行の後ろの `i` から、本文を待つヒアドキュメントの本文を順に読み、終わりの行の次の位置を返す。

        終わりの行は Bash と同じく論理行で照らす。終わりの語を引用しなければ、行末のバックスラッシュと改行で次の行とつなぐ。
        `<<-` は論理行の先頭のタブだけを外す。終わりの語を引用しない本文は、中の置換を転送先の語の `scripts` に足す。
        """
        n = self.n
        pending, self.pending = self.pending, []
        for heredoc in pending:
            body: List[str] = []
            while i < n:
                line, i = self._logical_line(i, heredoc)
                if line == heredoc.delimiter:
                    break
                body.append(line)
            if not heredoc.quoted and body:
                heredoc.token.scripts = _heredoc_scripts("\n".join(body))
        return min(i, n)

    def _logical_line(self, i: int, heredoc: _Heredoc) -> Tuple[str, int]:
        """`i` から始まる本文の論理行と、次の行の位置。"""
        text, n = self.text, self.n
        newline = text.find("\n", i)
        end = n if newline < 0 else newline
        line = text[i:end].lstrip("\t") if heredoc.strip_tabs else text[i:end]
        while not heredoc.quoted and _ends_with_continuation(line) and end < n:
            newline = text.find("\n", end + 1)
            following = n if newline < 0 else newline
            line, end = line[:-1] + text[end + 1 : following], following
        return line, end + 1


def _nesting(token: Tuple[str, str], at_start: bool, depth: int, cases: int) -> Tuple[int, int]:
    """字句 1 つを読んだ後の、括弧の深さと `case` の深さ（`case` の中のパターンの `)` で置換を閉じないために数える）。"""
    kind, value = token
    if kind == _OPERATOR and value in ("(", ")"):
        return (depth + 1 if value == "(" else max(depth - 1, 0)), cases
    if kind == _WORD and at_start and value in ("case", "esac"):
        return depth, (cases + 1 if value == "case" else max(cases - 1, 0))
    return depth, cases


def _ends_with_continuation(line: str) -> bool:
    """行末に、エスケープされていないバックスラッシュがあるか。"""
    return (len(line) - len(line.rstrip("\\"))) % 2 == 1


def _heredoc_scripts(body: str) -> Tuple[str, ...]:
    """終わりの語を引用しないヒアドキュメントの本文で、Bash が実行する置換の中のスクリプト。"""
    lexer = _Lexer(body)
    scripts: List[str] = []
    i = 0
    while i < lexer.n:
        if body[i] == "\\" and i + 1 < lexer.n and body[i + 1] in _HEREDOC_ESCAPABLE:
            i += 2
        else:
            i = lexer._expansion_into(i, [], scripts)
    return tuple(scripts)


def _redirection(text: str, i: int) -> Optional[Tuple[str, int]]:
    """`i`（語の先頭）から始まるリダイレクトの演算子と、演算子の後ろの位置。リダイレクトでなければ None。

    照らすのは、先頭が `<`・`>`・`&` か、`<`・`>` に隣接する ASCII の数字（ファイル記述子）のときだけである。空白を挟んだ
    数字（`5085 >out` の `5085`）は引数。`&&` は区切りで、`&&>x` の 2 つ目の `&` を `&>` と読まない。
    """
    j = i
    while j < len(text) and text[j] in _ASCII_DIGITS:
        j += 1
    if j >= len(text) or text[j] not in "<>&" or (j > i and text[j] == "&") or text.startswith("&&", j):
        return None
    operator = next((op for op in _REDIRECTIONS if text.startswith(op, j)), None)
    return None if operator is None else (operator, j + len(operator))


def _after_blanks(text: str, j: int) -> int:
    while j < len(text) and (text[j] in _BLANKS or text.startswith("\\\n", j)):
        j += 2 if text[j] == "\\" else 1
    return j


def _split(tokens: List[Tuple[str, str]]) -> Iterator[Union[List[str], str]]:
    words: List[str] = []
    for kind, value in tokens:
        if kind in (_OPERATOR, _NEWLINE):
            if words:
                yield words
            words = []
            if kind == _OPERATOR:
                yield value
        else:
            words.append(value)
    if words:
        yield words
