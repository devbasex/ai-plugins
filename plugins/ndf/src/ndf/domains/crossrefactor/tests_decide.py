"""テストのファイルの見分けと、範囲テストに渡すテストのファイルの選び方。

- 項目の範囲テストは、項目が触るソースを import するか名前の対応するテストのファイルへ絞る。ディレクトリを渡さず、
  実質の全体テストにしない（#3049）。選び方の本体は cross-review と共用する `ndf.testing.related` が持つ（#4850）
- 全体テストを CI に任せる戦略の着手前の範囲テストは、`--scope` の配下のテストのファイルだけを `{paths}` へ渡す。
  ファイルだけを受けるテンプレート（`python3 -m unittest {paths}` など）で落ちない（#2096）
- 足したテストが全体の実行に収集されるかを、設定の `collect_command` の出力から分ける（#620）

テストのファイルの見分け方は領域の表 `test-files`（cross-review・試走の候補と同じ表）から読む。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from ndf.testing.related import (  # noqa: F401  crossrefactor のほかのモジュールの呼び方を変えない
    TABLE,
    PickedTests,
    imports_of,
    is_test_file,
    module_names,
    names_match,
    tests_for_change,
)
from ndf.testing.scoped import NODE_SEPARATOR, in_scope


def scope_test_files(tracked: Iterable[str], scope: Sequence[str]) -> list[str]:
    """追跡されるファイルのうち、範囲の配下のテストのファイル（ファイルだけで、ディレクトリを含まない）。"""
    return sorted(p for p in tracked if in_scope(p, tuple(scope)) and is_test_file(p))


@dataclass(frozen=True)
class CollectVerdict:
    """足したテストのファイルの収集の判定。どのファイルもちょうど 1 つに入る。"""

    collected: tuple[str, ...]
    uncollected: tuple[str, ...]
    undecided: tuple[str, ...]


def collected_files(output: str) -> frozenset[str]:
    """収集の出力（pytest の `--collect-only -q` の `<ファイル>::<名前>` の行、または 1 行 1 ファイル）からファイルを集める。"""
    files: set[str] = set()
    for raw in output.splitlines():
        line = raw.strip()
        file = line.split(NODE_SEPARATOR, 1)[0]
        if not line or " " in file:
            continue
        files.add(file)
    return frozenset(files)


def collect_verdict(paths: Iterable[str], collected: Mapping[str, frozenset[str] | None]) -> CollectVerdict:
    """`collected` はファイル → そのファイルを受け持つ suite が収集したファイル（設定が無ければ None）。"""
    sure: list[str] = []
    missed: list[str] = []
    undecided: list[str] = []
    for path in sorted(set(paths)):
        got = collected[path] if path in collected else None
        if got is None:
            undecided.append(path)
        elif path in got:
            sure.append(path)
        else:
            missed.append(path)
    return CollectVerdict(tuple(sure), tuple(missed), tuple(undecided))
