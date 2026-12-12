"""殻: 関数の複雑度と行数を `lizard` で測り、項目の効き目の前後の値を書く（#4879）。

- `lizard` は対応しない拡張子を別の言語の解析部で読むため、`get_reader_for` が None のファイルは渡さない
- `lizard` の関数名はクラス名を持たない。Python は構文木の名前（`symbols_decide.python_symbols`）を補って
  `Class.method` で引き、ほかの言語は名前の最後の要素で引く
- 同じ名前の関数が複数あれば（プロパティの取得と設定・オーバーロードなど）、値ごとの最大にまとめる
- 測れないときは None を返す。呼ぶ側は「未測定」として扱い、止めない
- 選ぶとき（`screen_items`）は作業場所のファイルを測る。適用の前後（`record_after`）は検証した差分の blob だけを読み、作業場所の
  編集によって値が変わらないようにする
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple, Optional

import lizard
from lizard_languages import JavaScriptReader, TypeScriptReader, get_reader_for

from ndf.adapters.git import Git, RawChange
from ndf.domains.crossrefactor import effect_decide, symbols_decide, tests_decide

Values = dict[str, int]
ADDED, DELETED = "A", "D"  # `git diff --raw` の、足したファイルと消したファイルの状態
TEST_CALLS = ("it", "test")  # JavaScript・TypeScript で、コールバックをテストとして登録する関数


@dataclass(frozen=True)
class _Function:
    """関数の値と、定義の行（Python はデコレータを含む）。"""

    values: Values
    lines: frozenset[int]


Functions = Mapping[str, _Function]


class _Test(NamedTuple):
    """テストの定義 1 つ。`text` は定義の中身（`_meaningful_lines`）。"""

    name: str
    lines: frozenset[int]
    text: tuple[str, ...]


def _within_work(work: Path, path: str) -> Optional[Path]:
    """`work` の中にあるファイル。無い・外を指す（シンボリックリンクの先を含む）・パスとして読めなければ None。"""
    try:
        found = (work / path).resolve()
        return found if found.is_relative_to(work.resolve()) and found.is_file() else None
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 担当の申告のパスが読めなければ、無いファイルとして扱う
        return None


def _utf8_or_none(data: Optional[bytes]) -> Optional[str]:
    try:
        return data.decode("utf-8") if data is not None else None
    except UnicodeDecodeError:  # noqa: NDF401 ファイル: UTF-8 でないファイルは未測定として扱う
        return None


def _blank_if_missing(text: Optional[str]) -> str:
    """読めない・存在しないファイルは、空のファイルとして数える（消えたファイルと新しいファイルの行数を片側だけ数えるため）。"""
    return "" if text is None else text


def _source_of(work: Path, path: str) -> Optional[str]:
    found = _within_work(work, path)
    try:
        return _utf8_or_none(found.read_bytes()) if found is not None else None
    except OSError:  # noqa: NDF401 ファイル: 読めないファイルは未測定として扱う
        return None


def _python_name(symbols: Sequence[symbols_decide.Symbol], name: str, line: int) -> str:
    """`lizard` の名前（メソッドは `m`、関数の中の関数は `f.inner`）に、外側のクラスの名前を補う。"""
    holders = [s for s in symbols if s.start <= line <= s.end]
    if not holders:
        return name
    holder = min(holders, key=lambda s: s.end - s.start).name
    outer, _, _ = name.partition(".")
    # 条件文の中の定義は構文木の名前の一覧に無く、外側のクラスだけが当たる
    owner = holder.rpartition(".")[0] if holder.rpartition(".")[2] == outer else holder
    return f"{owner}.{name}" if owner else name


def _functions_in(path: str, source: str) -> Optional[dict[str, _Function]]:
    if get_reader_for(path) is None:
        return None
    try:
        symbols = symbols_decide.python_symbols(path, source) if path.endswith(symbols_decide.PYTHON_SUFFIX) else ()
        found = lizard.analyze_file.analyze_source_code(path, source).function_list
    except Exception:  # noqa: BLE001, NDF401 ファイル: 解析部が読めない中身は、例外の種類によらず未測定として扱う
        return None
    starts = {(s.name, s.end): s.start for s in symbols}
    out: dict[str, _Function] = {}
    for f in found:
        name = _python_name(symbols, f.name, f.start_line)
        values = {"complexity": f.cyclomatic_complexity, "length": f.length}
        start = starts[(name, f.end_line)] if (name, f.end_line) in starts else f.start_line
        held = out.get(name)
        out[name] = _Function(
            effect_decide.after_of(held.values if held is not None else None, [values]) or values,
            frozenset(range(start, f.end_line + 1)) | (held.lines if held is not None else frozenset()),
        )
    return out


def _defined(path: str, source: str) -> dict[str, _Function]:
    """測れない（対応しない言語・読めない中身）ファイルは、関数を持たないものとして扱う。"""
    found = _functions_in(path, source)
    return {} if found is None else found


def _meaningful_lines(source: str, lines: Iterable[int]) -> tuple[str, ...]:
    """指定した行の中身。字下げと、括弧だけの行は、移動や偶然の一致と見分ける役に立たないので落とす。"""
    rows = source.splitlines()
    return tuple(rows[n - 1].strip() for n in sorted(lines) if n <= len(rows) and re.search(r"\w", rows[n - 1]))


def functions(work: Path, path: str) -> Optional[dict[str, Values]]:
    """ファイルの関数ごとの `{complexity, length}`。対応しない言語と読めないファイルは None。"""
    source = _source_of(work, path)
    found = _functions_in(path, source) if source is not None else None
    return {name: f.values for name, f in found.items()} if found is not None else None


def _leaf(name: str) -> str:
    return re.split(r"\.|::", name)[-1]


def _matching_names(path: str, symbol: str, names: Sequence[str]) -> list[str]:
    """`symbol` が指す名前。Python のクラス付きの名前は全体の一致だけを見て、別のクラスの同名のメソッドと混ぜない。"""
    if symbol in names:
        return [symbol]
    if path.endswith(symbols_decide.PYTHON_SUFFIX) and "." in symbol:
        return []
    return [n for n in names if _leaf(n) == _leaf(symbol)]


def measure(work: Path, path: str, symbol: str) -> Optional[Values]:
    """対象の関数の値。関数でない・見つからない・測れなければ None。"""
    source = _source_of(work, path)
    return _value_in(path, source, symbol) if source is not None else None


def _value_in(path: str, source: str, symbol: str) -> Optional[Values]:
    found = _defined(path, source)
    return effect_decide.after_of(None, [found[n].values for n in _matching_names(path, symbol, list(found))])


def exists(work: Path, ref: Mapping[str, Any]) -> bool:
    """重複の相手の場所 `{path, symbol}`（`symbol` は省略可）が作業場所に実在するか。

    名前は定義で確かめる。コメントや呼び出しにも同じ名前が出るため、定義を読めない名前（対応しない言語の名前と、Python 以外の
    クラスなど関数でない名前）は、実在を確かめられないものとして偽を返す。Python 以外のクラス付きの名前は全体の一致だけを見る。
    `lizard` が所有するクラスを返さない言語（TypeScript など）では、別のクラスの同名のメソッドと見分けられないので偽になる。
    """
    path, symbol = ref.get("path"), ref.get("symbol")
    if not isinstance(path, str) or not path or _within_work(work, path) is None:
        return False
    if symbol is None:
        return True
    source = _source_of(work, path)
    if not isinstance(symbol, str) or source is None:
        return False
    if not path.endswith(symbols_decide.PYTHON_SUFFIX):
        names = [n.replace("::", ".") for n in _defined(path, source)]
        wanted = symbol.replace("::", ".")
        return wanted in names or ("." not in wanted and wanted in map(_leaf, names))
    try:
        names = [s.name for s in symbols_decide.python_symbols(path, source)]
    except symbols_decide.SymbolsError:  # noqa: NDF401 ファイル: 構文の誤りのファイルは、相手の名前を確かめられない
        return False
    return bool(_matching_names(path, symbol, [*names, *_defined(path, source)]))


def screen_items(
    work: Path,
    items: Sequence[Mapping[str, Any]],
    rejected: Sequence[Mapping[str, Any]],
    require_kind: bool,
    floor: Mapping[str, int],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """項目を、残すもの（`effect` に申告した種類と選ぶときの値を付ける）と見送るもの（`reason` に理由を書く）へ分ける。"""
    kept: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for item in items:
        before = measure(work, item["path"], item["symbol"])
        ref = item.get("duplicate_of")
        why = effect_decide.screen(item, before, isinstance(ref, Mapping) and exists(work, ref), rejected, require_kind, floor)
        if why is None:
            kept.append({**item, "effect": {"kinds": effect_decide.declared_kinds(item), "before": before}})
        else:
            skipped.append({**item, "reason": why})
    return kept, skipped


def _is_moved(gone: Sequence[str], added: Sequence[str]) -> bool:
    """同じ名前の消えた定義と加わった定義が、同じ関数の移動か。行の過半が一致すれば、移動に伴う小さな直しとみなす。"""
    return (Counter(gone) & Counter(added)).total() * 2 > max(len(gone), len(added))


def _added(
    before: Mapping[str, Functions],
    after: Mapping[str, Functions],
    old: Mapping[str, str],
    new: Mapping[str, str],
    own: Sequence[str],
    target: str,
) -> dict[str, Functions]:
    """ファイル → 新しく加わった関数。消えた定義 1 つにつき、中身から移動と裏付けられる同じ名前の定義 1 つを除く。

    対象そのもの（`target` の `own`）を移したときは、移した先を対象の後の値として数えるので除かない。
    """
    out = {path: {name: f for name, f in found.items() if name not in before[path]} for path, found in after.items()}
    for path, found in before.items():
        for name in found.keys() - after[path].keys():
            if path == target and name in own:
                continue
            gone = _meaningful_lines(old[path], found[name].lines)
            places = {place: _meaningful_lines(new[place], added[name].lines) for place, added in out.items() if name in added}
            moved = [place for place, text in places.items() if _is_moved(gone, text)]
            if moved:
                del out[max(moved, key=lambda place: (Counter(gone) & Counter(places[place])).total())][name]
    return dict(out)


def _closing_bracket(tokens: Sequence[tuple[str, int]], start: int) -> int:
    """`start` の開き括弧に対応する閉じ括弧の位置。閉じていなければ最後の位置。"""
    depth = 0
    for at in range(start, len(tokens)):
        token = tokens[at][0]
        depth += (token in ("(", "[", "{", "${")) - (token in (")", "]", "}"))
        if depth == 0:
            return at
    return len(tokens) - 1


def _test_call(tokens: Sequence[tuple[str, int]], start: int) -> Optional[tuple[str, int]]:
    """`start` の `it`・`test` の呼び出しの（題, 閉じ括弧の位置）。`test.each(表)(題, …)` は最後の括弧を読む。テストの登録でなければ None。"""
    at, end = start + 1, 0
    title = ""
    while at + 1 < len(tokens) and tokens[at][0] == ".":
        at += 2
    # 表をテンプレートリテラルで渡す `test.each`。TSX の解析部は 1 つの字句で、ほかは前後の ` を別の字句で返す
    if at < len(tokens) and tokens[at][0].startswith("`"):
        at = at + 1 if len(tokens[at][0]) > 1 else next((n for n in range(at + 1, len(tokens)) if tokens[n][0] == "`"), at) + 1
    while at < len(tokens) and tokens[at][0] == "(":
        end = _closing_bracket(tokens, at)
        comma = next((n for n in range(at, end) if tokens[n][0] == ","), end)
        title = "".join(token for token, _ in tokens[at + 1 : comma]) if comma < end else ""
        at = end + 1
    return (title, end) if title[:1] in ("'", '"', "`") and title else None


def _called_tests(source: str, reader: Any) -> list[tuple[str, frozenset[int]]]:
    """`it("題", …)`・`test("題", …)` の形のテストの、題と行。コールバックは名前を持たず、関数の一覧では見分けられない。"""
    tokens: list[tuple[str, int]] = []
    line = 1
    for token in reader.generate_tokens(source):
        if token.strip() and not token.startswith(("//", "/*")):
            tokens.append((token, line))
        line += token.count("\n")
    out = []
    for at, (token, first) in enumerate(tokens):
        if token in TEST_CALLS and (at == 0 or tokens[at - 1][0] != "."):
            call = _test_call(tokens, at)
            if call is not None:
                out.append((call[0], frozenset(range(first, tokens[call[1]][1] + 1))))
    return out


def _test_definitions(path: str, source: str, found: Functions) -> list[_Test]:
    """テストのファイルの中のテストの定義。JavaScript・TypeScript は登録の呼び出し、ほかの言語は `test` で始まる名前の関数。"""
    if not tests_decide.is_test_file(path):
        return []
    reader = get_reader_for(path)
    if reader is not None and issubclass(reader, (JavaScriptReader, TypeScriptReader)):
        tests = _called_tests(source, reader)
    else:
        tests = [(name, f.lines) for name, f in found.items() if _leaf(name).lower().startswith("test")]
    return [_Test(name, lines, _meaningful_lines(source, lines)) for name, lines in tests]


def _unpaired(old: Sequence[_Test], new: Sequence[_Test]) -> list[_Test]:
    """同じファイルの起点のテストと対にならないテスト。同じ名前が複数あれば、中身の一致するものを先に対にする。"""
    names = Counter(t.name for t in old)
    same = {(t.name, t.text) for t in old}
    out = []
    for one in sorted(new, key=lambda t: (t.name, t.text) not in same):
        if names[one.name]:
            names[one.name] -= 1
        else:
            out.append(one)
    return out


def _is_added_test_file(path: str, target: str) -> bool:
    """新しいファイル `path` が、項目が足したテストか。対象がテストなら、名前がテストの形でない補助のファイルは整理の結果として扱う。"""
    if not tests_decide.is_test_file(path):
        return False
    return not tests_decide.is_test_file(target) or tests_decide.is_test_file(PurePosixPath(path).name)


def _added_test_lines(
    old: Mapping[str, str],
    new: Mapping[str, str],
    changes: Sequence[RawChange],
    target: str,
    before: Mapping[str, Functions],
    after: Mapping[str, Functions],
) -> dict[str, frozenset[int]]:
    """ファイル → 項目が足したテストの行。

    起点に無いテストの定義を候補にし、中身の過半が既存のテストから消えた行なら、改名・分割・移動した既存のテストとみなして
    外す。すべてのテストが足したものである新しいファイルは、import や補助の関数も含めてすべての行を入れる。
    """
    everything = {path: frozenset(range(1, len(text.splitlines()) + 1)) for path, text in new.items()}
    whole = {path for status, path, _, _ in changes if status == ADDED and _is_added_test_file(path, target)}
    tests = {path: _test_definitions(path, text, after[path]) for path, text in new.items()}
    fresh = {path: _unpaired(_test_definitions(path, old[path], before[path]), found) for path, found in tests.items()}
    for path in whole:
        # テストの定義を読めない新しいファイルは、ファイルの全体を 1 つのテストとして比べる
        fresh[path] = fresh[path] or [_Test(path, everything[path], _meaningful_lines(new[path], everything[path]))]
    lost: Counter[str] = Counter()
    kept: Counter[str] = Counter()
    for path in filter(tests_decide.is_test_file, new):
        lost.update(_meaningful_lines(old[path], range(1, len(old[path].splitlines()) + 1)))
        kept.update(_meaningful_lines(new[path], everything[path].difference(*(t.lines for t in fresh[path]))))
    lost -= kept
    out: dict[str, frozenset[int]] = {}
    for path, found in fresh.items():
        added = []
        for one in found:
            shared = Counter(one.text) & lost
            if shared.total() * 2 > len(one.text):
                lost -= shared
            else:
                added.append(one)
        out[path] = everything[path] if path in whole and len(added) == len(found) else frozenset().union(*(t.lines for t in added))
    return out


def _texts_at(work: Path, changes: Sequence[RawChange], target: str, head: str) -> tuple[dict[str, str], dict[str, str], str]:
    """変えたファイルの起点と適用後の中身と、差分に無いときの対象のファイルの中身（差分にあれば空）。

    パスでなく blob の ID で読む（改行を含むパスは `cat-file --batch` で別の要求に分かれる）。
    """
    git = Git(work)
    ids = {("old", path): sha for status, path, (_, sha), _ in changes if status != ADDED}
    ids.update({("new", path): sha for status, path, _, (_, sha) in changes if status != DELETED})
    if all(path != target for _, path, _, _ in changes):
        ids.update({("target", path): sha for _, _, sha, path in git.tree_entries(head, target)})
    blobs = git.blobs(*ids.values()) if ids else []
    texts = {key: _blank_if_missing(_utf8_or_none(blob)) for key, blob in zip(ids, blobs, strict=True)}

    def side(name: str) -> dict[str, str]:
        return {path: _blank_if_missing(texts.get((name, path))) for _, path, _, _ in changes}

    return side("old"), side("new"), _blank_if_missing(texts.get(("target", target)))


def record_after(work: Path, item: dict[str, Any], changes: Sequence[RawChange], head: str) -> None:
    """採った項目の `effect` に、着手時点と適用後の値と、変えたファイルの行数の合計の前後を書く。

    `changes` は項目の起点（`start`）から検証したコミット `head` までの `Git.raw_diff`。検証で取った差分を渡し、測定のために
    取り直さない。前も後も Git の中身で測るので、作業場所に未コミットの編集があっても、測り直しても、同じ値になる。`before` は
    選ぶときの値から起点の値へ置き換える（先に採った項目が同じ関数を変えていると、その分が混ざるため）。項目が足したテストは
    数えない（テストを足すほど効き目が悪く見えるため）。
    """
    target, symbol = item["path"], item["symbol"]
    old, new, unchanged = _texts_at(work, changes, target, head)
    before = {path: _defined(path, text) for path, text in old.items()}
    after = {path: _defined(path, text) for path, text in new.items()}
    tests = _added_test_lines(old, new, changes, target, before, after)
    own = _matching_names(target, symbol, list(before[target])) if target in before else []
    added = _added(before, after, old, new, own, target)
    extracted = [f.values for path, found in added.items() for f in found.values() if not f.lines <= tests[path]]
    item["effect"] = {
        **item["effect"],
        "before": _value_in(target, old[target] if target in old else unchanged, symbol),
        "after": effect_decide.after_of(_value_in(target, new[target] if target in new else unchanged, symbol), extracted),
        effect_decide.FILES_LINES: {
            "before": sum(len(text.splitlines()) for text in old.values()),
            "after": sum(len(text.splitlines()) - len(tests[path]) for path, text in new.items()),
        },
    }
