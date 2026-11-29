"""`ndf ci merge`・`ask`・`answer` のテストが共有する、ネットワークへ出ない GitHub の偽物（#4409）。

PR・マージ先のブランチごとの設定（`.ndf/project.json` の本文と blob の oid）・コメントを持ち、マージとコメントの投稿を
記録する。`GitHub.merge` の確かめ（`expect`）は、PR の今のマージ先・HEAD と設定の oid を照らすだけの単純な形で真似る。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from ndf.adapters import github, github_merge
from ndf.adapters.github import Authored, FileAt, MergeExpect, MergeOutcome, Pull, Viewer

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
    # (workflow, コミット) → workflow の実行の一覧
    runs_of: dict[tuple[str, str], list[dict]] = field(default_factory=dict)

    # 真なら MEMBER・COLLABORATOR の書き手の権限を読めない token（照会が 403・404）
    permissions_unreadable: bool = False
    # あれば、マージキューから外す要求がこの失敗で終わる
    dequeue_error: Optional[Exception] = None
    # あれば、マージキューから外す前の照会で読む PR（回答を確かめた後に HEAD・マージ先が変わったか、マージされた PR）
    queue_at_dequeue: Optional[Pull] = None

    def trusts(self, authored: Authored) -> bool:
        return authored.association == "OWNER"

    def trust_known(self, authored: Authored) -> Optional[bool]:
        if self.permissions_unreadable and authored.association in ("MEMBER", "COLLABORATOR"):
            self.calls.append("permission")
            return None
        return self.trusts(authored)

    def workflow_runs(self, workflow: str, *, branch: str, head_sha: str) -> list[dict]:
        self.calls.append("workflow_runs")
        return list(self.runs_of.get((workflow, head_sha), []))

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
        """`branch_file` と同じ値に、選択ごとの None（読めない）と、失敗した後続の要求の空の並びを添える。"""
        return self.branch_file(base, path), {k: None for k in selections}, []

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
            number = int(path.split("/")[-2])
            self.comments_of.setdefault(number, []).append(Authored(self.login, "OWNER", payload["body"], author_id=self.account_id))
            return {"html_url": f"https://example.invalid/{number}"}
        return {}

    def dequeue(self, number: int, keep: Optional[Callable[[str, str], bool]] = None) -> str:
        """キューの状態は持たず、マージ済みでなく `keep` が偽なら外したとして記録する（`queue_at_dequeue` があれば、照会で読む PR）。"""
        if self.dequeue_error is not None:
            raise self.dequeue_error
        now = self.queue_at_dequeue or self.pulls_of.get(number)
        moved = keep is not None and now is not None and keep(now.base_ref, now.head_sha)
        if now is not None and now.merged:
            return github.DEQUEUE_MERGED_OTHER if moved else github.DEQUEUE_MERGED
        if moved:
            return github.DEQUEUE_KEPT
        self.dequeued.append(number)
        return github.DEQUEUE_LEFT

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
