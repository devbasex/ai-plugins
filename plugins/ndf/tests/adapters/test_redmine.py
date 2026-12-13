"""Redmine のアダプター（`adapters/redmine.py`）と `http.request_json` の `strict_json` のテスト（#5418 の Task 3）。

受け入れ条件 1（制御文字を含む本文を読める）・3（状態ごとの停止理由）・25（接続はテストで差し替え、実際のサーバーへ出ない）を縛る。
転送は `TracingTransport`（`on_send` を呼ぶ trace を出す）で、実際の Redmine には接続しない。
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from ndf.adapters import http, redmine, run_log

from ._http_helpers import TracingTransport

URL = "https://redmine.example.test"
KEY = "fake-redmine-key-0123456789"
NO_HOOKS = http.SendHooks()


def _client(handler, key: str | None = KEY) -> tuple[redmine.Client, TracingTransport]:
    transport = TracingTransport(handler)
    return redmine.Client(URL, key=key, transport=transport), transport


def _json(status: int, body: Any, **kw: Any) -> httpx.Response:
    return httpx.Response(status, json=body, **kw)


def _raw_issue(**over: Any) -> dict[str, Any]:
    issue = {
        "id": 5,
        "subject": "題",
        "description": "本文\r\n2 行目",
        "status": {"id": 1, "name": "新規", "is_closed": False},
        "tracker": {"id": 2, "name": "機能"},
        "priority": {"id": 3, "name": "通常"},
        "author": {"id": 7, "name": "作者"},
        "project": {"id": 9, "name": "P"},
        "created_on": "2026-12-01T00:00:00Z",
        "updated_on": "2026-12-02T00:00:00Z",
    }
    issue.update(over)
    return issue


@pytest.fixture(autouse=True)
def _reset_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(redmine, "_held", None)
    monkeypatch.setattr(run_log, "_extra_secrets", [])


# --- request_json の strict_json ---


def _serve_body(raw: bytes) -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: httpx.Response(200, content=raw))


def test_request_json_reads_control_chars_when_not_strict() -> None:
    raw = b'{"issue": {"description": "a\x01b"}}'
    options = http.RequestOptions(transport=_serve_body(raw), strict_json=False)
    status, data = http.request_json("GET", URL + "/x", {}, 5, options)
    assert (status, data) == (200, {"issue": {"description": "a\x01b"}})


def test_request_json_rejects_control_chars_by_default() -> None:
    raw = b'{"issue": {"description": "a\x01b"}}'
    status, data = http.request_json("GET", URL + "/x", {}, 5, http.RequestOptions(transport=_serve_body(raw)))
    assert (status, data) == (200, None)


# --- take_key / held_key ---


def test_take_key_removes_from_environment_and_masks() -> None:
    env = {"REDMINE_API_KEY": KEY, "OTHER": "x"}
    redmine.take_key(env)
    assert env == {"OTHER": "x"}
    assert redmine.held_key() == KEY
    assert KEY in run_log.secret_values()


@pytest.mark.parametrize("env", [{}, {"REDMINE_API_KEY": ""}])
def test_take_key_ignores_absent_or_empty(env: dict[str, str]) -> None:
    redmine.take_key(env)
    assert redmine.held_key() is None
    assert "REDMINE_API_KEY" not in env


# --- Client.ticket ---


def test_ticket_converts_subject_description_and_notes() -> None:
    issue = _raw_issue(
        journals=[
            {"id": 11, "user": {"id": 7, "name": "a"}, "notes": "注記\r\n二行", "created_on": "t", "details": []},
            {
                "id": 12,
                "user": {"id": 7, "name": "a"},
                "notes": "",
                "created_on": "t",
                "details": [{"property": "attr", "name": "status_id", "old_value": "1", "new_value": "2"}],
            },
        ]
    )
    client, transport = _client(lambda request: _json(200, {"issue": issue}))
    got = client.ticket(5)
    assert got["number"] == 5
    assert got["subject"] == "題"
    assert got["description"] == "本文\n2 行目"
    assert got["notes"] == ["注記\n二行"]
    assert got["last_journal_id"] == 12
    assert got["status_id"] == 1 and got["status_name"] == "新規" and got["is_closed"] is False
    assert got["author_id"] == 7 and got["author_name"] == "作者"
    request = transport.seen[0]
    assert request.method == "GET" and request.url.path == "/issues/5.json"
    assert request.url.params["include"] == "journals"
    assert request.headers["X-Redmine-API-Key"] == KEY


def test_ticket_without_journals_omits_include() -> None:
    client, transport = _client(lambda request: _json(200, {"issue": _raw_issue()}))
    client.ticket(5, journals=False)
    assert "include" not in transport.seen[0].url.params


def test_ticket_reads_raw_control_characters_in_body() -> None:
    raw = b'{"issue": {"id": 5, "subject": "s", "description": "a\x01b\\r\\nc"}}'
    client, _ = _client(lambda request: httpx.Response(200, content=raw))
    got = client.ticket(5)
    assert got["description"] == "a\x01b\nc"


def test_ticket_missing_fields_become_none_not_false() -> None:
    issue = {"id": 5, "subject": "s", "status": {"id": 1, "name": "新規"}}
    client, _ = _client(lambda request: _json(200, {"issue": issue}))
    got = client.ticket(5)
    assert got["is_closed"] is None
    assert got["description"] == ""
    assert got["notes"] == [] and got["journals"] == [] and got["last_journal_id"] == 0
    assert got["parent_id"] is None and got["fixed_version_id"] is None and got["fixed_version_name"] is None
    assert got["author_id"] == 0 and got["author_name"] == ""
    assert got["custom_fields"] == {}


@pytest.mark.parametrize(
    ("status", "kind"),
    [(401, "auth"), (403, "forbidden"), (404, "not_found"), (301, "redirect"), (302, "redirect"), (500, "server"), (503, "server")],
)
def test_ticket_failure_kinds(status: int, kind: str) -> None:
    client, _ = _client(lambda request: httpx.Response(status))
    with pytest.raises(redmine.RedmineError) as info:
        client.ticket(5)
    assert info.value.kind == kind
    assert info.value.status == status


def test_ticket_failure_messages_name_the_cause() -> None:
    def fail(status: int) -> str:
        client, _ = _client(lambda request: httpx.Response(status))
        with pytest.raises(redmine.RedmineError) as info:
            client.ticket(42)
        return str(info.value)

    assert "401" in fail(401) and "REDMINE_API_KEY" in fail(401)
    assert "403" in fail(403) and "#42" in fail(403)
    assert "404" in fail(404) and "#42" in fail(404)
    assert KEY not in fail(401)


def test_ticket_unreadable_body_is_bad_body() -> None:
    client, _ = _client(lambda request: httpx.Response(200, content=b"<html>"))
    with pytest.raises(redmine.RedmineError) as info:
        client.ticket(5)
    assert info.value.kind == "bad_body"


def test_ticket_no_response_is_connect_when_nothing_was_sent() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    transport = httpx.MockTransport(refuse)  # trace を出さない = ヘッダーを書き終えていない
    client = redmine.Client(URL, key=KEY, transport=transport)
    with pytest.raises(redmine.RedmineError) as info:
        client.ticket(5)
    assert info.value.kind == "connect"
    assert info.value.sent is False


def test_ticket_no_response_after_send_is_timeout() -> None:
    def lost(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    client, _ = _client(lost)
    with pytest.raises(redmine.RedmineError) as info:
        client.ticket(5)
    assert info.value.kind == "timeout"
    assert info.value.sent is True
    assert "秒" in str(info.value)


def test_request_json_body_over_max_bytes_is_distinct_from_timeout() -> None:
    options = http.RequestOptions(transport=_serve_body(b'{"a": "' + b"x" * 64 + b'"}'), max_bytes=16)
    assert http.request_json("GET", URL + "/x", {}, 5, options) == (http.BODY_TOO_LARGE, None)


def test_ticket_body_over_limit_is_too_large_not_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    real = redmine.limits.value
    monkeypatch.setattr(redmine.limits, "value", lambda name, key: 64 if key == "max_bytes" else real(name, key))
    journals = [{"id": i, "user": {"id": 7}, "notes": "長い注記" * 10, "created_on": "t", "details": []} for i in range(5)]
    client, _ = _client(lambda request: _json(200, {"issue": _raw_issue(journals=journals)}))
    with pytest.raises(redmine.RedmineError) as info:
        client.ticket(5)
    assert info.value.kind == "too_large"
    assert info.value.sent is True


def test_no_key_does_not_send() -> None:
    client, transport = _client(lambda request: _json(200, {"issue": _raw_issue()}), key=None)
    with pytest.raises(redmine.RedmineError) as info:
        client.ticket(5)
    assert info.value.kind == "no_key"
    assert transport.seen == []


def test_key_falls_back_to_held_key() -> None:
    redmine.take_key({"REDMINE_API_KEY": KEY})
    client, transport = _client(lambda request: _json(200, {"issue": _raw_issue()}), key=None)
    client.ticket(5)
    assert transport.seen[0].headers["X-Redmine-API-Key"] == KEY


# --- to_ticket ---


def test_to_ticket_relations_and_custom_fields() -> None:
    raw = _raw_issue(
        parent={"id": 3},
        fixed_version={"id": 4, "name": "v1"},
        assigned_to={"id": 8, "name": "担当"},
        category={"id": 6, "name": "c"},
        start_date="2026-12-01",
        due_date="2026-12-10",
        estimated_hours=2.5,
        done_ratio=30,
        closed_on="2026-12-09T00:00:00Z",
        custom_fields=[{"id": 1, "name": "a", "value": "x"}, {"id": 2, "name": "b", "multiple": True, "value": ["p", "q"]}],
    )
    got = redmine.to_ticket(raw)
    assert got["parent_id"] == 3
    assert got["fixed_version_id"] == 4 and got["fixed_version_name"] == "v1"
    assert got["assigned_to_id"] == 8 and got["category_id"] == 6 and got["project_id"] == 9
    assert got["tracker_id"] == 2 and got["tracker_name"] == "機能" and got["priority_id"] == 3 and got["priority_name"] == "通常"
    assert (got["start_date"], got["due_date"], got["estimated_hours"], got["done_ratio"]) == ("2026-12-01", "2026-12-10", 2.5, 30)
    assert got["closed_on"] == "2026-12-09T00:00:00Z"
    assert got["custom_fields"] == {1: "x", 2: ["p", "q"]}
    assert got["created_on"] == "2026-12-01T00:00:00Z"


def test_to_ticket_journal_details_normalize_description_newlines() -> None:
    raw = _raw_issue(
        journals=[
            {
                "id": 1,
                "user": {"id": 7, "name": "a"},
                "notes": "",
                "created_on": "t",
                "details": [{"property": "attr", "name": "description", "old_value": "a\r\nb", "new_value": "c\rd"}],
            }
        ]
    )
    detail = redmine.to_ticket(raw)["journals"][0]["details"][0]
    assert detail == {"property": "attr", "name": "description", "old_value": "a\nb", "new_value": "c\nd"}


def test_to_ticket_list_item_keeps_number() -> None:
    assert redmine.to_ticket({"id": "12", "subject": "s"})["number"] == 12


def test_to_version() -> None:
    raw = {"id": 4, "name": "v1", "project": {"id": 9, "name": "P"}, "sharing": "descendants", "status": "open", "extra": 1}
    assert redmine.to_version(raw) == {"id": 4, "name": "v1", "project_id": 9, "sharing": "descendants", "status": "open"}


# --- 一覧 ---


def _pages(total: int):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        offset = int(request.url.params["offset"])
        limit = int(request.url.params["limit"])
        issues = [{"id": n, "subject": f"s{n}"} for n in range(offset + 1, min(offset + limit, total) + 1)]
        return _json(200, {"issues": issues, "total_count": total, "offset": offset, "limit": limit})

    return handler, seen


def test_tickets_reads_all_pages() -> None:
    handler, seen = _pages(250)
    client, _ = _client(handler)
    got = list(client.tickets({"status_id": "*"}))
    assert [t["number"] for t in got] == list(range(1, 251))
    assert [r.url.params["offset"] for r in seen] == ["0", "100", "200"]
    assert all(r.url.params["status_id"] == "*" and r.url.params["limit"] == "100" for r in seen)


def test_tickets_exactly_one_page() -> None:
    handler, seen = _pages(100)
    client, _ = _client(handler)
    assert len(list(client.tickets({}))) == 100
    assert len(seen) == 1


def test_tickets_too_many_pages() -> None:
    handler, _ = _pages(250)
    client, _ = _client(handler)
    with pytest.raises(redmine.RedmineError) as info:
        list(client.tickets({}, max_pages=2))
    assert info.value.kind == "too_many"


# --- 検索 ---


def _search_handler(total: int, seen: list[httpx.Request]):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        offset = int(request.url.params["offset"])
        limit = int(request.url.params["limit"])
        results = [
            {"id": n, "title": f"#{n}: t{n}", "type": "issue-closed" if n % 2 == 0 else "issue", "description": f"d{n}"}
            for n in range(offset + 1, min(offset + limit, total) + 1)
        ]
        return _json(200, {"results": results, "total_count": total, "offset": offset, "limit": limit})

    return handler


def test_search_reads_open_and_closed_without_open_issues_param() -> None:
    seen: list[httpx.Request] = []
    client, _ = _client(_search_handler(250, seen))
    result = client.search("proj-a", "重複 語", max_pages=5)
    assert result.complete is True
    assert len(result.results) == 250
    assert result.results[0]["number"] == 1 and result.results[0]["closed"] is False
    assert result.results[1]["closed"] is True
    assert [r.url.params["offset"] for r in seen] == ["0", "100", "200"]
    for request in seen:
        assert request.url.path == "/projects/proj-a/search.json"
        assert "open_issues" not in request.url.params
        assert request.url.params["issues"] == "1" and request.url.params["q"] == "重複 語"


def test_search_adds_subprojects_scope_only_when_asked() -> None:
    seen: list[httpx.Request] = []
    client, _ = _client(_search_handler(1, seen))
    client.search("proj-a", "w", max_pages=1)
    client.search("proj-a", "w", max_pages=1, subprojects=True)
    assert "scope" not in seen[0].url.params
    assert seen[1].url.params["scope"] == "subprojects"


def test_search_incomplete_when_pages_exceeded() -> None:
    seen: list[httpx.Request] = []
    client, _ = _client(_search_handler(250, seen))
    result = client.search("proj-a", "w", max_pages=2)
    assert result.complete is False
    assert len(result.results) == 200


def test_search_rejects_unsafe_project_identifier() -> None:
    client, transport = _client(_search_handler(1, []))
    with pytest.raises(redmine.RedmineError) as info:
        client.search("../x", "w", max_pages=1)
    assert info.value.kind == "bad_project"
    assert transport.seen == []


# --- そのほかの読み取り ---


def test_versions_project_id_current_user_statuses() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/projects/p1/versions.json":
            return _json(200, {"versions": [{"id": 4, "name": "v1", "project": {"id": 9}, "sharing": "none", "status": "open"}]})
        if path == "/projects/p1.json":
            return _json(200, {"project": {"id": 9, "identifier": "p1"}})
        if path == "/projects/gone.json":
            return httpx.Response(404)
        if path == "/users/current.json":
            return _json(200, {"user": {"id": 77}})
        if path == "/issue_statuses.json":
            return _json(200, {"issue_statuses": [{"id": 1, "name": "新規"}, {"id": 5, "name": "終了", "is_closed": True}]})
        raise AssertionError(path)

    client, _ = _client(handler)
    assert client.versions("p1")[0]["name"] == "v1"
    assert client.project_id("p1") == 9
    assert client.project_id("gone") is None
    assert client.current_user() == 77
    assert client.statuses() == {1: False, 5: True}


# --- 書き込み ---


def test_create_sends_issue_wrapper_and_returns_number() -> None:
    sent: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request.content)
        return _json(201, {"issue": {"id": 31}})

    client, transport = _client(handler)
    marks: list[str] = []
    reply = client.create({"project_id": 9, "subject": "題"}, http.SendHooks(on_send=lambda: marks.append("sent")))
    assert reply.number == 31 and reply.status == 201
    assert json.loads(sent[0]) == {"issue": {"project_id": 9, "subject": "題"}}
    request = transport.seen[0]
    assert request.method == "POST" and request.url.path == "/issues.json"
    assert marks == ["sent"]
    assert request.headers["X-Redmine-API-Key"] == KEY
    assert KEY.encode() not in sent[0]


def test_update_sends_put_and_accepts_204() -> None:
    client, transport = _client(lambda request: httpx.Response(204))
    reply = client.update(5, {"notes": "n"}, NO_HOOKS)
    assert reply.status == 204 and reply.number == 5
    request = transport.seen[0]
    assert request.method == "PUT" and request.url.path == "/issues/5.json"
    assert json.loads(request.content) == {"issue": {"notes": "n"}}


def test_create_rejected_422_carries_errors() -> None:
    client, _ = _client(lambda request: _json(422, {"errors": ["期日を入力してください", "題名を入力してください"]}))
    with pytest.raises(redmine.RedmineError) as info:
        client.create({"subject": ""}, NO_HOOKS)
    err = info.value
    assert err.kind == "rejected" and err.status == 422
    assert err.errors == ("期日を入力してください", "題名を入力してください")
    assert "期日を入力してください" in str(err)


def test_update_rejected_422_without_errors_still_rejected() -> None:
    client, _ = _client(lambda request: httpx.Response(422))
    with pytest.raises(redmine.RedmineError) as info:
        client.update(5, {"x": 1}, NO_HOOKS)
    assert info.value.kind == "rejected" and info.value.errors == ()


def test_create_201_without_id_is_no_id() -> None:
    client, _ = _client(lambda request: _json(201, {"issue": {}}))
    with pytest.raises(redmine.RedmineError) as info:
        client.create({"subject": "s"}, NO_HOOKS)
    assert info.value.kind == "no_id"
    assert info.value.sent is True


def test_create_server_error_after_send() -> None:
    client, _ = _client(lambda request: httpx.Response(502))
    with pytest.raises(redmine.RedmineError) as info:
        client.create({"subject": "s"}, NO_HOOKS)
    assert info.value.kind == "server" and info.value.status == 502 and info.value.sent is True


def test_write_no_response_after_on_send_is_timeout_with_sent() -> None:
    def lost(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadError("reset")

    client, _ = _client(lost)
    marks: list[str] = []
    with pytest.raises(redmine.RedmineError) as info:
        client.update(5, {"notes": "n"}, http.SendHooks(on_send=lambda: marks.append("sent")))
    assert info.value.kind == "timeout" and info.value.sent is True
    assert marks == ["sent"]


def test_write_on_start_veto_does_not_send() -> None:
    client, transport = _client(lambda request: httpx.Response(204))
    with pytest.raises(redmine.RedmineError) as info:
        client.update(5, {"notes": "n"}, http.SendHooks(on_start=lambda: "停止中"))
    assert info.value.kind == "blocked"
    assert "停止中" in str(info.value)
    assert info.value.sent is False


def test_write_without_key_does_not_send() -> None:
    client, transport = _client(lambda request: httpx.Response(204), key=None)
    with pytest.raises(redmine.RedmineError) as info:
        client.create({"subject": "s"}, NO_HOOKS)
    assert info.value.kind == "no_key" and transport.seen == []


def test_redirect_is_not_followed_and_key_not_forwarded() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "redmine.example.test":
            return httpx.Response(302, headers={"Location": "https://other.example.test/issues/5.json"})
        raise AssertionError("転送先へ送った")

    client, transport = _client(handler)
    with pytest.raises(redmine.RedmineError) as info:
        client.ticket(5)
    assert info.value.kind == "redirect"
    assert len(transport.seen) == 1
