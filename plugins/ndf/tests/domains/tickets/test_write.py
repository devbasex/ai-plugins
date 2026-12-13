"""チケットの書き込みと読み直し（`domains/tickets/write.py`。#5418 の Task 4）。

受け入れ条件 3・11・12・13・16・17・22 のうち、書き込みの部分を縛る。転送は状態を持つ偽の Redmine（`fake_redmine`）で、実際のサーバーへは
接続せず、本物の時間を待たない。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import fake_redmine
import httpx
import pytest
from filelock import FileLock
from tickets_world import World

from ndf.core import issue_body
from ndf.core.tracker import ConfigError, Ticket, WriteError
from ndf.domains.tickets import read, write

ORIGIN = "retro:42"
CREATE = {"subject": "題", "description": "本文"}


def _rows(world: World) -> list[dict[str, Any]]:
    path = world.ctx.state / "writes.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("{")] if path.exists() else []


def _phases(world: World) -> list[str]:
    return [r["phase"] for r in _rows(world)]


def _drafts(world: World) -> list[str]:
    return write.drafts_of(world.ctx)


def _notes(world: World, number: int) -> list[str]:
    return [j["notes"] for j in world.fake.issues[number]["journals"] if j["notes"]]


def _posts(world: World) -> int:
    return world.fake.count("POST", r"/issues\.json")


def _searches(world: World) -> int:
    return world.fake.count("GET", r"/issues\.json")


def _timeout_after_apply(world: World, method: str) -> None:
    world.fake.rules.append((lambda r: r.method == method, fake_redmine.apply_then_timeout(world.fake)))


def _lost(world: World, method: str) -> None:
    def lose(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("lost", request=request)

    world.fake.rules.append((lambda r: r.method == method, lose))


# --- 許可の表 ---


@pytest.mark.parametrize(
    "name",
    [
        "is_private",
        "deleted_attachment_ids",
        "project_id",
        "status_id",
        "notes",
        "subject",
        "description",
        "parent_issue_id",
        "uploads",
        "lock_version",
    ],
)
def test_forbidden_fields_are_refused_on_every_route(world: World, name: str) -> None:
    world.fake.add(5)
    with pytest.raises(WriteError) as caught:
        write.allowed_fields("create", {name: 1}, "--field")
    assert caught.value.kind == "field" and name in str(caught.value) and "--field" in str(caught.value)
    with pytest.raises(WriteError):
        write.create(world.ctx, CREATE, ORIGIN, extra={name: 1})
    with pytest.raises(WriteError):
        write.set_status(world.ctx, 5, "done", ORIGIN, opts=write.StatusOpts(fields={name: 1}))
    if name not in write.CONTENT:
        with pytest.raises(WriteError):
            write.create(world.ctx, {**CREATE, name: 1}, ORIGIN)
    assert world.fake.count("POST", r"/issues\.json") == 0 and world.fake.count("PUT", r".*") == 0


def test_status_fields_exclude_tracker_and_note_takes_none(world: World) -> None:
    write.allowed_fields("create", {"tracker_id": 2}, "--field")
    with pytest.raises(WriteError):
        write.allowed_fields("status", {"tracker_id": 2}, "--field")
    with pytest.raises(WriteError):
        write.allowed_fields("note", {"priority_id": 2}, "--field")
    assert write.allowed_fields("status", {"priority_id": 2}, "--field") == {"priority_id": 2}


# --- 識別子 ---


def test_ident_is_stable_and_ignores_content(world: World) -> None:
    a = write.ident_of(world.ctx, "5", "note", ORIGIN)
    assert a == write.ident_of(world.ctx, "5", "note", ORIGIN) and len(a) == 16
    assert a != write.ident_of(world.ctx, "6", "note", ORIGIN) != write.ident_of(world.ctx, "5", "note", "retro:43")


# --- 起票 ---


def test_first_create_does_not_search_and_confirms(world: World) -> None:
    result = write.create(world.ctx, CREATE, ORIGIN, extra={"priority_id": 3})
    assert result.number == 101 and _searches(world) == 0 and _posts(world) == 1
    assert _phases(world) == ["sending", "unconfirmed", "applied"]
    assert world.fake.issues[101]["description"].endswith(issue_body.id_line(result.ident or "") + "\n")
    assert _drafts(world) == []


def test_create_again_after_applied_does_not_post(world: World) -> None:
    first = write.create(world.ctx, CREATE, ORIGIN)
    again = write.create(world.ctx, CREATE, ORIGIN)
    assert again.number == first.number and again.sent is False and _posts(world) == 1


def test_lost_response_retry_finds_it_and_stays_one_issue(world: World) -> None:
    _timeout_after_apply(world, "POST")
    with pytest.raises(WriteError) as caught:
        write.create(world.ctx, CREATE, ORIGIN)
    assert caught.value.kind == "timeout" and _phases(world)[-1] == "unknown" and len(_drafts(world)) == 1
    again = write.create(world.ctx, CREATE, ORIGIN)
    assert again.number == 101 and len([i for i in world.fake.issues if i > 100]) == 1 and _posts(world) == 1
    assert _phases(world)[-1] == "applied" and _drafts(world) == [] and _searches(world) == 1


def test_not_found_stops_without_sending_until_resend(world: World) -> None:
    _lost(world, "POST")
    with pytest.raises(WriteError):
        write.create(world.ctx, CREATE, ORIGIN)
    with pytest.raises(WriteError) as caught:
        write.create(world.ctx, CREATE, ORIGIN)
    assert caught.value.kind == "unknown" and "--resend" in str(caught.value) and _posts(world) == 1 and len(_drafts(world)) == 1
    resent = write.create(world.ctx, CREATE, ORIGIN, resend=True)
    assert resent.number == 101 and _posts(world) == 2


def test_changed_key_user_does_not_resend_even_with_resend(world: World) -> None:
    _lost(world, "POST")
    with pytest.raises(WriteError):
        write.create(world.ctx, CREATE, ORIGIN)
    world.fake.user = 8
    read.reset_cache()
    with pytest.raises(WriteError) as caught:
        write.create(world.ctx, CREATE, ORIGIN, resend=True)
    assert caught.value.kind == "unknown" and _posts(world) == 1


def test_search_that_cannot_finish_in_five_pages_stops(world: World) -> None:
    _lost(world, "POST")
    with pytest.raises(WriteError):
        write.create(world.ctx, CREATE, ORIGIN)
    for n in range(1, 602):
        world.fake.add(1000 + n, description="別の本文")
    with pytest.raises(WriteError) as caught:
        write.create(world.ctx, CREATE, ORIGIN, resend=True)
    assert caught.value.kind == "unknown" and _posts(world) == 1
    assert world.fake.count("GET", r"/issues\.json") == 5


def test_422_keeps_a_draft_and_fabricates_nothing(world: World) -> None:
    world.fake.rules.append((lambda r: r.method == "POST", fake_redmine.status(422)))
    with pytest.raises(WriteError) as caught:
        write.create(world.ctx, CREATE, ORIGIN, extra={"priority_id": 3})
    assert caught.value.kind == "rejected" and caught.value.errors == ("拒否された",) and caught.value.ident in _drafts(world)
    assert [i for i in world.fake.issues] == [] and _phases(world)[-1] == "failed"
    draft = write.load_draft(world.ctx, caught.value.ident or "")
    assert draft["fields"] == CREATE and draft["extra"] == {"priority_id": 3}


@pytest.mark.parametrize(
    "action",
    [fake_redmine.connect_error, fake_redmine.status(401), fake_redmine.status(403), fake_redmine.status(404), fake_redmine.status(500)],
)
@pytest.mark.parametrize("op", ["create", "note"])
def test_every_stop_keeps_a_draft(world: World, action: Any, op: str) -> None:
    world.fake.add(5)
    world.fake.rules.append((lambda r: r.method in ("POST", "PUT"), action))
    with pytest.raises(WriteError):
        write.create(world.ctx, CREATE, ORIGIN) if op == "create" else write.note(world.ctx, 5, "retro", "文", ORIGIN)
    assert len(_drafts(world)) == 1


def test_missing_key_and_url_keep_a_draft(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    from ndf.adapters import redmine

    monkeypatch.setattr(redmine, "available", lambda: False)
    for call in (lambda: write.create(world.ctx, CREATE, ORIGIN), lambda: write.note(world.ctx, 5, "retro", "文", ORIGIN)):
        with pytest.raises(WriteError) as caught:
            call()
        assert caught.value.kind == "no_cli"
    assert len(_drafts(world)) == 2 and world.fake.requests == []
    monkeypatch.undo()


def test_missing_redmine_server_still_writes_through_the_cli(world: World) -> None:
    """接続先は redmine-cli が決める（`redmine auth login` の保存）ので、`REDMINE_SERVER` が無くても書ける（#5574）。"""
    world.ctx = world.context(REDMINE_SERVER="")
    done = write.create(world.ctx, CREATE, ORIGIN)
    assert done.number == 101 and _posts(world) == 1


def test_unconfirmed_after_number_is_received_never_posts_again(world: World) -> None:
    world.fake.hide_custom = True
    with pytest.raises(WriteError) as caught:
        write.create(world.ctx, CREATE, ORIGIN, extra={"custom_fields": [{"id": 3, "value": "x"}]})
    assert caught.value.kind == "unconfirmed" and caught.value.number == 101 and "custom_fields[3]" in caught.value.fields
    assert _phases(world)[-1] == "unconfirmed" and len(_drafts(world)) == 1
    with pytest.raises(WriteError):
        write.create(world.ctx, CREATE, ORIGIN, resend=True, extra={"custom_fields": [{"id": 3, "value": "x"}]})
    assert _posts(world) == 1
    world.fake.hide_custom = False
    done = write.create(world.ctx, CREATE, ORIGIN, extra={"custom_fields": [{"id": 3, "value": "x"}]})
    assert done.number == 101 and _posts(world) == 1 and _phases(world)[-1] == "applied"


def test_readback_failure_after_number_does_not_post_on_retry(world: World) -> None:
    world.fake.rules.append((lambda r: r.method == "GET" and r.url.path == "/issues/101.json", fake_redmine.connect_error))
    with pytest.raises(WriteError):
        write.create(world.ctx, CREATE, ORIGIN)
    assert _phases(world)[-1] == "unconfirmed"
    done = write.create(world.ctx, CREATE, ORIGIN, resend=True)
    assert done.number == 101 and _posts(world) == 1 and _phases(world)[-1] == "applied"


def test_a_differing_field_is_fixed_by_update_then_applied(world: World) -> None:
    def mangled(request: httpx.Request) -> httpx.Response:
        issue = json.loads(request.content)["issue"]
        return world.fake.route(request, {"issue": {**issue, "priority_id": 9}})

    world.fake.rules.append((lambda r: r.method == "POST", mangled))
    done = write.create(world.ctx, CREATE, ORIGIN, extra={"priority_id": 3})
    assert done.number == 101 and world.fake.issues[101]["priority_id"] == 3
    assert world.fake.count("PUT", r".*") == 1 and _posts(world) == 1 and _phases(world)[-1] == "applied"


def test_project_id_is_always_the_configured_project(world: World) -> None:
    write.create(world.ctx, CREATE, ORIGIN)
    posted = next(r for r in world.fake.requests if r[0] == "POST")
    assert posted[3]["issue"]["project_id"] == 9


# --- 注記 ---


def test_note_is_wrapped_and_applied_once(world: World) -> None:
    world.fake.add(5)
    first = write.note(world.ctx, 5, "retro", "振り返り", ORIGIN)
    again = write.note(world.ctx, 5, "retro", "振り返り", ORIGIN)
    assert again.sent is False and len(_notes(world, 5)) == 1 and _searches(world) == 0
    assert issue_body.decode_block(_notes(world, 5)[0]).kind == "retro" and issue_body.id_line(first.ident or "") in _notes(world, 5)[0]
    assert _phases(world) == ["sending", "applied"]


def test_new_origin_writes_a_new_note(world: World) -> None:
    world.fake.add(5)
    write.note(world.ctx, 5, "retro", "a", "retro:1")
    write.note(world.ctx, 5, "retro", "a", "retro:2")
    assert len(_notes(world, 5)) == 2


def test_success_response_without_visible_note_is_unknown_not_failed(world: World) -> None:
    world.fake.add(5)
    world.fake.rules.append((lambda r: r.method == "PUT", lambda r: httpx.Response(204)))
    with pytest.raises(WriteError) as caught:
        write.note(world.ctx, 5, "retro", "文", ORIGIN)
    assert caught.value.kind == "unknown" and _phases(world)[-1] == "unknown" and len(_drafts(world)) == 1


def test_note_lost_response_retry_finds_it_with_one_read(world: World) -> None:
    world.fake.add(5)
    _timeout_after_apply(world, "PUT")
    with pytest.raises(WriteError):
        write.note(world.ctx, 5, "retro", "文", ORIGIN)
    reads_before = world.fake.count("GET", r"/issues/5\.json")
    again = write.note(world.ctx, 5, "retro", "文", ORIGIN)
    assert again.sent is False and len(_notes(world, 5)) == 1
    assert world.fake.count("GET", r"/issues/5\.json") - reads_before == 1 and world.fake.count("PUT", r".*") == 1


def test_note_not_found_stops_then_resend_writes(world: World) -> None:
    world.fake.add(5)
    _lost(world, "PUT")
    with pytest.raises(WriteError):
        write.note(world.ctx, 5, "retro", "文", ORIGIN)
    with pytest.raises(WriteError) as caught:
        write.note(world.ctx, 5, "retro", "文", ORIGIN)
    assert caught.value.kind == "unknown" and len(_notes(world, 5)) == 0
    write.note(world.ctx, 5, "retro", "文", ORIGIN, resend=True)
    assert len(_notes(world, 5)) == 1


def test_same_ident_lock_is_exclusive(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.fake.add(5)
    ident = write.ident_of(world.ctx, "5", "note", ORIGIN)
    monkeypatch.setattr(write.limits, "seconds", lambda name: 0.05)
    held = FileLock(str(world.ctx.state / f"writes-{ident}.lock"))
    world.ctx.state.mkdir(parents=True, exist_ok=True)
    with held:
        with pytest.raises(WriteError) as caught:
            write.note(world.ctx, 5, "retro", "文", ORIGIN)
    assert caught.value.kind == "lock" and world.fake.requests == []


def test_note_records_hold_no_body_and_no_key(world: World) -> None:
    world.fake.add(5)
    write.note(world.ctx, 5, "retro", "秘密の本文", ORIGIN)
    text = (world.ctx.state / "writes.jsonl").read_text(encoding="utf-8")
    assert "秘密の本文" not in text and "fake-redmine-key" not in text


# --- 状態の変更 ---


def _cfg_states(world: World) -> None:
    world.fake.add(5, "題", "本文")


def test_done_on_open_ticket_sets_status_and_reason_note(world: World) -> None:
    _cfg_states(world)
    result = write.set_status(world.ctx, 5, "done", "pr:9", notes="理由")
    assert world.fake.issues[5]["status_id"] == 5 and result.closed is True and len(_notes(world, 5)) == 1
    assert world.fake.count("PUT", r".*") == 1
    assert _phases(world) == ["sending", "applied"]


def test_closed_ticket_is_not_closed_again(world: World) -> None:
    world.fake.add(5, status=5)
    result = write.set_status(world.ctx, 5, "done", "pr:9")
    assert result.sent is False and result.skipped == "already_closed" and world.fake.count("PUT", r".*") == 0


def test_reopen_only_closed_tickets(world: World) -> None:
    world.fake.add(5, status=5)
    world.fake.add(6, status=1)
    assert write.set_status(world.ctx, 5, "reopen", "pr:9").closed is False
    assert write.set_status(world.ctx, 6, "reopen", "pr:9").skipped == "already_open"
    assert world.fake.issues[5]["status_id"] == 2


def test_204_that_changes_nothing_is_a_mismatch(world: World) -> None:
    _cfg_states(world)
    world.fake.ignore_status = True
    with pytest.raises(WriteError) as caught:
        write.set_status(world.ctx, 5, "done", "pr:9")
    assert caught.value.kind == "mismatch" and "status_id" in caught.value.fields


def test_status_applied_but_still_open_is_a_mismatch(world: World) -> None:
    _cfg_states(world)
    world.fake.force_closed = False
    with pytest.raises(WriteError) as caught:
        write.set_status(world.ctx, 5, "done", "pr:9")
    assert "is_closed" in caught.value.fields


def test_reason_note_is_not_duplicated_when_retried(world: World) -> None:
    _cfg_states(world)
    _timeout_after_apply(world, "PUT")
    with pytest.raises(WriteError) as caught:
        write.set_status(world.ctx, 5, "done", "pr:9", notes="理由")
    assert caught.value.kind == "timeout"
    again = write.set_status(world.ctx, 5, "done", "pr:9", notes="理由")
    assert len(_notes(world, 5)) == 1 and again.sent is False and _phases(world)[-1] == "applied"


def test_retry_after_status_only_applied_sends_only_the_note(world: World) -> None:
    _cfg_states(world)
    world.fake.issues[5]["status_id"] = 5  # 前の送信で状態だけが反映された
    result = write.set_status(world.ctx, 5, "done", "pr:9", notes="理由")
    assert result.skipped == "already_closed" and len(_notes(world, 5)) == 1
    puts = [r for r in world.fake.requests if r[0] == "PUT"]
    assert len(puts) == 1 and set(puts[0][3]["issue"]) == {"notes"}


def test_status_without_is_closed_in_response_still_works(world: World) -> None:
    world.fake.with_is_closed = False
    world.fake.add(5, status=5)
    world.fake.add(6, status=1)
    assert write.set_status(world.ctx, 6, "done", "pr:9").closed is True
    assert write.set_status(world.ctx, 5, "reopen", "pr:9").closed is False
    assert world.fake.issues[5]["status_id"] == 2


def test_status_list_must_match_config(world: World) -> None:
    from ndf.core.tracker import RedmineConfig

    world.fake.add(5)
    bad = RedmineConfig(None, False, world.ctx.cfg.endpoint, "sample", {"done": 1, "rejected": 6, "reopen": 2}, "feature/")
    ctx = world.ctx.__class__(**{**world.ctx.__dict__, "cfg": bad})
    with pytest.raises(ConfigError, match="statuses.done"):
        write.set_status(ctx, 5, "done", "pr:9")
    assert world.fake.count("PUT", r".*") == 0
    reopen = RedmineConfig(None, False, world.ctx.cfg.endpoint, "sample", {"done": 5, "rejected": 6, "reopen": 5}, "feature/")
    read.reset_cache()
    with pytest.raises(ConfigError, match="statuses.reopen"):
        write.set_status(world.ctx.__class__(**{**world.ctx.__dict__, "cfg": reopen}), 5, "done", "pr:9")


def test_422_on_status_keeps_a_draft_with_fields(world: World) -> None:
    _cfg_states(world)
    world.fake.rules.append((lambda r: r.method == "PUT", fake_redmine.status(422)))
    with pytest.raises(WriteError) as caught:
        write.set_status(world.ctx, 5, "done", "pr:9", notes="理由", opts=write.StatusOpts(fields={"priority_id": 2}))
    assert caught.value.kind == "rejected"
    draft = write.load_draft(world.ctx, caught.value.ident or "")
    assert draft["which"] == "done" and draft["extra"] == {"priority_id": 2} and draft["notes"] == "理由"


# --- 本文の更新・上書きの報告・人の編集 ---


def _ticket(world: World, number: int) -> Ticket:
    return read.ticket(world.ctx, number)


def test_update_body_confirms_and_returns_the_body(world: World) -> None:
    world.fake.add(5, description="人の文")
    before = _ticket(world, 5)
    result = write.update_body(world.ctx, 5, "人の文\r\n追記", before)
    assert result.body == "人の文\n追記" and result.overwritten == ()


def test_same_second_edit_by_someone_else_is_reported(world: World) -> None:
    world.fake.add(5, description="人の文")
    before = _ticket(world, 5)
    world.fake.human_edit(5, "人が直した", user=7)  # 同じアカウント・同じ秒
    result = write.update_body(world.ctx, 5, "NDF の更新", before)
    assert result.overwritten is not None and len(result.overwritten) == 1 and result.overwritten[0].user_id == 7


def test_edits_before_the_boundary_are_not_reported(world: World) -> None:
    world.fake.add(5, description="人の文")
    world.fake.human_edit(5, "先の編集")
    result = write.update_body(world.ctx, 5, "NDF の更新", _ticket(world, 5))
    assert result.overwritten == ()


def test_body_mismatch_is_reported(world: World) -> None:
    world.fake.add(5, description="人の文")
    before = _ticket(world, 5)
    world.fake.rules.append((lambda r: r.method == "PUT", lambda r: httpx.Response(204)))
    with pytest.raises(WriteError) as caught:
        write.update_body(world.ctx, 5, "新しい", before)
    assert caught.value.kind == "mismatch"


def _body(human_before: str, sections: str, human_after: str) -> str:
    return human_before + issue_body.encode_block(sections) + human_after


def test_edit_human_keeps_the_ndf_block_in_place(world: World) -> None:
    world.fake.add(5, description=_body("前\n", "## 進行\n- a", "\n後"))
    before = _ticket(world, 5)
    result = write.edit_human(world.ctx, 5, f"前を直した\n{write.BLOCK_MARK}\n後を直した", before.last_journal_id)
    split = issue_body.split_body(result.body or "")
    assert split.before == "前を直した\n" and split.after == "\n後を直した" and split.sections == "## 進行\n- a"


def test_edit_human_without_mark_puts_the_block_at_the_end_and_two_marks_stop(world: World) -> None:
    world.fake.add(5, description=_body("", "## 進行", ""))
    result = write.edit_human(world.ctx, 5, "新しい人の文", 0)
    assert issue_body.split_body(result.body or "").sections == "## 進行" and (result.body or "").startswith("新しい人の文")
    with pytest.raises(WriteError) as caught:
        write.edit_human(world.ctx, 5, f"{write.BLOCK_MARK}{write.BLOCK_MARK}", 0)
    assert caught.value.kind == "invalid"


def test_edit_human_stops_when_a_human_edited_after_show(world: World) -> None:
    world.fake.add(5, description="元")
    since = _ticket(world, 5).last_journal_id
    world.fake.human_edit(5, "人が直した")
    puts = world.fake.count("PUT", r".*")
    with pytest.raises(WriteError) as caught:
        write.edit_human(world.ctx, 5, "上書き", since)
    assert caught.value.kind == "conflict" and world.fake.count("PUT", r".*") == puts


# --- 属性の変更 ---


def test_set_attrs_sends_only_changes_and_verifies(world: World) -> None:
    world.fake.add(5, parent=3)
    same = write.set_attrs(world.ctx, 5, {"parent_issue_id": 3})
    assert same.sent is False and world.fake.count("PUT", r".*") == 0
    write.set_attrs(world.ctx, 5, {"parent_issue_id": None, "fixed_version_id": 4})
    assert world.fake.issues[5]["parent"] is None and world.fake.issues[5]["fixed_version"] == 4


def test_set_attrs_mismatch_and_unknown_field(world: World) -> None:
    world.fake.add(5)
    world.fake.rules.append((lambda r: r.method == "PUT", lambda r: httpx.Response(204)))
    with pytest.raises(WriteError) as caught:
        write.set_attrs(world.ctx, 5, {"parent_issue_id": 3})
    assert caught.value.kind == "mismatch"
    with pytest.raises(WriteError) as caught2:
        write.set_attrs(world.ctx, 5, {"is_private": 1})
    assert caught2.value.kind == "field"


def test_writes_replace_the_copy_and_mark_it_unsettled(world: World, tmp_path: Path) -> None:
    world.fake.add(5)
    write.note(world.ctx, 5, "retro", "文", ORIGIN)
    assert read.read_copy(world.ctx, 5).notes
    doc = json.loads(next(world.ctx.state.rglob("5.json")).read_text(encoding="utf-8"))
    assert doc["settled"] is False


def test_401_on_a_write_drops_the_copy(world: World) -> None:
    world.fake.add(5)
    read.ticket(world.ctx, 5)
    world.fake.rules.append((lambda r: r.method == "PUT", fake_redmine.status(404)))
    with pytest.raises(WriteError):
        write.note(world.ctx, 5, "retro", "文", ORIGIN)
    with pytest.raises(Exception, match="コピーが無い"):
        read.read_copy(world.ctx, 5)
