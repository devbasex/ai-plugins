"""`strict` の guard が読むシェルの文の分割（区切りで分けたコマンドの語の並び）。

`shlex` で字句を読み、標準ライブラリだけで書く（環境が無いときのエントリポイントも `strict` から呼ぶ）。
"""

from __future__ import annotations

import shlex
from typing import Iterator, List, Optional, Union

# シェルの字句のうち、コマンドを区切るもの
_SEPARATORS = frozenset({";", "&&", "||", "|", "&", "|&", ";;", "(", ")"})
# 前後のコマンドを別のシェル（サブシェル）で走らせる区切り（パイプライン・裏で走らせる `&`）
PIPES = frozenset({"|", "|&"})
BACKGROUND = "&"
# 区切りでない演算子の字句（リダイレクト）。続けて書かれた演算子を分けるときに区切りと並べて長い順に当てる
_REDIRECTIONS = frozenset({"<", ">", "<<", ">>", "<<<", "<&", ">&", "&>", "&>>", ">|", "<>"})
_OPERATORS = sorted(_SEPARATORS | _REDIRECTIONS, key=len, reverse=True)
# 引用の外で語を区切る字（Bash のメタ文字）。この後の `#` は語の先頭なのでコメントになる
METACHARS = frozenset(" \t\n;&|()<>")
# ファイル記述子の数字（全角の数字などは数えない）
_ASCII_DIGITS = frozenset("0123456789")


def parts(text: str) -> Iterator[Union[List[str], str]]:
    """コマンドの語の並びと区切りの字句（`(`・`)`・`|` など、str）を現れた順に。

    引用の中の改行は次の行とつなぐ。ヒアドキュメントの本文は読まない。閉じない引用は ValueError。
    """
    buffer = ""
    heredocs: List[str] = []
    for line in text.split("\n"):
        if heredocs:
            if line.strip() == heredocs[0]:
                heredocs.pop(0)
            continue
        buffer = f"{buffer}\n{line}" if buffer else line
        if buffer.endswith("\\"):
            buffer = buffer[:-1]
            continue
        try:
            tokens = _tokens(buffer)
        except ValueError:  # noqa: S112 利用者の入力: 引用が次の行へ続くので、次の行とつないで読み直す
            continue
        buffer = ""
        heredocs = _heredoc_delimiters(tokens)
        yield from _split(tokens)
    if buffer:
        raise ValueError("閉じない引用")


def _tokens(line: str) -> List[str]:
    lex = shlex.shlex(_without_comments(line), posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""
    return [piece for token in lex for piece in _operators(token)]


def _without_comments(text: str) -> str:
    """Bash と同じく、語の先頭（引用・エスケープの外）の `#` から行末までと、リダイレクトのファイル記述子の数字を除いた文。

    `shlex` の `commenters` は語の途中の `#`（`fix/tag#42`）でもコメントを始めるので使わない。閉じない引用は残し、`shlex` が読めずに止める。
    """
    out: List[str] = []
    start = True  # 次の字が語の先頭か（文の先頭か、直前の字が引用・エスケープの外のメタ文字）
    i, n = 0, len(text)
    while i < n:
        char = text[i]
        if char == "#" and start:
            newline = text.find("\n", i)
            i = n if newline < 0 else newline
            continue
        fd_end = _fd_end(text, i) if start else None
        if fd_end is not None:  # `2>` の `2` はファイル記述子で、引数ではない（`shlex` は `2` と `>` を分けて隣接を失う）
            i = fd_end
            continue
        step = _quoted_end(text, i) if char in "'\"" else i + (2 if char == "\\" else 1)
        out.append(text[i:step])
        start = step == i + 1 and char in METACHARS
        i = step
    return "".join(out)


def _fd_end(text: str, i: int) -> Optional[int]:
    """`i` から始まる語が、引用されずリダイレクトの演算子（`<`・`>`）に隣接する ASCII の数字（ファイル記述子）なら、演算子の位置。

    Bash は空白を挟んだ数字（`5085 >out` の `5085`）を引数として読むので、隣接するときだけ当てる。
    """
    j = i
    while j < len(text) and text[j] in _ASCII_DIGITS:
        j += 1
    return j if j > i and j < len(text) and text[j] in "<>" else None


def _quoted_end(text: str, i: int) -> int:
    """`i` の引用符で始まる引用の終わりの次の位置（閉じなければ文の終わり）。二重引用符の中は `\\` の次の字を飛ばす。"""
    quote, j = text[i], i + 1
    while j < len(text) and text[j] != quote:
        j += 2 if quote == '"' and text[j] == "\\" else 1
    return min(j + 1, len(text))


def _operators(token: str) -> List[str]:
    """`shlex` が 1 つにまとめた続きの演算子（`);`・`&&(` など）を、演算子ごとに分ける。演算子でない語はそのまま。"""
    if not token or token in _OPERATORS or not set(token) <= set("();<>|&"):
        return [token]
    pieces: List[str] = []
    rest = token
    while rest:
        head = next((op for op in _OPERATORS if rest.startswith(op)), rest[0])
        pieces.append(head)
        rest = rest[len(head) :]
    return pieces


def _heredoc_delimiters(tokens: List[str]) -> List[str]:
    """行に現れたヒアドキュメント（`<<` / `<<-`）の終わりの語。本文はコマンドではない。"""
    return [tokens[i + 1].lstrip("-") for i, token in enumerate(tokens[:-1]) if token == "<<"]


def _split(tokens: List[str]) -> Iterator[Union[List[str], str]]:
    words: List[str] = []
    for token in tokens:
        if token in _SEPARATORS:
            if words:
                yield words
            words = []
            yield token
        else:
            words.append(token)
    if words:
        yield words
