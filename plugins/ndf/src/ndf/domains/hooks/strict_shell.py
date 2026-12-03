"""`strict` の guard が読むシェルの文の分割（区切りで分けたコマンドの語の並び）。

字句は `shlex` で読み、その前に Bash の規則でコメント・リダイレクト・引用した演算子の字を処理する。標準ライブラリだけで書く（環境が無いときのエントリポイントも `strict` から呼ぶ）。
"""

from __future__ import annotations

import re
import shlex
from typing import Iterator, List, Optional, Tuple, Union

# シェルの字句のうち、コマンドを区切るもの
_SEPARATORS = frozenset({";", "&&", "||", "|", "&", "|&", ";;", "(", ")"})
# 前後のコマンドを別のシェル（サブシェル）で走らせる区切り（パイプライン・裏で走らせる `&`）
PIPES = frozenset({"|", "|&"})
BACKGROUND = "&"
# shlex が 1 つにまとめた続きの演算子（`);` など）を分けるときに、長い順に当てる
_OPERATORS = sorted(_SEPARATORS, key=len, reverse=True)
# 引用の外で語を区切る字（Bash のメタ文字）。この後の `#` は語の先頭なのでコメントになる
METACHARS = frozenset(" \t\n;&|()<>")
# ファイル記述子の数字（全角の数字などは数えない）
_ASCII_DIGITS = frozenset("0123456789")
# リダイレクトの演算子（長い順）。前処理で、演算子と転送先の語をまとめて外す
_REDIRECTIONS = ("&>>", "<<<", "<<-", "&>", "<<", ">>", "<&", ">&", ">|", "<>", "<", ">")
_HEREDOCS = frozenset({"<<", "<<-"})
# 引用・エスケープした演算子の字を shlex に演算子と読ませないための置き換え（私用領域の字）。字句を読んだ後に戻す
_SHIELD = {char: chr(0xE000 + i) for i, char in enumerate(sorted(set(";&|()<>")))}
_SHIELDED = str.maketrans(_SHIELD)
_UNSHIELDED = str.maketrans({v: k for k, v in _SHIELD.items()})


class Word(str):
    """引用かエスケープした演算子の字を含む語。字が `;`・`>` などと同じでも、区切りやリダイレクトとして読まない。"""


def parts(text: str) -> Iterator[Union[List[str], str]]:
    """コマンドの語の並びと区切りの字句（`(`・`)`・`|` など、str）を現れた順に。

    引用の中の改行は次の行とつなぐ。ヒアドキュメントの本文は読まない。リダイレクトは語に含めない。閉じない引用は ValueError。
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
            scanned, delimiters = _lexable(buffer)
            tokens = _tokens(scanned)
        except ValueError:  # noqa: S112 利用者の入力: 引用が次の行へ続くので、次の行とつないで読み直す
            continue
        buffer = ""
        heredocs = delimiters
        yield from _split(tokens)
    if buffer:
        raise ValueError("閉じない引用")


def _tokens(text: str) -> List[str]:
    lex = shlex.shlex(text, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""
    return [piece for token in lex for piece in _operators(_unshielded(token))]


def _unshielded(token: str) -> str:
    """置き換えた演算子の字を戻した語。戻した語は `Word` にし、区切りと見分ける。"""
    restored = token.translate(_UNSHIELDED)
    return token if restored == token else Word(restored)


def _lexable(text: str) -> Tuple[str, List[str]]:
    """Bash の字句の規則で前処理した文と、ヒアドキュメントの終わりの語。

    - 語の先頭（引用・エスケープの外）の `#` から行末まではコメントとして除く（`fix/tag#42` の `#` は語の一部）
    - 引用・エスケープの外のリダイレクト（演算子に隣接するファイル記述子の数字・演算子・転送先の語）を空白に置き換える。
      転送先を読み終えてから次の字を見るので、`2>&1>/dev/null` の `1` は転送先で、次のリダイレクトのファイル記述子ではない
    - 引用した演算子の字（`'>'`）と、バックスラッシュでエスケープした演算子の字は置き換え、shlex に演算子と読ませない

    閉じない引用は残し、shlex が読めずに止める。
    """
    out: List[str] = []
    delimiters: List[str] = []
    start = True  # 次の字が語の先頭か（文の先頭か、直前の字が引用・エスケープの外のメタ文字）
    i, n = 0, len(text)
    while i < n:
        if text[i] == "#" and start:
            newline = text.find("\n", i)
            i = n if newline < 0 else newline
            continue
        redirected = _redirection(text, i, start)
        if redirected is not None:
            i, operator, target = redirected
            if operator in _HEREDOCS:
                delimiters.append(re.sub(r"[\\'\"]", "", target))
            out.append(" ")
            start = True
            continue
        step = _word_piece_end(text, i)
        piece = text[i:step]
        out.append(piece if step == i + 1 else _shielded(piece))
        start = step == i + 1 and piece in METACHARS
        i = step
    return "".join(out), delimiters


def _word_piece_end(text: str, i: int) -> int:
    """`i` から始まる 1 まとまり（引用の全体・エスケープした 2 字・ほかは 1 字）の終わりの次の位置。"""
    if text[i] in "'\"":
        return _quoted_end(text, i)
    return min(i + (2 if text[i] == "\\" else 1), len(text))


def _shielded(piece: str) -> str:
    """引用かエスケープの 1 まとまり。中の演算子の字を置き換え、エスケープした演算子の字は `\\` を外して置き換える。"""
    if piece.startswith("\\") and piece[1:] in _SHIELD:
        return _SHIELD[piece[1:]]
    return piece.translate(_SHIELDED)


def _redirection(text: str, i: int, start: bool) -> Optional[Tuple[int, str, str]]:
    """`i` から始まるリダイレクトの、終わりの次の位置・演算子・転送先の語。リダイレクトでなければ None。

    ファイル記述子の数字は、語の先頭から演算子に隣接するときだけ数える（`5085 >out` の `5085` は引数）。
    """
    j = i
    while start and j < len(text) and text[j] in _ASCII_DIGITS:
        j += 1
    operator = next((op for op in _REDIRECTIONS if text.startswith(op, j)), None)
    if operator is None or (j > i and operator.startswith("&")):
        return None
    end, target = _redirection_word(text, j + len(operator))
    return end, operator, target


def _redirection_word(text: str, j: int) -> Tuple[int, str]:
    """`j` の後の空白を飛ばした、リダイレクトの転送先の語（引用・エスケープの外のメタ文字の手前まで）と、その終わりの次の位置。"""
    while j < len(text) and text[j] in " \t":
        j += 1
    begin = j
    while j < len(text) and text[j] not in METACHARS:
        j = _word_piece_end(text, j)
    return j, text[begin:j]


def _quoted_end(text: str, i: int) -> int:
    """`i` の引用符で始まる引用の終わりの次の位置（閉じなければ文の終わり）。二重引用符の中は `\\` の次の字を飛ばす。"""
    quote, j = text[i], i + 1
    while j < len(text) and text[j] != quote:
        j += 2 if quote == '"' and text[j] == "\\" else 1
    return min(j + 1, len(text))


def _operators(token: str) -> List[str]:
    """`shlex` が 1 つにまとめた続きの演算子（`);`・`&&(` など）を、演算子ごとに分ける。演算子でない語と `Word` はそのまま。"""
    if isinstance(token, Word) or not token or token in _OPERATORS or not set(token) <= set("();|&"):
        return [token]
    pieces: List[str] = []
    rest = token
    while rest:
        head = next((op for op in _OPERATORS if rest.startswith(op)), rest[0])
        pieces.append(head)
        rest = rest[len(head) :]
    return pieces


def _split(tokens: List[str]) -> Iterator[Union[List[str], str]]:
    words: List[str] = []
    for token in tokens:
        if token in _SEPARATORS and not isinstance(token, Word):
            if words:
                yield words
            words = []
            yield token
        else:
            words.append(token)
    if words:
        yield words
