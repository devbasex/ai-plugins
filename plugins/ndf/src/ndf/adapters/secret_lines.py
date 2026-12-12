"""書かない値の形と、当たる行を丸ごと伏せる伏せ字（`ndf.domains.project.secret` から移した。#4566・#1959）。

設定の解析（`ndf.domains.project`）と、cross-refactoring の手元の最終ゲートのログと指示文（`ndf.domains.crossrefactor.local_gate`）、
起動の設定の検査（`adapters/launch_settings`・`ndf launch-config`）が同じ形を使う。下の層に置くのは、adapters が domains を
読めないためである。標準ライブラリだけで書く。

形では秘密と分からない値は、呼び手が渡した値の出現を `value_spans` で探す（#5304）。値は、そのままの形のほか、JSON などで
エスケープした形と、途中に端末の色の指定が入った形でも出力に現れる。色の指定だけを除いた文字列と、エスケープを
1 重ずつ戻した文字列でも同じ値を探し、見つけた範囲を元の文字列の位置へ戻す。2 つを一度に行うと、値がバックスラッシュを含むとき
（`C:\\new` など）に、色の指定だけを除いた形が現れず見逃す。値の形ごとの正規表現は使わない（続くバックスラッシュを各位置から走査し
直し、時間が長さの 2 乗に増える）。
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Callable, Iterable, Iterator, Sequence
from typing import NamedTuple, Optional

SECRET_VALUE = re.compile(
    r"\b(?:AKIA|ASIA)[0-9A-Z]{16}"  # AWS のアクセスキー
    r"|gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,}"  # GitHub
    r"|\bglpat-[A-Za-z0-9_-]{16,}|\bgl(?:dt|rt|ptt|cbt|oas)-[A-Za-z0-9_-]{16,}"  # GitLab
    r"|xox[abprse]-[A-Za-z0-9-]{8,}"  # Slack
    r"|\bsk-[A-Za-z0-9_-]{16,}|\b(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{16,}"  # OpenAI・Anthropic・Stripe
    r"|\bAIza[0-9A-Za-z_-]{30,}|\bya29\.[0-9A-Za-z_-]{20,}"  # Google
    r"|\bnpm_[A-Za-z0-9]{30,}|\bpypi-[A-Za-z0-9_-]{30,}"  # npm・PyPI
    r"|\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+"  # JWT
    r"|-----BEGIN"  # キー
    r"|://[^/\s:@]+:[^/\s@]+@"  # URL に埋めた資格情報
)
# 代入の形。テストの固定値にも当たるため、設定の値の判定（`has_secret`）には使わず、表示と出力で伏せるときだけ当てる
ASSIGNED_SECRET = re.compile(r"(?i:\b(?:password|passwd|secret|token|api[_-]?key|access[_-]?key)\b\s*[=:]\s*[\"']?[^\s\"']{8,})")
MASK = "（伏せた）"


def redact(text: str) -> str:
    """秘密の形に当たる行を伏せる（根拠の行・差分の行に当てる）。"""
    return MASK if SECRET_VALUE.search(text) or ASSIGNED_SECRET.search(text) else text


# 環境変数の参照だけの値（`$API_TOKEN`・`${API_TOKEN}`、参照の間と後ろは英数字を含まない記号だけ。`$API_TOKEN:*)` を含む）
ONLY_REFERENCES = re.compile(r"(?:\$(?:\{[A-Za-z_][A-Za-z0-9_]*\}|[A-Za-z_][A-Za-z0-9_]*)[^A-Za-z0-9$]*)+")


def holds_secret(text: str) -> bool:
    """秘密の形（`redact` が伏せる形）を含むか。

    代入の値が環境変数の参照だけ（`token=$API_TOKEN`）なら値が現れないので当てない。参照に平文をつないだ値
    （`token=${PREFIX}abcd1234`）は平文が承認の一覧とプロセスの一覧に出るため、秘密の形として当てる。
    """
    if SECRET_VALUE.search(text):
        return True
    return any(
        not ONLY_REFERENCES.fullmatch(re.split(r"[=:]", m.group(0), maxsplit=1)[1].lstrip().lstrip("\"'"))
        for m in ASSIGNED_SECRET.finditer(text)
    )


# 戻すエスケープ: `\uXXXX`（BMP の外は 2 つで 1 字）・`\xXX`・`\n` などの 1 字・記号の前のバックスラッシュ
_ESCAPE = re.compile(
    r"\\[uU]([dD][89abAB][0-9a-fA-F]{2})\\[uU]([dD][c-fC-F][0-9a-fA-F]{2})"
    r"|\\[uU]([0-9a-fA-F]{4})|\\[xX]([0-9a-fA-F]{2})|\\([nrtbf])|\\([^A-Za-z0-9])"
)
# 取り除く端末の色などの指定（`ESC[31m`）と、その ESC が `\x1b` のような文字で書かれたもの
_COLOR = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_WRITTEN_COLOR = re.compile(r"\\(?:[uU]001[bB]|[xX]1[bB]|033|e)\[[0-?]*[ -/]*[@-~]")
_CONTROL = dict(zip("nrtbf", "\n\r\t\b\f"))
# 色の指定を除くか、エスケープを戻す回数の上限。続くバックスラッシュは 1 回で半分になるので、実際の出力は収まる
MAX_LEVELS = 64


class NotHidden(Exception):
    """値をすべて探し終えられなかった。呼び手は元の文字列を書き出さない。"""


def check_time(expired: Optional[Callable[[], bool]]) -> None:
    """期限を過ぎていれば `NotHidden`。"""
    if expired is not None and expired():
        raise NotHidden("期限までに伏せ字の処理が終わらなかった")


def _shift(value: str) -> int:
    """`value` が自分自身と重なる最小のずれ（重ならなければ長さ）。"""
    border = [0] * len(value)
    size = 0
    for i in range(1, len(value)):
        while size and value[i] != value[size]:
            size = border[size - 1]
        if value[i] == value[size]:
            size += 1
        border[i] = size
    return len(value) - size


def find_all(text: str, value: str) -> list[tuple[int, int]]:
    """`value` の出現の範囲。一定のずれで重なって続く出現は 1 つの範囲にまとめ、同じ文字を走査し直さない。"""
    at = text.find(value) if value else -1
    if at < 0:
        return []
    size, step = len(value), _shift(value)
    unit, out = value[-step:], []
    while at >= 0:
        end = at + size
        while text.startswith(unit, end):
            end += step
        out.append((at, end))
        at = text.find(value, end - size + step)
    return out


class _Piece(NamedTuple):
    """戻した文字列の `at` から始まる部分の、元の位置。`end` があれば、元の `start`〜`end` のエスケープが 1 字になった部分。"""

    start: int
    end: Optional[int] = None


class _Decoded(NamedTuple):
    """色の指定を除くか、エスケープを 1 重戻した文字列と、元の位置への対応（`at` は `pieces` の始まりの位置）。"""

    text: str
    at: list[int]
    pieces: list[_Piece]

    def back(self, span: tuple[int, int]) -> tuple[int, int]:
        """戻した文字列の範囲を、戻す前の文字列の範囲にする。"""
        first, last = span[0], span[1] - 1
        i, j = bisect_right(self.at, first) - 1, bisect_right(self.at, last) - 1
        tail = self.pieces[j]
        start = self.pieces[i].start + first - self.at[i]
        return start, tail.start + last - self.at[j] + 1 if tail.end is None else tail.end


def _char(m: re.Match[str]) -> str:
    """一致した所を戻した 1 字。色の指定なら空。"""
    if m.re is not _ESCAPE:
        return ""
    high, low, code, byte, control, symbol = m.groups()
    if high:
        return chr(0x10000 + ((int(high, 16) - 0xD800) << 10) + int(low, 16) - 0xDC00)
    if code or byte:
        return chr(int(code or byte, 16))
    return _CONTROL[control] if control else str(symbol)


def _undo_once(pattern: re.Pattern[str], text: str) -> Optional[_Decoded]:
    """色の指定（`_COLOR`・`_WRITTEN_COLOR`）を除くか、エスケープ（`_ESCAPE`）を 1 重戻す。当たるものが無ければ None。"""
    parts: list[str] = []
    at, pieces = [0], [_Piece(0)]
    size = copied = 0
    for m in pattern.finditer(text):
        plain, char = text[copied : m.start()], _char(m)
        parts += [plain, char]
        size += len(plain)
        if char:
            at.append(size)
            pieces.append(_Piece(m.start(), m.end()))
            size += 1
        at.append(size)
        pieces.append(_Piece(m.end()))
        copied = m.end()
    if not parts:
        return None
    return _Decoded("".join(parts) + text[copied:], at, pieces)


def _found_in(
    shown: str, values: Iterable[str], levels: Sequence[_Decoded], expired: Optional[Callable[[], bool]]
) -> Iterator[tuple[int, int]]:
    """`shown` の中の `values` の出現を、`levels` を逆にたどって最初の文字列の範囲で返す。"""
    for value in values:
        check_time(expired)
        spans = find_all(shown, value)
        for level in reversed(levels):
            spans = [level.back(span) for span in spans]
        yield from spans
    check_time(expired)


def value_spans(text: str, values: Sequence[str], expired: Optional[Callable[[], bool]] = None) -> list[tuple[int, int]]:
    """`values` のどれかが、そのままか、色の指定が入った形か、エスケープした形で現れる `text` の範囲（重なりうる。順は決めない）。

    期限を過ぎるか、エスケープの重なりが `MAX_LEVELS` を超えれば `NotHidden`。
    """
    if not values:
        return []
    wanted = {*values, *(_COLOR.sub("", value) for value in values)}  # 値の中の色の指定も、除いた後の文字列では消えている
    found: set[tuple[int, int]] = set()
    levels: list[_Decoded] = []
    shown = text
    while True:
        found.update(_found_in(shown, wanted, levels, expired))
        # 文字で書かれた色の指定は、エスケープを戻せば `_COLOR` になるので、ここでは除いた形を探すだけにする
        written = _undo_once(_WRITTEN_COLOR, shown)
        if written is not None:
            found.update(_found_in(written.text, wanted, [*levels, written], expired))
        decoded = _undo_once(_COLOR, shown) or _undo_once(_ESCAPE, shown)
        if decoded is None:
            return list(found)
        if len(levels) == MAX_LEVELS:
            raise NotHidden("エスケープの重なりが多すぎて、伏せる値を探し終えられない")
        levels.append(decoded)
        shown = decoded.text
