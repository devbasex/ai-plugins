"""書かない値の形と、当たる値の所だけを伏せる伏せ字（`ndf.domains.project.secret` から移した。#4566）。

設定の解析（`ndf.domains.project`）と、実行のログ（`adapters/run_log`）が同じ形を使う。下の層に置くのは、adapters が domains を
読めないためである。標準ライブラリだけで書く。
"""

from __future__ import annotations

import re
from typing import Any

# トークンの形
_TOKEN = (
    r"\b(?:AKIA|ASIA)[0-9A-Z]{16}"  # AWS のアクセスキー
    r"|gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,}"  # GitHub
    r"|\bglpat-[A-Za-z0-9_-]{16,}|\bgl(?:dt|rt|ptt|cbt|oas)-[A-Za-z0-9_-]{16,}"  # GitLab
    r"|xox[abprse]-[A-Za-z0-9-]{8,}"  # Slack
    r"|\bsk-[A-Za-z0-9_-]{16,}|\b(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{16,}"  # OpenAI・Anthropic・Stripe
    r"|\bAIza[0-9A-Za-z_-]{30,}|\bya29\.[0-9A-Za-z_-]{20,}"  # Google
    r"|\bnpm_[A-Za-z0-9]{30,}|\bpypi-[A-Za-z0-9_-]{30,}"  # npm・PyPI
    r"|\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+"  # JWT
)
# URL に埋めた資格情報（`@` の手前まで）
_URL_LOGIN = r"[^/\s:@]+:[^/\s@]+"
SECRET_VALUE = re.compile(rf"{_TOKEN}|-----BEGIN|://{_URL_LOGIN}@")
# 代入の形。テストの固定値にも当たるため、設定の値の判定（`has_secret`）には使わず、表示と出力で伏せるときだけ当てる
_ASSIGNED = r"(?i:\b(?:password|passwd|secret|token|api[_-]?key|access[_-]?key)\b\s*[=:]\s*)"
ASSIGNED_SECRET = re.compile(rf"{_ASSIGNED}[\"']?[^\s\"']{{8,}}")
MASK = "（伏せた）"


def contains_secret(value: Any) -> bool:
    """値（JSON の形）のどこかに、秘密（token・API キー）の形の文字列があるか。"""
    if isinstance(value, str):
        return bool(SECRET_VALUE.search(value))
    if isinstance(value, dict):
        return any(contains_secret(k) or contains_secret(v) for k, v in value.items())
    if isinstance(value, list):
        return any(contains_secret(v) for v in value)
    return False


def masked_value(value: Any) -> Any:
    """人へ見せるか記録する値。秘密の形を含めば、値の全体を伏せる。"""
    return MASK if contains_secret(value) else value


def _named_values(lead: str, least: int) -> tuple[re.Pattern[str], re.Pattern[str]]:
    """`lead`（名前と区切り）に続く値の形（群 `value`）。空白と引用符でない字が `least` 字以上続くときに当たり、値の終わりまで広げる。"""
    return (
        # 引用符で囲んだ値は、閉じる引用符まで。閉じなければ文の最後まで
        re.compile(rf"{lead}(?P<quote>[\"'])(?=[^\s\"']{{{least}}})(?P<value>(?s:\\.|(?!(?P=quote)).)*)"),
        # 引用符の無い値は、空白か、8 字より後の日本語の区切りまで（`\ ` と、つなげた引用符の中の空白は値に含む）
        re.compile(
            rf"{lead}(?=[^\s\"']{{{least}}})(?P<value>(?:\\[^\n]?|[^\s\\\"']){{1,8}}"
            r"(?:\\[^\n]?|\"(?=[A-Za-z0-9])[^\"\n]*\"|'(?=[A-Za-z0-9])[^'\n]*'|[^\s\\、。）」』】])*)"
        ),
    )


# 伏せる値（群 `value`）。当たる条件は `SECRET_VALUE`・`ASSIGNED_SECRET` と同じで、値の終わりまで広げる
_VALUES = (
    # トークンに続く英数字と記号まで（`<ID>:<キー>`・`<ID>,<キー>` のような組も含む）
    re.compile(rf"(?P<value>(?:{_TOKEN})(?:[A-Za-z0-9_.~+/=:@%-]|,(?=[A-Za-z0-9_+/-]))*)"),
    # キーのブロックは終わりの行まで。終わりが無ければ文の最後まで。始まりの行の形になっていない `-----BEGIN` は、行の終わりまで
    re.compile(r"(?P<value>-----BEGIN(?:(?:[^\n]*?PRIVATE KEY|[\w #]*-----)(?s:.*?)(?:-----END[^\n]*?-----|\Z)|[^\n]*))"),
    # パスワードに `@` があっても残さないよう、最後の `@` の手前まで
    re.compile(rf"://(?P<value>{_URL_LOGIN}(?:@[^\s\"'<>]*)?)@"),
    *_named_values(_ASSIGNED, 8),
)
# 秘密を表す語を含む名前（`AWS_SECRET_ACCESS_KEY`・`SecretAccessKey`）。語の前は問わず、後ろはマッチが遅くならないよう 64 字まで
_CREDENTIAL = r"(?i:password|passwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential|authorization)[A-Za-z0-9_-]{0,64}"
# 別の秘密に当たった文でだけ伏せる値。名前だけで当てると秘密でない代入（`secrets: list[str]`）も伏せるので、単独では当てない。
# 当たった文では、隣に並ぶ秘密（AWS のキーの組など）を残さないよう、短い値も伏せる
_NEIGHBORS = (
    # 代入と JSON のキー
    *_named_values(rf"{_CREDENTIAL}\\?[\"']?\s*[=:]+>?\s*(?:(?i:bearer|basic)\s+)?", 1),
    # 空白で区切ったオプション（`--secret-key 値`）と設定のコマンド（`aws configure set aws_secret_access_key 値`）
    *_named_values(rf"(?:(?<![\w-])--?|\bset\s+)[\w.-]{{0,64}}{_CREDENTIAL}\s+(?!-)", 1),
)


def union_marked_spans(spans: list[tuple[int, int, bool]]) -> list[tuple[int, int, bool]]:
    """伏せる範囲（始まり・終わり・秘密か）の重なりを和にまとめ、始まりの順に並べる。まとめた範囲は、どれかが秘密なら真。"""
    out: list[tuple[int, int, bool]] = []
    for start, end, mark in sorted(spans):
        if out and start < out[-1][1]:
            last = out[-1]
            out[-1] = (last[0], max(last[1], end), last[2] or mark)
        else:
            out.append((start, end, mark))
    return out


def union_spans(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """重なる範囲を和にまとめ、始まりの順に並べる。"""
    return [(start, end) for start, end, _ in union_marked_spans([(start, end, False) for start, end in spans])]


def replace_spans(text: str, spans: list[tuple[int, int, str]]) -> str:
    """重ならない範囲（始まり・終わり・置き換える文。始まりの順）を順に置き換えてつなぐ。"""
    out, at = [], 0
    for start, end, repl in spans:
        out += [text[at:start], repl]
        at = end
    return "".join(out) + text[at:]


def _value_spans(patterns: tuple[re.Pattern[str], ...], text: str) -> list[tuple[int, int]]:
    return [m.span("value") for pattern in patterns for m in pattern.finditer(text)]


def redact(text: str) -> str:
    """秘密の形に当たる値の所だけを伏せる。複数の行に続く値も伏せるので、行に分けずに全文を渡す。

    1 つでも当たれば、同じ文の、名前が秘密を表す値（`_NEIGHBORS`）も伏せる。
    """
    found = _value_spans(_VALUES, text)
    if found:
        found += _value_spans(_NEIGHBORS, text)
    return replace_spans(text, [(start, end, MASK) for start, end in union_spans(found)])
