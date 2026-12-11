"""リリースのテストが共有する、ネットワークへ出ない GitHub の偽物と、手元の git のリポジトリの作り方。"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import git_sandbox
from strategy_fixture import KINDS, section  # noqa: F401 代表の 5 種の設定（10 系のテストも同じファイルを読む）

from ndf.adapters import github_merge
from ndf.adapters.github import Authored, FileAt, GitHubError, MergeOutcome, PermissionUnknown, Pull, Viewer
from ndf.adapters.github_merge import Dequeued
from ndf.adapters.github_rules import RuleFacts, rule_facts_of
from ndf.core.branch_strategy import Strategy

HEAD = "a" * 40
OTHER = "b" * 40


def strategy(kind: str = "web-develop", **merge: Any) -> Strategy:
    """種類 `kind` の設定。`merge` は `merge` の値を差し替える（`admin=True` など）。"""
    got = section(kind)
    got["merge"].update(merge)
    return Strategy(got)


def pull(number: int = 7, head: str = HEAD, base: str = "main", ref: str = "release/v1.2.4", merged: bool = False, body: str = "") -> Pull:
    return Pull(number, "open", merged, head, ref, base, body, "clean", "octocat", "OWNER")


def merged_node(number: int, body: str = "", merged_at: str = "2026-11-01T00:00:00Z", author: str = "octocat") -> dict:
    """対応の記録が読む GraphQL の形の、マージ済みの PR（`node_data` に無い PR の既定）。"""
    return {
        "number": number,
        "state": "MERGED",
        "merged": True,
        "mergedAt": merged_at,
        "headRefOid": f"head-of-{number}",
        "headRefName": f"feat/{number}",
        "baseRefName": "main",
        "body": body,
        "mergeStateStatus": "UNKNOWN",
        "author": {"login": author},
        "authorAssociation": "OWNER" if author == "octocat" else "CONTRIBUTOR",
        "mergeCommit": {"oid": f"merge-of-{number}", "parents": {"nodes": [{"oid": f"base-of-{number}"}]}},
    }


@dataclass
class FakeHub:
    """`GitHub` の代わり。書いたコメントは `comments_of` に足し、REST の要求は `requests` に残す。"""

    repo: str = "o/r"
    pulls: dict[int, Pull] = field(default_factory=dict)
    comments_of: dict[int, list[Authored]] = field(default_factory=dict)
    trusted: set[str] = field(default_factory=lambda: {"octocat"})
    requests: list[tuple[str, str, Any]] = field(default_factory=list)
    responses: dict[tuple[str, str], Any] = field(default_factory=dict)
    merged: list[int] = field(default_factory=list)
    merge_methods: list[str | None] = field(default_factory=list)
    merge_required: list[bool] = field(default_factory=list)
    drop_comments: bool = False
    node_data: dict[int, dict] = field(default_factory=dict)
    # `nodes` で読んだ (節点, 番号) の並び
    node_reads: list[tuple[str, tuple[int, ...]]] = field(default_factory=list)
    runs: list[dict] = field(default_factory=list)
    status_list: list[dict] = field(default_factory=list)
    bot_apps: dict[str, int] = field(default_factory=dict)
    # compare で読むコミット（HEAD の SHA ごと）と、読んだ (base, head)
    commits_of: dict[str, list[dict]] = field(default_factory=dict)
    compared: list[tuple[str, str]] = field(default_factory=list)
    # マージキューに入っている PR と、キューから外した PR
    queued: set[int] = field(default_factory=set)
    dequeued: list[int] = field(default_factory=list)
    # `dequeue` が外さずに返す結果（外せなかった失敗など。None なら外す）
    dequeue_result: Dequeued | None = None
    # キューへ入れるときの先頭への指定（`merge` の jump）
    merge_jumps: list[bool] = field(default_factory=list)
    # 当たった ruleset の迂回の可否（規則があるときだけ使う）と、ruleset を読めないことにするフラグ
    bypass: str | None = "always"
    rules_unreadable: bool = False
    # 早送りの参照の更新（`update_ref`）を、HEAD が動いたとして拒む
    ref_moved: bool = False
    # GraphQL の応答（クエリの先頭の語で引く）
    graphql_data: dict[str, Any] = field(default_factory=dict)
    # PR ごとのレビュー（REST の形）と、本番ブランチ宛てで開いている PR の (番号, head)
    reviews_of: dict[int, list[dict]] = field(default_factory=dict)
    open_at: list[tuple[int, str]] = field(default_factory=list)
    # 権限を照会できない書き手（`trusts_strict` が 403 で止まる）と、`trusts_strict` で照会した書き手（照会の順）
    unknown: set[str] = field(default_factory=set)
    asked: list[str] = field(default_factory=list)
    # Issue（か PR）の本文と書き手（`issue_body`）
    bodies_of: dict[int, Authored] = field(default_factory=dict)
    # 書いたコメントの数（ID に使う）・ブランチの更新（新しい順）・CD の実行の照会ごとの応答（尽きたら最後を繰り返す）と照会・消したコメント
    made: int = 0
    activities: list[dict] = field(default_factory=list)
    cd_runs: list[list[dict]] = field(default_factory=list)
    run_queries: list[tuple[str, str, str, float | None]] = field(default_factory=list)
    deleted: list[int] = field(default_factory=list)
    # 消すのに失敗するコメントの ID
    undeletable: set[int] = field(default_factory=set)
    # PR のコミットの数（無ければ 1）・コミットに紐づく PR の番号（例外なら照会の失敗、None なら GitHub に無いコミット）と、
    # 照会したコミットと照会の回数
    commit_counts: dict[int, int] = field(default_factory=dict)
    linked: dict[str, Any] = field(default_factory=dict)
    linked_asked: list[str] = field(default_factory=list)
    linked_batches: int = 0
    # 配列を返す一覧の応答（パスと絞り込みの head の組ごと。`pages`）
    lists: dict[tuple[str, str], list[dict]] = field(default_factory=dict)
    # 設定の照会（`branch_file_with`）と比較（`compare_contains`）が読む bare のリポジトリ（GitHub の代わり）と、照会したマージ先・
    # 比べた (マージ先, HEAD)・照会の応答の PR の状態に重ねる値（照会の間に PR が更新された状態を作る）
    origin: Path | None = None
    file_reads: list[str] = field(default_factory=list)
    contains_asked: list[tuple[str, str]] = field(default_factory=list)
    pull_override: dict[str, Any] = field(default_factory=dict)
    # `origin` の代わりに設定の照会が返すマージ先ごとの設定（ブランチ → (本文, blob の oid)）。HEAD の設定はマージ先と同じとみなす
    files: dict[str, tuple[str, str]] = field(default_factory=dict)
    # キューへの追加だけを求めた PR（`enqueue`）
    enqueued_prs: list[int] = field(default_factory=list)

    def pages(self, path: str, query: dict | None = None) -> list[dict]:
        head = (query or {}).get("head", "")
        self.requests.append(("PAGES", path, query))
        return list(self.lists.get((path, head), []))

    def pull(self, number: int) -> Pull:
        return self.pulls[number]

    def comments(self, number: int) -> list[Authored]:
        return list(self.comments_of.get(number, []))

    def trusts(self, authored: Authored) -> bool:
        return authored.author in self.trusted

    def permission(self, login: str) -> str:
        return "write" if login in self.trusted else "read"

    def trusts_strict(self, authored: Authored) -> bool:
        self.asked.append(authored.author)
        if authored.author in self.unknown:
            raise PermissionUnknown(authored.author, 403)
        return authored.author in self.trusted

    def issue_body(self, number: int) -> Authored:
        self.requests.append(("GET", f"/repos/{self.repo}/issues/{number}", None))
        return self.bodies_of[number]

    def reviews(self, number: int) -> list[dict]:
        return list(self.reviews_of.get(number, []))

    def open_heads(self, base: str) -> list[tuple[int, str]]:
        return list(self.open_at)

    def token_trusted(self) -> bool:
        # 書いたコメントの書き手は octocat（`rest` の POST）
        return "octocat" in self.trusted

    def visibilities(self, repos: Any) -> dict[str, str]:
        return {r: "PRIVATE" for r in repos}

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        self.requests.append((method, path, payload))
        if method == "POST" and path.endswith("/comments"):
            number = int(path.split("/")[-2])
            self.made += 1
            if not self.drop_comments:
                made = Authored(
                    "octocat", "OWNER", payload["body"], f"https://example.invalid/{number}#{self.made}", author_id=1, comment_id=self.made
                )
                self.comments_of.setdefault(number, []).append(made)
            return {"html_url": f"https://example.invalid/{number}", "id": self.made}
        got = self.responses.get((method, path))
        if isinstance(got, Exception):
            raise got
        return got if got is not None else {}

    def update_ref(self, branch: str, before: str, after: str) -> str | None:
        """`GitHub.update_ref` の代わり。要求を `("UPDATE_REF", <ブランチ>, {before, after})` で残し、`ref_moved` なら拒む。"""
        self.requests.append(("UPDATE_REF", branch, {"before": before, "after": after}))
        return "参照が動いた（偽の拒否）" if self.ref_moved else None

    def branch_activity(self, branch: str) -> Any:
        self.requests.append(("GET", f"/repos/{self.repo}/activity", branch))
        return iter(self.activities)

    def workflow_runs(self, workflow: str, branch: str, commit: str, timeout: float | None = None) -> list[dict]:
        self.run_queries.append((workflow, branch, commit, timeout))
        return list(self.cd_runs.pop(0) if len(self.cd_runs) > 1 else self.cd_runs[0]) if self.cd_runs else []

    def pull_commit_count(self, number: int) -> int:
        return self.commit_counts.get(number, 1)

    def commits_pulls(self, shas: Any) -> dict[str, list[int] | None]:
        self.linked_batches += 1
        self.linked_asked.extend(shas)
        failed = next((self.linked[s] for s in shas if isinstance(self.linked.get(s), Exception)), None)
        if failed is not None:
            raise failed
        got = {s: self.linked.get(s, []) for s in shas}
        return {s: list(v) if v is not None else None for s, v in got.items()}

    def delete_comment(self, comment_id: int) -> None:
        if comment_id in self.undeletable:
            raise GitHubError("消せない", 403)
        self.deleted.append(comment_id)
        for number, rows in self.comments_of.items():
            self.comments_of[number] = [c for c in rows if c.comment_id != comment_id]

    def branch_rules(self, branch: str) -> list[dict]:
        got = self.rest("GET", f"/repos/{self.repo}/rules/branches/{branch}")
        return got if isinstance(got, list) else []

    def rule_facts(self, branch: str, listed: list[dict] | None = None) -> RuleFacts | None:
        """`GitHub.rule_facts` の代わり。規則（`branch_rules`。`listed` を渡されればそれ）だけから組み、従来の保護は無いとみなす。"""
        if self.rules_unreadable:
            return None
        rules = listed if listed is not None else self.branch_rules(branch)
        return rule_facts_of(rules, [self.bypass] if rules else [])

    def _git(self, *args: str) -> subprocess.CompletedProcess[str]:
        assert self.origin is not None, "設定の照会には origin（bare のリポジトリ）を渡す"
        return subprocess.run(["git", "--git-dir", str(self.origin), *args], capture_output=True, text=True, check=False)

    def _blob(self, expr: str) -> dict[str, str] | None:
        oid = self._git("rev-parse", "--verify", "--quiet", expr)
        if oid.returncode != 0:
            return None
        return {"oid": oid.stdout.strip(), "text": self._git("show", expr).stdout}

    def _config_at(self, base: str, path: str) -> tuple[str | None, dict[str, str] | None]:
        """マージ先 `base` の HEAD と、その設定 `path` の blob を 1 回の `git cat-file --batch` で読む（無ければ None）。"""
        assert self.origin is not None, "設定の照会には origin（bare のリポジトリ）を渡す"
        asked = f"refs/heads/{base}\nrefs/heads/{base}:{path}\n".encode()
        out = subprocess.run(
            ["git", "--git-dir", str(self.origin), "cat-file", "--batch"], input=asked, capture_output=True, check=False
        ).stdout
        found: list[tuple[str, bytes] | None] = []
        at = 0
        while at < len(out):
            end = out.index(b"\n", at)
            head, at = out[at:end].split(), end + 1
            if len(head) != 3:  # `<名前> missing` など
                found.append(None)
                continue
            size = int(head[2])
            found.append((head[0].decode(), out[at : at + size]))
            at += size + 1
        tip, blob = (found + [None, None])[:2]
        return (tip[0] if tip else None), ({"oid": blob[0], "text": blob[1].decode()} if blob else None)

    def _pull_node(self, number: int) -> dict[str, Any] | None:
        merged = False
        if number in self.pulls:
            p = self.pulls[number]
            head, ref, base, merged = p.head_sha, p.head_ref, p.base_ref, p.merged
        else:
            made = [pl for m, path, pl in self.requests if (m, path) == ("POST", f"/repos/{self.repo}/pulls")]
            if not made or self.responses.get(("POST", f"/repos/{self.repo}/pulls"), {}).get("number") != number:
                return None
            ref, base = made[-1]["head"], made[-1]["base"]
            head = self._git("rev-parse", f"refs/heads/{ref}").stdout.strip()
        node = {"number": number, "state": "MERGED" if merged else "OPEN", "merged": merged, "headRefOid": head, "headRefName": ref, "baseRefName": base,
                "body": "", "mergeStateStatus": "CLEAN", "author": {"login": "octocat"}, "authorAssociation": "OWNER",
                "mergeCommit": None, "title": "", "isInMergeQueue": False, "isCrossRepository": False, "mergedAt": None,
                "mergeQueueEntry": None}  # fmt: skip
        return {**node, **self.pull_override}

    def branch_file_with(self, base: str, path: str, selections: dict[str, str]) -> tuple[FileAt, dict[str, Any], list]:
        """`GitHub.branch_file_with` の代わり。`origin` のマージ先 `base` のファイルと、選択の `object(expression)`・
        `pullRequest(number)` を読み、マージ先の HEAD を `FileAt.tip` に入れる（照会の回数は `file_reads` に残す）。"""
        self.file_reads.append(base)
        if self.origin is None:
            return self._files_with(base, selections)
        tip, found = self._config_at(base, path)
        out: dict[str, Any] = {}
        for key, sel in selections.items():
            expr = re.search(r'object\(expression: "([^"]+)"\)', sel)
            number = re.search(r"pullRequest\(number: (\d+)\)", sel)
            if expr:
                out[key] = self._blob(expr.group(1))
            elif number:
                out[key] = self._pull_node(int(number.group(1)))
            else:
                out[key] = {"name": "main"} if key == "default" else None
        return FileAt(self.repo, found["text"] if found else None, found["oid"] if found else None, tip), out, []

    def _files_with(self, base: str, selections: dict[str, str]) -> tuple[FileAt, dict[str, Any], list]:
        """`files` から設定の照会の応答を返す（PR の状態・HEAD の設定・既定のブランチ。ほかの選択は None）。"""
        text, oid = self.files.get(base, (None, None))
        out: dict[str, Any] = {}
        for key, sel in selections.items():
            number = re.search(r"pullRequest\(number: (\d+)\)", sel)
            if number:
                out[key] = self._pull_node(int(number.group(1)))
            elif "object(expression:" in sel:
                out[key] = {"oid": oid, "text": text} if oid is not None else None
            else:
                out[key] = {"name": "main"} if key == "default" else None
        return FileAt(self.repo, text, oid), out, []

    def viewer(self) -> Viewer:
        return Viewer("octocat", 1)

    def compare_contains(self, base: str, head: str) -> bool:
        self.contains_asked.append((base, head))
        return self._git("merge-base", "--is-ancestor", f"refs/heads/{base}", head).returncode == 0

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        self.requests.append(("GRAPHQL", query.split("{", 1)[0].strip(), variables))
        return self.graphql_data

    def nodes(self, numbers: Any, node: str, fields: str, batch: str = "github.graphql-batch") -> dict[int, dict]:
        self.node_reads.append((node, tuple(sorted(int(n) for n in numbers))))
        if node == "pullRequest" and "mergedAt" in fields:  # 対応の記録が読む含めた PR（#4735）
            return {int(n): self.node_data.get(int(n), merged_node(int(n))) for n in numbers}
        return {int(n): self.node_data.get(int(n), {}) for n in numbers}

    def commit_parents(self, sha: str) -> list[str]:
        return [f"parent-of-{sha}"]

    def compare_commits(self, base: str, head: str) -> list[dict]:
        self.compared.append((base, head))
        return list(self.commits_of.get(head, []))

    def check_runs(self, sha: str) -> list[dict]:
        return list(self.runs)

    def statuses(self, sha: str) -> list[dict]:
        return list(self.status_list)

    def bot_app(self, login: str) -> int | None:
        return self.bot_apps.get(login)

    def merge(
        self,
        number: int,
        expect_head: str | None = None,
        method: str | None = None,
        require_method: bool = False,
        jump: bool = False,
    ) -> MergeOutcome:
        self.merged.append(number)
        self.merge_methods.append(method)
        self.merge_required.append(require_method)
        self.merge_jumps.append(jump)
        return MergeOutcome(True, None, f"#{number} をマージした", self.pulls[number].head_sha)

    def enqueue(
        self, number: int, expect_head: str | None = None, method: str | None = None, require_method: bool = False, jump: bool = False
    ) -> MergeOutcome:
        """`GitHub.enqueue` の代わり。キューへの追加だけを求めた PR を残し、マージは `merge` と同じに扱う。"""
        self.enqueued_prs.append(number)
        return self.merge(number, expect_head=expect_head, method=method, require_method=require_method, jump=jump)

    def merge_onto(self, number: int, onto: Any) -> MergeOutcome:
        """`GitHub.merge_onto` の代わり。マージ先が `onto.base` でなければ送らずに断り、ほかは `enqueue`・`merge` と同じに扱う。"""
        if self.pulls[number].base_ref != onto.base:
            return MergeOutcome(False, "refused", f"#{number} のマージ先が {onto.base} でない", self.pulls[number].head_sha)
        send = self.enqueue if onto.queue_only else self.merge
        return send(number, expect_head=onto.expect_head, method=onto.method, require_method=True, jump=onto.jump)

    def in_merge_queue(self, number: int) -> bool:
        return number in self.queued

    def dequeue(self, number: int, entry_at: str | None = None, keep: Any = None) -> Dequeued:
        """`GitHub.dequeue` の代わり。`dequeue_result` があればそれを返し（外さない）、`keep` が今のマージ先と HEAD で真なら外さない。"""
        self.dequeued.append(number)
        if self.dequeue_result is not None:
            return self.dequeue_result
        now = self.pulls[number]
        if keep is not None and keep(now.base_ref, now.head_sha):
            return Dequeued(github_merge.SUPERSEDED)
        self.queued.discard(number)
        return Dequeued(github_merge.REMOVED, None, entry_at)


def not_found() -> GitHubError:
    return GitHubError("無い", 404)


def configure(path: Path) -> Path:
    """コミットの作者と署名なしを、そのリポジトリだけに設定する。"""
    git_sandbox.sh(path, "config", "user.email", "t@example.invalid")
    git_sandbox.sh(path, "config", "user.name", "t")
    git_sandbox.sh(path, "config", "commit.gpgsign", "false")
    return path


def init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git_sandbox.sh(path, "init", "-q", "-b", "develop")
    return configure(path)


def clone(tmp_path: Path, origin: Path, name: str, branch: str = "develop") -> Path:
    """origin のブランチを `tmp_path/<name>` へ clone し、設定する。"""
    path = tmp_path / name
    git_sandbox.sh(tmp_path, "clone", "-q", "-b", branch, str(origin), str(path))
    return configure(path)


def commit_files(repo: Path, files: dict[str, str], message: str) -> str:
    """`files`（リポジトリの根からのパス → 中身）を書き出してすべてをコミットし、そのコミットの SHA を返す。"""
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    git_sandbox.sh(repo, "add", "-A")
    git_sandbox.sh(repo, "commit", "-q", "-m", message)
    return git_sandbox.sh(repo, "rev-parse", "HEAD").strip()


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
