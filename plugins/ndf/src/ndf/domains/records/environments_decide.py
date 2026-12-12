"""未公開環境の定義（`.ndf/environments.json`）の読み取りの判断（純粋な関数。#5037）。

通信は `environments.py` に分け、ここはバイト列と値だけを扱う。定義が無い・読めないときは既定の中身を作らず、
C1〜C4 はすべて当たる側に倒す（I1）。
"""

from __future__ import annotations

import collections
import functools
import html.entities
import json
import re
import string
from collections.abc import Callable, Sequence
from enum import Enum, StrEnum, auto
from typing import Any, NamedTuple, Optional

from markdown_it import MarkdownIt
from markdown_it.common import html_re
from markdown_it.rules_inline import StateInline, backtick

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
_ROOT_KEYS = frozenset({"$schema", "version", "unreleased"})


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
    """読んだ定義。`salvaged` は、形に合わない定義（`definition_invalid`）から漏れなく取り出せた `private` の値。

    取り出せなければ None（値が 1 つも無いと確かめられた空の並びと区別する）。ほかの状態ではいつも None。
    """

    state: State
    environments: tuple[Environment, ...]
    base: str = ""
    commit: str = ""
    problems: tuple[str, ...] = ()
    cause: Optional[UnreadableCause] = None
    salvaged: Optional[tuple[str, ...]] = None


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


def _salvaged(raw: bytes) -> Optional[tuple[str, ...]]:
    """形に合わない定義から取り出した、すべての `private` の値。漏れが無いと確かめられなければ None。

    同じ名前の欄が重なっていれば、どちらの値も集める。知らない欄があれば、`private` の書き誤りかもしれないので None にする。
    """
    try:
        data = json.loads(raw, object_pairs_hook=tuple)  # オブジェクトは (欄, 値) の組の並び、配列は list になる
    except ValueError:  # noqa: NDF401 ファイル: JSON として読めなければ値を取り出せないことを None で返し、呼ぶ側が投稿を止める
        return None
    if not isinstance(data, tuple) or not {k for k, _ in data} <= _ROOT_KEYS:
        return None
    lists = [v for k, v in data if k == "unreleased"]
    if not lists or not all(isinstance(v, list) for v in lists):
        return None
    out: list[str] = []
    for e in (e for envs in lists for e in envs):
        if not isinstance(e, tuple) or not {k for k, _ in e} <= set(Environment._fields):
            return None
        held = [v for k, v in e if k == "private"]
        if not held or not all(isinstance(v, list) and all(isinstance(x, str) and x for x in v) for v in held):
            return None
        out += [x for v in held for x in v]
    return _longest_first(out)


def definition_of(raw: Optional[bytes], *, base: str = "", commit: str = "") -> Definition:
    """読んだバイト列から状態と環境の一覧を決める。None は起点にファイルが無いと確かめたときだけ。"""
    if raw is None:
        return Definition(ABSENT, (), base, commit)
    problems = problems_of(raw)
    if problems:
        return Definition(UNREADABLE, (), base, commit, tuple(problems), UnreadableCause.definition_invalid, _salvaged(raw))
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
    return _longest_first([v for e in d.environments for v in e.private])


def _longest_first(values: Sequence[str]) -> tuple[str, ...]:
    return tuple(sorted(set(values), key=lambda v: (-len(v), v)))


def mask_values(d: Definition) -> Optional[tuple[str, ...]]:
    """定義 `d` が効いていた間に書かれた文で伏せる値。伏せる範囲を確かめられなければ None（空の並びは、伏せる値が無いことが確か）。"""
    return d.salvaged if d.state == UNREADABLE else private_values(d)


def masker(values: Sequence[str]) -> Callable[[Sequence[str]], list[str]]:
    """`values` の値を「［定義の値］」へ置き換える関数を作る。呼び出し元は定義 1 つにつき 1 回作り、使い回す。

    文を Markdown や HTML として解析せず、元の文字列の上で値を探す。値の 1 文字ずつに、表示や URL で同じ文字に
    なる書き方（`\\` のエスケープ・数値と名前の文字参照・UTF-8 のパーセントエンコード）を許し、複数の文字に展開される
    名前の文字参照（`&fjlig;`）も展開した文字として読む。文字の間に改行にならない書式（強調・取り消し線・コードの記号、
    インラインのリンクの `[`・`](…)` と、文字を飾る HTML のタグ）と、表示されない HTML の
    コメントが挟まってもよいとする。タグとコメントの形は markdown-it-py の `html_re` の式で読む。
    挟まった書式は伏せた後も残し、開く書式を「［定義の値］」の前、閉じる書式とコメントを後ろに置く。残すタグは
    名前と属性の名前を変えず、属性の値とコメントの中を同じ規則で伏せる。名前が伏せる値に当たる属性は属性ごと除く。
    動かした書式が同じ記号で隣と接するときは、空白を 1 つ挟んで区切りがつながらないようにする（`_joined`）。
    書式の並びは後戻りせずに読むので、伏せる時間は文の長さに比例する（`_between`）。
    前後の区切りは、どれか 1 つの読み方（文字どおり・Markdown・URL）で区切りになれば区切りとみなす。
    リンク先・画像・表・HTML・コードの中を区別しないので、コードの中の `sample&#95;role` のように表示では値に
    ならない書き方も伏せる。英字の大小は区別しない。値がホスト名かアカウント名かは定義から分からず、どこに
    書かれても表示される値を漏らさないため、多く伏せる側に倒す。
    """
    found = sorted({v for v in values if v}, key=lambda v: (-len(v), v))
    if not found:
        return list
    return _Masker(_value_pattern(found)).mask


def _value_pattern(found: Sequence[str]) -> re.Pattern[str]:
    """`found` の値のどれかに、表示が同じになる書き方ごと当たる式。"""
    # 一致の始まりになれる文字（値の先頭の文字をそのまま表す文字と、書き換えの始まりの `\`・`&`・`%`）で先に絞り、
    # 後読みを打つ位置を減らす。先頭の文字は本体と同じ `_alike` で集め、`_closable` が替えた `<`・`!` も含める
    heads = "".join(sorted({c for v in found for c in _alike(v[0])} | set("\\&%")))
    body = "|".join(_value(v) for v in found)
    return re.compile(f"(?=[{re.escape(heads)}]){_LEFT}(?:{body}){_RIGHT}", re.IGNORECASE)


def _value(v: str) -> str:
    """値 `v` 1 つに当たる式。文字の間はグループで取り、値そのものの `~` などと、間に挟まった書式を式が区別する。

    複数の文字に展開される名前の文字参照（`&fjlig;` は `fj`）は、展開した文字の並びの代わりとして参照全体に当てる。
    """
    lead = _lead(v)
    parts: list[str] = []
    i = 0
    while i < len(v):
        size, names = _expansion_at(v, i)
        chars = _spelled(v[i]) + "".join(_gap_at(v, j, lead) + _spelled(v[j]) for j in range(i + 1, i + size))
        if names:
            chars = "(?:" + "|".join([chars, *(re.escape(f"&{n}") for n in names)]) + ")"
        parts.append(_gap_at(v, i, lead) + chars)
        i += size
    return "".join(parts)


def _lead(v: str) -> int:
    """値の先頭に同じ書式記号（`*`・`~`・`` ` ``・`_`・`[`・`!`）が続く数。先頭が書式記号でなければ 0。"""
    if v[0] not in _LEAD_MARKS:
        return 0
    return len(v) - len(v.lstrip(v[0]))


def _gap_at(v: str, i: int, lead: int) -> str:
    """値の `i` 番目の文字の前に挟まってよい書式の並び（先頭の文字の前には無い）。

    先頭に続く同じ書式記号の直後の並びからは、その記号も外す。外さないと、記号の並びの中の開始位置ごとに、
    並びの終わりまで読み直す（時間が並びの長さの 2 乗に比例する）。外しても、並びの中の最後の同じ記号から
    読み始めれば同じ所で一致するので、伏せる値は減らない。
    """
    if i == 0:
        return ""
    return _between(frozenset({v[i], v[i - 1]} if i == lead else {v[i]}))


def _expansion_at(v: str, i: int) -> tuple[int, tuple[str, ...]]:
    """`v[i:]` の先頭に当たる、複数の文字に展開される名前の文字参照の、展開した文字の数と名前。無ければ `(1, ())`。"""
    for size in _MULTI_SIZES:
        names = _MULTI.get(v[i : i + size].lower())
        if names:
            return size, names
    return 1, ()


class _Masker:
    """1 つの式で文を伏せる。挟まった書式は残し、残すタグとコメントの中も同じ式で伏せる。"""

    def __init__(self, pattern: re.Pattern[str]) -> None:
        self.pattern = pattern

    def mask(self, texts: Sequence[str]) -> list[str]:
        return [self.one(t) for t in texts]

    def one(self, text: str) -> str:
        probe = _closable(text)
        marks = _Marks(text)
        pieces: list[str] = []
        done = 0
        for m in self.pattern.finditer(probe):
            opens: list[str] = []
            closes: list[str] = []
            for a, b in m.regs[1:]:
                for mark in _MARK.finditer(probe, a, b) if a < b else ():
                    (opens if marks.opening(mark) else closes).append(self.kept(text[mark.start() : mark.end()]))
            pieces += [text[done : m.start()], "".join(opens), MASKED, "".join(closes)]
            done = m.end()
        return _joined([*pieces, text[done:]])

    def kept(self, mark: str) -> str:
        # コメントは中を伏せる。タグは名前と属性の名前を残し、属性の値だけを伏せる。名前が伏せる値に当たる属性は、
        # 名前を書き換えるとタグが壊れるので、属性ごと除く。タグの名前が当たれば、タグごと除く
        if mark.startswith(("<!", "](")):
            # コメントの中とリンク先は、同じ規則で伏せる
            return self.one(mark)
        if mark.startswith("<"):
            name = _TAG_NAME.match(mark)
            if name is None or self.one(name[1]) != name[1]:
                return ""
            return name[0] + _ATTRIBUTE.sub(self.attribute, mark[name.end() :])
        return mark

    def attribute(self, a: re.Match[str]) -> str:
        if self.one(a[2]) != a[2]:
            return ""
        return a[0] if a[4] is None else a[1] + a[2] + a[3] + self.one(a[4])


def mask_private(texts: Sequence[str], values: Sequence[str]) -> list[str]:
    """`masker(values)` を 1 回だけ使う。同じ値で何度も伏せるなら `masker` で作った関数を使い回す。"""
    return masker(values)(texts)


def _joined(pieces: Sequence[str]) -> str:
    """伏せた文の部品（元の文・開く書式・「［定義の値］」・閉じる書式の繰り返し）をつなぐ。

    部品の境目の両側が同じ書式の記号（`*`・`~`・`` ` ``）なら、間に空白を 1 つ置く。伏せた後は、元は値の文字で
    隔てられていた書式がほかの部品と隣り合う。同じ記号が並ぶと 1 つの区切りにつながり（`` `［定義の値］` `` の後ろの
    `` `x` `` が `` ``x` `` になる）、伏せる範囲の外のコードや強調の表示が変わる。元の文どうしは「［定義の値］」で
    隔てられるので、空白を置くのは書式が動いた境目だけである。
    """
    out: list[str] = []
    for piece in (p for p in pieces if p):
        if out and out[-1][-1] == piece[0] and piece[0] in "*~`_":
            out.append(" ")
        out.append(piece)
    return "".join(out)


def _closable(text: str) -> str:
    """閉じられない HTML のコメントの開きとタグの `<` を、同じ長さの別の文字に替えた写し（位置は元と同じ）。

    markdown-it-py の `html_inline` と同じく、閉じ記号（`-->`・`>`）の最後の位置を 1 回だけ求め、それより後ろの開きは
    コメントやタグとして読ませない。読ませると、開きのたびに式が末尾まで読み、開きの数の 2 乗に比例して時間がかかる。
    替えた文字（`<` は `_HIDDEN_LT`、コメントの `!` は `_HIDDEN_BANG`）は、値の文字としては元の文字と同じに読む
    （`_spelled`）。書式を探す分岐だけから外し、`qa<blue` のように値そのものに含まれる `<` や `!` は伏せる。
    """
    if "<" not in text:
        return text
    tag_end = text.rfind(">")
    comment_end = text.rfind("-->")
    chars = list(text)
    for at in (i for i, c in enumerate(text) if c == "<"):
        if text.startswith("<!--", at) and not text.startswith(("<!-->", "<!--->"), at) and comment_end < at + 4:
            chars[at + 1] = _HIDDEN_BANG
        elif tag_end < at:
            chars[at] = _HIDDEN_LT
    return "".join(chars)


class _Marks:
    """1 つの文の中の、挟まった書式が開く側かを決める。解析は必要になったときに文ごとに 1 回だけ行う。"""

    def __init__(self, text: str) -> None:
        self.text = text

    @functools.cached_property
    def state(self) -> StateInline:
        return StateInline(self.text, _INLINE, {}, [])

    @functools.cached_property
    def code_runs(self) -> dict[int, bool]:
        """バッククォートの並びの位置ごとに、インラインコードを開くか（偽は閉じる）。対の無い並びは載せない。

        対は markdown-it-py の `backtick` の規則で、前から順に決める。
        """
        found: dict[int, bool] = {}
        pos = 0
        while (start := self.text.find("`", pos)) != -1:
            end = start
            while end < len(self.text) and self.text[end] == "`":
                end += 1
            self.state.pos = start
            backtick(self.state, True)
            if self.state.pos > end:
                found[start] = True
                found[self.state.pos - (end - start)] = False
            pos = self.state.pos
        return found

    def opening(self, mark: re.Match[str]) -> bool:
        """開く側なら真（「［定義の値］」の前に置く）。閉じる側・どちらとも決まらないもの・コメントは偽（後ろに置く）。

        タグは `</` で始まらなければ開く側。リンクは `[`・`![` が開く側で `](…)` が閉じる側。バッククォートは実際の対で
        決める。`*`・`~`・`_` は markdown-it-py の `scanDelims`（CommonMark の左右の条件。Unicode の句読点と空白も見る）で、
        開けて閉じられないときだけ開く側とする。単語の中で強調を分けられないのは `_` だけ（markdown-it-py の `emphasis` と同じ）。
        """
        text = mark.group()
        if text.startswith("<"):
            return not text.startswith(("</", "<!"))
        if text.startswith(("[", "![", "]")):
            return not text.startswith("]")
        if text.startswith("`"):
            return self.code_runs.get(mark.start()) is True
        found = self.state.scanDelims(mark.start(), not text.startswith("_"))
        return found.can_open and not found.can_close


# 名前の文字参照（`&lowbar;` など）を、表す 1 文字から引く表と、複数の文字（小文字にそろえる）から引く表。
# HTML の名前の一覧（標準ライブラリ）から作る
_NAMES: collections.defaultdict[str, list[str]] = collections.defaultdict(list)
_MULTI: collections.defaultdict[str, tuple[str, ...]] = collections.defaultdict(tuple)
for _name, _char in html.entities.html5.items():
    if _name.endswith(";") and len(_char) == 1:
        _NAMES[_char].append(_name)
    elif _name.endswith(";"):
        _MULTI[_char.lower()] += (_name,)
_MULTI_SIZES = sorted({len(k) for k in _MULTI}, reverse=True)


def _alike(char: str) -> tuple[str, ...]:
    """`char` をそのまま表す 1 文字（大文字と小文字、`_closable` が書式の候補から外した `<`・`!` の代わりの文字）。"""
    hidden = (_HIDDEN[char],) if char in _HIDDEN else ()
    return tuple(dict.fromkeys(c for c in (char, char.lower(), char.upper(), *hidden) if len(c) == 1))


@functools.cache
def _spelled(char: str) -> str:
    """`char` と表示や URL で同じ文字になる書き方の正規表現（英字は大文字と小文字の両方）。

    結果は 1 文字ごとに使い回す（文字の種類の数で上限が決まり、値そのものは持たない）。
    """
    forms = [re.escape(c) for c in _alike(char)]
    if char in string.punctuation:
        forms.append(re.escape("\\" + char))
    for case in {c for c in (char, char.lower(), char.upper()) if len(c) == 1}:
        code = ord(case)
        forms += [f"&#0*{code};", f"&#x0*{code:x};", *(re.escape(f"&{n}") for n in (_NAMES[case] if case in _NAMES else ()))]
        # パーセントエンコードは UTF-8 のバイト列（日本語などは 1 文字が複数の `%XX` になる）。対になっていない
        # サロゲート（JSON の `\ud800` などで書ける）は UTF-8 で表せず、URL にも書けないので形を足さない
        if not 0xD800 <= code <= 0xDFFF:
            forms.append("".join(f"%{byte:02x}" for byte in case.encode()))
    return "(?:" + "|".join(forms) + ")"


# 値の文字の間に挟まっても、表示では前後の文字がつながる書式と、表示されない HTML のコメント。改行や段落になる
# `<br>`・`<p>` などのタグは含めない
_TAGS = "a|abbr|b|cite|code|del|dfn|em|i|ins|kbd|mark|q|s|samp|small|span|strike|strong|sub|sup|tt|u|var"
# 記号は 1 文字ずつ、タグとコメントは markdown-it-py の `html_re` の式で読み、同じ文字列を 2 通りに分けて読まない
_TAG = rf"(?=</?(?:{_TAGS})\b)(?:{html_re.open_tag}|{html_re.close_tag})"
# インラインのリンクと画像の開き（`[`・`![`）と、閉じからリンク先まで（`](https://…)`。リンク先は空白と括弧の前まで）
_LINK_OPEN = r"!?\["
_LINK_CLOSE = r"\]\([^()\s]*+\)"
_MARK = re.compile(rf"\*+|~+|`+|_+|{_LINK_OPEN}|{_LINK_CLOSE}|{html_re.comment}|{_TAG}", re.IGNORECASE)
# 書式の記号のうち、値の先頭に続くと `_gap_at` が直後の並びから外すもの
_LEAD_MARKS = "*~`_[!"
# `_closable` が書式の候補から外した文字の代わりの文字（制御文字で、報告の文にはまず現れない）
_HIDDEN_LT, _HIDDEN_BANG = "\0", "\1"
_HIDDEN = {"<": _HIDDEN_LT, "!": _HIDDEN_BANG}
# 残すタグの名前と、名前の後ろの属性 1 つ（空白・名前・`=`・値）
_TAG_NAME = re.compile(r"</?([A-Za-z][A-Za-z0-9-]*)")
_ATTRIBUTE = re.compile(rf"(\s+)({html_re.attr_name})(?:(\s*=\s*)({html_re.attr_value}))?")


@functools.cache
def _between(excluded: frozenset[str]) -> str:
    """値の文字の前に挟まってよい書式の並びを、グループ 1 つで取る式。`excluded` の文字で始まる書式は並びから外す。

    並びは後戻りせずに読み切る（`*+`）。値と書式の境目を何通りも試すと、値に `~` などがあるとき、同じ記号の並びを
    開始位置ごとに読み直して時間が並びの長さの 2 乗に比例する。読み切っても値の文字を書式として読まないように、
    呼び出し元は次の値の文字を `excluded` に入れる。`*`・`~`・`` ` ``・`_` はその記号を、`[` はリンクの開きを、
    `!` は画像の開きの `!` を、`]` はリンクの閉じを、`<` はタグとコメントを外す。値の `~` は、記号の並びの最初の `~` で
    読み、残りは次の文字の前の並びが書式として取る。
    """
    chars = "".join(m for m in "*~`_" if m not in excluded)
    items = [f"[{re.escape(chars)}]"] if chars else []
    if "[" not in excluded:
        items.append(r"\[" if "!" in excluded else _LINK_OPEN)
    if "]" not in excluded:
        items.append(_LINK_CLOSE)
    if "<" not in excluded:
        items += [html_re.comment, _TAG]
    return rf"((?:{'|'.join(items)})*+)"


# 挟まった記号の開閉を決めるためだけに使う。規則の既定（CommonMark）で足りる
_INLINE = MarkdownIt()
# 値の前後の区切り。どれか 1 つの読み方で区切りになれば区切りとみなす（多く伏せる側）。
# 前: 文字どおりに英数字・`-`・`_` でない。または、英数字・`-`・`_` でない文字のパーセントエンコード（`%2F` など）の直後。
# または、強調を開ける `_` の並び（前が英数字・`-` でない 3 つまでの `_`）の直後
_LEFT = (
    r"(?:(?<![A-Za-z0-9_-])"
    r"|(?<=%[0-9a-f]{2})(?<!%2d|%5f)(?<!%3[0-9])(?<!%[46][1-9a-f])(?<!%[57][0-9a])"
    r"|(?<=_)(?<![A-Za-z0-9-]_)(?<![A-Za-z0-9-]__)(?<![A-Za-z0-9-]___))"
)
# 後ろ: 文字どおりに英数字・`-`・`_` でない（`\`・`&`・`%` で始まる書き換えもここに入る）。または、強調を閉じる `_` の並びの前
_RIGHT = r"(?:(?![A-Za-z0-9_-])|(?=_++(?![A-Za-z0-9-])))"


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
