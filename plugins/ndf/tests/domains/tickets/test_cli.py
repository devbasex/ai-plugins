"""`ndf tickets` のサブコマンド（`domains/tickets/cli.py`。#5418 の Task 6）。

受け入れ条件 7（重複の検索・起票・由来の注記）・13（足りない必須の項目を `--draft` と `--field` で足す）・14（質問を返さずに直接書く）を縛る。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import fake_redmine
import pytest
from tickets_world import World

from ndf.adapters import redmine
from ndf.core import issue_body
from ndf.domains.tickets import cli, read, write

SECTIONS = "## 進行\n\n- [x] 要求"


@pytest.fixture
def ndf(world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Any:
    """`ndf tickets` を打ち、結果 JSON と終了コードを返す。"""
    monkeypatch.setattr(cli, "open_context", lambda: world.ctx)

    def run(*argv: object) -> dict[str, Any]:
        capsys.readouterr()
        code = cli.main([str(a) for a in argv])
        out = json.loads(capsys.readouterr().out.splitlines()[-1])
        assert out["status"] in ("ok", "stopped") and "routes" not in out
        assert (code == 0) == (out["status"] == "ok")
        return {**out, "code": code}

    return run


def _file(world: World, name: str, content: Any) -> Path:
    path = world.root / name
    path.write_text(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False), encoding="utf-8")
    return path


def _writes(world: World) -> int:
    return world.fake.count("POST", r".*") + world.fake.count("PUT", r".*")


def _notes(world: World, number: int) -> list[str]:
    return [j["notes"] for j in world.fake.issues[number]["journals"] if j["notes"]]


def _rejected(world: World, method: str) -> None:
    world.fake.rules.append((lambda r: r.method == method, fake_redmine.status(422)))


def _content(world: World, **over: Any) -> Path:
    return _file(world, "content.json", {"subject": "題", "description": "本文", **over})


# --- 書き込みは質問を返さずに直接行う（受け入れ条件 14） ---


def test_every_write_is_sent_directly_without_a_question(world: World, ndf: Any) -> None:
    world.fake.add(5, description="人の文")
    world.fake.add(6)
    text = _file(world, "t.txt", "新しい文")
    for argv in (
        ("create", "--file", _content(world), "--key", "5-a"),
        ("note", 5, "--kind", "retro", "--key", "c1", "--file", text),
        ("edit", 5, "--file", text, "--since", 1),
        ("parent", 5, 6),
        ("status", 5, "done", "--key", "pr-1", "--note-file", text),
    ):
        before = _writes(world)
        out = ndf(*argv)
        assert out["status"] == "ok" and out["metrics"]["sent"] is True and _writes(world) == before + (2 if argv[0] == "create" else 1), (
            argv
        )  # 起票は担当者も付ける
    assert world.fake.issues[5]["status_id"] == 5 and world.fake.issues[5]["parent"] == 6


# --- show・edit ---


@pytest.mark.parametrize("ref", ["#R5", "redmine#5", "R#5"])
def test_show_returns_human_text_sections_times_parent_and_notes(world: World, ndf: Any, ref: str) -> None:
    block = issue_body.encode_block(SECTIONS)
    world.fake.add(5, description=f"前\n{block}\n後", status=5, parent=3, closed_on="2026-12-09T02:00:00Z", tracker_id=2, fixed_version=4)
    note = issue_body.encode_block("振り返り: <URL>", "retro")
    world.fake._journal(world.fake.issues[5], 7, note)
    world.fake._journal(world.fake.issues[5], 8, "人の注記")
    out = ndf("show", ref)
    got = out["metrics"]
    assert got["description"] == f"前\n{write.BLOCK_MARK}\n後" and got["sections"] == SECTIONS
    assert got["created_on"] == fake_redmine.STAMP and got["closed_on"] == "2026-12-09T02:00:00Z" and got["is_closed"] is True
    assert got["parent"] == 3 and got["last_journal_id"] == 2
    assert (got["status_id"], got["status_name"], got["tracker_id"], got["fixed_version_id"]) == (5, "完了", 2, 4)
    assert [(i["kind"], i["text"]) for i in out["items"]] == [("retro", "振り返り: <URL>"), (None, "人の注記")]
    assert out["items"][0]["created_on"] == fake_redmine.STAMP


@pytest.mark.parametrize("mark", ["#R", "redmine#", "R#"])
def test_every_number_argument_reads_the_ticket_marks_and_the_text_writes_the_ticket_mark(world: World, ndf: Any, mark: str) -> None:
    """どの書き方で渡しても同じチケットを扱い、文では `#R<番号>` と書く（#7151）。"""
    world.fake.add(5, description="人の文")
    world.fake.add(6)
    text = _file(world, "t.txt", "新しい文")
    for argv in (
        ("show", f"{mark}5"),
        ("note", f"{mark}5", "--kind", "retro", "--key", "c1", "--file", text),
        ("parent", f"{mark}5", f"{mark}6"),
        ("status", f"{mark}5", "done", "--key", "pr-1", "--note-file", text),
    ):
        out = ndf(*argv)
        assert out["metrics"]["number"] == 5 and "チケット #R5 " in out["summary"], argv
    assert [i["number"] for i in ndf("list", "--state", "all", "--parent", f"{mark}6")["items"]] == [5]


def test_show_without_key_reads_the_copy_and_stops_without_one(world: World, ndf: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    world.fake.add(5, "題")
    ndf("show", 5)
    monkeypatch.setattr(redmine, "available", lambda: False)
    sent = len(world.fake.requests)
    assert ndf("show", 5)["metrics"]["subject"] == "題"
    out = ndf("show", 6)
    assert (
        out["code"] == 2
        and "チケット #R6 " in out["cause"]["detail"]
        and "ndf tickets show 6" in out["cause"]["detail"]
        and len(world.fake.requests) == sent
    )


def test_without_the_cli_the_command_says_how_to_get_it(world: World, ndf: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """redmine-cli が無ければ、コピーの無いチケットの停止理由に CLI を使える会話で打つことが出る（#5574）。"""
    monkeypatch.setattr(redmine, "available", lambda: False)
    out = ndf("show", 6)
    assert out["code"] == 2 and "redmine-cli" in out["cause"]["detail"] and world.fake.requests == []


def test_edit_keeps_the_block_in_place(world: World, ndf: Any) -> None:
    block = issue_body.encode_block(SECTIONS)
    world.fake.add(5, description=f"前\n{block}\n後")
    shown = ndf("show", 5)["metrics"]
    path = _file(world, "body.md", shown["description"].replace("前", "直した前"))
    out = ndf("edit", 5, "--file", path, "--since", shown["last_journal_id"])
    split = issue_body.split_body(world.fake.issues[5]["description"])
    assert (split.before, split.sections, split.after) == ("直した前\n", SECTIONS, "\n後")
    assert out["metrics"]["overwritten"] == []


def test_edit_stops_when_a_human_edited_after_show(world: World, ndf: Any) -> None:
    world.fake.add(5, description="元")
    since = ndf("show", 5)["metrics"]["last_journal_id"]
    world.fake.human_edit(5, "人が直した")
    out = ndf("edit", 5, "--file", _file(world, "b.md", "AI の文"), "--since", since)
    assert out["code"] == 2 and out["metrics"]["error"] == "conflict" and _writes(world) == 0
    assert world.fake.issues[5]["description"] == "人が直した"


# --- search・list・parent ---


def test_search_finds_open_and_closed_and_notes(world: World, ndf: Any) -> None:
    world.fake.add(5, "重い処理")
    world.fake.add(6, "別", description="重い処理", status=5)
    world.fake.add(7, "無関係")
    out = ndf("search", "重い処理")
    assert [(i["number"], i["closed"]) for i in out["items"]] == [(5, False), (6, True)] and out["metrics"]["complete"] is True


def test_search_that_cannot_read_everything_is_not_ok(world: World, ndf: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    found = redmine.SearchResult([{"number": 5, "title": "題", "description": "", "closed": False}], False)
    monkeypatch.setattr(read, "search_all", lambda ctx, words: found)
    out = ndf("search", "題")
    assert out["cause"]["kind"] == "incomplete" and [i["number"] for i in out["items"]] == [5]


def test_list_reads_every_page_with_bodies_and_names(world: World, ndf: Any) -> None:
    for n in range(1, 251):
        world.fake.add(n, description=f"本文{n}\n{issue_body.encode_block(SECTIONS)}", tracker_id=2, priority_id=3, fixed_version=4)
    world.fake.add(900, status=5)
    out = ndf("list")
    assert len(out["items"]) == 250 and out["metrics"]["tickets"] == 250 and world.fake.count("GET", r"/issues\.json") == 3
    row = out["items"][0]
    assert row["description"] == f"本文{row['number']}\n{write.BLOCK_MARK}"
    assert (row["tracker_id"], row["tracker_name"], row["priority_id"], row["fixed_version_id"]) == (2, "x", 3, 4)
    assert (row["status_id"], row["status_name"], row["parent"]) == (1, "新規", None)
    lists = [q for _, path, q, _ in world.fake.requests if path == "/issues.json"]
    assert all(q["subproject_id"] == ["!*"] and q["project_id"] == ["9"] for q in lists)


def test_list_state_and_parent_narrow_the_tickets(world: World, ndf: Any) -> None:
    world.fake.add(1)
    world.fake.add(2, parent=1)
    world.fake.add(3, parent=1, status=5)
    assert [i["number"] for i in ndf("list", "--parent", 1)["items"]] == [2]
    assert [i["number"] for i in ndf("list", "--parent", 1, "--state", "all")["items"]] == [3, 2]
    assert [i["number"] for i in ndf("list", "--state", "closed")["items"]] == [3]


def test_parent_sends_only_a_change(world: World, ndf: Any) -> None:
    world.fake.add(1)
    world.fake.add(2, parent=1)
    same = ndf("parent", 2, 1)
    assert same["metrics"]["sent"] is False and same["metrics"]["skipped"] == "same" and _writes(world) == 0
    assert ndf("parent", 2, "--none")["metrics"]["sent"] is True and world.fake.issues[2]["parent"] is None


def test_parent_needs_exactly_one_of_number_and_none(ndf: Any) -> None:
    for argv in (("parent", 2), ("parent", 2, 1, "--none")):
        with pytest.raises(SystemExit) as caught:
            ndf(*argv)
        assert caught.value.code == 2


# --- 起票と、下書き・--field（受け入れ条件 7・13） ---


def test_create_again_with_the_same_key_stays_one_ticket(world: World, ndf: Any) -> None:
    path = _content(world, parent_issue_id=3)
    first, again = (ndf("create", "--file", path, "--key", "5-a")["metrics"] for _ in range(2))
    assert first["number"] == again["number"] == 101 and again["sent"] is False and world.fake.count("POST", r".*") == 1
    assert world.fake.issues[101]["parent"] == 3


@pytest.mark.parametrize(("field", "want"), [((), 7), (("--field", "assigned_to_id=8"), 8)], ids=["本人", "渡した利用者"])
def test_created_ticket_is_assigned_to_the_key_user_unless_given(world: World, ndf: Any, field: tuple[str, ...], want: Any) -> None:
    number = ndf("create", "--file", _content(world), "--key", "5-a", *field)["metrics"]["number"]
    assert world.fake.issues[number]["assigned_to_id"] == want


def test_rejected_create_is_finished_with_draft_and_field(world: World, ndf: Any) -> None:
    _rejected(world, "POST")
    out = ndf("create", "--file", _content(world), "--key", "5-a", "--field", 'custom_fields=[{"id": 1, "value": "x"}]')
    draft = out["metrics"]["draft"]
    assert out["code"] == 2 and out["metrics"]["errors"] == ["拒否された"] and "拒否された" in out["cause"]["detail"]
    assert f"ndf tickets create --draft {draft} --field" in out["cause"]["detail"] and world.fake.issues == {}
    again = ndf("create", "--draft", draft, "--field", "priority_id=3", "--field", 'custom_fields=[{"id": 2, "value": "y"}]')
    made = world.fake.issues[again["metrics"]["number"]]
    assert made["subject"] == "題" and made["priority_id"] == 3 and made["custom_fields"] == {1: "x", 2: "y"}
    assert write.drafts_of(world.ctx) == []


def test_rejected_status_is_finished_with_draft_and_field(world: World, ndf: Any) -> None:
    world.fake.add(5)
    _rejected(world, "PUT")
    out = ndf("status", 5, "done", "--key", "pr-1", "--note-file", _file(world, "n.txt", "直った"))
    draft = out["metrics"]["draft"]
    assert f"ndf tickets status 5 done --draft {draft} --field" in out["cause"]["detail"]
    assert ndf("status", 5, "done", "--draft", draft, "--field", "done_ratio=100")["metrics"]["closed"] is True
    assert world.fake.issues[5]["done_ratio"] == "100" and "直った" in _notes(world, 5)[0]


def test_rejected_note_is_finished_with_draft_alone(world: World, ndf: Any) -> None:
    world.fake.add(5)
    _rejected(world, "PUT")
    out = ndf("note", 5, "--kind", "origin", "--key", "4-a", "--file", _file(world, "n.txt", "由来"))
    draft = out["metrics"]["draft"]
    assert f"ndf tickets note 5 --draft {draft}" in out["cause"]["detail"] and "--field" not in out["cause"]["detail"]
    for bad in (("--kind", "retro"), ("--key", "4-b")):
        assert ndf("note", 5, "--draft", draft, *bad)["metrics"]["error"] == "invalid"
    assert ndf("note", 5, "--draft", draft, "--kind", "origin", "--key", "4-a")["status"] == "ok" and len(_notes(world, 5)) == 1


@pytest.mark.parametrize("name", ["is_private", "project_id", "subject", "status_id"])
def test_unlisted_fields_are_refused_on_every_route(world: World, ndf: Any, name: str) -> None:
    world.fake.add(5)
    path = _content(world)
    assert "--field" in ndf("create", "--file", path, "--key", "k", "--field", f"{name}=1")["cause"]["detail"]
    assert ndf("status", 5, "done", "--key", "k", "--field", f"{name}=1")["metrics"]["error"] == "field"
    if name != "subject":
        assert ndf("create", "--file", _content(world, **{name: 1}), "--key", "k2")["metrics"]["error"] == "field"
    doc = {"op": "create", "target": "sample", "source": "k", "fields": {"subject": "題"}, "extra": {name: 1}, "keep_last": None}
    write.save_draft(world.ctx, "d1", doc)
    out = ndf("create", "--draft", "d1")
    assert out["metrics"]["error"] == "field" and "下書き" in out["cause"]["detail"]
    assert _writes(world) == 0


def test_draft_of_another_operation_or_target_stops(world: World, ndf: Any) -> None:
    for n in (5, 6):
        world.fake.add(n)
    _rejected(world, "PUT")
    text = _file(world, "n.txt", "由来")
    note = ndf("note", 5, "--kind", "origin", "--key", "a", "--file", text)["metrics"]["draft"]
    _rejected(world, "PUT")
    close = ndf("status", 5, "done", "--key", "a", "--note-file", text)["metrics"]["draft"]
    before = _writes(world)
    for argv in (
        ("create", "--draft", note),
        ("note", 6, "--draft", note),
        ("status", 5, "done", "--draft", note),
        ("status", 5, "rejected", "--draft", close),
        ("status", 5, "done", "--draft", close, "--key", "b"),
        ("note", 5, "--draft", "missing"),
    ):
        assert ndf(*argv)["code"] == 2, argv
    assert _writes(world) == before


@pytest.mark.parametrize(
    "argv",
    [
        ("create",),
        ("create", "--key", "k"),
        ("create", "--draft", "d", "--file", "x"),
        ("note", "5", "--key", "k", "--file", "x"),
        ("note", "5", "--draft", "d", "--file", "x"),
        ("status", "5", "done"),
        ("status", "5", "done", "--draft", "d", "--note-file", "x"),
        ("create", "--key", "k", "--file", "missing.json"),
        ("create", "--key", "", "--file", "x"),
        ("show", "https://github.com/o/r/issues/5"),
    ],
)
def test_wrong_arguments_stop_without_connecting(world: World, ndf: Any, argv: tuple[str, ...]) -> None:
    out = ndf(*argv)
    assert out["code"] == 2 and out["cause"]["kind"] == "invalid" and world.fake.requests == []


@pytest.mark.parametrize("value", ["priority_id", "=1", "custom_fields=x", 'custom_fields=[{"id": "a", "value": 1}]', "custom_fields=[1]"])
def test_malformed_field_stops(world: World, ndf: Any, value: str) -> None:
    assert ndf("create", "--file", _content(world), "--key", "k", "--field", value)["code"] == 2 and world.fake.requests == []


@pytest.mark.parametrize("content", ["[1]", "{", {"subject": 1}, {"subject": " "}, {"subject": "題", "parent_issue_id": "x"}])
def test_malformed_content_file_stops(world: World, ndf: Any, content: Any) -> None:
    assert ndf("create", "--file", _file(world, "c.json", content), "--key", "k")["code"] == 2 and world.fake.requests == []


def test_content_file_may_leave_optional_items_null(world: World, ndf: Any) -> None:
    out = ndf("create", "--file", _content(world, description=None, parent_issue_id=None), "--key", "k")
    made = world.fake.issues[out["metrics"]["number"]]
    assert made["parent"] is None and made["description"].strip() == issue_body.id_line(out["metrics"]["ident"])


def test_unknown_result_needs_resend(world: World, ndf: Any) -> None:
    def lose(request: Any) -> Any:
        raise fake_redmine.httpx.ReadTimeout("lost", request=request)

    world.fake.rules.append((lambda r: r.method == "POST", lose))
    argv = ("create", "--file", _content(world), "--key", "k")
    assert ndf(*argv)["code"] == 2
    out = ndf(*argv)
    assert out["metrics"]["error"] == "unknown" and "--resend" in out["cause"]["detail"]
    assert ndf(*argv, "--resend")["metrics"]["sent"] is True and len(world.fake.issues) == 1


# --- 注記の種類とキー（受け入れ条件 7） ---


def test_note_is_wrapped_in_its_kind(world: World, ndf: Any) -> None:
    world.fake.add(5)
    ndf("note", 5, "--kind", "retro", "--key", "c1", "--file", _file(world, "n.txt", "振り返り: https://example.test/1"))
    block = issue_body.decode_block(_notes(world, 5)[0])
    assert block is not None and block.kind == "retro" and block.text.startswith("振り返り: https://example.test/1")
    assert ndf("show", 5)["items"][0]["kind"] == "retro"


@pytest.mark.parametrize("kind", ["close", "acceptance-table", "record"])
def test_note_refuses_other_kinds(world: World, ndf: Any, kind: str) -> None:
    world.fake.add(5)
    with pytest.raises(SystemExit) as caught:
        ndf("note", 5, "--kind", kind, "--key", "k", "--file", _file(world, "n.txt", "x"))
    assert caught.value.code == 2
    write.save_draft(world.ctx, "d1", {"op": "note", "target": 5, "kind": kind, "source": f"{kind}:k", "text": "x"})
    assert ndf("note", 5, "--draft", "d1")["code"] == 2 and world.fake.requests == []


def test_origin_notes_of_two_items_are_both_written(world: World, ndf: Any) -> None:
    world.fake.add(5)
    path = _file(world, "n.txt", "由来")
    for key in ("42-slow-query", "42-typo", "42-typo"):
        assert ndf("note", 5, "--kind", "origin", "--key", key, "--file", path)["status"] == "ok"
    assert len(_notes(world, 5)) == 2


# --- 管理先の判定 ---


def test_open_context_stops_when_primary_is_not_redmine(world: World, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    (world.main / ".ndf" / "project.json").write_text('{"issues": {"primary": "github"}}', encoding="utf-8")
    monkeypatch.chdir(world.main)
    assert cli.main(["show", "5"]) == 2
    assert "issues.primary" in json.loads(capsys.readouterr().out)["cause"]["detail"]
