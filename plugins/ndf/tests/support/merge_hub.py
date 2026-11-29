"""`ndf ci merge`・`ask`・`answer` のテストが共有する、ネットワークへ出ない GitHub の偽物（#4409）。

PR・マージ先のブランチごとの設定（`.ndf/project.json` の本文と blob の oid）・コメントを持ち、マージとコメントの投稿を
記録する。`GitHub.merge` の確かめ（`expect`）は、PR の今のマージ先・HEAD と設定の oid を照らすだけの単純な形で真似る。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from ndf.adapters import github_merge
from ndf.adapters.github import Authored, FileAt, GitHubError, MergeExpect, MergeOutcome, Pull, Viewer

REPO = "o/r"
HEAD = "a" * 40
OTHER = "b" * 40


def strategy(base: str = "main", production: str = "main", deliveries: Any = "auto", cd: Any = None) -> dict:
    """`branch_strategy` のセクション。`deliveries` は `auto`・`manual`・`[]`・None（キーを置かない）か任意の値。"""
    release: dict[str, Any] = {"cd": cd}
    if deliveries == "auto":
        release["deliveries"] = [{"target": "対象", "kind": "auto", "channel": "production"}]
    elif deliveries == "manual":
        release["deliveries"] = [{"target": "対象", "kind": "manual", "channel": "production"}]
    elif deliveries is not None:
        release["deliveries"] = deliveries
    return {"branches": {"base": base, "production": production}, "release": release}


def project_text(section: Optional[dict]) -> str:
    return json.dumps({"version": 1, "branch_strategy": section} if section is not None else {"version": 1})


def pull(number: int = 7, head: str = HEAD, base: str = "main", ref: str = "sprint/x", merged: bool = False, queued: bool = False) -> Pull:
    return Pull(number, "closed" if merged else "open", merged, head, ref, base, "", "clean", "octocat", "OWNER", "", queued)


@dataclass
class MergeHub:
    """`GitHub` の代わり。`files` はブランチ → (本文, oid)、`merged` はマージした PR の番号、`calls` は呼んだ口の名前。"""

    repo: str = REPO
    pulls_of: dict[int, Pull] = field(default_factory=lambda: {7: pull()})
    files: dict[str, tuple[Optional[str], Optional[str]]] = field(default_factory=lambda: {"main": (project_text(strategy()), "c1")})
    comments_of: dict[int, list[Authored]] = field(default_factory=dict)
    login: str = "octocat"
    # token の利用者と、偽物が書いたコメントの書き手のアカウント ID（0 は読めない利用者）
    account_id: int = 1
    file_repo: Optional[str] = None
    merged: list[int] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    dequeued: list[int] = field(default_factory=list)
    # マージの直前の確かめで返す設定（ブランチ → (本文, oid)）。無ければ `files`
    files_at_merge: Optional[dict[str, tuple[Optional[str], Optional[str]]]] = None
    # 確かめで見せる PR（判定の後に変わった PR）。無ければ `pulls_of`
    pull_at_merge: Optional[Pull] = None
    # コミット → 必須のチェック `pytest` の結論。無いコミットは success
    conclusions: dict[str, str] = field(default_factory=dict)
    checked: list[str] = field(default_factory=list)
    # PR の HEAD のコミット → 設定の (本文, oid)（`release_config.read_pair` の HEAD の設定）。無いコミットはマージ先の設定と同じ
    head_files: dict[str, tuple[Optional[str], Optional[str]]] = field(default_factory=dict)
    # 書いたコメントの数（コメントの ID に使う）と、本文にこの文字列を含む投稿を失敗させる（写しの投稿の失敗を作る）
    made: int = 0
    failing_posts: tuple[str, ...] = ()
    # 古い形の記録のときだけ打つタイムラインの照会（`repository`）の応答。None なら読めない（`GitHubError`）
    timeline: Optional[dict[str, Any]] = None

    def repository(self, query: str, variables: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        self.calls.append("timeline")
        if self.timeline is None:
            raise GitHubError("タイムラインを読めない（偽の失敗）")
        return self.timeline

    def check_runs(self, sha: str) -> list[dict]:
        self.calls.append("check_runs")
        self.checked.append(sha)
        conclusion = self.conclusions.get(sha, "success")
        return [{"id": 1, "name": "pytest", "status": "completed", "conclusion": conclusion, "started_at": "", "completed_at": "t"}]

    def pulls_by_head(self, branches: Any) -> dict[str, list[Pull]]:
        self.calls.append("pulls_by_head")
        return {b: [p for p in self.pulls_of.values() if p.head_ref == b] for b in branches}

    def open_pulls_of_head(self, branch: str, enough: int, base: Optional[str] = None) -> list[Pull]:
        self.calls.append("open_pulls_of_head")
        found = [p for p in self.pulls_of.values() if p.head_ref == branch and p.state == "open" and not p.cross_repository]
        return [p for p in found if base is None or p.base_ref == base][:enough]

    def pulls(self, numbers: Any) -> dict[int, Optional[Pull]]:
        self.calls.append("pulls")
        return {int(n): self.pulls_of.get(int(n)) for n in numbers}

    def pull(self, number: int) -> Pull:
        self.calls.append("pull")
        return self.pulls_of[number]

    def branch_file(self, base: str, path: str) -> FileAt:
        self.calls.append("branch_file")
        text, oid = self.files.get(base, (None, None))
        return FileAt(self.file_repo or self.repo, text, oid)

    def branch_file_with(self, base: str, path: str, selections: dict[str, str]) -> tuple[FileAt, dict[str, Any], list[Any]]:
        """`branch_file` と同じ値に、選択ごとの応答と、失敗した後続の要求の空の並びを添える。PR の状態（`pullRequest(number)`）と
        HEAD の設定（`object(expression)`）だけに応じ、ほかの選択は None（読めない）にする。"""
        found = self.branch_file(base, path)
        out: dict[str, Any] = {}
        for key, sel in selections.items():
            number = re.search(r"pullRequest\(number: (\d+)\)", sel)
            expr = re.search(r'object\(expression: "([0-9a-f]{40}):', sel)
            if number and int(number.group(1)) in self.pulls_of:
                out[key] = _pull_node(self.pulls_of[int(number.group(1))])
            elif expr:
                text, oid = self.head_files.get(expr.group(1), self.files.get(base, (None, None)))
                out[key] = {"oid": oid, "text": text} if oid is not None else None
            else:
                out[key] = None
        return found, out, []

    def trusts(self, authored: Authored) -> bool:
        """書き手の関係が `OWNER` のコメントを信用する（`GitHub.trusts` の代わり）。"""
        return authored.association == "OWNER"

    def viewer(self) -> Viewer:
        return Viewer(self.login, self.account_id)

    def comments(self, number: int) -> list[Authored]:
        self.calls.append("comments")
        return list(self.comments_of.get(number, []))

    def visibilities(self, repos: Any) -> dict[str, str]:
        return {r: "PRIVATE" for r in repos}

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        if method == "POST" and path.endswith("/comments"):
            self.calls.append("post_comment")
            if any(mark in payload["body"] for mark in self.failing_posts):
                raise GitHubError("コメントを投稿できない（偽の失敗）")
            number = int(path.split("/")[-2])
            self.made += 1
            made = Authored(self.login, "OWNER", payload["body"], author_id=self.account_id, comment_id=self.made)
            self.comments_of.setdefault(number, []).append(made)
            return {"html_url": f"https://example.invalid/{number}", "id": self.made}
        return {}

    def dequeue(self, number: int) -> None:
        self.dequeued.append(number)

    def merge(
        self,
        number: int,
        expect_head: Optional[str] = None,
        method: Optional[str] = None,
        require_method: bool = False,
        jump: bool = False,
        expect: Optional[MergeExpect] = None,
    ) -> MergeOutcome:
        self.calls.append("merge")
        now = self.pull_at_merge or self.pulls_of[number]
        if expect is not None:
            if now.base_ref != expect.base or now.head_sha != expect.head:
                return MergeOutcome(False, github_merge.TARGET_MOVED, "確かめで変わった", now.head_sha)
            text, oid = (self.files_at_merge or self.files).get(expect.base, (None, None))
            if oid != expect.config_oid:
                stop = expect.rejudge(text)
                if stop is not None:
                    return stop
        self.merged.append(number)
        self.pulls_of[number] = self.pulls_of[number]._replace(merged=True, state="closed")
        return MergeOutcome(True, None, f"#{number} をマージした", now.head_sha)


class ReleaseHub(MergeHub):
    """`release-steps present`・`answer` も打てる偽物。信用する書き手の扱い（`trusts`）は `MergeHub` と同じ。"""


def _pull_node(p: Pull) -> dict[str, Any]:
    """`Pull.from_graphql` が読む形の PR の状態。"""
    return {
        "number": p.number, "state": p.state.upper(), "merged": p.merged, "headRefOid": p.head_sha, "headRefName": p.head_ref,
        "baseRefName": p.base_ref, "body": p.body, "mergeStateStatus": p.merge_state.upper(), "author": {"login": p.author},
        "authorAssociation": p.association, "mergeCommit": None, "title": "", "isInMergeQueue": p.queued,
        "isCrossRepository": p.cross_repository, "mergedAt": None, "mergeQueueEntry": None,
    }  # fmt: skip
