"""head のブランチとマージ先から、同じリポジトリの開いた PR を 1 本選ぶ（#4716）。

ブランチ名だけで PR を引くと、同じブランチから出してマージ済みの設計 PR が当たる。開いていてマージ先が合う PR だけを
選び、選べなければ理由を返す。結果 JSON を作るのは呼び手である。
"""

from __future__ import annotations

from typing import NamedTuple

from ndf.adapters import github


class Unpicked(NamedTuple):
    """PR を選べなかった理由。結果 JSON の `summary` と `cause.detail` になる。"""

    summary: str
    detail: str


def unauthenticated(repo: str, exc: Exception) -> Unpicked:
    """`repo` の PR を探す GitHub の認証を取得できない理由。`exc` の説明が空なら要約を説明に使う。"""
    summary = f"{repo} の PR を探す GitHub の認証を取得できない"
    return Unpicked(summary, str(exc).strip() or summary)


def pick(hub: github.GitHub, branch: str, pr_base: str) -> int | Unpicked:
    """`hub` のリポジトリで、head が `branch`・マージ先が `pr_base` の開いた PR（フォークを除く）の番号を返す。"""
    where = f"{hub.repo} の {branch} から {pr_base} への"
    try:
        # 同じ head とマージ先の組で開いている PR は、GitHub では多くとも 1 本である
        found = hub.open_pulls_of_head(branch, enough=1, base=pr_base)
    except github.GitHubError as exc:
        return Unpicked(f"{where} PR を探す GitHub への照会に失敗した", str(exc).strip() or "GitHub への照会が失敗した（説明が空）")
    if found:
        return found[0].number
    missing = f"{where}開いている PR が無い"
    return Unpicked(f"{missing}。{branch} から {pr_base} への PR（Draft でよい）を作ってから、もう一度実行する", missing)
