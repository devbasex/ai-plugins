"""`strict` の guard が読むシェルの文の分割（区切りで分けたコマンドの語の並び）。

字句は Bash の規則で 1 回だけ走査して読む。語ごとに、区切りの演算子か、語か、リダイレクトの転送先かを見分けて持つ
（引用かエスケープした `'>'`・`';'` は語で、演算子にしない）。標準ライブラリだけで書く（環境が無いときのエントリポイントも
`strict` から呼ぶ）。
"""

from __future__ import annotations

from typing import Iterator, List, Optional, Tuple, Union

# シェルの字句のうち、コマンドを区切るもの（長い順に当てる）
_SEPARATORS = ("&&", "||", ";;", "|&", ";", "|", "&", "(", ")")
# 前後のコマンドを別のシェル（サブシェル）で走らせる区切り（パイプライン・裏で走らせる `&`）
PIPES = frozenset({"|", "|&"})
BACKGROUND = "&"
# 引用の外で語を区切る字（Bash のメタ文字）。この後の `#` は語の先頭なのでコメントになる
METACHARS = frozenset(" \t\n;&|()<>")
# 語と語の間の空白
_BLANKS = frozenset(" \t\n")
# ファイル記述子の数字（全角の数字などは数えない）
_ASCII_DIGITS = frozenset("0123456789")
# リダイレクトの演算子（同じ字で始まるものは長い順）。`&` で始まるものは `&&` の後にだけ照らす
_REDIRECTIONS = ("<<<", "<<-", "<<", "<&", "<>", "<", ">>", ">&", ">|", ">", "&>>", "&>")
_HEREDOCS = frozenset({"<<", "<<-"})
# 二重引用符の中でバックスラッシュが外れる字（Bash の引用の規則。改行は行の継続として消える）。hook の context と guards も使う
DQUOTE_ESCAPABLE = frozenset('$`"\\\n')
# 字句の種類
_OPERATOR, _WORD, _REDIRECT = "operator", "word", "redirect"


class Redirect(str):
    """リダイレクトの転送先の語。コマンドの引数ではないが、中のコマンド置換は実行されるので検査には渡す。"""


class Heredoc(tuple):
    """ヒアドキュメントの終わりの語（引用を外した値）と、行の先頭のタブを外して照らすか（`<<-`）。"""

    def ends_at(self, line: str) -> bool:
        delimiter, strip_tabs = self
        return (line.lstrip("\t") if strip_tabs else line) == delimiter


def parts(text: str) -> Iterator[Union[List[str], str]]:
    """コマンドの語の並びと区切りの字句（`(`・`)`・`|` など、str）を現れた順に。

    語の並びには、リダイレクトの転送先を `Redirect` として含める。引用の中の改行は次の行とつなぐ。ヒアドキュメントの本文は
    読まない。閉じない引用は ValueError。
    """
    buffer = ""
    heredocs: List[Heredoc] = []
    for line in text.split("\n"):
        if heredocs:
            if heredocs[0].ends_at(line):
                heredocs.pop(0)
            continue
        buffer = f"{buffer}\n{line}" if buffer else line
        if buffer.endswith("\\"):
            buffer = buffer[:-1]
            continue
        try:
            tokens, delimiters = _lex(buffer)
        except ValueError:  # noqa: S112 利用者の入力: 引用が次の行へ続くので、次の行とつないで読み直す
            continue
        buffer = ""
        heredocs = delimiters
        yield from _split(tokens)
    if buffer:
        raise ValueError("閉じない引用")


def _lex(text: str) -> Tuple[List[Tuple[str, str]], List[Heredoc]]:
    """字句（種類と値）の並びと、ヒアドキュメントの終わりの語。閉じない引用は ValueError。

    走査の位置は、いつも語の先頭か空白にある。そのため、ここで見る `#` はコメントの始まりである（`fix/tag#42` の `#` は
    語の途中なので `_unquoted_word` が読む）。
    """
    tokens: List[Tuple[str, str]] = []
    heredocs: List[Heredoc] = []
    i, n = 0, len(text)
    while i < n:
        char = text[i]
        if char in _BLANKS:
            i += 1
        elif char == "#":
            newline = text.find("\n", i)
            i = n if newline < 0 else newline
        else:
            i = _next_token(text, i, tokens, heredocs)
    return tokens, heredocs


def _next_token(text: str, i: int, tokens: List[Tuple[str, str]], heredocs: List[Heredoc]) -> int:
    """`i` から始まる字句 1 つ（リダイレクト・区切りの演算子・語）を読んで足し、終わりの次の位置を返す。"""
    redirection = _redirection(text, i)
    if redirection is not None:
        operator, j = redirection
        target, end = _unquoted_word(text, _after_blanks(text, j))
        if operator in _HEREDOCS:
            heredocs.append(Heredoc((target, operator == "<<-")))
        elif target:
            tokens.append((_REDIRECT, target))
        return end
    separator = next((op for op in _SEPARATORS if text.startswith(op, i)), None) if text[i] in ";&|()" else None
    if separator is not None:
        tokens.append((_OPERATOR, separator))
        return i + len(separator)
    word, end = _unquoted_word(text, i)
    tokens.append((_WORD, word))
    return end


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
    while j < len(text) and text[j] in " \t":
        j += 1
    return j


def _unquoted_word(text: str, i: int) -> Tuple[str, int]:
    """`i` から始まる語の、引用とエスケープを外した値と、終わりの次の位置（引用の外のメタ文字の手前まで）。

    単一引用符の中はそのまま、二重引用符の中は `$`・`` ` ``・`"`・`\\`・改行の前のバックスラッシュだけを外す。
    閉じない引用は ValueError。
    """
    out: List[str] = []
    n = len(text)
    while i < n and text[i] not in METACHARS:
        char = text[i]
        if char == "'":
            end = text.find("'", i + 1)
            if end < 0:
                raise ValueError("閉じない引用")
            out.append(text[i + 1 : end])
            i = end + 1
        elif char == '"':
            i = _double_quoted_into(text, i + 1, out)
        else:
            step = 2 if char == "\\" and i + 1 < n else 1
            out.append(text[i + step - 1])
            i += step
    return "".join(out), i


def _double_quoted_into(text: str, i: int, out: List[str]) -> int:
    """二重引用符の中身を `out` へ足し、閉じる `"` の次の位置を返す。閉じなければ ValueError。"""
    n = len(text)
    while i < n and text[i] != '"':
        escaped = text[i] == "\\" and i + 1 < n and text[i + 1] in DQUOTE_ESCAPABLE
        out.append(text[i + 1] if escaped else text[i])
        i += 2 if escaped else 1
    if i >= n:
        raise ValueError("閉じない引用")
    return i + 1


def _split(tokens: List[Tuple[str, str]]) -> Iterator[Union[List[str], str]]:
    words: List[str] = []
    for kind, value in tokens:
        if kind == _OPERATOR:
            if words:
                yield words
            words = []
            yield value
        else:
            words.append(Redirect(value) if kind == _REDIRECT else value)
    if words:
        yield words
