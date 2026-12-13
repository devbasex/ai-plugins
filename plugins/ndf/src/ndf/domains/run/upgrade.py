"""工程の境目で、今有効な NDF の導入のバージョンを読み、動いているコードより新しいかを決める（#5856）。

- 読み方は中継（#3909）と同じで、導入の記録（`claude plugin list --json`）から、自分と同じキャッシュの親を指す有効な NDF の導入
  （`claude.same_cache_rows`）がちょうど 1 件のときその行を読む。PATH の `ndf` は使わない（Claude Code は会話を始めたときのバージョンの
  `bin/` を PATH に足すので、古いバージョンを指したままになる）
- 自分の根が導入のキャッシュの下に無い（開発のチェックアウト・`--plugin-dir`）なら、一覧を読まずに「新しいバージョンは無い」とする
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
    """今有効な導入が動いているコードより新しい。`entry` はその導入の `bin/ndf`。"""

    before: str
    after: str
    entry: Path

    def fields(self) -> dict[str, Any]:
        return {"from": self.before, "to": self.after, "entrypoint": str(self.entry)}


def _is_newer(after: str, before: str) -> bool:
    """`after` が `before` より新しいか。どちらかが読めない（semver でない）バージョンなら偽（移らない）。"""
    return semver.Version.is_valid(after) and semver.Version.is_valid(before) and semver.Version.parse(after).compare(before) > 0


def installed_newer(
    cwd: Path,
    environ: Mapping[str, str] = os.environ,
    listed: Callable[..., Optional[list[dict[str, Any]]]] = claude.list_plugins,
    root: Path = identity.ROOT,
    own: Optional[str] = OWN_VERSION,
) -> Optional[Newer]:
    """`cwd` で読んだ導入の一覧に、`own` より新しく実行できる NDF の導入がちょうど 1 件あればそれ。ほかは None。"""
    if own is None or root.resolve().name != own:  # 導入のキャッシュの外のコードは、一覧を読まない
        return None
    env = session_env.tool_env(environ)
    rows = listed(cwd=cwd, env=env)
    hits = claude.same_cache_rows(rows, root, own, env) if rows is not None else []
    if len(hits) != 1 or not isinstance(hits[0].get("version"), str) or not _is_newer(hits[0]["version"], own):
        return None
    entry = identity.entrypoint(claude.install_root(hits[0]))
    return Newer(own, hits[0]["version"], entry) if os.access(entry, os.X_OK) else None
