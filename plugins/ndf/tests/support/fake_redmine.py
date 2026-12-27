"""状態を持つ Redmine の偽物（`httpx.BaseTransport`。呼ぶと redmine-cli の偽物として働く）。実際のサーバーへは接続せず、要求を記録する（受け入れ条件 25）。

`TracingTransport` と同じく、応答の前に `http11.send_request_headers.complete` の trace を呼ぶので、`on_send` が呼ばれる。
`rules` に `(条件, 動作)` を足すと、最初に条件へ合った 1 件の要求だけ動作が応答を決める（`apply_then_timeout` は書き込みを反映して無応答にする）。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any, Optional
from urllib.parse import parse_qs

import httpcore
import httpx
import redmine_cli_fake

STAMP = "2026-12-09T00:00:00Z"
# `updated_on` が受ける日時の形。Redmine は時差の付いた形を 422 で拒む（#7154）
_ACCEPTED_TIME = re.compile(r">=\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2}Z)?")
_IDS = ("tracker_id", "priority_id", "assigned_to_id", "category_id")
_PLAIN = ("start_date", "due_date", "estimated_hours", "done_ratio")
_SHOWN = (*_PLAIN, "closed_on")
STATUSES = {1: ("新規", False), 2: ("再開", False), 5: ("完了", True), 6: ("却下", True)}


class FakeRedmine(httpx.BaseTransport):
    """チケットと履歴を持つ偽物。`user` はキーの利用者の ID。"""

    def __init__(self, user: int = 7, with_is_closed: bool = True) -> None:
        self.user = user
        self.with_is_closed = with_is_closed
        self.issues: dict[int, dict[str, Any]] = {}
        self.requests: list[tuple[str, str, dict[str, list[str]], Any]] = []
        self.rules: list[tuple[Callable[[httpx.Request], bool], Callable[[httpx.Request], httpx.Response]]] = []
        self.ignore_status = False
        self.next_id = 100
        self.journal_id = 0
        self.hide_custom = False
        self.force_closed: Optional[bool] = None
        # プロジェクトで使えるバージョン（`/projects/<識別子>/versions.json` の `versions`）
        self.versions: list[dict[str, Any]] = []
        # 子プロジェクトの ID → 親プロジェクトの ID
        self.parents: dict[int, int] = {}

    # --- 状態の用意 ---

    def add(
        self, number: int, subject: str = "題", description: str = "", status: int = 1, author: Optional[int] = None, **over: Any
    ) -> dict[str, Any]:
        issue = {
            "id": number,
            "subject": subject,
            "description": description,
            "status_id": status,
            "project_id": 9,
            "author": self.user if author is None else author,
            "created_on": STAMP,
            "closed_on": None,
            "journals": [],
            "parent": None,
            "fixed_version": None,
            "custom_fields": {},
        }
        issue.update(over)
        self.issues[number] = issue
        return issue

    def human_edit(self, number: int, description: str, user: int = 8) -> None:
        """人が画面で本文を変えた履歴を足す。"""
        self._set_description(self.issues[number], description, user)

    def _journal(self, issue: dict[str, Any], user: int, notes: str = "", details: Optional[list[dict[str, Any]]] = None) -> None:
        self.journal_id += 1
        issue["journals"].append(
            {"id": self.journal_id, "user": {"id": user}, "created_on": STAMP, "notes": notes, "details": details or []}
        )

    def _set_description(self, issue: dict[str, Any], text: str, user: int) -> None:
        detail = {"property": "attr", "name": "description", "old_value": issue["description"], "new_value": text}
        issue["description"] = text
        self._journal(issue, user, "", [detail])

    # --- 要求の処理 ---

    def __call__(self, argv: list[str], stdin: Optional[bytes], seconds: float) -> tuple[int, bytes, bytes]:
        """redmine-cli の偽物として呼ばれる（`Client(runner=fake)`）。"""
        return redmine_cli_fake.run_via(self, argv, stdin, seconds)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        found = next((i for i, (match, _) in enumerate(self.rules) if match(request)), None)
        action = self.rules.pop(found)[1] if found is not None else None
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, request.url.path, parse_qs(request.url.query.decode()), body))
        if action is not None and getattr(action, "pre_header", False):
            return action(request)
        trace = request.extensions.get("trace")
        if trace is not None:
            trace("http11.send_request_headers.started", {"request": httpcore.Request(request.method.encode(), str(request.url))})
            trace("http11.send_request_headers.complete", {"return_value": None})
        return action(request) if action is not None else self.route(request, body)

    def count(self, method: str, pattern: str) -> int:
        return sum(1 for m, path, _, _ in self.requests if m == method and re.fullmatch(pattern, path))

    def route(self, request: httpx.Request, body: Any) -> httpx.Response:
        path, method = request.url.path, request.method
        query = parse_qs(request.url.query.decode())
        if path == "/users/current.json":
            return _ok({"user": {"id": self.user}})
        if path == "/issue_statuses.json":
            return _ok({"issue_statuses": [{"id": i, "name": n, "is_closed": c} for i, (n, c) in STATUSES.items()]})
        if re.fullmatch(r"/projects/[\w-]+/versions\.json", path):
            return _ok({"versions": self.versions})
        found = re.fullmatch(r"/projects/([\w-]+)\.json", path)
        if found:
            return _ok({"project": {"id": 9, "identifier": found.group(1)}})
        if re.fullmatch(r"/projects/[\w-]+/search\.json", path):
            return self._search(path.split("/")[2], query)
        if path == "/issues.json" and method == "GET":
            return self._list(query)
        if path == "/issues.json" and method == "POST":
            return self._create(body["issue"])
        found = re.fullmatch(r"/issues/(\d+)\.json", path)
        if found and found.group(1) and int(found.group(1)) in self.issues:
            issue = self.issues[int(found.group(1))]
            if method == "GET":
                return _ok({"issue": self.render(issue)})
            if method == "PUT":
                return self._update(issue, body["issue"])
        return httpx.Response(404, json={})

    def render(self, issue: dict[str, Any]) -> dict[str, Any]:
        name, closed = STATUSES[issue["status_id"]]
        status: dict[str, Any] = {"id": issue["status_id"], "name": name}
        if self.with_is_closed:
            status["is_closed"] = closed if self.force_closed is None else self.force_closed
        out: dict[str, Any] = {
            "id": issue["id"],
            "subject": issue["subject"],
            "description": issue["description"],
            "status": status,
            "project": {"id": issue["project_id"], "name": "P"},
            "author": {"id": issue["author"], "name": "作者"},
            "created_on": issue["created_on"],
            "updated_on": issue.get("updated_on", STAMP),
            "closed_on": issue.get("closed_on"),
            "journals": issue["journals"],
        }
        for key in _IDS:
            if issue.get(key) is not None:
                out[key.removesuffix("_id")] = {"id": issue[key], "name": issue.get(key.removesuffix("_id") + "_name", "x")}
        for key in _SHOWN:
            if key in issue:
                out[key] = issue[key]
        if issue["parent"] is not None:
            out["parent"] = {"id": issue["parent"]}
        if issue["fixed_version"] is not None:
            out["fixed_version"] = {"id": issue["fixed_version"], "name": issue.get("fixed_version_name", "v")}
        if issue["custom_fields"] and not self.hide_custom:
            out["custom_fields"] = [{"id": k, "name": f"c{k}", "value": v} for k, v in issue["custom_fields"].items()]
        return out

    def _list(self, query: dict[str, list[str]]) -> httpx.Response:
        rows = sorted(self.issues.values(), key=lambda i: -i["id"])
        if "author_id" in query:
            rows = [i for i in rows if i["author"] == int(query["author_id"][0])]
        if "project_id" in query:
            rows = self._in_project(rows, query["project_id"][0], query.get("subproject_id") != ["!*"])
        if "updated_on" in query:
            if _ACCEPTED_TIME.fullmatch(query["updated_on"][0]) is None:
                return httpx.Response(422, json={"errors": ["更新日 は不正な値です"]})
            rows = [i for i in rows if i.get("updated_on", STAMP) >= query["updated_on"][0].removeprefix(">=")]
        if "issue_id" in query:
            wanted = {int(x) for x in query["issue_id"][0].split(",")}
            rows = [i for i in rows if i["id"] in wanted]
        if "parent_id" in query:
            rows = [i for i in rows if i["parent"] == int(query["parent_id"][0])]
        # `status_id` は `open`・`closed` を絞る（無指定と `*` は絞らない）
        want = query.get("status_id", ["*"])[0]
        if want in ("open", "closed"):
            rows = [i for i in rows if STATUSES[i["status_id"]][1] == (want == "closed")]
        if "closed_on" in query:
            since = query["closed_on"][0].removeprefix(">=")
            rows = [i for i in rows if i.get("closed_on") is not None and i["closed_on"] >= since]
        limit, offset = int(query.get("limit", ["25"])[0]), int(query.get("offset", ["0"])[0])
        page = rows[offset : offset + limit]
        return _ok(
            {"issues": [self.render({**i, "journals": []}) for i in page], "total_count": len(rows), "offset": offset, "limit": limit}
        )

    def _in_project(self, rows: list[dict[str, Any]], project: str, descend: bool) -> list[dict[str, Any]]:
        """プロジェクト（ID か識別子。識別子はどれも 9）のチケット。`descend` なら子プロジェクトのものも。"""
        wanted = {int(project) if project.isdigit() else 9}
        while descend and (more := {c for c, p in self.parents.items() if p in wanted} - wanted):
            wanted |= more
        return [i for i in rows if i["project_id"] in wanted]

    def _search(self, project: str, query: dict[str, list[str]]) -> httpx.Response:
        """題・本文・注記に語を含むチケット。`open_issues` があれば（値によらず）開いたチケットだけにする（Redmine と同じ）。"""
        word = query["q"][0]
        rows = [
            i for i in self.issues.values() if word in "\n".join((i["subject"], i["description"], *(j["notes"] for j in i["journals"])))
        ]
        rows = self._in_project(rows, project, query.get("scope") == ["subprojects"])
        if "open_issues" in query:
            rows = [i for i in rows if not STATUSES[i["status_id"]][1]]
        limit, offset = int(query["limit"][0]), int(query["offset"][0])
        found = [
            {
                "id": i["id"],
                "title": f"バグ #{i['id']}: {i['subject']}",
                "type": "issue-closed" if STATUSES[i["status_id"]][1] else "issue",
                "description": i["description"],
            }
            for i in rows[offset : offset + limit]
        ]
        return _ok({"results": found, "total_count": len(rows), "offset": offset, "limit": limit})

    def _create(self, fields: dict[str, Any]) -> httpx.Response:
        self.next_id += 1
        issue = self.add(self.next_id, fields.get("subject", ""), fields.get("description", ""))
        self._apply(issue, {k: v for k, v in fields.items() if k not in ("subject", "description", "project_id")}, record=False)
        return httpx.Response(201, json={"issue": self.render(issue)})

    def _update(self, issue: dict[str, Any], fields: dict[str, Any]) -> httpx.Response:
        if "description" in fields:
            self._set_description(issue, fields["description"], self.user)
        self._apply(issue, {k: v for k, v in fields.items() if k != "description"}, record=True)
        return httpx.Response(204)

    def _apply(self, issue: dict[str, Any], fields: dict[str, Any], record: bool) -> None:
        for key, value in fields.items():
            if key == "status_id" and not self.ignore_status:
                issue["status_id"] = int(value)
                if STATUSES[int(value)][1]:
                    issue["closed_on"] = STAMP
            elif key == "parent_issue_id":
                issue["parent"] = int(value) if value != "" else None
            elif key == "fixed_version_id":
                issue["fixed_version"] = int(value) if value != "" else None
            elif key == "custom_fields":
                issue["custom_fields"].update({int(f["id"]): f["value"] for f in value})
            elif key == "subject":
                issue["subject"] = value
            elif key in _IDS:
                issue[key] = int(value) if value != "" else None
            elif key in _PLAIN:
                issue[key] = value
        if record and "notes" in fields:
            self._journal(issue, self.user, fields["notes"])


def _ok(doc: Any) -> httpx.Response:
    return httpx.Response(200, json=doc)


def apply_then_timeout(fake: FakeRedmine) -> Callable[[httpx.Request], httpx.Response]:
    """書き込みを反映してから、ヘッダーを書き終えた後の無応答（時間切れ）にする動作。"""

    def act(request: httpx.Request) -> httpx.Response:
        fake.route(request, json.loads(request.content))
        raise httpx.ReadTimeout("lost", request=request)

    return act


def status(code: int) -> Callable[[httpx.Request], httpx.Response]:
    """反映せずに状態 `code` を返す動作。"""
    return lambda request: httpx.Response(code, json={"errors": ["拒否された"]} if code == 422 else {})


def connect_error(request: httpx.Request) -> httpx.Response:
    """ヘッダーを書く前の接続の失敗。"""
    raise httpx.ConnectError("down", request=request)


connect_error.pre_header = True  # type: ignore[attr-defined]
