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
from pathlib import Path
from typing import Any, Optional

import lizard
from lizard_languages import get_reader_for

from ndf.adapters.git import NO_RENAMES, Git
from ndf.domains.crossrefactor import effect_decide, symbols_decide, tests_decide

Values = dict[str, int]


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


def _functions_in(path: str, source: str) -> Optional[dict[str, Values]]:
    if get_reader_for(path) is None:
        return None
    try:
        symbols = symbols_decide.python_symbols(path, source) if path.endswith(symbols_decide.PYTHON_SUFFIX) else ()
        found = lizard.analyze_file.analyze_source_code(path, source).function_list
    except Exception:  # noqa: BLE001, NDF401 ファイル: 解析部が読めない中身は、例外の種類によらず未測定として扱う
        return None
    out: dict[str, Values] = {}
    for f in found:
        name = _python_name(symbols, f.name, f.start_line)
        values = {"complexity": f.cyclomatic_complexity, "length": f.length}
        out[name] = effect_decide.after_of(out.get(name), [values]) or values
    return out


def _defined(path: str, source: str) -> dict[str, Values]:
    """測れない（対応しない言語・読めない中身）ファイルは、関数を持たないものとして扱う。"""
    found = _functions_in(path, source)
    return {} if found is None else found


def functions(work: Path, path: str) -> Optional[dict[str, Values]]:
    """ファイルの関数ごとの `{complexity, length}`。対応しない言語と読めないファイルは None。"""
    source = _source_of(work, path)
    return _functions_in(path, source) if source is not None else None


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
    found = functions(work, path)
    if found is None:
        return None
    return effect_decide.after_of(None, [found[n] for n in _matching_names(path, symbol, list(found))])


def peer_exists(work: Path, ref: Mapping[str, Any]) -> bool:
    """重複の相手の場所 `{path, symbol}`（`symbol` は省略可）が作業場所に実在するか。"""
    path, symbol = ref.get("path"), ref.get("symbol")
    if not isinstance(path, str) or not path or _within_work(work, path) is None:
        return False
    if symbol is None:
        return True
    source = _source_of(work, path)
    if not isinstance(symbol, str) or source is None:
        return False
    if not path.endswith(symbols_decide.PYTHON_SUFFIX):
        # 関数でない名前（クラス・SQL など）と、測れない言語の名前も相手になるため、語として現れるかを見る
        return re.search(rf"(?<!\w){re.escape(_leaf(symbol))}(?!\w)", source) is not None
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
    """項目を、残すもの（`effect` に申告した種類と着手前の値を付ける）と見送るもの（`reason` に理由を書く）へ分ける。"""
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


def _added(old: Mapping[str, str], new: Mapping[str, str], target: str, symbol: str) -> list[Values]:
    """変えたファイルで増えた関数の値。ほかのファイルから移しただけの関数は数えない（移した対象そのものは、対象の後の値として数える）。"""
    known = {path: _defined(path, text) for path, text in old.items()}
    moved = {name for names in known.values() for name in names}
    moved -= set(_matching_names(target, symbol, list(known[target]))) if target in known else set()
    return [
        values
        for path, text in new.items()
        for name, values in _defined(path, text).items()
        if name not in known[path] and name not in moved
    ]


def record_after(work: Path, item: dict[str, Any]) -> None:
    """採った項目の `effect` に、適用後の値と、変えたファイルの行数の合計の前後を書く。

    前は項目の起点（`start`）のコミット、後は作業場所のファイルで数える。項目が足したテストは数えない（テストを足すほど
    効き目が悪く見えるため）。対象そのものがテストのファイルなら数える。
    """
    git = Git(work)
    start, target = item["start"], item["path"]
    # 改名を 1 つのファイルにまとめさせず、消えたファイルの行数も前の値に入れる
    changed = git.changed_files(start, "HEAD", NO_RENAMES)
    if not tests_decide.is_test_file(target):
        changed = [path for path in changed if not tests_decide.is_test_file(path)]
    blobs = git.blobs(*(f"{start}:{path}" for path in changed)) if changed else []
    old = {path: _blank_if_missing(_utf8_or_none(blob)) for path, blob in zip(changed, blobs, strict=True)}
    new = {path: _blank_if_missing(_source_of(work, path)) for path in changed}
    after = effect_decide.after_of(measure_symbol(work, target, item["symbol"]), _added(old, new, target, item["symbol"]))
    lines = {side: sum(len(text.splitlines()) for text in texts.values()) for side, texts in (("before", old), ("after", new))}
    item["effect"] = {**item["effect"], "after": after, effect_decide.FILES_LINES: lines}
