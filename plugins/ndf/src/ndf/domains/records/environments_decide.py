"""未公開環境の定義（`.ndf/environments.json`）の読み取りの判断（純粋な関数。#5037）。

通信は `environments.py` に分け、ここはバイト列と値だけを扱う。定義が無い・読めないときは既定の中身を作らず、
C1〜C4 はすべて当たる側に倒す（I1）。
"""

from __future__ import annotations

import bisect
import functools
import json
import re
from collections.abc import Callable, Sequence
from enum import Enum, StrEnum, auto
from typing import Any, NamedTuple, Optional

from markdown_it import MarkdownIt
from markdown_it.rules_inline import StateInline, entity, escape

from ndf import contracts
from ndf.progress import model
from ndf.progress.gate import checks


class State(StrEnum):
    """定義の状態。値は名前と同じ文字列。"""

    defined = auto()
    absent = auto()
    unreadable = auto()


DEFINED, ABSENT, UNREADABLE = State.defined, State.absent, State.unreadable
SCOPE_HEADING = "C1〜C4 の当たる範囲"
MASKED = "［定義の値］"
ALL_APPLY = "C1〜C4 はすべて当たる。当たらない判定は返さない。"
# 定義と突き合わせない経路（MVV 判定・MVV のスナップショット）で、当たる範囲の代わりに渡す理由
NOT_MATCHED = "このバージョンの NDF は未公開環境の定義と突き合わせない"
SCHEMA = "schemas/ndf-settings/environments.schema.json"
_HEADING = re.compile(r"(#+)\s+(.*)")


class UnreadableCause(Enum):
    """`unreadable` の原因。`Definition.cause` にだけ置く。"""

    query_failed = "query_failed"
    settings_broken = "settings_broken"
    base_missing = "base_missing"
    definition_invalid = "definition_invalid"


class Environment(NamedTuple):
    name: str
    stage: str
    targets: tuple[str, ...]
    private: tuple[str, ...]
    ended: Optional[dict[str, Any]]


class Definition(NamedTuple):
    state: State
    environments: tuple[Environment, ...]
    base: str = ""
    commit: str = ""
    problems: tuple[str, ...] = ()
    cause: Optional[UnreadableCause] = None


class _DuplicateKey(ValueError):
    """同じ階層に同じ名前の欄がある。後勝ちで読むと先の値（`ended` など）が検証に届かないため、読めない扱いにする。"""


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [k for k, _ in pairs]
    if len(set(keys)) != len(keys):
        raise _DuplicateKey()
    return dict(pairs)


def _load(raw: bytes) -> Any:
    return json.loads(raw, object_pairs_hook=_unique_pairs)


def problems_of(raw: bytes) -> list[str]:
    """定義の形に合わない理由（JSON として読めない・欄が重なる・スキーマに合わない・名前が重なる）。合えば空。

    理由は欄の位置と破った制約だけで組み、入力の値（型を誤って書いた接続先・環境の名前など）を含めない。
    """
    try:
        data = _load(raw)
    except _DuplicateKey:
        return ["同じ階層に同じ名前の欄が 2 つ以上ある"]
    except ValueError as exc:
        where = f"{exc.lineno} 行 {exc.colno} 列" if isinstance(exc, json.JSONDecodeError) else "不明な位置"
        return [f"JSON として読めない（{where}）"]
    found = contracts.broken_places(data, SCHEMA)
    if found:
        return found
    names = [e["name"] for e in data["unreleased"]]
    return [f"unreleased/{i}/name: 名前がほかの環境と重なる" for i, n in enumerate(names) if names.count(n) > 1]


def definition_of(raw: Optional[bytes], *, base: str = "", commit: str = "") -> Definition:
    """読んだバイト列から状態と環境の一覧を決める。None は起点にファイルが無いと確かめたときだけ。"""
    if raw is None:
        return Definition(ABSENT, (), base, commit)
    problems = problems_of(raw)
    if problems:
        return Definition(UNREADABLE, (), base, commit, tuple(problems), UnreadableCause.definition_invalid)
    envs = tuple(
        Environment(e["name"], e["stage"], tuple(e["targets"]), tuple(e["private"]), e.get("ended")) for e in _load(raw)["unreleased"]
    )
    return Definition(DEFINED, envs, base, commit)


def _active(e: Environment) -> bool:
    return e.ended is None


def active_names(d: Definition) -> frozenset[str]:
    """有効な環境（`ended` を持たない）の名前。"""
    return frozenset(e.name for e in d.environments if _active(e))


def basis_of(d: Definition) -> checks.ExemptBasis:
    """突き合わせに使う値（コミットと、環境ごとの名前・対象の数・有効か）。"""
    return checks.ExemptBasis(d.commit, tuple(checks.ExemptEnv(e.name, len(e.targets), _active(e)) for e in d.environments))


def scope_section(principles: str) -> str:
    """共通原則の本文から `### C1〜C4 の当たる範囲` のセクションを、同じか上の階層の見出しの前まで切り出す。"""
    lines = principles.splitlines()
    start = level = None
    for i, line in enumerate(lines):
        m = _HEADING.fullmatch(line)
        if start is None:
            if m and m.group(2).strip() == SCOPE_HEADING and len(m.group(1)) == 3:
                start, level = i, 3
        elif m and len(m.group(1)) <= level:
            return "\n".join(lines[start:i]).rstrip()
    if start is None:
        raise ValueError(f"共通原則に見出し「{SCOPE_HEADING}」が無い")
    return "\n".join(lines[start:]).rstrip()


def _form() -> str:
    items = " / ".join(sorted(model.EXEMPT_OPERATIONS))
    pairs = "、".join(f"{k}: {'・'.join(v)}" for k, v in model.EXEMPT_OPERATIONS.items())
    return "\n".join(
        [
            "当たらない判定は `exempted` の配列で返す。1 件は次の 6 つの欄だけを持つ（知らない欄があれば定義に合わないものになる）。",
            f"- `{model.EXEMPT_FIELDS[0]}`: {items}",
            f"- `{model.EXEMPT_FIELDS[1]}`: 上の環境の名前",
            f"- `{model.EXEMPT_FIELDS[2]}`: その環境の対象の番号（0 から）",
            f"- `{model.EXEMPT_FIELDS[3]}`: {' / '.join(sorted({o for v in model.EXEMPT_OPERATIONS.values() for o in v}))}",
            f"- `{model.EXEMPT_FIELDS[4]}`: {' / '.join(model.EXEMPT_MATCHED_BY)}",
            f"- `{model.EXEMPT_FIELDS[5]}`: {' / '.join(model.EXEMPT_RESTORE)}",
            f"`{model.EXEMPT_FIELDS[0]}` と `{model.EXEMPT_FIELDS[3]}` の組は次のとおり（{pairs}）。自由記述の理由は書かない。",
        ]
    )


def scope_withheld(principles: str, why: str) -> str:
    """共通原則の本文の `### C1〜C4 の当たる範囲` の本文を、定義を渡さない理由 `why` と「すべて当たる」の 2 文に差し替える。

    定義と突き合わせない経路に使う。当たる範囲の条件だけを渡すと、判定役や担当が PR の説明などを根拠に承認を省けるため。
    当たる範囲の案内はすべてこの見出しの下にあるので、見出しだけで差し替え、本文の文言には依らない。
    改行は LF にそろえてから差し替える。差し替えられなければ `ValueError`（条件を残したまま返さない）。
    """
    text = principles.replace("\r\n", "\n")
    section = scope_section(text)
    head = section.splitlines()[0]
    replaced = text.replace(section, f"{head}\n\n{why}。{ALL_APPLY}", 1)
    if replaced == text:
        raise ValueError(f"共通原則の「{SCOPE_HEADING}」を差し替えられない")
    return replaced


def block(principles: str, d: Definition) -> str:
    """当たる範囲・定義の状態・環境と対象の番号・回答の形を 1 つの Markdown の文に組む。読んだコミットは載せない。"""
    if d.state != DEFINED:
        # 定義が無ければ当たる範囲の条件は使い道が無いので、適用の結果だけを渡す（判定のたびの入力を増やさない）
        why = "定義が無い" if d.state == ABSENT else "定義を読めない"
        return "\n\n".join([f"定義: {why}", ALL_APPLY])
    parts = [scope_section(principles), f"定義: 起点 `{d.base}` の未公開環境の定義"]
    lines: list[str] = []
    for number, e in enumerate(d.environments):
        if _active(e):
            lines.append(f"環境 {number}: {e.name}（{e.stage}）")
            lines += [f"  - 対象 {t}: {text}" for t, text in enumerate(e.targets)]
        else:
            lines.append(f"環境 {number}: 未公開環境でなくなった（{e.ended['on']}・{e.ended['reason']}）")
    parts.append("\n".join(lines) if lines else "有効な環境は無い。C1〜C4 はすべて当たる。")
    parts.append(_form())
    return "\n\n".join(parts)


def private_values(d: Definition) -> tuple[str, ...]:
    """すべての環境（`ended` を含む）の `private` の値を、長い順に重なりを除いて並べる。"""
    seen = {v for e in d.environments for v in e.private}
    return tuple(sorted(seen, key=lambda v: (-len(v), v)))


def mask_private(texts: Sequence[str], values: Sequence[str]) -> list[str]:
    """文の中の `values` の値を、前後が英数字・`-`・`_` でない位置だけ「［定義の値］」へ置き換える。

    比較は Markdown を表示した文字列の上で行い、一致した範囲を元の Markdown の上で伏せる。記号のエスケープ
    （`sample\\_role`）と文字参照（`&#95;`・`&#X5F;`・`&lowbar;`）は表示される文字に解いてから比べ、コードブロックと
    インラインコードの中は文字どおりに比べる（`\\` もそのまま表示されるため）。どこが段落・コードかと、どの表記が
    エスケープ・文字参照かは markdown-it-py（CommonMark）の解析で決める。英字の大小は、解いた文字にも同じく区別しない。
    ホスト名は大小を区別せず、値がホスト名かアカウント名かは定義から分からないため、多く伏せる側に倒す。
    """
    pattern = _value_pattern(tuple(sorted({v for v in values if v})))
    if pattern is None:
        return list(texts)
    return [_mask_markdown(t, pattern) for t in texts]


@functools.lru_cache(maxsize=8)
def _value_pattern(values: tuple[str, ...]) -> Optional[re.Pattern[str]]:
    """値の並び（重なりを除き整列したもの）を探す正規表現。同じ定義を使う間は作り直さない。"""
    if not values:
        return None
    body = "|".join(re.escape(v) for v in sorted(values, key=lambda v: (-len(v), v)))
    return re.compile(r"(?<![A-Za-z0-9_-])(?:" + body + r")(?![A-Za-z0-9_-])", re.IGNORECASE)


class _Piece(NamedTuple):
    """表示した文字列の 1 つのセグメントと、元の文字列の範囲。`literal` なら 1 文字ずつ対応する。"""

    shown: int
    raw: int
    raw_end: int
    literal: bool


def _mask_markdown(text: str, pattern: re.Pattern[str]) -> str:
    # 表示が元の文字と変わる表記（記号のエスケープ・文字参照）は `\\` か `&` で始まる。無ければ元の文字列のまま比べる
    spans = _decoded_spans(text) if "\\" in text or "&" in text else []
    if not spans:
        return pattern.sub(MASKED, text)
    shown, pieces = _displayed(text, spans)
    starts = [p.shown for p in pieces]
    out, done = [], 0
    for m in pattern.finditer(shown):
        a, b = _raw_at(pieces, starts, m.start(), False), _raw_at(pieces, starts, m.end() - 1, True)
        out += [text[done:a], MASKED]
        done = b
    return "".join(out) + text[done:]


def _raw_at(pieces: list[_Piece], starts: list[int], index: int, end: bool) -> int:
    """表示した文字列の `index` 文字目が元の文字列で始まる位置（`end` なら終わる位置）。"""
    p = pieces[bisect.bisect_right(starts, index) - 1]
    if p.literal:
        at = p.raw + index - p.shown
        return at + 1 if end else at
    return p.raw_end if end else p.raw


def _displayed(text: str, spans: Sequence[tuple[int, int, str]]) -> tuple[str, list[_Piece]]:
    """`spans`（元の範囲と表示する文字）を解いた文字列と、そのセグメントごとの元の位置。ほかは文字どおり写す。"""
    shown: list[str] = []
    pieces: list[_Piece] = []
    width = at = 0

    def put(chars: str, raw: int, raw_end: int, literal: bool) -> None:
        nonlocal width
        if chars:
            pieces.append(_Piece(width, raw, raw_end, literal))
            shown.append(chars)
            width += len(chars)

    for start, stop, chars in spans:
        put(text[at:start], at, start, True)
        put(chars, start, stop, False)
        at = stop
    put(text[at:], at, len(text), True)
    return "".join(shown), pieces


def _noting(rule: Callable[[StateInline, bool], bool]) -> Callable[[StateInline, bool], bool]:
    """インラインの規則が表示する文字を変えた範囲（元の文字列の上）を `env["spans"]` に残す規則。"""

    def run(state: StateInline, silent: bool) -> bool:
        start, count = state.pos, len(state.tokens)
        matched = rule(state, silent)
        # 画像の代替テキストは別の文字列として解析されるので、位置を残さない
        if matched and not silent and state.src == state.env["src"] and len(state.tokens) > count:
            token = state.tokens[-1]
            if token.type == "text_special" and token.content != token.markup:
                state.env["spans"].append((start, state.pos, token.content))
        return matched

    return run


# 段落などのブロックの範囲は CommonMark（引数なしの設定）に表を足した解析で決め、記号のエスケープと文字参照は同じ解析の規則で読む。
# コードブロックとインラインコードの中は、この規則が読まないので文字どおりに残る
_MARKDOWN = MarkdownIt().enable("table").disable(["inline", "text_join"])
_MARKDOWN.inline.ruler.at("escape", _noting(escape))
_MARKDOWN.inline.ruler.at("entity", _noting(entity))
# markdown-it と同じ行の区切り（ブロックの行の番号を元の文字列の位置へ戻す）
_NEWLINE = re.compile(r"\r\n|\r|\n")


def _decoded_spans(text: str) -> list[tuple[int, int, str]]:
    """表示する文字が元と変わる範囲（記号のエスケープ・文字参照）の (開始, 終了, 表示する文字)。前から並べる。

    インラインの解析は段落・見出し・表の行・HTML のブロックごとに元の行のまま行い、ブロックをまたいでコード表記を対にしない。
    """
    breaks = list(_NEWLINE.finditer(text))
    starts = [0] + [m.end() for m in breaks]
    ends = [m.start() for m in breaks] + [len(text)]
    found: list[tuple[int, int, str]] = []
    done: set[tuple[int, int]] = set()
    for token in _MARKDOWN.parse(text):
        if token.type not in ("inline", "html_block") or token.map is None or tuple(token.map) in done:
            continue
        first, last = token.map
        done.add((first, last))
        segment = text[starts[first] : ends[last - 1]]
        if "\\" in segment or "&" in segment:
            env: dict[str, Any] = {"src": segment, "spans": []}
            _MARKDOWN.inline.parse(segment, _MARKDOWN, env, [])
            found += [(starts[first] + a, starts[first] + b, chars) for a, b, chars in env["spans"]]
    return sorted(found)


def target_unchanged(before: Definition, after: Definition, environment: int, target: int) -> bool:
    """同じ番号の環境が `after` で有効で、名前・区分（`stage`）・`target` の記述が `before` と同じか。

    区分が変われば（開発環境から公開前の本番へ、など）公開後へ引き継がれるかの判定が変わるので、偽にして判定し直させる。
    """
    if not all(0 <= environment < len(d.environments) for d in (before, after)):
        return False
    b, a = before.environments[environment], after.environments[environment]
    if not (_active(a) and a.name == b.name and a.stage == b.stage and 0 <= target < min(len(a.targets), len(b.targets))):
        return False
    return a.targets[target] == b.targets[target]
