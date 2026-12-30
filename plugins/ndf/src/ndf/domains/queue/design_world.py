"""`ndf supervisor` の外の口（`world.World`）のうち、設計の PR を読み、要求の承認を求める行へ置き換える口（#6587・#7077・#7192）。`World` が継ぐ。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Optional

from ndf.adapters import github, github_queue
from ndf.core import design_settings, issue_paths
from ndf.domains.queue import decisions
from ndf.domains.run import approved_design, design_gate, design_move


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

    def _design_to_approve(self, url: str) -> tuple[Optional[decisions.Design], str]:
        """承認の質問にする設計の PR `url`。`_design` に、設計書の章「移す先の設定」の値を足す（#7711）。"""
        design, unread = self._design(url)
        found = design_gate.pull_of(url)
        if design is None or found is None:
            return design, unread
        return design._replace(settings=_target_settings(github.GitHub(found[0], github.client()), found[0], design)), unread

    def design_merged(self: Any, main: str, number: int, design: str) -> bool:
        """Issue `number` の設計の承認の行が指す設計の PR `design` が、マージ済みか（#7192）。"""
        found = design_gate.pull_of(design_gate.link_of(design, self._issues(main).link(number)))
        return found is not None and bool(github.GitHub(found[0], github.client()).pull(found[1]).merged)

    def require_requirement(self: Any, main: str, number: int) -> None:
        """Issue の受け入れ条件に、要求の承認を求める行を足す（`design_move.ask_requirement`。#6587・#7077）。"""
        design_move.ask_requirement(self._issues(main), number)

    def withdraw_approvals(self: Any, main: str, number: int, gone: design_move.Approvals) -> None:
        """Issue の、設計書か画面モックを先に作るかの判定で必要でなくなった作る前の承認を取り下げる（#7278）。"""
        design_move.withdraw_approvals(self._issues(main), number, gone)

    def keep_approved_design(self: Any, main: str, question: Mapping[str, Any]) -> None:
        """設計を先に作った Issue の設計を承認する回答なら、承認した中身（PR・コミット・ファイル）を本文に残す（#7278）。
        設計の PR を読めなければ例外にし、回答を写す前に止めて次のサイクルでやり直す。"""
        issues, decided = self._issues(main), question[decisions.DECIDE]
        number = int(decided["issue"])
        if not decisions.approves_ahead(issues.body(number), question):
            return
        design, unread = self._design(decisions.design_url(decided[decisions.CONDITION], issues.link(number)))
        if design is None:
            raise RuntimeError(f"承認した設計の PR を読めない: {unread}")
        issues.put_in_body(number, approved_design.HEADING, decisions.approved_section(design))

    def replace_design(self: Any, main: str, number: int) -> bool:
        """Issue の決まっていない設計の承認を、要求の承認に置き換える（#7077）。"""
        return design_move.replace_design(self._issues(main), number)


def _target_settings(hub: github.GitHub, repo: str, design: decisions.Design) -> dict[str, Any]:
    """PR の先頭のコミットの設計書から読んだ、質問の `decide` に足す項目。章があるか確かめられないときと、章を読めないときは、その理由。"""
    texts = {}
    for path in filter(issue_paths.is_design_or_detail, design.files):
        try:  # GitHub: 設計書を読めなくても、設計の承認の質問は理由を添えて出す
            text = github_queue.contents_text(hub, repo, path, design.head)
        except github.GitHubError as exc:
            return {design_settings.UNREAD: f"{path}: {exc}"}
        if text is None:
            return {design_settings.UNREAD: f"{path} の本文を読めない"}
        texts[path] = text
    try:
        settings = design_settings.read_settings(texts, repo)
    except design_settings.Unusable as exc:
        return {design_settings.UNREAD: str(exc)}
    return {} if settings is None else {design_settings.SETTINGS: settings}
