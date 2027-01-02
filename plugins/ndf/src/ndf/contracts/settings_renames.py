"""設定のキーの改名表（`contracts/data/ndf-settings-renames.json`）の行の読み取りと、旧いキーの検出（#3613・#4882）。

行は同じファイルの中でキーの名前と値を改める行と、その場で消す行（`new` が null）で、`ndf settings migrate`
（`ndf.domains.settings.renames`）と設定を読む側の止める検査が読む。

旧いキーを探して停止理由の文を作る部分もここに置く。設定を読む `ndf.core` の部品は上の層
（`ndf.domains`）を読めないためである。旧いキーの名前と旧い値はコードに書かず、改名表から引く。ここの関数は設定ファイルを
読み書きせず、終了コードを持たない。

位置は JSON Pointer（RFC 6901）で書き、`*` は配列のすべての要素を指す。改名表は親のキーの行を子のキーの行より先に置き、
子の行の `old` は親を改めた後の位置で書く。旧いキーを探すときは各行の `old` を今の中身にそのまま当てるため、未移行の
中身では親の行だけが当たる。
"""

from __future__ import annotations

import copy
import shlex
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from ndf import contracts, place_paths, values

# 改名表（コントラクトの保存先からの相対パス）
TABLE = values.SETTINGS_RENAMES_TABLE
# 配列のすべての要素を指す参照トークン
EVERY = "*"


def rows(error_type: type[contracts.ContractError], rel: str = TABLE) -> list:
    """改名表の行の並び。読めなければ `error_type`、`rows` が無ければ `KeyError`、配列でなければ `TypeError`。

    `rel` はコントラクトの保存先からの相対パス。形の誤りの文は読み手ごとに違うため、読み手が受けて組む。
    """
    data = contracts.load_as(rel, error_type)
    found = data["rows"] if isinstance(data, dict) else None
    if not isinstance(found, list):
        raise TypeError("rows が配列でない")
    return found


@dataclass(frozen=True)
class Rename:
    """同じファイルの中で扱う改名表の 1 行。`new` が None なら消す行。`values` は旧い値 → 新しい値（無ければ空）。
    `when` は消す行の条件（JSON Pointer → 値。全部が一致する中身だけを消す。無ければ空）。
    `stops` が偽の消す行は、残っていても止めずに除いて読む（前のバージョンが必須にしていたキーか、読まなくても困らないキー）。"""

    id: str
    file: str
    old: str
    new: Optional[str]
    values: Mapping[str, str] = field(default_factory=dict)
    when: Mapping[str, Any] = field(default_factory=dict)
    stops: bool = True


@dataclass(frozen=True)
class OldKey:
    """設定に実在する旧いキー。`old` と `new` は配列の添字を広げた位置。消す項目は `new` が None。"""

    file: str
    old: str
    new: Optional[str]


def relpath(file: str) -> str:
    """設定ファイルの根からの相対パス（`ndf.place_paths.file_rel`。層の下なので `ndf.core.places` を読まない）。"""
    return place_paths.file_rel(file)


def load() -> tuple[Rename, ...]:
    """改名表の行を、表の並びのまま返す。"""
    try:
        found = rows(contracts.ContractError)
    except (KeyError, TypeError):
        raise contracts.ContractError(f"{TABLE}: rows が配列でない") from None
    return tuple(
        Rename(
            r["id"],
            r["file"],
            r["old"],
            r["new"],
            dict(r["values"]) if "values" in r else {},
            dict(r["when"]) if "when" in r else {},
            r["stops"] if "stops" in r else True,
        )
        for r in found
    )


def tokens(pointer: str) -> list[str]:
    """JSON Pointer を参照トークンの並びに割る（`~1` → `/`・`~0` → `~` の順で戻す）。"""
    if not pointer:
        return []
    return [t.replace("~1", "/").replace("~0", "~") for t in pointer.lstrip("/").split("/")]


def pointer_of(parts: list[str]) -> str:
    """参照トークンの並びを JSON Pointer へ書き出す。"""
    return "/" + "/".join(p.replace("~", "~0").replace("/", "~1") for p in parts)


def _pointers(data: Any, parts: list[str], done: list[str]) -> Iterator[list[str]]:
    """`parts`（`*` を含む）の親のコンテナが実在する位置を、`*` を添字へ広げて返す。最後のトークンの実在は見ない。"""
    if len(parts) == 1:
        if isinstance(data, dict):
            yield [*done, parts[0]]
        return
    head, rest = parts[0], parts[1:]
    if head == EVERY:
        if isinstance(data, list):
            for i, item in enumerate(data):
                yield from _pointers(item, rest, [*done, str(i)])
        return
    if isinstance(data, dict) and head in data:
        yield from _pointers(data[head], rest, [*done, head])


def container_of(data: Any, parts: list[str]) -> Any:
    """位置 `parts` の親のコンテナ。"""
    for p in parts[:-1]:
        data = data[int(p)] if isinstance(data, list) else data[p]
    return data


def _positions_in(data: Any, pointer: str) -> Iterator[list[str]]:
    """`pointer`（`*` を含む）が今の中身に実在する位置。"""
    return (parts for parts in _pointers(data, tokens(pointer), []) if parts[-1] in container_of(data, parts))


def _when_holds(row: Rename, data: Any) -> bool:
    """行の条件 `when` の全部が今の中身に成り立つか（条件の無い行は真）。"""
    return all(any(container_of(data, parts)[parts[-1]] == value for parts in _positions_in(data, at)) for at, value in row.when.items())


def expanded_positions(row: Rename, data: Any) -> Iterator[tuple[list[str], Optional[list[str]]]]:
    """行の `old` が今の中身に実在する位置と、それに当たる `new` の位置（同じ添字。消す行は None）。
    条件 `when` が成り立たない中身では何も返さない。"""
    if not _when_holds(row, data):
        return
    new_last = None if row.new is None else tokens(row.new)[-1]
    for parts in _positions_in(data, row.old):
        yield parts, None if new_last is None else [*parts[:-1], new_last]


def old_keys(file: str, data: Mapping[str, Any]) -> list[OldKey]:
    """設定の今の中身に実在する旧いキー。表の並び・配列の添字の順に並ぶ。表に無い `file` なら空。"""
    found: list[OldKey] = []
    for row in load():
        if row.file == file:
            found += [OldKey(file, pointer_of(old), None if new is None else pointer_of(new)) for old, new in expanded_positions(row, data)]
    return found


def any_old_keys(read: Callable[[str], Optional[Mapping[str, Any]]]) -> bool:
    """改名表に当たる設定のどれかに旧いキーが残っているか。`read` は `.ndf/` のファイルの名前から中身（無ければ None）を返す。"""
    found = ((file, read(Path(relpath(file)).name)) for file in sorted({row.file for row in load()}))
    return any(data is not None and old_keys(file, data) for file, data in found)


# 元の clone のパスが分からないときに `--root` へ書く仮の値
ROOT_PLACEHOLDER = "<元の clone>"


def migrate_steps(root: Optional[Path]) -> str:
    """旧いキーを移行する手順の文（差分を示し、利用者の承認を得てから `--apply` で書く）。旧いキーで止まるどのコマンドも
    この文で案内する（PR #5168 のレビューの r5-2）。`--apply` は利用者の `.ndf/` を書き換えるので、承認を得る相手を書く。

    `root` は案内どおりに貼って打てるよう、シェルで 1 つの引数になる形に引用する（空白を含むパス。r5-1）。分からなければ
    `ROOT_PLACEHOLDER` を置き、設定を作った元の clone で打つと書く。"""
    where = "設定を作った元の clone で " if root is None else ""
    target = ROOT_PLACEHOLDER if root is None else shlex.quote(str(root))
    return (
        f"{where}ndf settings migrate --root {target} を打って差分を利用者に示し、"
        "利用者が承認してから --apply <差分のハッシュ> を付けて打ち直す。承認を得ずに --apply を打たない"
    )


def without_dropped(file: str, data: Mapping[str, Any]) -> dict[str, Any]:
    """その場で消す行（`new` が null）が指す項目を除いた写し。`data` は変えない。移す・改める行の旧いキーは残す。

    消す項目は読み手が無く、除いても読む値は変わらない。コミット済みの設定（マージ先のブランチなど）を、項目を消した後の規則で
    読むときに使う（#3881。消す変更の Pull Request が、まだ項目を持つマージ先の設定を読めずに止まらないように）。"""
    return _minus_dropped(file, data, lambda row: True)


def without_skipped(file: str, data: Mapping[str, Any]) -> dict[str, Any]:
    """消す行のうち、残っていても止めない行（`stops` が偽）が指す項目だけを除いた写し。`data` は変えない。

    前のバージョンが必須にしていたキーは、残すと新しいバージョンが、消すと前のバージョンが止まる。2 つのバージョンが同じ設定を
    読む間（リリースの前後・チームの PC ごとの更新の差）に、どちらも止めないために使う（#8026）。"""
    return _minus_dropped(file, data, lambda row: not row.stops)


def _minus_dropped(file: str, data: Mapping[str, Any], drops: Callable[[Rename], bool]) -> dict[str, Any]:
    """消す行のうち `drops` が真の行が指す項目を除いた写し。"""
    out = copy.deepcopy(dict(data))
    for row in load():
        if row.file != file or row.new is not None or not drops(row):
            continue
        for old, _ in list(expanded_positions(row, out)):
            container_of(out, old).pop(old[-1], None)
    return out


def old_keys_detail(file: str, data: Mapping[str, Any], root: Path) -> Optional[str]:
    """旧いキーが残れば、停止理由の文（ファイル・旧いキーの位置 → 新しいキーの位置か「消す」・打つコマンド）。無ければ `None`。"""
    found = old_keys(file, data)
    if not found:
        return None
    pairs = "、".join(f"{k.old} は消す" if k.new is None else f"{k.old} → {k.new}" for k in found)
    return f"{relpath(file)} に旧いキーが残る: {pairs}。{migrate_steps(root)}"
