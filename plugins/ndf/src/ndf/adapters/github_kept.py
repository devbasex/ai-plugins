"""GraphQL で読んだ結果を、プロセスをまたいで使い回すための保存（#7994）。

- 書き込みの順番の記録（`write_gate`）と同じ保存先の `graphql-kept/` に、結果 1 件を 1 ファイルで置く。本人だけが読めるディレクトリにする
- ファイルの名前はキーの SHA-256 で、token もキーも平文で書かない。Issue の本文を渡さないのは呼び手の役目である（`issue_history.to_kept`）
- 無い・読めない・壊れたファイルは、保存が無いものとして扱う。書けなくても、GitHub の要求は止めない
- 保存した結果が今も正しいかは、ここでは決めない。token の利用者は token ごとに 1 人なので token をキーにし、Issue の履歴は呼び手が今の Issue と照らす
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import slot_pool
from ndf.adapters.run_log import diag
from ndf.adapters.write_gate import WriteGate
from ndf.contracts import limits
from ndf.values import text_digest

KEPT_DIR = "graphql-kept"


class Kept(NamedTuple):
    """保存した結果 1 件のファイル。"""

    path: Path

    def read(self) -> Optional[dict[str, Any]]:
        """保存した結果。無いか、読めないか、壊れていれば None。"""
        return slot_pool.read_json(self.path)

    def write(self, value: Mapping[str, Any]) -> None:
        """結果を置き換えて、保持の期間を超えたファイルを消す。"""
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            slot_pool.write_json(self.path, value)
            _delete_past_keep(self.path.parent)
        except OSError as exc:
            diag(f"GraphQL で読んだ結果を保存できない（続ける）: {self.path}: {exc}", kind="github_kept")


def _delete_past_keep(folder: Path) -> None:
    oldest = time.time() - limits.seconds("run-log.keep")
    for path in folder.iterdir():
        if path.stat().st_mtime < oldest:
            path.unlink(missing_ok=True)


def kept_at(gate: Optional[WriteGate], kind: str, *key: object) -> Optional[Kept]:
    """種類 `kind` のキー `key` の結果の保存先。`gate` が無ければ（ネットワークへ出ないテストなど）None。"""
    if gate is None:
        return None
    return Kept(gate.path.parent / KEPT_DIR / f"{kind}-{text_digest(json.dumps(key))}.json")


def viewer_at(gate: Optional[WriteGate], auth: object) -> Optional[Kept]:
    """認証 `auth` の token の利用者の保存先。token を読めなければ、利用者が同じかを確かめられないので None。"""
    from githubkit import TokenAuthStrategy

    if not isinstance(auth, TokenAuthStrategy) or not auth.token:
        return None
    return kept_at(gate, "viewer", auth.token)
