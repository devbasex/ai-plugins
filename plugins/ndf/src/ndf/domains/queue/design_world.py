"""`ndf supervisor` の外の口（`world.World`）のうち、設計の PR を読み、要求の承認を求める行へ置き換える口（#6587・#7077・#7192）。`World` が継ぐ。"""

from __future__ import annotations

from typing import Any, Optional

from ndf.adapters import github, github_queue
from ndf.domains.queue import decisions
from ndf.domains.run import design_gate, design_move


class DesignOps:
    """設計の PR の読み取りと、要求の承認の行の書き込み。"""

    def _design(self, url: str) -> tuple[Optional[decisions.Design], str]:
        """設計の PR `url` の題・本文・先頭のコミットと、変えて残っているファイル。読めなければ None と読めなかった理由
        （質問は止めずに、読めなかった理由を分かったことに書いて出す）。"""
        found = design_gate.pull_of(url)
        if found is None:
            return None, f"{url} は PR の URL でない"
        hub = github.GitHub(found[0], github.client())
        try:  # GitHub: 設計の PR を読めなくても、決めることの質問は理由を添えて出す
            pull = hub.pull(found[1])
            rows = github_queue.pull_file_rows(hub, found[1])
        except github.GitHubError as exc:
            return None, str(exc)
        files = tuple(r["filename"] for r in rows if r["status"] != "removed")
        return decisions.Design(url, pull.title, pull.body, pull.head_sha, files), ""

    def design_merged(self: Any, main: str, number: int, design: str) -> bool:
        """Issue `number` の設計の承認の行が指す設計の PR `design` が、マージ済みか（#7192）。"""
        found = design_gate.pull_of(design_gate.link_of(design, self._issues(main).link(number)))
        return found is not None and bool(github.GitHub(found[0], github.client()).pull(found[1]).merged)

    def require_requirement(self: Any, main: str, number: int) -> None:
        """Issue の受け入れ条件に、要求の承認を求める行を足す（`design_move.ask_requirement`。#6587・#7077）。"""
        design_move.ask_requirement(self._issues(main), number)

    def replace_design(self: Any, main: str, number: int) -> bool:
        """Issue の決まっていない設計の承認を、要求の承認に置き換える（#7077）。"""
        return design_move.replace_design(self._issues(main), number)
