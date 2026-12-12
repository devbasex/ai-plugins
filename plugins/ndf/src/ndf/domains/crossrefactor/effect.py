"""殻: 関数の複雑度と行数を `lizard` で測り、項目の効き目の前後の値を書く（#4879）。

- `lizard` は対応しない拡張子を別の言語の解析部で読むため、`get_reader_for` が None のファイルは渡さない
- `lizard` の関数名はクラス名を持たない。Python は構文木の名前（`symbols_decide.python_symbols`）を補って
  `Class.method` で引き、ほかの言語は名前の最後の要素で引く
- 同じ名前の関数が複数あれば（プロパティの取得と設定・オーバーロードなど）、値ごとの最大にまとめる
- 測れないときは None を返す。呼ぶ側は「未測定」として扱い、止めない
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Optional

import lizard
from lizard_languages import get_reader_for

from ndf.adapters.git import Git, RawChange
from ndf.domains.crossrefactor import effect_decide, symbols_decide, tests_decide

Values = dict[str, int]
ADDED, DELETED = "A", "D"  # `git diff --raw` の、足したファイルと消したファイルの状態


@dataclass(frozen=True)
class _Function:
    """関数の値と、定義の行（Python はデコレータを含む）。"""

    values: Values
    lines: frozenset[int]


Functions = Mapping[str, _Function]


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


def measure_symbol(work: Path, path: str, symbol: str) -> Optional[Values]:
    """対象の関数の値。関数でない・見つからない・測れなければ None。"""
    source = _source_of(work, path)
    return _value_in(path, source, symbol) if source is not None else None


def _value_in(path: str, source: str, symbol: str) -> Optional[Values]:
    found = _defined(path, source)
    return effect_decide.after_of(None, [found[n].values for n in _matching_names(path, symbol, list(found))])


def peer_exists(work: Path, ref: Mapping[str, Any]) -> bool:
    """重複の相手の場所 `{path, symbol}`（`symbol` は省略可）が作業場所に実在するか。

    名前は定義で確かめる。コメントや呼び出しにも同じ名前が出るため、定義を読めない名前（対応しない言語の名前と、Python 以外の
    クラスなど関数でない名前）は、実在を確かめられないものとして偽を返す。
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
        return bool(_matching_names(path, symbol, list(_defined(path, source))))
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
        before = measure_symbol(work, item["path"], item["symbol"])
        ref = item.get("duplicate_of")
        why = effect_decide.screen(item, before, isinstance(ref, Mapping) and peer_exists(work, ref), rejected, require_kind, floor)
        if why is None:
            kept.append({**item, "effect": {"kinds": effect_decide.declared_kinds(item), "before": before}})
        else:
            skipped.append({**item, "reason": why})
    return kept, skipped


def _lost_functions(before: Mapping[str, Functions], after: Mapping[str, Functions]) -> dict[str, list[Values]]:
    """元のファイルから定義が消えた関数の、名前 → 消えた定義ごとの値。"""
    out: dict[str, list[Values]] = {}
    for path, found in before.items():
        for name in found.keys() - after[path].keys():
            out.setdefault(name, []).append(found[name].values)
    return out


def _added(before: Mapping[str, Functions], after: Mapping[str, Functions], gone: Mapping[str, Sequence[Values]]) -> dict[str, Functions]:
    """ファイル → 新しく加わった関数。消えた定義 1 つにつき、同じ名前で加わった定義 1 つを移動とみなして除く（値の同じものを先に選ぶ）。"""
    out = {path: {name: f for name, f in found.items() if name not in before[path]} for path, found in after.items()}
    for name, values in gone.items():
        places = sorted((path for path in out if name in out[path]), key=lambda path: out[path][name].values not in values)
        for path in places[: len(values)]:
            del out[path][name]
    return dict(out)


def _test_lines(added: Functions) -> frozenset[int]:
    """加わった関数のうち、テストの関数の行。"""
    return frozenset().union(*(f.lines for name, f in added.items() if _leaf(name).lower().startswith("test")))


def _is_added_test_file(path: str, target: str) -> bool:
    """新しいファイル `path` が、項目が足したテストか。対象がテストなら、名前がテストの形でない補助のファイルは整理の結果として扱う。"""
    if not tests_decide.is_test_file(path):
        return False
    return not tests_decide.is_test_file(target) or tests_decide.is_test_file(PurePosixPath(path).name)


def _added_test_lines(
    texts: Mapping[str, str], changes: Sequence[RawChange], target: str, before: Mapping[str, Functions], after: Mapping[str, Functions]
) -> dict[str, frozenset[int]]:
    """ファイル → 項目が足したテストの行。対象のファイルと、既存のテストを整理した変更の行は入れない。

    新しいテストのファイルはすべての行、既存のテストのファイルは加わったテストの関数の行を入れる。テストの定義かファイルが
    消えていて改名・分割と見分けられないものは、整理の結果とみなして入れない。
    """
    gone = _lost_functions(before, after)
    added = _added(before, after, gone)
    removed = any(status == DELETED and tests_decide.is_test_file(path) for status, path, _, _ in changes)
    out: dict[str, frozenset[int]] = {}
    for status, path, _, _ in changes:
        out[path] = frozenset()
        if path == target or not tests_decide.is_test_file(path):
            continue
        if status != ADDED:
            out[path] = frozenset() if before[path].keys() - after[path].keys() else _test_lines(added[path])
        elif _is_added_test_file(path, target) and not removed and not after[path].keys() & gone.keys():
            out[path] = frozenset(range(1, len(texts[path].splitlines()) + 1))
    return out


def _changed_texts(work: Path, changes: Sequence[RawChange]) -> tuple[dict[str, str], dict[str, str]]:
    """変えたファイルの、起点と今の中身。起点はパスでなく blob の ID で読む（改行を含むパスは `cat-file --batch` で別の要求に分かれる）。"""
    old = {path: "" for _, path, _, _ in changes}
    ids = {path: sha for status, path, (_, sha), _ in changes if status != ADDED}
    blobs = Git(work).blobs(*ids.values()) if ids else []
    old.update({path: _blank_if_missing(_utf8_or_none(blob)) for path, blob in zip(ids, blobs, strict=True)})
    return old, {path: _blank_if_missing(_source_of(work, path)) for path in old}


def record_after(work: Path, item: dict[str, Any], changes: Sequence[RawChange]) -> None:
    """採った項目の `effect` に、着手時点と適用後の値と、変えたファイルの行数の合計の前後を書く。

    `changes` は項目の起点（`start`）から HEAD までの `Git.raw_diff`。検証で取った差分を渡し、測定のために取り直さない。
    前は起点の blob、後は作業場所のファイルで測る。`before` は選ぶときの値から起点の値へ置き換える（先に採った項目が同じ関数を
    変えていると、その分が混ざるため）。項目が足したテストは数えない（テストを足すほど効き目が悪く見えるため）。
    """
    target, symbol = item["path"], item["symbol"]
    old, new = _changed_texts(work, changes)
    before = {path: _defined(path, text) for path, text in old.items()}
    after = {path: _defined(path, text) for path, text in new.items()}
    tests = _added_test_lines(new, changes, target, before, after)
    # 対象そのものを移したときは、移した先を対象の後の値として数えるので、消えた定義に入れない
    own = _matching_names(target, symbol, list(before[target])) if target in before else []
    others = {path: {name: f for name, f in found.items() if path != target or name not in own} for path, found in before.items()}
    added = _added(before, after, _lost_functions(others, after))
    measured_paths = [path for path in added if tests_decide.is_test_file(target) or not tests_decide.is_test_file(path)]
    extracted = [f.values for path in measured_paths for f in added[path].values() if not f.lines <= tests[path]]
    current = measure_symbol(work, target, symbol)
    item["effect"] = {
        **item["effect"],
        "before": _value_in(target, old[target], symbol) if target in old else current,
        "after": effect_decide.after_of(current, extracted),
        effect_decide.FILES_LINES: {
            "before": sum(len(text.splitlines()) for text in old.values()),
            "after": sum(len(text.splitlines()) - len(tests[path]) for path, text in new.items()),
        },
    }
