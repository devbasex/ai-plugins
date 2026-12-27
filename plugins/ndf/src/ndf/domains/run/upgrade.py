"""工程の境目で、今有効な NDF の導入のバージョンを読み、動いているコードより新しいかを決める（#5856）。

- 読み方は中継（#3909）と同じで、導入の記録（`claude plugin list --json`）から、自分と同じキャッシュの親を指す有効な NDF の導入
  （`claude.same_cache_rows`）がちょうど 1 件のときその行を読む。PATH の `ndf` は使わない（Claude Code は会話を始めたときのバージョンの
  `bin/` を PATH に足すので、古いバージョンを指したままになる）
- 自分の根が導入のキャッシュの下に無い（開発のチェックアウト・`--plugin-dir`）なら、一覧を読まずに「新しいバージョンは無い」とする
- 取得元に Git のタグを指定した導入（`claude.tag_pinned`）だけは、古いバージョンへも移る。指定を古いタグへ替えたときに、中継と同じ
  バージョンで続けるため（#7450）。指定が無ければ、古いバージョンへは移らない
- 新しいバージョンの `bin/ndf` を実行できるときだけ新しいとする（起動し直しても動かないバージョンへは移らない）
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Mapping, NamedTuple, Optional

import semver

from ndf import identity
from ndf.adapters import claude
from ndf.domains.relay import session_env

# 起動時の自分のバージョン（自分の根が後で消えても、一覧の導入を起動時の所属で選ぶ）
OWN_VERSION: Optional[str] = identity.version_of(identity.ROOT)


class Newer(NamedTuple):
    """今有効な導入が動いているコードより新しいか、取得元に指定したタグのバージョンで動いているコードと違う。`entry` はその導入の `bin/ndf`。"""

    before: str
    after: str
    entry: Path

    def fields(self) -> dict[str, Any]:
        return {"from": self.before, "to": self.after, "entrypoint": str(self.entry)}


def _should_move(row: Mapping[str, Any], own: str) -> bool:
    """導入の行 `row` のバージョンへ移るか。`own` より新しいか、古くても取得元に指定したタグのバージョンなら移る。

    どちらかのバージョンが読めない（semver でない）なら移らない。"""
    after = row.get("version")
    if not isinstance(after, str) or not semver.Version.is_valid(after) or not semver.Version.is_valid(own):
        return False
    order = semver.Version.parse(after).compare(own)
    return order > 0 or (order < 0 and claude.tag_pinned(row))


def installed_newer(
    cwd: Path,
    environ: Mapping[str, str] = os.environ,
    listed: Callable[..., Optional[list[dict[str, Any]]]] = claude.list_plugins,
    root: Path = identity.ROOT,
    own: Optional[str] = OWN_VERSION,
) -> Optional[Newer]:
    """`cwd` で読んだ導入の一覧に、`own` から移る（`_should_move`）実行できる NDF の導入がちょうど 1 件あればそれ。ほかは None。"""
    if own is None or root.resolve().name != own:  # 導入のキャッシュの外のコードは、一覧を読まない
        return None
    env = session_env.tool_env(environ)
    rows = listed(cwd=cwd, env=env)
    hits = claude.same_cache_rows(rows, root, own, env) if rows is not None else []
    if len(hits) != 1 or not _should_move(hits[0], own):
        return None
    entry = identity.entrypoint(claude.install_root(hits[0]))
    return Newer(own, hits[0]["version"], entry) if os.access(entry, os.X_OK) else None
