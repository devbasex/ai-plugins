"""`ndf ci merge`・`ask`・`answer` のテストが共有する、ネットワークへ出ない GitHub の偽物（#4409）。

PR・マージ先のブランチごとの設定（`.ndf/project.json` の本文と blob の oid）・コメントを持ち、マージとコメントの投稿を
記録する。`GitHub.merge` の確かめ（`expect`）は、PR の今のマージ先・HEAD と設定の oid を照らすだけの単純な形で真似る。
`ReleaseHub` は、承認に結び付いた通常のマージ（`expect.guard`。#4990）だけを本物の `GitHub.merge` で送り、送る直前の照会・規則・
マージの要求・記録のコメントの読み書きに応える。
"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Callable, Optional

from ndf.adapters import github, github_merge, github_queue, github_rules
from ndf.adapters.github import Authored, FileAt, GitHubError, MergeExpect, MergeOutcome, Pull, Viewer
from ndf.adapters.github_rules import MethodFacts, method_facts_of

REPO = "o/r"
HEAD = "a" * 40
OTHER = "b" * 40
# 偽の壁時計の始まり（キューの追加時刻とコメントの作成時刻。`ci_queue.clock` を `MergeHub.now` に差し替えるテストが使う）
EPOCH = datetime(2026, 11, 29, tzinfo=timezone.utc).timestamp()
# キューにある PR の項目の追加時刻（GitHub はキューの項目に必ず返す。失効の後始末はこの時刻で項目を特定して外す）
QUEUED_AT = "2026-12-02T00:00:00Z"
# キューがマージしたコミットと、PR を適用する前のマージ先のコミット（既定は squash の形: 親が 1 つ）
MERGE_SHA, BEFORE_SHA = "c" * 40, "d" * 40
# キューの検査の定義を置く別のリポジトリ（`workflows` の規則の `repository_id`）
FLOWS_REPO_ID, FLOWS_REPO = 99, "o/flows"


def iso(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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
    # 失敗させる投稿の HTTP の状態（0 は届いたか分からない失敗）
    post_status: int = 0
    # 古い形の記録のときだけ打つタイムラインの照会（`repository`）の応答。None なら読めない（`GitHubError`）
    timeline: Optional[dict[str, Any]] = None
    # ブランチ → 規則の一覧（`method_rules`。無いブランチは規則が無い）と、読めないことにするブランチ
    rules_of: dict[str, list[dict]] = field(default_factory=dict)
    # キューの照会（`mergeQueue`）の応答。None なら読めない
    merge_queue: Optional[dict[str, Any]] = None
    rules_unreadable: tuple[str, ...] = ()
    # 照会の応答の従来のブランチ保護（`read_pair` の `strict_protected`・`protected`）
    classic: Optional[dict[str, Any]] = None
    # head がマージ先の HEAD を含むか（`compare_tip`）と、比べたマージ先の HEAD
    contains: bool = True
    tip: str = "f" * 40
    # マージで渡された方式と、早送りの参照の更新（ブランチ, 前, 後）。`ref_moved` なら参照の更新を拒む
    methods: list[Optional[str]] = field(default_factory=list)
    refs: list[tuple[str, str, str]] = field(default_factory=list)
    ref_moved: bool = False
    # 送る直前の確かめ（`expect.rejudge`）を呼ぶ前に打つ関数（CI を待つ間の却下などを作る）
    before_verify: Optional[Any] = None
    # --- 偽のマージキュー（#4795）: PR → 項目の追加時刻、キューへの追加の要求の数、外す変更を失敗させるか ---
    entries: dict[int, str] = field(default_factory=dict)
    enqueued: list[int] = field(default_factory=list)
    dequeue_fails: bool = False
    # 外す変更の失敗の種類（`Dequeued.cause`）
    dequeue_cause: str = "other"
    dequeue_retry_after: Optional[float] = None
    # 偽の壁時計（`ci_queue.clock`）と、`ci_queue.sleep` が眠るたびに呼ぶ関数（キューのマージ・設定の変更などを作る）
    now: float = EPOCH
    on_sleep: Optional[Callable[["MergeHub"], None]] = None
    # GitHub Actions の稼働状況（`actions_status`）を読むたびに先頭から返す値（空なら operational）
    statuses: list[Optional[str]] = field(default_factory=list)
    # キューの検査の定義（規則の SHA → 本文）と API の URL
    workflow_files: dict[str, str] = field(default_factory=dict)
    api: Any = field(default_factory=lambda: SimpleNamespace(config=SimpleNamespace(base_url="https://api.github.com/")))
    # 本文にこの文字列を含む投稿の前に打つ関数（並ぶ 2 つのコマンドの順を作る）
    before_post: Optional[Callable[["MergeHub", str], None]] = None
    # compare で読むコミット（HEAD の SHA ごと。版上げのコミットの `Ndf-Notes` の行。#4882）
    commits_of: dict[str, list[dict]] = field(default_factory=dict)
    # (workflow, コミット) → workflow の実行の一覧
    runs_of: dict[tuple[str, str], list[dict]] = field(default_factory=dict)
    # マージ先の HEAD のコミット（`FileAt.tip`）。None なら読めない（履歴を読まず、工程の外と決められない）
    config_tip: Optional[str] = None
    # マージ先の更新履歴（Activity API。新しい順。`branch_activity`）と、コミット → 設定の本文（`files_at`・確かめの照会に並べるバージョン）
    activity: list[dict] = field(default_factory=list)
    texts_at: dict[str, Optional[str]] = field(default_factory=dict)
    # 本文を読めないコミット（`files_at` の失敗）と、履歴の読み取りを失敗させるか
    unreadable: set[str] = field(default_factory=set)
    activity_fails: bool = False
    # 確かめの照会に並べたバージョンの本文を数える（確かめの照会ごとの `before_verify` の返り値）
    verified_commits: list[tuple[str, ...]] = field(default_factory=list)
    # --- 偽のキューの先行項目（#5099）: 自分（PR 7）より前に並ぶ他の PR の（番号, HEAD）の並びと、PR ごとの変更ファイルのパス ---
    ahead: list[tuple[int, str]] = field(default_factory=list)
    changes: dict[int, list[str]] = field(default_factory=dict)
    # 先行項目の読み取りを失敗させるか（キューの一覧・変更ファイルのそれぞれ）
    queue_read_fails: bool = False
    # マージ後の突き合わせ（#5099）: キューがマージしたコミットと、その親（第 1 親から順）・PR のコミット数・マージの時刻
    parents_of: dict[str, list[str]] = field(default_factory=lambda: {MERGE_SHA: [BEFORE_SHA]})
    commit_count: int = 1
    merged_at: dict[int, str] = field(default_factory=dict)
    files_read_fails: bool = False
    # PR がキューから外れた出来事（時刻, 理由）。外すと `manual`、キューがマージすると `merged`（`github_queue.queue_removals` の応答）
    removals_of: dict[int, list[tuple[str, str]]] = field(default_factory=dict)
    # blob の oid → 本文（`github_rules.blob_text_by_oid`。無い oid は `files` の同じ oid の本文）と、読み取りを失敗させるか
    blobs: dict[str, Optional[str]] = field(default_factory=dict)
    blob_read_fails: bool = False

    def _commit_history(self, variables: dict[str, Any]) -> dict[str, Any]:
        """`github_queue.HISTORY_QUERY` の応答: PR のコミット数・マージ先・マージの時刻と、`sha` から第 1 親をたどる履歴
        （`parents_of` に無いコミットで終わる）。次のページの位置は、続きの最初のコミットの SHA。"""
        self.calls.append("commit_history")
        sha = variables.get("after") or variables["sha"]
        if sha not in self.parents_of:
            raise GitHubError(f"コミット {sha[:12]} を読めない（偽の失敗）")
        nodes: list[dict[str, Any]] = []
        while sha in self.parents_of and len(nodes) < variables["first"]:
            parents = self.parents_of[sha]
            nodes.append({"oid": sha, "parents": {"parentCount": len(parents), "nodes": [{"oid": p} for p in parents[:2]]}})
            sha = parents[0] if parents else ""
        more = sha in self.parents_of
        history = {"pageInfo": {"hasNextPage": more, "endCursor": sha if more else None}, "nodes": nodes}
        number = int(variables["number"])
        held = self.pulls_of.get(number)
        base = held.base_ref if held is not None else None
        pulled = {"commits": {"commitCount": self.commit_count}, "baseRefName": base, "mergedAt": self.merged_at.get(number)}
        return {"pullRequest": pulled, "object": {"history": history}}

    def compare_commits(self, base: str, head: str) -> list[dict]:
        self.calls.append("compare_commits")
        return list(self.commits_of.get(head, []))

    def commit_workflow_runs(self, workflow: str, *, branch: str, head_sha: str) -> list[dict]:
        self.calls.append("commit_workflow_runs")
        return list(self.runs_of.get((workflow, head_sha), []))

    def repository(self, query: str, variables: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        if query == github_queue.HISTORY_QUERY:
            return self._commit_history(variables or {})
        if query == github_rules.BLOB_TEXT_QUERY:
            return self._blob(str((variables or {})["oid"]))
        if query == github_queue.REMOVALS_QUERY:
            self.calls.append("queue_removals")
            nodes = [{"removedAt": at, "reason": why} for at, why in self.removals_of.get(int((variables or {})["number"]), [])]
            return {"pullRequest": {"timelineItems": {"nodes": nodes}}}
        self.calls.append("timeline")
        if self.timeline is None:
            raise GitHubError("タイムラインを読めない（偽の失敗）")
        return self.timeline

    def _blob(self, oid: str) -> dict[str, Any]:
        self.calls.append("approved_blob")
        if self.blob_read_fails:
            raise GitHubError("blob を読めない（偽の失敗）")
        text = self.blobs.get(oid) or next((t for t, held in self.files.values() if held == oid), None)
        return {"object": None if text is None else {"oid": oid, "text": text, "isTruncated": False}}

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        """キューの項目の読み取り（`github_queue.queue_items`）の応答。先行項目の後ろに、キューにいる自分（PR 7）が並ぶ。"""
        self.calls.append("queue_items")
        if self.queue_read_fails:
            raise GitHubError("キューを読めない（偽の失敗）")
        rows = [(n, h, iso(self.now)) for n, h in self.ahead]
        rows += [(n, p.head_sha, self.entries[n]) for n, p in self.pulls_of.items() if p.queued and n in self.entries]
        nodes = [{"position": i + 1, "enqueuedAt": at, "pullRequest": {"number": n, "headRefOid": h}} for i, (n, h, at) in enumerate(rows)]
        entries = {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}
        return {"repository": {"mergeQueue": {"entries": entries}}}

    def check_runs(self, sha: str) -> list[dict]:
        self.calls.append("check_runs")
        self.checked.append(sha)
        conclusion = self.conclusions.get(sha, "success")
        return [{"id": 1, "name": "pytest", "status": "completed", "conclusion": conclusion, "started_at": "", "completed_at": "t"}]

    def pulls_by_head(self, branches: Any) -> dict[str, list[Pull]]:
        self.calls.append("pulls_by_head")
        return {b: [p for p in self.pulls_of.values() if p.head_ref == b] for b in branches}

    def branch_activity(self, base_ref: str) -> Any:
        """新しい順の更新（本物と同じく生成器で、失敗は読み始めて初めて起きる）。"""
        self.calls.append("branch_activity")
        if self.activity_fails:
            raise GitHubError("更新履歴を読めない（偽の失敗）")
        yield from list(self.activity)

    def files_at(self, commits: Any, path: str) -> tuple[list[Optional[str]], set[str]]:
        self.calls.append("files_at")
        unread = {c for c in commits if c in self.unreadable}
        return [None if c in unread else self.texts_at.get(c) for c in commits], unread

    def open_pulls_of_head(self, branch: str, enough: int, base: Optional[str] = None, forks: bool = False) -> list[Pull]:
        self.calls.append("open_pulls_of_head")
        found = [p for p in self.pulls_of.values() if p.head_ref == branch and p.state == "open" and (forks or not p.cross_repository)]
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
        return FileAt(self.file_repo or self.repo, text, oid, self.config_tip)

    def branch_file_with(
        self, base: str, path: str, selections: dict[str, str], tolerate: Any = (), every_error: bool = False
    ) -> tuple[FileAt, dict[str, Any], list[Any]]:
        """`branch_file` と同じ値に、選択ごとの応答と、失敗した後続の要求の空の並びを添える。PR の状態（`pullRequest(number)`）と
        HEAD の設定（`object(expression)`）だけに応じ、ほかの選択は None（読めない）にする。"""
        found = self.branch_file(base, path)
        out: dict[str, Any] = {}
        for key, sel in selections.items():
            number = re.search(r"pullRequest\(number: (\d+)\)", sel)
            expr = re.search(r'object\(expression: "([0-9a-f]{40}):', sel)
            if number and int(number.group(1)) in self.pulls_of:
                out[key] = _pull_node(
                    self.pulls_of[int(number.group(1))], self.entries.get(int(number.group(1))), self.merged_at.get(int(number.group(1)))
                )
            elif expr:
                text, oid = self.head_files.get(expr.group(1), self.files.get(base, (None, None)))
                out[key] = {"oid": oid, "text": text} if oid is not None else None
            elif sel.startswith("mergeQueue("):
                out[key] = self.merge_queue
            elif (version := re.search(r'object\(oid: "([0-9A-Za-z]+)"', sel)) is not None:
                text = self.texts_at.get(version.group(1))
                out[key] = {"file": {"object": {"text": text}}} if text is not None else None
            elif "branchProtectionRule" in sel:
                out[key] = {"branchProtectionRule": self.classic}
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

    def delete_comment(self, comment_id: int) -> None:
        """コメントを消す（`GitHub.delete_comment` の代わり。送らないと決めた追加の記録を消す）。"""
        self.calls.append("delete_comment")
        for number, found in self.comments_of.items():
            self.comments_of[number] = [c for c in found if c.comment_id != comment_id]

    def visibilities(self, repos: Any) -> dict[str, str]:
        return {r: "PRIVATE" for r in repos}

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        if method == "POST" and path.endswith("/comments"):
            self.calls.append("post_comment")
            if self.before_post is not None:
                self.before_post(self, payload["body"])
            if any(mark in payload["body"] for mark in self.failing_posts):
                raise GitHubError("コメントを投稿できない（偽の失敗）", status=self.post_status)
            number = int(path.split("/")[-2])
            self.made += 1
            made = Authored(
                self.login, "OWNER", payload["body"], author_id=self.account_id, comment_id=self.made, created_at=iso(self.now),
                node_id=f"IC_{self.made}",
            )  # fmt: skip
            self.comments_of.setdefault(number, []).append(made)
            return {"html_url": f"https://example.invalid/{number}", "id": self.made}
        if path == f"/repositories/{FLOWS_REPO_ID}":
            return {"full_name": FLOWS_REPO}
        if path.startswith(f"/repos/{FLOWS_REPO}/contents/"):
            text = self.workflow_files.get(str((params or {}).get("ref")))
            if text is None:
                raise GitHubError("定義が無い（偽の 404）", status=404)
            return {"content": base64.b64encode(text.encode("utf-8")).decode("ascii")}
        pulled = re.fullmatch(rf"/repos/{self.repo}/pulls/(\d+)(/files)?", path)
        if pulled is not None and int(pulled.group(1)) in self.changes:
            return self._pull_files(int(pulled.group(1)), bool(pulled.group(2)))
        if "/git/commits" in path:
            # 早送りのマージのコミット（読んだ head の木と、作ったコミット）
            return {"tree": {"sha": "e" * 40}} if method == "GET" else {"sha": "d" * 40}
        return {}

    def dequeue(
        self, number: int, entry_at: Optional[str] = None, keep: Optional[Callable[[str, str], bool]] = None
    ) -> github_merge.Dequeued:
        """`GitHub.dequeue` の結果の表（マージ済み・キューに無い・項目の入れ替わり・失敗・外した）を真似る。

        `keep` を渡す呼び方（承認の取り消し `merge_revocations.write_revocations`）は、キューの状態を問わずに外したと数え、
        今のマージ先と HEAD で `keep` が真なら外さない（`superseded`）。"""
        if keep is not None:
            held = self.pulls_of.get(number)
            if held is not None and keep(held.base_ref, held.head_sha):
                return github_merge.Dequeued(github_merge.SUPERSEDED)
            self.dequeued.append(number)
            return github_merge.Dequeued(github_merge.REMOVED)
        self.calls.append("dequeue")
        p = self.pulls_of[number]
        if p.merged:
            return github_merge.Dequeued(github_merge.DEQUEUE_MERGED, "m" * 40)
        if not p.queued:
            return github_merge.Dequeued(github_merge.NOT_QUEUED)
        now = self.entries.get(number)
        if entry_at is not None and now != entry_at:
            return github_merge.Dequeued(github_merge.ENTRY_CHANGED, None, now)
        # `dequeued` は外す変更を送った PR（キューに無い・項目が違う PR には送らない）
        self.dequeued.append(number)
        if self.dequeue_fails:
            return github_merge.Dequeued(github_merge.DEQUEUE_FAILED, cause=self.dequeue_cause, retry_after=self.dequeue_retry_after)
        self.leave_queue(number)
        return github_merge.Dequeued(github_merge.REMOVED, None, now)

    def _pull_files(self, number: int, listing: bool) -> Any:
        """先行 PR の本体（HEAD・マージ先の最新のコミット・変更ファイルの総数）か、変更ファイルの一覧（`github_queue.pull_files`）の応答。"""
        self.calls.append("pull_files")
        if self.files_read_fails:
            raise GitHubError("変更ファイルを読めない（偽の失敗）")
        paths = self.changes[number]
        if listing:
            return [{"filename": p, "status": "modified"} for p in paths]
        head = dict(self.ahead).get(number, HEAD)
        return {"head": {"sha": head}, "base": {"ref": "main", "sha": "f" * 40}, "changed_files": len(paths)}

    def leave_queue(self, number: int, reason: str = "manual") -> None:
        """PR をキューから外す（キューの検査で外れた場合も同じ）。キューにあれば、外れた出来事を `reason` で残す。"""
        if self.pulls_of[number].queued:
            self.removals_of.setdefault(number, []).append((iso(self.now), reason))
        self.pulls_of[number] = self.pulls_of[number]._replace(queued=False)
        self.entries.pop(number, None)

    def put_in_queue(self, number: int) -> str:
        """PR をキューへ入れ、項目の追加時刻（偽の壁時計）を返す。"""
        self.enqueued.append(number)
        self.pulls_of[number] = self.pulls_of[number]._replace(queued=True)
        self.entries[number] = iso(self.now)
        return self.entries[number]

    def land_queue(self, number: int = 7) -> None:
        """キューが PR をマージした（キューに無かった PR も、キューでマージされた出来事を残す）。"""
        if not self.pulls_of[number].queued:
            self.removals_of.setdefault(number, []).append((iso(self.now), github_queue.MERGED_REASON))
        self.leave_queue(number, github_queue.MERGED_REASON)
        self.pulls_of[number] = self.pulls_of[number]._replace(merged=True, state="closed", merge_sha=MERGE_SHA)
        self.merged_at[number] = iso(self.now)
        self.merged.append(number)

    def _queue_only(self, number: int, expect: Optional[MergeExpect]) -> MergeOutcome:
        """`GitHub.merge`（`expect.queue_only`）の真似: キューに無ければ、`before_enqueue` が止めなければ入れる。"""
        head = self.pulls_of[number].head_sha
        if not self.pulls_of[number].queued:
            stop = expect.before_enqueue() if expect is not None and expect.before_enqueue is not None else None
            if stop is not None:
                return stop
            self.put_in_queue(number)
        return MergeOutcome(False, github_merge.MERGE_QUEUE_PENDING, f"#{number} をキューへ入れた", head, entry_at=self.entries.get(number))

    def actions_status(self) -> Optional[str]:
        self.calls.append("actions_status")
        return self.statuses.pop(0) if self.statuses else "operational"

    def branch_rules(self, branch: str) -> list[dict]:
        self.calls.append("branch_rules")
        if branch in self.rules_unreadable:
            raise GitHubError("規則を読めない（偽の失敗）")
        return list(self.rules_of.get(branch, []))

    def method_rules(self, branch: str, classic_strict: bool = False, classic_present: bool = False) -> Optional[MethodFacts]:
        self.calls.append("method_rules")
        if branch in self.rules_unreadable:
            return None
        return method_facts_of(self.rules_of.get(branch, []), classic_strict, classic_present)

    def compare_tip(self, base: str, head: str) -> tuple[bool, str]:
        self.calls.append("compare_tip")
        return self.contains, self.tip

    def update_ref(self, branch: str, before: str, after: str) -> Optional[str]:
        self.calls.append("update_ref")
        if self.ref_moved:
            return "参照が動いた（偽の拒否）"
        self.refs.append((branch, before, after))
        return None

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
        self.methods.append(method)
        now = self.pull_at_merge or self.pulls_of[number]
        if now.merged:
            return MergeOutcome(True, None, f"#{number} は既にマージ済み", now.head_sha)
        if expect is not None:
            if self.before_verify is not None:
                self.before_verify(self)
            commits = expect.before_verify()
            self.verified_commits.append(commits)
            if now.base_ref != expect.base or now.head_sha != expect.head:
                return MergeOutcome(False, github_merge.TARGET_MOVED, "確かめで変わった", now.head_sha)
            text, oid = (self.files_at_merge or self.files).get(expect.base, (None, None))
            if oid != expect.config_oid or expect.always:
                fresh = FileAt(self.file_repo or self.repo, text, oid, self.config_tip)
                stop = expect.rejudge(fresh, tuple(self.texts_at.get(c) for c in commits))
                if stop is not None:
                    return stop
        if expect is not None and expect.queue_only:
            return self._queue_only(number, expect)
        self.merged.append(number)
        self.pulls_of[number] = self.pulls_of[number]._replace(merged=True, state="closed")
        return MergeOutcome(True, None, f"#{number} をマージした", now.head_sha)


@dataclass
class ReleaseHub(MergeHub):
    """`release-steps present`・`answer` も打てる偽物。信用する書き手の扱い（`trusts`）は `MergeHub` と同じ。

    承認に結び付いた通常のマージ（`expect.guard`。#4990）は本物の `GitHub.merge` で送る。規則は `rules_of`、従来の保護は `classic`、
    チェックの結果は `conclusions`・`check_names` から応える。`before_verify` は送る直前の照会のたびに呼ぶ。"""

    # マージの要求（方式, 送った HEAD）の並びと、要求のたびに先頭から呼ぶ関数（応答の失敗は `GitHubError` を投げて作る）
    sent: list[tuple[str, str]] = field(default_factory=list)
    merge_replies: list[Callable[["ReleaseHub"], None]] = field(default_factory=list)
    # HEAD のコミットが持つチェックの名前、下書きか、本番ブランチの GET の従来の保護の有無
    check_names: tuple[str, ...] = ("pytest",)
    draft: bool = False
    # コメントを読むたび（`comments` と `since` 付きの読み取り）に呼ぶ関数（読み取りの失敗や割り込みの書き込みを作る）
    on_comments: Optional[Callable[["ReleaseHub", str], None]] = None
    # 編集の情報を返さないコメントの ID
    edit_unknown: set[int] = field(default_factory=set)

    _merge_with = github.GitHub._merge_with

    def merge(
        self,
        number: int,
        expect_head: Optional[str] = None,
        method: Optional[str] = None,
        require_method: bool = False,
        jump: bool = False,
        expect: Optional[MergeExpect] = None,
    ) -> MergeOutcome:
        if expect is None or expect.guard is None:
            return super().merge(number, expect_head, method, require_method, jump, expect)
        self.calls.append("merge")
        return github.GitHub.merge(self, number, expect_head, method, require_method, jump, expect)  # type: ignore[arg-type]

    def sending_once(self, before_send: Callable[[], None]) -> "ReleaseHub":
        once = _Once(self)
        once.before_send = before_send
        return once  # type: ignore[return-value]

    def _send_rest_merge(self, number: int, pull: Pull, method: str) -> str:
        self.calls.append("merge_request")
        self.sent.append((method, pull.head_sha))
        if self.merge_replies:
            self.merge_replies.pop(0)(self)
        self.land(number, method)
        return MERGE_SHA

    def land(self, number: int = 7, method: str = "merge", at: Optional[float] = None) -> None:
        """PR が通常のマージで入った。時刻は前後のコメントと分かれるように、偽の壁時計を進めてから刻む（`at` があればその時刻）。"""
        self.now += 5
        head = self.pulls_of[number].head_sha
        self.pulls_of[number] = self.pulls_of[number]._replace(merged=True, state="closed", merge_sha=MERGE_SHA)
        self.parents_of[MERGE_SHA] = [BEFORE_SHA, head] if method == "merge" else [BEFORE_SHA]
        self.merged_at[number] = iso(self.now if at is None else at)
        self.merged.append(number)
        self.methods.append(method)
        self.now += 5

    def repository(self, query: str, variables: Optional[dict[str, Any]] = None, every_error: bool = False) -> dict[str, Any]:
        if "reviewDecision" not in query:
            return super().repository(query, variables)
        self.calls.append("guarded_query")
        if self.before_verify is not None:
            self.before_verify(self)
        return self._guarded(int((variables or {})["number"]))

    def _guarded(self, number: int) -> dict[str, Any]:
        """保護つきの照会（`github_guard.guarded_verify_query`）の応答。"""
        held = self.pull_at_merge or self.pulls_of[number]
        text, oid = (self.files_at_merge or self.files).get(held.base_ref, (None, None))
        done = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        runs = [
            {"databaseId": i + 1, "name": name, "status": "COMPLETED", "conclusion": self.conclusions.get(held.head_sha, "success").upper(),
             "completedAt": done, "isRequired": False}
            for i, name in enumerate(self.check_names)
        ]  # fmt: skip
        suite = {
            "id": "S1", "databaseId": 1, "createdAt": done, "app": {"databaseId": 15368},
            "workflowRun": {"event": "pull_request", "workflow": {"databaseId": 1}}, "checkRuns": _one_page(runs),
        }  # fmt: skip
        pulled = {
            "id": f"PR_{number}", "baseRefName": held.base_ref, "headRefOid": held.head_sha, "updatedAt": iso(self.now),
            "isInMergeQueue": held.queued, "mergeQueueEntry": None, "isDraft": self.draft, "mergeStateStatus": "CLEAN",
            "reviewDecision": None, "merged": held.merged, "mergeCommit": {"oid": held.merge_sha} if held.merged else None,
            "potentialMergeCommit": {"oid": "9" * 40, "checkSuites": _one_page([suite]), "status": None},
            "commits": {"nodes": [{"commit": {"oid": held.head_sha, "checkSuites": _one_page([]), "status": None}}]},
            "latestOpinionatedReviews": _one_page([]),
        }  # fmt: skip
        return {
            "nameWithOwner": self.file_repo or self.repo,
            "pullRequest": pulled,
            "protection": {"target": {"oid": self.tip}, "branchProtectionRule": self.classic},
            "config": {"target": {"oid": self.tip, "file": {"object": {"oid": oid, "text": text}}}},
        }

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        if path.startswith(f"/repos/{self.repo}/branches/"):
            self.calls.append("branch_get")
            contexts = [c["context"] for c in (self.classic or {}).get("requiredStatusChecks", [])]
            protection: dict[str, Any] = {"enabled": self.classic is not None}
            if self.classic is not None:
                protection["required_status_checks"] = {"contexts": contexts, "checks": [{"context": c, "app_id": None} for c in contexts]}
            ruled = bool(self.rules_of.get(path.rsplit("/", 1)[-1]))
            return {"protected": self.classic is not None or ruled, "protection": protection}
        return super().rest(method, path, payload, params)

    def comments(self, number: int) -> list[Authored]:
        if self.on_comments is not None:
            self.on_comments(self, "comments")
        return super().comments(number)

    def pages(self, path: str, query: Optional[dict] = None) -> list[dict]:
        """`since` 付きのコメントの読み取り（`github_rules.comments_since`）の応答。"""
        self.calls.append("comments_since")
        if self.on_comments is not None:
            self.on_comments(self, "comments_since")
        since = str((query or {}).get("since", ""))
        found = self.comments_of.get(int(path.split("/")[-2]), [])
        return [_rest_comment(c) for c in found if c.created_at >= since]

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        if query != github_rules.COMMENT_EDIT_NODES:
            return super().graphql(query, variables)
        self.calls.append("comment_edits")
        known = {c.node_id: c for found in self.comments_of.values() for c in found if c.comment_id not in self.edit_unknown}
        return {
            "nodes": [
                {
                    "comment_id": c.comment_id,
                    "body": c.body,
                    "url": c.url,
                    "last_edited_at": c.created_at if c.edited else None,
                    "includes_created_edit": False,
                    "created_at": c.created_at,
                    "author": {"login": c.author, "databaseId": c.author_id},
                }
                for c in (known.get(i) for i in variables["ids"])
                if c is not None
            ]  # fmt: skip
        }


class _Once:
    """`GitHub.sending_once` の真似: 読み書きは元の偽物へ渡し、マージの要求の直前にだけ `before_send` を呼ぶ。"""

    def __init__(self, hub: ReleaseHub) -> None:
        self.hub = hub
        self.before_send: Callable[[], None] = lambda: None

    def __getattr__(self, name: str) -> Any:
        return getattr(self.hub, name)

    def _send_rest_merge(self, number: int, pull: Pull, method: str) -> str:
        self.before_send()
        return self.hub._send_rest_merge(number, pull, method)


def _one_page(nodes: list) -> dict[str, Any]:
    return {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}


def _rest_comment(c: Authored) -> dict[str, Any]:
    return {
        "id": c.comment_id, "node_id": c.node_id, "body": c.body, "author_association": c.association, "html_url": c.url,
        "user": {"login": c.author, "id": c.author_id}, "created_at": c.created_at,
        "updated_at": c.created_at + ("+edited" if c.edited else ""),
    }  # fmt: skip


def _pull_node(p: Pull, entry_at: Optional[str] = None, merged_at: Optional[str] = None) -> dict[str, Any]:
    """`Pull.from_graphql` が読む形の PR の状態。`entry_at` はキューの項目の追加時刻、`merged_at` はマージの時刻。"""
    return {
        "number": p.number, "state": p.state.upper(), "merged": p.merged, "headRefOid": p.head_sha, "headRefName": p.head_ref,
        "baseRefName": p.base_ref, "body": p.body, "mergeStateStatus": p.merge_state.upper(), "author": {"login": p.author},
        "authorAssociation": p.association, "mergeCommit": {"oid": p.merge_sha} if p.merge_sha else None, "title": "", "isInMergeQueue": p.queued,
        "isCrossRepository": p.cross_repository, "mergedAt": merged_at,
        "mergeQueueEntry": {"enqueuedAt": entry_at} if entry_at is not None and p.queued else None,
    }  # fmt: skip
