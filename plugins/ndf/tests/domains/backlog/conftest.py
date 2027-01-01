"""棚卸しのテストが共有する、ネットワークへ出ない GitHub（REST と GraphQL の偽物）と git のリポジトリ。"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any

import git_sandbox
import httpx
import pytest
from githubkit import GitHub as Client

from ndf.adapters import github
from ndf.domains.backlog import cli
from ndf.domains.run import issues_cli

REPO = "acme/widgets"
ME, OTHER = 7, 77
LOGINS = {ME: "me", OTHER: "alice"}


def _who(user: int) -> dict[str, Any]:
    return {"login": LOGINS[user], "databaseId": user}


class FakeHub:
    """1 つのリポジトリの Issue・マイルストーン・PR・ファイルを持ち、要求を記録する。"""

    def __init__(self) -> None:
        self.issues: dict[int, dict[str, Any]] = {}
        self.milestones: dict[str, int] = {}
        self.pulls: dict[int, dict[str, Any]] = {}
        self.pull_files: dict[int, list[dict[str, Any]]] = {}
        self.contents: dict[tuple[str, str], str] = {}
        # 基底のブランチ（develop）の祖先のコミットと、基底に無い（別のブランチの）コミット
        self.commits: set[str] = set()
        self.off_base: set[str] = set()
        self.writes: list[tuple[str, str, Any]] = []
        self.descriptions: dict[int, str] = {}
        # 説明の長さの上限（超えたら 422）。None なら上限なし
        self.max_description: int | None = None
        self.next_number = 500
        # この token の利用者（None なら読めない）と、Issue ごとの担当者（利用者の ID）
        self.me: int | None = ME
        self.assigned: dict[int, list[int]] = {}
        # Issue ごとの作成者（無ければ ME）・本文のバージョン（書いた人・全文。古い順。今の本文は最後のもの）・コメント（書いた人・文）
        self.authors: dict[int, int] = {}
        self.versions: dict[int, list[tuple[int, str]]] = {}
        self.comments: dict[int, list[tuple[int, str]]] = {}

    def issue(self, n: int, title: str = "", body: str = "", milestone: str | None = None, labels: tuple[str, ...] = (),
              updated: str = "2026-11-01T00:00:00Z", state: str = "open", parent: int | None = None,
              closed_at: str | None = None) -> None:  # fmt: skip
        self.issues[n] = {"number": n, "title": title or f"課題 {n}", "body": body, "milestone": milestone, "labels": list(labels),
                          "updated": updated, "state": state, "parent": parent, "id": 1000 + n, "closed_at": closed_at}  # fmt: skip

    def rewrite(self, n: int, who: int, body: str) -> None:
        """利用者 `who` が本文を書き換えた履歴を足す。"""
        self.versions.setdefault(n, [(self.authors.get(n, ME), self.issues[n]["body"])]).append((who, body))
        self.issues[n]["body"] = body

    # ---- GraphQL ----
    def _written(self, n: int, query: str) -> dict[str, Any]:
        """編集の履歴か、コメントか、つながる番号の応答（`issue(number: $number)`）。"""
        end = {"hasNextPage": False, "endCursor": None}
        if "comments(" in query:
            nodes = [{"databaseId": k, "createdAt": "2026-10-02T00:00:00Z", "lastEditedAt": None, "body": text, "author": _who(by),
                      "edits": {"total": 0, "nodes": []}, "oldest": {"nodes": []}} for k, (by, text) in enumerate(self.comments.get(n, []), 1)]  # fmt: skip
            return {"comments": {"pageInfo": end, "nodes": nodes}}
        i, made = self.issues[n], "2026-10-01T00:00:00Z"
        # 作成したときのバージョンの時刻は、Issue の作成の時刻と同じ
        edits = [{"editedAt": made if k == 0 else f"2026-10-02T00:{k:02d}:00Z", "deletedAt": None, "editor": _who(by),
                  **({"diff": text} if "diff" in query else {})}  # 本物と同じく、求めない照会には全文を返さない
                 for k, (by, text) in enumerate(self.versions.get(n, []))][::-1]  # fmt: skip
        return {"createdAt": made, "updatedAt": i["updated"], "title": i["title"], "body": i["body"],
                "lastEditedAt": edits[0]["editedAt"] if edits else None, "author": _who(self.authors.get(n, ME)),
                "titles": {"pageInfo": end, "nodes": []}, "edits": {"pageInfo": end, "nodes": edits}}  # fmt: skip

    def _node(self, n: int) -> dict[str, Any] | None:
        i = self.issues.get(n)
        if i is None:
            return None
        return {"number": n, "title": i["title"], "body": i["body"], "createdAt": "2026-10-01T00:00:00Z", "updatedAt": i["updated"],
                "milestone": {"title": i["milestone"]} if i["milestone"] else None,
                "labels": {"nodes": [{"name": lb} for lb in i["labels"]]},
                "holders": {"nodes": [{"databaseId": who} for who in self.assigned.get(n, [])]},
                "parent": {"number": i["parent"]} if i["parent"] else None, "closedAt": i["closed_at"], "closers": {"nodes": []},
                "subIssues": {"nodes": [{"number": k} for k, c in sorted(self.issues.items()) if c["parent"] == n]}}  # fmt: skip

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        if "issue(number: $number)" in query:
            return {"repository": {"issue": self._written(variables["number"], query) if variables["number"] in self.issues else None}}
        if "viewer" in query:
            return {"viewer": None if self.me is None else {"login": LOGINS[self.me], "databaseId": self.me}}
        if "milestones(" in query:
            nodes = [{"number": v, "title": k, "description": self.descriptions.get(v, "")} for k, v in self.milestones.items()]
            return {"repository": {"milestones": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}}}
        if "filterBy" in query:
            nodes = [{"number": n, "closedAt": i["closed_at"], "milestone": {"title": i["milestone"]} if i["milestone"] else None}
                     for n, i in sorted(self.issues.items()) if i["state"] == "closed"]  # fmt: skip
            return {"repository": {"issues": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}}}
        if "issues(labels" in query:
            nodes = [{"number": n} for n, i in sorted(self.issues.items()) if i["state"] == "open"]
            return {
                "repository": {"issues": {"totalCount": len(nodes), "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}}
            }
        return {"repository": {alias: self._node(int(n)) for alias, n in re.findall(r"(\w+): issue\(number: (\d+)\)", query)}}

    # ---- REST ----
    def rest(self, method: str, path: str, body: Any, params: dict[str, str]) -> httpx.Response:
        prefix = f"/repos/{REPO}"
        tail = path[len(prefix) :]
        if method != "GET":
            self.writes.append((method, tail, body))
        for pattern, fn in self._routes():
            m = re.fullmatch(pattern, f"{method} {tail}")
            if m:
                return fn(m, body, params)
        return httpx.Response(404, json={"message": f"no route {method} {tail}"})

    def _routes(self) -> list[tuple[str, Any]]:
        return [
            (r"GET ", lambda m, b, p: httpx.Response(200, json={"default_branch": "develop"})),
            (r"GET /issues/(\d+)/parent", self._parent),
            (r"GET /issues/(\d+)", lambda m, b, p: self._issue_rest(int(m.group(1)))),
            (r"PATCH /issues/(\d+)", self._patch),
            (r"POST /issues", self._create),
            (r"POST /issues/(\d+)/labels", self._add_labels),
            (r"DELETE /issues/(\d+)/labels/(.+)", self._remove_label),
            (r"PATCH /milestones/(\d+)", self._milestone),
            (r"POST /issues/(\d+)/comments", lambda m, b, p: httpx.Response(201, json={"id": 1})),
            (r"POST /issues/(\d+)/sub_issues", self._add_sub),
            (r"DELETE /issues/(\d+)/sub_issue", self._remove_sub),
            (r"GET /pulls/(\d+)/files", self._files),
            (r"GET /pulls/(\d+)", self._pull),
            (r"GET /contents/(.+)", self._content),
            (r"GET /compare/(\w+)\.\.\.(.+)", self._compare),
        ]

    def _compare(self, m: re.Match, b: Any, p: Any) -> httpx.Response:
        commit, base = m.group(1), m.group(2)
        if commit in self.commits and base == "develop":
            # 比較の起点のコミットの親は、コミットに p を足した名前にする
            return httpx.Response(200, json={"status": "ahead", "base_commit": {"sha": commit, "parents": [{"sha": f"{commit}p"}]}})
        if commit in self.commits | self.off_base:
            return httpx.Response(200, json={"status": "diverged"})
        return httpx.Response(404, json={})

    def _issue_rest(self, n: int) -> httpx.Response:
        i = self.issues.get(n)
        if not i:
            return httpx.Response(404, json={})
        held = [{"id": who, "login": LOGINS[who]} for who in self.assigned.get(n, [])]
        return httpx.Response(200, json={"number": n, "id": i["id"], "state": i["state"], "title": i["title"], "body": i["body"],
                                         "labels": [{"name": lb} for lb in i["labels"]], "updated_at": i["updated"], "assignees": held,
                                         "milestone": {"title": i["milestone"]} if i["milestone"] else None})  # fmt: skip

    def _parent(self, m: re.Match, body: Any, params: Any) -> httpx.Response:
        parent = self.issues[int(m.group(1))]["parent"]
        if parent is None:
            return httpx.Response(404, json={"message": "No parent issue found", "status": "404"})
        return httpx.Response(200, json={"number": parent})

    def _patch(self, m: re.Match, body: dict, params: Any) -> httpx.Response:
        i = self.issues[int(m.group(1))]
        for key in ("state", "title", "body"):
            if key in body:
                i[key] = body[key]
        if "milestone" in body:
            i["milestone"] = next((t for t, v in self.milestones.items() if v == body["milestone"]), None)
        return httpx.Response(200, json={})

    def _create(self, m: re.Match, body: dict, params: Any) -> httpx.Response:
        n = self.next_number
        self.next_number += 1
        self.issue(n, title=body["title"], body=body["body"], labels=tuple(body["labels"]))
        return httpx.Response(201, json={"number": n})

    def _add_labels(self, m: re.Match, body: dict, params: Any) -> httpx.Response:
        i = self.issues[int(m.group(1))]
        i["labels"] += [lb for lb in body["labels"] if lb not in i["labels"]]
        return httpx.Response(200, json=[])

    def _remove_label(self, m: re.Match, body: Any, params: Any) -> httpx.Response:
        from urllib.parse import unquote

        self.issues[int(m.group(1))]["labels"].remove(unquote(m.group(2)))
        return httpx.Response(200, json=[])

    def _milestone(self, m: re.Match, body: dict, params: Any) -> httpx.Response:
        if self.max_description is not None and len(body["description"]) > self.max_description:
            return httpx.Response(422, json={"message": "Validation Failed"})
        self.descriptions[int(m.group(1))] = body["description"]
        return httpx.Response(200, json={})

    def _by_id(self, sub_id: int) -> dict[str, Any]:
        return next(i for i in self.issues.values() if i["id"] == sub_id)

    def _add_sub(self, m: re.Match, body: dict, params: Any) -> httpx.Response:
        self._by_id(body["sub_issue_id"])["parent"] = int(m.group(1))
        return httpx.Response(201, json={})

    def _remove_sub(self, m: re.Match, body: dict, params: Any) -> httpx.Response:
        self._by_id(body["sub_issue_id"])["parent"] = None
        return httpx.Response(200, json={})

    def _pull(self, m: re.Match, body: Any, params: Any) -> httpx.Response:
        raw = self.pulls.get(int(m.group(1)))
        return httpx.Response(200, json=raw) if raw else httpx.Response(404, json={})

    def _files(self, m: re.Match, body: Any, params: Any) -> httpx.Response:
        return httpx.Response(200, json=self.pull_files.get(int(m.group(1)), []))

    def _content(self, m: re.Match, body: Any, params: dict) -> httpx.Response:
        text = self.contents.get((m.group(1), params.get("ref", "")))
        if text is None:
            return httpx.Response(404, json={"message": "Not Found"})
        return httpx.Response(200, json={"encoding": "base64", "content": base64.b64encode(text.encode()).decode()})

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/graphql"):
            asked = json.loads(request.content)
            return httpx.Response(200, json={"data": self.graphql(asked["query"], asked.get("variables", {}))})
        if request.url.path == "/search/issues":
            return self._search(dict(request.url.params))
        body = json.loads(request.content) if request.content else None
        return self.rest(request.method, request.url.path, body, dict(request.url.params))

    def _search(self, params: dict[str, str]) -> httpx.Response:
        """最初の語を題か本文に持つもの。一致した箇所と本文も、GitHub と同じように返す。"""
        word = params["q"].split()[0]
        hits = [{"number": n, "title": i["title"], "state": i["state"], "body": i["body"], "text_matches": [{"fragment": i["body"]}],
                 "html_url": f"https://github.com/{REPO}/issues/{n}"}
                for n, i in sorted(self.issues.items()) if word in i["title"] + i["body"]]  # fmt: skip
        most = int(params["per_page"])
        return httpx.Response(200, json={"total_count": len(hits), "incomplete_results": False, "items": hits[:most]})

    def client(self) -> github.GitHub:
        return github.GitHub(REPO, Client("t", transport=httpx.MockTransport(self.handler), http_cache=False, auto_retry=False))


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeHub:
    """`ndf issues` の GitHub を偽物へ差し替える。"""
    hub = FakeHub()
    monkeypatch.setattr(cli, "hub", lambda repo: hub.client())
    return hub


@pytest.fixture
def repo_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """コミットを 1 つ持つ git のリポジトリ（作業ディレクトリをここへ移す）。"""
    root = tmp_path / "repo"
    root.mkdir()
    git_sandbox.sh(root, "init", "-q", "-b", "develop")
    git_sandbox.sh(root, "config", "user.email", "t@example.com")
    git_sandbox.sh(root, "config", "user.name", "t")
    (root / "README").write_text("x\n")
    git_sandbox.sh(root, "add", ".")
    git_sandbox.sh(root, "commit", "-q", "-m", "init")
    monkeypatch.chdir(root)
    monkeypatch.delenv("NDF_UPKEEP_STATE_DIR", raising=False)
    return root


@pytest.fixture
def run_issues(capsys: pytest.CaptureFixture[str], last_result):
    """`ndf issues` を打ち、標準出力の最後の結果 JSON を返す関数（`run_issues(*argv)`）。"""

    def run(*argv: str) -> dict:
        issues_cli.main(list(argv))
        return last_result(capsys.readouterr().out)

    return run


@pytest.fixture
def git_in():
    """`git` を作業ディレクトリで打つ関数。"""
    return git_sandbox.sh


@pytest.fixture
def redmine_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Redmine が管理先のプロジェクト（偽の Redmine と文脈つき）。`world.ctx` が棚卸しの Redmine の読み書きに渡す文脈。"""
    import fake_redmine
    from tickets_world import World, project

    from ndf.adapters import redmine
    from ndf.core import places
    from ndf.domains.tickets import read

    monkeypatch.setattr(redmine, "available", lambda: True)
    read.reset_cache()
    locks = tmp_path / "locks"
    monkeypatch.setattr(places, "prepare_locks", lambda cwd: (locks.mkdir(exist_ok=True), locks)[1])
    main = tmp_path / "main"
    (main / ".git").mkdir(parents=True)
    project(main)
    world = World(tmp_path, main, fake_redmine.FakeRedmine(), None)  # type: ignore[arg-type]
    world.ctx = world.context()
    return world
