"""設定のキーの改名表（`contracts/data/ndf-settings-renames.json`）の行の振り分けと、旧いキーの検出（#3613・#3672・#4882）。

改名表は 1 つで、2 つの読み手が行を分けて読む。同じ判定を読み手ごとに書かないため、振り分けをここに置く。

- ブランチ戦略のセクション（`branch_strategy`）へ移す行と、移した後に消す行: 解析の
  `ndf project branch-strategy migrate` と旧い設定の検査（`ndf.core.branch_strategy_legacy`）
- 残りの行（同じファイルの中でキーの名前と値を改める行と、その場で消す行）: `ndf settings migrate`
  （`ndf.domains.settings.renames`）と設定を読む側の止める検査

消す行（`new` が null）は 2 種類ある。キー `new_file` を持つ行はセクションへ移した後に消し、持たない行はその場で消す（#4882）。

残りの行で旧いキーを探して停止理由の文を作る部分もここに置く。設定を読む `ndf.core` の部品は上の層
（`ndf.domains`）を読めないためである。旧いキーの名前と旧い値はコードに書かず、改名表から引く。ここの関数は設定ファイルを
読み書きせず、終了コードを持たない。

位置は JSON Pointer（RFC 6901）で書き、`*` は配列のすべての要素を指す。改名表は親のキーの行を子のキーの行より先に置き、
子の行の `old` は親を改めた後の位置で書く。旧いキーを探すときは各行の `old` を今の中身にそのまま当てるため、未移行の
中身では親の行だけが当たる。
"""

from __future__ import annotations

import shlex
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from ndf import contracts, identity, place_paths

# 改名表（コントラクトの保存先からの相対パス）
TABLE = "data/ndf-settings-renames.json"
# ブランチ戦略のセクションの名前（`.ndf/project.json` の最上位のキー）
SECTION = identity.BRANCH_STRATEGY_SECTION
# 配列のすべての要素を指す参照トークン
EVERY = "*"


def removes(row: Mapping[str, Any]) -> bool:
    """セクションへ移した後に消す旧いキーの行（`new` が null で、キー `new_file` を持つ）。"""
    return row.get("new") is None and "new_file" in row


def drops_in_place(row: Mapping[str, Any]) -> bool:
    """同じファイルの中で項目を消す行（`new` が null で、キー `new_file` を持たない）。"""
    return row.get("new") is None and "new_file" not in row


def moves_into_section(row: Mapping[str, Any]) -> bool:
    """`.ndf/project.json` のセクション `branch_strategy` の下へ移す行。"""
    new = row.get("new")
    return row.get("new_file") == "project" and isinstance(new, str) and (new == f"/{SECTION}" or new.startswith(f"/{SECTION}/"))


def renames_in_place(row: Mapping[str, Any]) -> bool:
    """`ndf settings migrate` が扱う行（ブランチ戦略のセクションへ移す行と、移した後に消す行を除く）。"""
    return not removes(row) and not moves_into_section(row)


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
    `when` は消す行の条件（JSON Pointer → 値。全部が一致する中身だけを消す。無ければ空）。"""

    id: str
    file: str
    old: str
    new: Optional[str]
    values: Mapping[str, str] = field(default_factory=dict)
    when: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class LegacyKey:
    """設定に実在する旧いキー。`old` と `new` は配列の添字を広げた位置。消す項目は `new` が None。"""

    file: str
    old: str
    new: Optional[str]


def relpath(file: str) -> str:
    """設定ファイルの根からの相対パス（`ndf.place_paths.file_rel`。層の下なので `ndf.core.places` を読まない）。"""
    return place_paths.file_rel(file)


def load() -> tuple[Rename, ...]:
    """改名表のうち、同じファイルの中でキーの名前と値を改める行と、その場で消す行を、表の並びのまま返す。"""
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
        )
        for r in found
        if renames_in_place(r)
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


def legacy_keys(file: str, data: Mapping[str, Any]) -> list[LegacyKey]:
    """設定の今の中身に実在する旧いキー。表の並び・配列の添字の順に並ぶ。表に無い `file` なら空。"""
    found: list[LegacyKey] = []
    for row in load():
        if row.file == file:
            found += [
                LegacyKey(file, pointer_of(old), None if new is None else pointer_of(new)) for old, new in expanded_positions(row, data)
            ]
    return found


# 元の clone のパスが分からないときに `--root` へ書く置き場所の印
ROOT_PLACEHOLDER = "<元の clone>"


def migrate_steps(root: Optional[Path]) -> str:
    """旧いキーを移行する手順の文（差分を示し、利用者の承認を得てから `--apply` で書く）。旧いキーで止まるどのコマンドも
    この文で案内する（PR #5168 のレビューの r5-2）。`--apply` は `.ndf/` を書き換えるので（共通原則 C7）、承認を得る相手を書く。

    `root` は案内どおりに貼って打てるよう、シェルで 1 つの引数になる形に引用する（空白を含むパス。r5-1）。分からなければ
    `ROOT_PLACEHOLDER` を置き、設定を作った元の clone で打つと書く。"""
    where = "設定を作った元の clone で " if root is None else ""
    target = ROOT_PLACEHOLDER if root is None else shlex.quote(str(root))
    return (
        f"{where}ndf settings migrate --root {target} を打って差分を利用者に示し、"
        "利用者が承認してから --apply <差分のハッシュ> を付けて打ち直す。承認を得ずに --apply を打たない"
    )


def legacy_detail(file: str, data: Mapping[str, Any], root: Path) -> Optional[str]:
    """旧いキーが残れば、停止理由の文（ファイル・旧いキーの位置 → 新しいキーの位置か「消す」・打つコマンド）。無ければ `None`。"""
    found = legacy_keys(file, data)
    if not found:
        return None
    pairs = "、".join(f"{k.old} は消す" if k.new is None else f"{k.old} → {k.new}" for k in found)
    return f"{relpath(file)} に旧いキーが残る: {pairs}。{migrate_steps(root)}"
