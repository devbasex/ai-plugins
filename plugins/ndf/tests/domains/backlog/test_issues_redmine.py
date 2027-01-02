"""棚卸しの Redmine の読み書き（`domains/backlog/issues_redmine.py`・#5418 の Task 11・受け入れ条件 10）。

転送は状態を持つ偽の Redmine（`fake_redmine`）で、実際のサーバーへは接続しない。
"""

from __future__ import annotations

import pytest
from tickets_world import World

import fake_redmine
from ndf.adapters.redmine import Kind, RedmineError
from ndf.core import issue_body
from ndf.core.tracker import Ticket, WriteResult
from ndf.domains.backlog import issues_redmine as ir
from ndf.domains.tickets import read, write


def _lists(world: World) -> list[dict[str, list[str]]]:
    return [q for m, path, q, _ in world.fake.requests if m == "GET" and path == "/issues.json"]


def _puts(world: World) -> list[dict]:
    return [b["issue"] for m, _, _, b in world.fake.requests if m == "PUT"]


def test_open_issues_reads_every_page_past_the_per_response_limit(redmine_world: World) -> None:
    for n in range(1, 251):
        redmine_world.fake.add(n, f"題 {n}")
    got = ir.open_issues(redmine_world.ctx)
    assert [i["number"] for i in got] == list(range(1, 251))
    assert [q["offset"] for q in _lists(redmine_world)] == [["0"], ["100"], ["200"]]


def test_list_request_excludes_subprojects_and_closed_tickets(redmine_world: World) -> None:
    redmine_world.fake.add(1)
    redmine_world.fake.add(2, status=5)
    got = ir.open_issues(redmine_world.ctx)
    assert [i["number"] for i in got] == [1]
    (query,) = _lists(redmine_world)
    assert query["subproject_id"] == ["!*"] and query["project_id"] == ["sample"] and query["status_id"] == ["open"]


def test_tracker_and_priority_classify_by_name(redmine_world: World) -> None:
    redmine_world.fake.add(1, tracker_id=3, tracker_name="バグ", priority_id=5, priority_name="高")
    redmine_world.fake.add(2)
    first, second = ir.open_issues(redmine_world.ctx)
    assert first["tracker"] == {"id": 3, "name": "バグ"} and first["priority"] == {"id": 5, "name": "高"}
    assert first["labels"] == ["バグ", "高"]
    assert second["labels"] == [] and second["tracker"] is None  # 値の無いトラッカーと優先度は名前を持たない


def test_issue_shape_carries_version_by_id_and_name_and_hides_ndf_section(redmine_world: World) -> None:
    body = "人の文\n" + issue_body.encode_block("## 進行\n- 実装")
    redmine_world.fake.add(4, "題", body, fixed_version=11, fixed_version_name="01 主題", parent=2)
    got = ir.issue(redmine_world.ctx, 4)
    assert got["milestone"] == "01 主題" and got["fixed_version"] == {"id": 11, "name": "01 主題"}
    assert got["parent"] == 2 and got["state"] == "open"
    assert got["body"].strip() == "人の文" and "## 進行" not in got["body"]
    assert ir.parent_of(redmine_world.ctx, 4) == 2


@pytest.mark.parametrize(("status", "state"), [(1, "open"), (5, "closed"), (6, "closed")])
def test_issue_state_matches_the_issue_shape_and_reads_the_ticket_once(redmine_world: World, status: int, state: str) -> None:
    redmine_world.fake.add(4, "題", "人の文\n" + issue_body.encode_block("## 進行\n- 実装"), status=status)
    assert ir.issue(redmine_world.ctx, 4)["state"] == state
    before = redmine_world.fake.count("GET", r"/issues/4\.json")
    assert ir.issue_state(redmine_world.ctx, 4) == state
    assert redmine_world.fake.count("GET", r"/issues/4\.json") == before + 1


def test_issue_state_stops_on_a_missing_ticket(redmine_world: World) -> None:
    with pytest.raises(RedmineError) as caught:
        ir.issue_state(redmine_world.ctx, 404)
    assert caught.value.kind == Kind.not_found


def test_open_issues_stops_on_a_read_failure(redmine_world: World) -> None:
    redmine_world.fake.add(1)
    redmine_world.fake.rules.append((lambda r: r.url.path == "/issues.json", fake_redmine.status(403)))
    with pytest.raises(RedmineError) as caught:
        ir.open_issues(redmine_world.ctx)
    assert caught.value.kind == Kind.forbidden


def test_closed_since_keeps_tickets_closed_at_or_after_the_time(redmine_world: World) -> None:
    redmine_world.fake.add(1, status=5, closed_on="2026-12-01T00:00:00Z", fixed_version=3, fixed_version_name="v1")
    redmine_world.fake.add(2, status=5, closed_on="2026-11-01T00:00:00Z")
    redmine_world.fake.add(3)
    assert ir.closed_since(redmine_world.ctx, "2026-11-15T00:00:00Z") == [{"number": 1, "milestone": "v1"}]
    (query,) = _lists(redmine_world)
    assert query["subproject_id"] == ["!*"] and query["status_id"] == ["closed"]


def test_edit_body_changes_the_human_text_and_keeps_the_ndf_section(redmine_world: World) -> None:
    sections = "## 進行\n- 設計: 済\n"
    redmine_world.fake.add(7, "題", "古い文\n" + issue_body.encode_block(sections))
    result = ir.edit_body(redmine_world.ctx, 7, "訂正した文\n")
    assert isinstance(result, WriteResult) and not result.overwritten
    now = redmine_world.fake.issues[7]["description"]
    split = issue_body.split_body(now)
    assert (split.before + split.after).strip() == "訂正した文" and split.sections == sections


def test_edit_body_then_progress_update_keeps_both(redmine_world: World) -> None:
    redmine_world.fake.add(8, "題", "古い文\n" + issue_body.encode_block("## 進行\n- a"))

    class _IO:
        def ticket(self, number: int) -> Ticket:
            return read.ticket(redmine_world.ctx, number)

        def update_body(self, number: int, description: str, read: Ticket) -> WriteResult:
            return write.update_body(redmine_world.ctx, number, description, read)

    store = issue_body.RedmineBodies(_IO())
    ir.edit_body(redmine_world.ctx, 8, "新しい文\n")
    issue_body.rewrite(store, issue_body.BodyLocks(redmine_world.main), 8, lambda b: b + "\n- b")
    split = issue_body.split_body(redmine_world.fake.issues[8]["description"])
    assert (split.before + split.after).strip() == "新しい文" and split.sections.endswith("- b")


def test_edit_body_reports_a_human_edit_made_after_the_read(redmine_world: World) -> None:
    redmine_world.fake.add(9, "題", "古い文")
    real = read.ticket

    def stale(ctx, number):  # 読んだ後に、人が画面で本文を変える
        found = real(ctx, number)
        redmine_world.fake.human_edit(9, "人が直した文")
        return found

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(read, "ticket", stale)
        with pytest.raises(Exception) as caught:
            ir.edit_body(redmine_world.ctx, 9, "棚卸しの文")
    assert getattr(caught.value, "kind", None) == "conflict"
    assert redmine_world.fake.issues[9]["description"] == "人が直した文"


def test_close_with_comment_sends_the_note_and_rejected_in_one_update(redmine_world: World) -> None:
    redmine_world.fake.add(5)
    ir.close_with_comment(redmine_world.ctx, 5, "やらないと決めた")
    (put,) = _puts(redmine_world)
    assert put["status_id"] == 6 and "やらないと決めた" in put["notes"]
    assert redmine_world.fake.issues[5]["status_id"] == 6


def test_close_with_comment_does_not_send_for_a_closed_ticket(redmine_world: World) -> None:
    redmine_world.fake.add(5, status=6)
    got = ir.close_with_comment(redmine_world.ctx, 5, "理由")
    assert not got.sent and _puts(redmine_world) == []


def test_close_as_done_uses_the_done_status(redmine_world: World) -> None:
    redmine_world.fake.add(5)
    ir.close_as_done(redmine_world.ctx, 5, "証拠")
    assert redmine_world.fake.issues[5]["status_id"] == 5


def test_set_version_and_parent_send_only_a_change(redmine_world: World) -> None:
    redmine_world.fake.add(1, fixed_version=3, parent=2)
    redmine_world.fake.add(2)
    assert not ir.set_version(redmine_world.ctx, 1, 3).sent and not ir.set_parent(redmine_world.ctx, 1, 2, 2).sent
    ir.set_version(redmine_world.ctx, 1, 4)
    ir.set_parent(redmine_world.ctx, 1, None, 2)
    assert redmine_world.fake.issues[1]["fixed_version"] == 4 and redmine_world.fake.issues[1]["parent"] is None


def test_create_issue_files_in_the_configured_project(redmine_world: World) -> None:
    got = ir.create_issue(redmine_world.ctx, "新しい題", "本文", "backlog:create:x")
    made = redmine_world.fake.issues[got.number]
    assert made["subject"] == "新しい題" and made["assigned_to_id"] == redmine_world.fake.user  # 担当者は本人（#7114）


def test_create_issue_keeps_the_ticket_and_tells_when_the_assignee_is_refused(
    redmine_world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    redmine_world.fake.rules.append((lambda r: r.method == "PUT", fake_redmine.status(422)))
    got = ir.create_issue(redmine_world.ctx, "新しい題", "本文", "backlog:create:x")
    assert "assigned_to_id" not in redmine_world.fake.issues[got.number]
    assert f"#R{got.number} に担当者を付けられない" in capsys.readouterr().err


def test_create_issue_again_does_not_change_the_assignee(redmine_world: World) -> None:
    number = ir.create_issue(redmine_world.ctx, "新しい題", "本文", "backlog:create:x").number
    redmine_world.fake.issues[number]["assigned_to_id"] = 8  # 人が担当者を替えた
    assert ir.create_issue(redmine_world.ctx, "新しい題", "本文", "backlog:create:x").number == number
    assert redmine_world.fake.issues[number]["assigned_to_id"] == 8


def _versions() -> list[ir.Version]:
    return [ir.Version(1, "01 主題", 9), ir.Version(2, "02 主題", 5, "descendants"), ir.Version(3, "02 主題", 6, "system")]


def test_versions_carry_the_owning_project(redmine_world: World) -> None:
    redmine_world.fake.versions = [{"id": 1, "name": "01 主題", "project": {"id": 9, "name": "P"}, "sharing": "none", "status": "open"}]
    assert ir.versions(redmine_world.ctx) == [ir.Version(1, "01 主題", 9, "none", "open")]


def test_resolve_version_prefers_the_version_the_project_owns() -> None:
    same = [ir.Version(1, "v", 5), ir.Version(2, "v", 9)]
    assert ir.resolve_version(same, "v", 9).id == 2


def test_resolve_version_takes_a_single_shared_version() -> None:
    assert ir.resolve_version(_versions(), "01 主題", 7).id == 1


def test_resolve_version_does_not_pick_between_two_of_the_same_name() -> None:
    with pytest.raises(ir.AmbiguousVersion) as caught:
        ir.resolve_version(_versions(), "02 主題", 9)
    assert {c.id for c in caught.value.candidates} == {2, 3} and "ID 2" in str(caught.value)


def test_resolve_version_reports_a_missing_name() -> None:
    with pytest.raises(ir.AmbiguousVersion) as caught:
        ir.resolve_version(_versions(), "無い", 9)
    assert caught.value.candidates == () and "見つからない" in str(caught.value)


def test_unsupported_operations_carry_a_reason() -> None:
    assert {"rank_table", "milestone_create", "labels", "title"} <= set(ir.UNSUPPORTED)
    assert all(ir.UNSUPPORTED.values())


# --- 棚卸しの流れ（`ndf issues`）を Redmine へ向ける ---


@pytest.fixture
def redmine_cli(redmine_world: World, repo_dir, run_issues, monkeypatch: pytest.MonkeyPatch):
    """管理先が Redmine のプロジェクトで `ndf issues` を打つ（偽の Redmine。GitHub は使わない）。"""
    from tickets_world import project

    from ndf.domains.backlog import cli

    project(repo_dir)
    monkeypatch.setattr(cli, "ticket_context", lambda main: redmine_world.ctx)
    monkeypatch.setattr(cli, "hub", lambda repo: pytest.fail("管理先が Redmine のとき、GitHub へは書かない"))
    return run_issues


def _act(world: World, n: int, verdict: str, changes: dict | None = None, **extra) -> dict:
    from ndf.domains.backlog import model

    cur = ir.issue(world.ctx, n)
    out = {"number": n, "verdict": verdict, "updated_at": cur["updated_at"], "digest": model.snapshot_digest(cur), **extra}
    return {**out, "changes": changes} if changes is not None else out


def _plan(tmp_path, plan: dict) -> str:
    import json

    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan, ensure_ascii=False))
    return str(path)


def test_candidates_read_the_open_tickets_of_the_configured_project(redmine_world: World, redmine_cli) -> None:
    redmine_world.fake.add(1, "開いている")
    redmine_world.fake.add(2, "閉じている", status=5)
    got = redmine_cli("candidates", "--depth", "review")
    assert got["status"] == "ok", got
    assert [i["number"] for i in got["items"]] == [1] and got["metrics"]["repo"] == "redmine/sample"


def test_ほかの人の担当のチケットは_指示が無ければ見ずに書き込みも断る(redmine_world: World, redmine_cli, tmp_path) -> None:
    fake = redmine_world.fake
    fake.add(1, assigned_to_id=fake.user)
    fake.add(2)
    fake.add(3, assigned_to_id=77, assigned_to_name="alice")
    assert [i["number"] for i in redmine_cli("candidates", "--depth", "review")["items"]] == [1, 2]
    got = redmine_cli("apply", "--plan", _plan(tmp_path, {"actions": [_act(redmine_world, 3, "ルートコーズ", {"body": "新しい文"})]}))
    assert got["cause"]["kind"] == "precondition" and _puts(redmine_world) == []
    assert [i["number"] for i in redmine_cli("candidates", "--depth", "review", "--all-assignees")["items"]] == [1, 2, 3]


def test_read_は_チケットの人の書いた部分だけを返し_ほかの人のチケットと書き換えた文を伏せる(
    redmine_world: World, redmine_cli, git_in, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from ndf.domains.backlog import cli

    # 証跡は、コードのリポジトリの名前とチケットの番号で照らす
    git_in(redmine_world.main, "init", "-q")
    git_in(redmine_world.main, "remote", "add", "origin", "https://github.com/acme/widgets.git")
    monkeypatch.setattr(cli, "hub", lambda repo: SimpleNamespace(repo=repo))
    fake = redmine_world.fake
    fake.add(1, "題 1", "本人の文\n" + issue_body.encode_block("## 進行\n- 設計: 済\n"))
    fake.add(2, "題 2", "目印 二", author=8, parent=1)
    fake.add(3, "題 3", "本人の三")
    fake.human_edit(3, "本人の三\n\n目印 三")
    got = redmine_cli("read")
    assert got["status"] == "ok", got
    assert [(i["number"], i["result"], i.get("body", "").strip()) for i in got["items"]] == [
        (1, "readable", "本人の文"), (2, "waiting", ""), (3, "rewritten", "本人の三")]  # fmt: skip
    assert "目印" not in str(got)
    assert redmine_cli("read", "--issue", "1")["items"][0]["children"] == [2]
    found = redmine_cli("read", "--search", "目印")
    assert found["metrics"]["complete"] and "目印" not in str(found["items"])


def test_apply_corrects_the_body_closes_with_a_note_and_reports_what_it_did_not_do(redmine_world: World, redmine_cli, tmp_path) -> None:
    fake = redmine_world.fake
    sections = "## 進行\n- 設計: 済\n"
    fake.add(1, "題 1", "古い文\n" + issue_body.encode_block(sections), tracker_id=3, tracker_name="バグ")
    fake.add(2, "題 2")
    fake.add(3, "題 3")
    redmine_cli("candidates")
    plan = {"actions": [
        _act(redmine_world, 1, "ルートコーズ", {"body": "訂正した文\n", "title": "新しい題", "add_labels": ["bug"]}),
        _act(redmine_world, 2, "閉じてよい", {"state": "closed", "state_reason": "completed"}),
        _act(redmine_world, 3, "やらない", {"state": "closed", "state_reason": "not_planned"}, approved=True),
    ]}  # fmt: skip
    got = redmine_cli("apply", "--plan", _plan(tmp_path, plan))
    assert got["status"] == "ok", got
    assert got["metrics"]["applied"] == [1, 2, 3] and got["metrics"]["closed"] == [2, 3]
    split = issue_body.split_body(fake.issues[1]["description"])
    assert (split.before + split.after).strip() == "訂正した文" and split.sections == sections
    assert fake.issues[1]["subject"] == "題 1"  # 題は変えない
    assert fake.issues[2]["status_id"] == 5 and fake.issues[3]["status_id"] == 6
    assert any("棚卸しで閉じた" in n for n in (j["notes"] for j in fake.issues[2]["journals"]))
    reported = {(x["number"], x["operation"]) for x in got["metrics"]["not_done"]}
    assert reported == {(1, "title"), (1, "labels")}
    assert all(x["reason"] for x in got["metrics"]["not_done"]) and got["warnings"]


def test_apply_twice_does_not_write_twice(redmine_world: World, redmine_cli, tmp_path) -> None:
    redmine_world.fake.add(1, "題", "古い文")
    redmine_cli("candidates")
    path = _plan(tmp_path, {"actions": [_act(redmine_world, 1, "ルートコーズ", {"body": "新しい文"})]})
    assert redmine_cli("apply", "--plan", path, "--run-id", "r1")["metrics"]["applied"] == [1]
    writes = len(_puts(redmine_world))
    assert redmine_cli("apply", "--plan", path, "--run-id", "r1")["metrics"]["already"] == [1]
    assert len(_puts(redmine_world)) == writes


def test_apply_creates_tickets_without_labels_and_says_so(redmine_world: World, redmine_cli, tmp_path) -> None:
    redmine_cli("candidates")
    create = {"kind": "policy", "title": "新しい必要", "body": "本文", "sources": ["x"], "mvv_basis": "Value 4", "mvv_verdict": "judge"}
    got = redmine_cli("apply", "--plan", _plan(tmp_path, {"create": [create]}))
    assert got["status"] == "ok" and len(got["metrics"]["created"]) == 1
    number = got["metrics"]["created"][0]["number"]
    assert redmine_world.fake.issues[number]["subject"] == "新しい必要"
    assert [x["operation"] for x in got["metrics"]["not_done"]] == ["labels"]


def test_apply_reparents_through_the_parent_ticket_and_reverts(redmine_world: World, redmine_cli, tmp_path) -> None:
    fake = redmine_world.fake
    fake.add(1, parent=2)
    fake.add(2)
    fake.add(3)
    redmine_cli("candidates")
    got = redmine_cli("apply", "--plan", _plan(tmp_path, {"reparent": [{"number": 1, "parent": 3}]}), "--run-id", "r2")
    assert got["status"] == "ok" and fake.issues[1]["parent"] == 3
    back = redmine_cli("revert", "--run", "r2")
    assert back["status"] == "ok" and fake.issues[1]["parent"] == 2


def test_rank_table_is_not_written_and_the_reason_is_reported(redmine_world: World) -> None:
    from ndf.domains.backlog import tables

    got = tables.not_written([{"title": "01 主題", "rows": []}])
    assert got["written"] == [] and got[ir.NOT_DONE]["operation"] == "rank_table" and got[ir.NOT_DONE]["milestones"] == ["01 主題"]
    assert redmine_world.fake.requests == []


def test_reschedule_assigns_a_version_by_id_and_leaves_an_ambiguous_name(redmine_world: World) -> None:
    from ndf.domains.backlog import actions

    fake = redmine_world.fake
    fake.versions = [
        {"id": 1, "name": "01 主題", "project": {"id": 9}},
        {"id": 2, "name": "02 主題", "project": {"id": 5}},
        {"id": 3, "name": "02 主題", "project": {"id": 6}},
    ]
    fake.add(1)
    fake.add(2)
    plan = {"reschedule": [{"number": 1, "milestone": "01 主題"}, {"number": 2, "milestone": "02 主題"}]}
    got = actions.reschedule(redmine_world.ctx, plan, set(), {}, ir)
    assert got.moved == [1] and got.failed == [] and fake.issues[1]["fixed_version"] == 1
    assert fake.issues[2]["fixed_version"] is None
    (unmoved,) = got.unmoved
    assert unmoved["number"] == 2 and "ID 2" in unmoved["reason"] and "ID 3" in unmoved["reason"]


def test_settle_closes_a_ticket_as_done_with_the_evidence_note(redmine_world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    from ndf.domains.backlog import cli, settle, settle_decide

    redmine_world.fake.add(5)
    monkeypatch.setattr(settle, "check", lambda gh, row, base: None)
    row = settle_decide.Row(5, "M6", settle_decide.IMPROVED, {"test": "t.py::test_x", "pr": 7})
    got = settle.settle(None, [row], "develop", False, cli._redmine_closer(redmine_world.ctx))  # type: ignore[arg-type]
    assert got[0]["result"] == settle_decide.CLOSED and redmine_world.fake.issues[5]["status_id"] == 5
    assert any("閉じる証拠" in j["notes"] for j in redmine_world.fake.issues[5]["journals"])
    again = settle.settle(None, [row], "develop", False, cli._redmine_closer(redmine_world.ctx))  # type: ignore[arg-type]
    assert again[0]["result"] == settle_decide.ALREADY_CLOSED


def test_rank_reads_versions_as_milestones_and_says_the_table_is_not_written(redmine_world: World, redmine_cli, tmp_path) -> None:
    import json

    from backlog_estimates import estimate_row

    fake = redmine_world.fake
    fake.add(1, fixed_version=1, fixed_version_name="01 直近")
    fake.add(2, fixed_version=2, fixed_version_name="02 次")
    from ndf.domains.backlog import model

    redmine_cli("candidates")
    digest = {n: model.snapshot_digest(ir.issue(redmine_world.ctx, n)) for n in (1, 2)}
    scores = tmp_path / "scores.json"
    scores.write_text(json.dumps({"issues": [estimate_row(n, digest=digest[n]) for n in (1, 2)]}))
    got = redmine_cli("rank", "--scores", str(scores), "--capacity", "2")
    assert got["status"] == "ok", got
    assert [t["title"] for t in got["items"]] == ["01 直近", "02 次"]
    assert any(ir.UNSUPPORTED["rank_table"] == w for w in got["warnings"])
    assert fake.count("GET", r"/projects/[\w-]+/versions\.json") == 0 and _puts(redmine_world) == []


def test_棚卸しの断りと誤りの文は_チケットを_R_番号で書き_name_は番号のまま返す(redmine_world: World, redmine_cli, tmp_path) -> None:
    import json

    from backlog_estimates import estimate_row

    from ndf.domains.backlog import model

    fake = redmine_world.fake
    fake.add(1, fixed_version=1, fixed_version_name="01 直近")
    fake.add(3, assigned_to_id=77, assigned_to_name="alice")
    redmine_cli("candidates")

    def said(plan: dict) -> str:
        return redmine_cli("apply", "--plan", _plan(tmp_path, plan))["cause"]["detail"]

    assert said({"actions": [_act(redmine_world, 3, "ルートコーズ", {"body": "文"})]}).endswith(": #R3")
    assert "#R1 の verdict は" in said({"actions": [_act(redmine_world, 1, "知らない判定")]})
    digest = model.snapshot_digest(ir.issue(redmine_world.ctx, 1))
    scores = tmp_path / "scores.json"
    row = estimate_row(1, digest=digest)
    scores.write_text(json.dumps({"issues": [{**row, "tc": {"step": 999, "why": "根拠"}}]}))
    (gap,) = redmine_cli("rank", "--scores", str(scores), "--capacity", "2")["gaps"]
    assert gap["name"] == "#1" and gap["reason"].startswith("#R1 の ")


def test_順位の誤りの文は_渡した書き方で番号を書く() -> None:
    from ndf.core.tracker import ticket_ref
    from ndf.domains.backlog import plan_decide, rank_decide

    metrics = {"forward": [{"number": 23, "group": [21], "to": "次", "decision": "自動"}]}
    plan = {
        "rejected": [{"number": 21, "direction": "前倒し"}, {"number": "x", "direction": "前倒し"}],
        "reschedule": [{"number": 23, "direction": "前倒し", "milestone": "次"}],
    }
    errors = plan_decide.check(plan, metrics, ticket_ref).errors
    assert errors[0].startswith("#R21 は #R23 の依存先") and errors[1].startswith("#x の") and "依存先 #R21 も" in errors[2]
    assert rank_decide.CycleError([1, 2]).text(ticket_ref).endswith("#R1 → #R2")
    assert str(rank_decide.CycleError([1, 2])).endswith("#1 → #2")
