"""`ndf ci queue-setup --apply`（#5099 の決定 4。受け入れ条件 3・4・5）。

偽の GitHub（`test_ci_cli_queue_setup` の `SetupHub`）で、許可を信用できるときだけ PUT が送られることと、権限の無いトークン・
GitHub の拒否・書き込みの競合・書き込みの後の失敗と打ち直しの扱いを確かめる。
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Optional

import pytest

from ndf import ci_setup, ci_setup_apply
from ndf.adapters.github import GitHubError, Viewer
from ndf.contracts import causes
from ndf.core import merge_approval
from ndf.core import ruleset_permission as rp

from .test_ci_cli_queue_setup import (
    ORG_ARGS,
    PIN_SHA,
    PINNED,
    REPO,
    SetupHub,
    World,
    _add_comment,
    _changes,
    _chat,
    _present_b,
    _world,
    make_run,
)


@pytest.fixture
def run(monkeypatch, capsys, last_result, tmp_path):
    return make_run(monkeypatch, capsys, last_result, tmp_path)


def _puts(world: World) -> list[str]:
    return [p for m, p in world.sent if m == "PUT"]


def _bodies(world: World, mark: str) -> list[str]:
    return [c["body"] for c in world.comments[(REPO, 5)] if c["body"].startswith(mark)]


def _permitted_a(run, world: Optional[World] = None) -> tuple[World, list[str], str]:
    """A を提示して会話で許可し、（世界、適用のコマンドの引数、識別子）を返す。"""
    world = world if world is not None else _world("HEADGREEN")
    _, read = run(world, "--repo", REPO)
    change = _changes(read)["A"]
    _, shown = run(world, *read["next"]["argv"][3:], "--on", "5")
    code, out = run(world, *shown["next"]["argv"][3:], *_chat(shown, change))
    assert code == 0, out
    return world, list(out["next"]["argv"][3:]), change


def _grouping(world: World) -> str:
    return world.routes[("GET", f"/repos/{REPO}/rulesets/7")]["rules"][0]["parameters"]["grouping_strategy"]


def test_5099_apply_writes_change_a_only_after_a_trusted_permission_and_records_intent_and_result(run, tmp_path) -> None:
    world, apply, change = _permitted_a(run)
    before = copy.deepcopy(world.routes[("GET", f"/repos/{REPO}/rulesets/7")])
    code, out = run(world, *apply)
    assert code == 0, out
    assert _puts(world) == [f"/repos/{REPO}/rulesets/7"] and _grouping(world) == "ALLGREEN"
    (sent,) = world.put_bodies  # 読み取りの応答の ID・時刻は送らない
    assert set(sent) <= {"name", "target", "enforcement", "bypass_actors", "conditions", "rules"} and "rules" in sent
    (saved,) = tmp_path.glob(f"{change}-*-before.json")
    assert saved.stat().st_mode & 0o777 == 0o600
    assert json.loads(saved.read_text(encoding="utf-8")) == before
    (intent,) = _bodies(world, rp.INTENT_MARK)
    (applied,) = _bodies(world, rp.APPLIED_MARK)
    rec = rp.parse_ruleset_record(applied, rp.APPLIED_MARK)
    assert rec is not None and rec.raw(rp.SOURCE) == rp.APPLIED and rec.raw(rp.ROUTE) == rp.CHAT
    # 非公開のリポジトリでも、変更前の JSON の原文はコメントへ載せず、ハッシュと手元に残したことだけを書く
    sha = hashlib.sha256(saved.read_bytes()).hexdigest()
    assert "変更前の JSON" not in intent and '"grouping_strategy"' not in intent and sha in intent
    # 意図と結果のコメントには、マシン固有の絶対パスも保存先のパスも書かない（手元の絶対パスは結果 JSON だけに返す）
    for body in (intent, applied):
        assert str(tmp_path) not in body and saved.name not in body and "queue-setup/" not in body
        assert rp.KEPT_LOCALLY in body
    got = out["outputs"]["applied"]
    assert got["change"] == change and got["source"] == rp.APPLIED and got["before"] == str(saved)
    assert "--apply" not in out.get("next", {}).get("argv", [])


def test_5099_rerunning_a_finished_apply_does_not_write_twice(run) -> None:
    world, apply, _ = _permitted_a(run)
    _, first = run(world, *apply)
    code, again = run(world, *apply)
    assert code == 0, again
    assert len(_puts(world)) == 1 and len(_bodies(world, rp.APPLIED_MARK)) == 1
    assert again["outputs"]["applied"] == first["outputs"]["applied"]


def test_5099_apply_without_a_permission_sends_no_write(run) -> None:
    world = _world("HEADGREEN")
    _, read = run(world, "--repo", REPO)
    change = _changes(read)["A"]
    _, shown = run(world, *read["next"]["argv"][3:], "--on", "5")
    url = shown["outputs"]["presentation"]["url"]
    code, out = run(world, "--apply", "--on", url, "--change", change, "--repo", REPO)
    assert code == causes.exit_code("precondition") and "許可" in out["cause"]["detail"]
    assert _puts(world) == [] and _bodies(world, rp.INTENT_MARK) == []


def _edit_permission(world: World) -> None:
    next(c for c in world.comments[(REPO, 5)] if c["body"].startswith(rp.PERMISSION_MARK))["edited"] = "2026-12-02T02:00:00Z"


def _not_admin(world: World) -> None:
    world.admins = {"ndf-bot"}  # 承認者 alice が admin でない


def _ruleset_moved(world: World) -> None:
    world.routes[("GET", f"/repos/{REPO}/rulesets/7")]["rules"].append({"type": "deletion"})


@pytest.mark.parametrize("spoil", [_edit_permission, _not_admin, _ruleset_moved])
def test_5099_apply_sends_no_write_for_an_untrusted_permission_or_a_moved_ruleset(run, spoil) -> None:
    """編集された許可・admin でない承認者・許可の後に変わったルールセット（識別子が合わない）では、書き込みの要求を送らない。"""
    world, apply, _ = _permitted_a(run)
    spoil(world)
    code, _ = run(world, *apply)
    assert code == causes.exit_code("precondition")
    assert _puts(world) == [] and _bodies(world, rp.INTENT_MARK) == []


def test_5099_apply_with_another_identifier_sends_no_write(run) -> None:
    world, apply, _ = _permitted_a(run)
    apply[apply.index("--change") + 1] = "f" * 16
    code, _ = run(world, *apply)
    assert code == causes.exit_code("precondition") and _puts(world) == []


def test_5099_apply_on_an_empty_diff_stops_with_nothing_to_change(run) -> None:
    world, apply, _ = _permitted_a(run)
    world.routes[("GET", f"/repos/{REPO}/rulesets/7")]["rules"][0]["parameters"]["grouping_strategy"] = "ALLGREEN"
    world.routes[("GET", f"/repos/{REPO}/rules/branches/main")][0]["parameters"]["grouping_strategy"] = "ALLGREEN"
    code, out = run(world, *apply)
    assert code == causes.exit_code("precondition") and "nothing_to_change" in out["cause"]["detail"]
    assert _puts(world) == []


@pytest.mark.parametrize(("status", "kind"), [(403, "github"), (404, "github"), (422, "refused")])
def test_5099_a_refused_write_keeps_the_ruleset_and_names_the_permission_needed(run, status, kind) -> None:
    """権限の無いトークン（403）はルールセットを変えずに要る権限を示し、GitHub の画面でマージする案内を出さない。422 は GitHub の応答を示す。"""
    world, apply, _ = _permitted_a(run)
    world.put_error = GitHubError("Validation Failed: bad rule", status=status)
    code, out = run(world, *apply)
    assert code == causes.exit_code(kind)
    assert _grouping(world) == "HEADGREEN" and _bodies(world, rp.APPLIED_MARK) == []
    detail = out["cause"]["detail"]
    assert ("リポジトリの管理者" in detail) is (kind == "github") and ("bad rule" in detail) is (kind == "refused")
    assert ("Administration: write" in detail and REPO in detail) is (kind == "github")
    assert "画面" not in detail and "merge" not in str(out.get("next", ""))


def test_5099_a_write_overlapping_another_change_stops_without_restoring_and_names_the_saved_json(run, tmp_path) -> None:
    world, apply, change = _permitted_a(run)
    world.after_put = lambda stored: stored.update(enforcement="disabled")
    code, out = run(world, *apply)
    assert code == causes.exit_code("precondition")
    (saved,) = tmp_path.glob(f"{change}-*-before.json")
    assert str(saved) in out["cause"]["detail"]
    assert len(_puts(world)) == 1 and _bodies(world, rp.APPLIED_MARK) == []
    # 打ち直しても、規則が同じだけでは適用済みとしない（無効にされたルールセットを、済んだと記録しない）
    code, _ = run(world, *apply)
    assert code == causes.exit_code("precondition")
    assert len(_puts(world)) == 1 and _bodies(world, rp.APPLIED_MARK) == []


def test_5099_a_change_made_after_the_identifier_was_computed_stops_before_the_write(run) -> None:
    """識別子を計算した後（意図を書いた後）に別の管理者が規則を足したら、PUT を送らない（足された規則を上書きで消さない）。"""
    world, apply, _ = _permitted_a(run)

    def meddle(body: str) -> None:
        if body.startswith(rp.INTENT_MARK):
            world.routes[("GET", f"/repos/{REPO}/rulesets/7")]["rules"].append({"type": "deletion"})

    world.after_post = meddle
    code, out = run(world, *apply)
    assert code == causes.exit_code("precondition") and _puts(world) == []
    assert {"type": "deletion"} in world.routes[("GET", f"/repos/{REPO}/rulesets/7")]["rules"]


def test_5099_a_change_made_while_waiting_for_the_write_turn_stops_before_the_write(run) -> None:
    """書き込みの順番を待つ間に別の管理者が規則を足したら、送る直前の突き合わせで止まり、PUT を送らない。"""
    world, apply, _ = _permitted_a(run)
    world.while_waiting = lambda: world.routes[("GET", f"/repos/{REPO}/rulesets/7")]["rules"].append({"type": "deletion"})
    code, out = run(world, *apply)
    assert code == causes.exit_code("precondition") and _puts(world) == []
    assert {"type": "deletion"} in world.routes[("GET", f"/repos/{REPO}/rulesets/7")]["rules"]


def test_5099_an_unknown_write_failure_is_not_resent_and_resumes_by_reading_the_ruleset(run) -> None:
    """結果の分からない PUT の失敗（5xx）は共通の再試行で送り直さず、打ち直しで今の状態を読み直して突き合わせる。"""
    world, apply, _ = _permitted_a(run)

    def applied_then_failed(stored: dict) -> None:  # 反映されたが、応答は 502 だった
        world.after_put = None
        raise GitHubError("Server Error", status=502)

    world.after_put = applied_then_failed
    code, out = run(world, *apply)
    assert code == causes.exit_code("transient") and out["next"]["argv"][3:] == apply
    assert world.put_once == [True]
    code, out = run(world, *apply)
    assert code == 0, out
    assert len(_puts(world)) == 1 and out["outputs"]["applied"]["source"] == "observed"


def test_5099_a_failure_after_the_write_is_resumed_by_recording_only_the_result(run) -> None:
    """書き込みの後に結果のコメントを書けなければ transient。打ち直しは書き込みを送らず、観測した結果（observed）だけを書く。"""
    world, apply, _ = _permitted_a(run)
    world.fail_post = rp.APPLIED_MARK
    code, out = run(world, *apply)
    assert code == causes.exit_code("transient") and out["next"]["argv"][3:] == apply
    world.fail_post = None
    code, out = run(world, *apply)
    assert code == 0, out
    assert len(_puts(world)) == 1
    (applied,) = _bodies(world, rp.APPLIED_MARK)
    rec = rp.parse_ruleset_record(applied, rp.APPLIED_MARK)
    assert rec is not None and rec.raw(rp.SOURCE) == "observed" and out["outputs"]["applied"]["source"] == "observed"


def test_5099_a_newer_permission_does_not_hide_the_finished_apply(run) -> None:
    """適用の後に同じ提示への別の有効な許可が記録されても、打ち直しは意図が参照した許可で適用済みを突き合わせし、書き込みを送らない。"""
    world = _world("HEADGREEN")
    _, read = run(world, "--repo", REPO)
    change = _changes(read)["A"]
    _, shown = run(world, *read["next"]["argv"][3:], "--on", "5")
    _, first = run(world, *shown["next"]["argv"][3:], *_chat(shown, change))
    apply = list(first["next"]["argv"][3:])
    world.fail_post = rp.APPLIED_MARK
    run(world, *apply)
    world.fail_post = None
    # 適用の後はルールセットが変わっていて `--permit --answer` は変更が無いと止まるので、同じ提示への別の有効な許可は記録を直接足して作る
    digest, scope = shown["outputs"]["presentation"]["hash"], rp.Scope(REPO, None, 7)
    statement = rp.approval_statement(digest, change, scope, "alice")
    given = rp.Given(digest, change, scope, rp.CHAT, "alice", "", "2026-12-02T11:00:00+09:00", statement)
    second = _add_comment(world, REPO, 5, rp.render_permission(given))
    assert second["url"] != first["outputs"]["permission"]
    code, out = run(world, *apply)
    assert code == 0, out
    assert len(_puts(world)) == 1
    (applied,) = _bodies(world, rp.APPLIED_MARK)
    rec = rp.parse_ruleset_record(applied, rp.APPLIED_MARK)
    assert rec is not None and rec.raw(rp.PERMISSION) == first["outputs"]["permission"]


def test_5099_failing_to_save_the_before_json_or_the_intent_sends_no_write(run, monkeypatch, tmp_path) -> None:
    world, apply, _ = _permitted_a(run)
    world.fail_post = rp.INTENT_MARK
    code, _ = run(world, *apply)
    assert code == causes.exit_code("transient") and _puts(world) == []
    world.fail_post = None
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(ci_setup, "_original_dir", lambda scope: blocker / "dir")
    code, _ = run(world, *apply)
    assert code == causes.exit_code("transient") and _puts(world) == []


def _gate_permission(
    run, world: World, evidence_body: str, author: Viewer = Viewer("alice", 5), number: int = 5, url: str = ""
) -> list[str]:
    """ゲートの経路の許可を記録し、`--apply` の引数を返す。証跡は PR `number` に書く（5 は許可と同じ PR で、記録の一覧と一緒に読む）。
    `url` を渡せば、`--evidence` に証跡のコメントの URL の代わりに渡す（`{id}` は証跡のコメントの ID）。"""
    _, read = run(world, "--repo", REPO)
    change = _changes(read)["A"]
    _, shown = run(world, *read["next"]["argv"][3:], "--on", "5")
    digest = shown["outputs"]["presentation"]["hash"]
    record = _add_comment(world, REPO, number, evidence_body.format(digest=digest, change=change), author)
    gate = ("--by", "alice", "--route", "design_gate", "--evidence", url.format(id=record["id"]) if url else record["url"])
    code, out = run(world, *shown["next"]["argv"][3:], *gate)
    assert code == 0, out
    return list(out["next"]["argv"][3:])


def _gate_record(answer: str = merge_approval.APPROVED, note: str = f"alice は {REPO} の変更 {{change}} を承認する") -> str:
    """設計承認ゲートの回答の記録（マージの承認の証跡の形）。`note` は本文の最後の行（`{change}` は `_gate_permission` が埋める）。"""
    target = merge_approval.MergeTarget(REPO, 5, "main", "a" * 40)
    row = merge_approval.MergeRow(answer, merge_approval.USER_BY, target, True, "run:design:p1", note=note + "\n")
    return merge_approval.render_merge_row(row)


APPROVED_GATE = _gate_record()


@pytest.mark.parametrize(
    ("evidence", "author", "written"),
    [
        (APPROVED_GATE, "alice", True),
        (_gate_record(note="alice は承認する"), "alice", False),
        (APPROVED_GATE, "bob", False),  # 承認者の名前を挙げただけの、別の人の記録
    ],
)
def test_5099_a_gate_permission_counts_only_when_its_evidence_names_the_change_and_the_target(run, evidence, author, written) -> None:
    """ゲートの証跡は、承認者本人が書き、変更と対象を挙げた記録だけを数える。"""
    world = _world("HEADGREEN")
    apply = _gate_permission(run, world, evidence, Viewer(author, 5 if author == "alice" else 6))
    code, _ = run(world, *apply)
    assert (code == 0) is written and bool(_puts(world)) is written


@pytest.mark.parametrize("number", [5, 6])
def test_5099_a_gate_evidence_url_whose_pr_number_differs_from_the_comment_is_not_counted(run, number) -> None:
    """証跡の URL の PR の番号が、コメントの実際の所属先と違えば、ID の示すコメントが承認でも数えない。"""
    world = _world("HEADGREEN")
    wrong = f"https://github.com/{REPO}/issues/{11 - number}#issuecomment-{{id}}"
    apply = _gate_permission(run, world, APPROVED_GATE, number=number, url=wrong)
    code, out = run(world, *apply)
    assert code == causes.exit_code("precondition") and "許可" in out["cause"]["detail"] and _puts(world) == []


def _edited_after_the_answer(world: World) -> None:
    next(c for c in world.comments[(REPO, 5)] if c["author"].login == "alice")["edited"] = "2026-12-02T09:00:00Z"


@pytest.mark.parametrize(
    ("evidence", "spoil"),
    [
        (_gate_record(merge_approval.REJECTED), None),  # 承認者本人が却下した記録
        (f"alice は {REPO} の変更 {{change}} を保留する", None),  # 承認者本人が保留した記録（ゲートの回答の形でない）
        (APPROVED_GATE, _edited_after_the_answer),  # 回答の後に編集された承認の記録
    ],
)
def test_5099_a_gate_record_that_rejects_holds_or_was_edited_is_not_counted(run, evidence, spoil) -> None:
    """ゲートの証跡は、そのゲートの回答を既存の判定規則で読んで承認のときだけ数え、編集された記録は数えない。"""
    world = _world("HEADGREEN")
    apply = _gate_permission(run, world, evidence)
    if spoil is not None:
        spoil(world)
    code, out = run(world, *apply)
    assert code == causes.exit_code("precondition") and "許可" in out["cause"]["detail"]
    assert _puts(world) == [] and _bodies(world, rp.INTENT_MARK) == []


def test_5099_apply_and_permit_together_are_invalid(run) -> None:
    code, _ = run(_world(), "--repo", REPO, "--apply", "--permit", "--present", "--on", "5", "--change", "x")
    assert code == causes.exit_code("invalid")
    code, _ = run(_world(), "--repo", REPO, "--apply", "--on", "5")
    assert code == causes.exit_code("invalid")


def _org_admins(world: World) -> None:
    for login in ("ndf-bot", "alice"):
        world.routes[("GET", f"/orgs/o/memberships/{login}")] = {"role": "admin", "state": "active"}


def test_5099_apply_writes_change_b_to_the_org_ruleset_without_a_merge_queue_rule_and_keeps_the_json_off_the_comment(run) -> None:
    world = _world("ALLGREEN", org=True)
    _org_admins(world)
    shown = _present_b(run, world)
    (b,) = run(world, *ORG_ARGS)[1]["outputs"]["changes"]
    scope = rp.Scope(REPO, "o", 70)
    statement = rp.approval_statement(shown["outputs"]["presentation"]["hash"], b["change"], scope, "alice")
    chat = ("--by", "alice", "--route", "chat", "--quote", statement, "--answered-at", "2026-12-02T10:00:00+09:00")
    _, permitted = run(world, *shown["next"]["argv"][3:], *chat)
    code, out = run(world, *permitted["next"]["argv"][3:])
    assert code == 0, out
    assert _puts(world) == ["/orgs/o/rulesets/70"]
    types = [r["type"] for r in world.routes[("GET", "/orgs/o/rulesets/70")]["rules"]]
    assert "merge_queue" not in types and {"workflows", "required_status_checks"} <= set(types)
    (intent,) = _bodies(world, rp.INTENT_MARK)
    assert "変更前の JSON" not in intent  # 組織のルールセットはハッシュだけ


def test_5099_a_permission_for_change_a_does_not_write_change_b(run) -> None:
    """A の提示と許可を指して B の識別子で適用しても、書き込みは送られない（B の許可で A は書かず、A の許可で B は書かない）。"""
    world, apply, _ = _permitted_a(run)
    _, full = run(_world("ALLGREEN", org=True), *ORG_ARGS)
    apply[apply.index("--change") + 1] = _changes(full)["B"]
    code, _ = run(world, *apply)
    assert code == causes.exit_code("precondition") and _puts(world) == []


def _permitted_b(run, world: World) -> list[str]:
    """B を提示して会話で許可し、適用のコマンドの引数を返す。"""
    shown = _present_b(run, world)
    (b,) = run(world, *ORG_ARGS)[1]["outputs"]["changes"]
    statement = rp.approval_statement(shown["outputs"]["presentation"]["hash"], b["change"], rp.Scope(REPO, "o", 70), "alice")
    chat = ("--by", "alice", "--route", "chat", "--quote", statement, "--answered-at", "2026-12-02T10:00:00+09:00")
    code, permitted = run(world, *shown["next"]["argv"][3:], *chat)
    assert code == 0, permitted
    return list(permitted["next"]["argv"][3:])


def test_5099_an_unreadable_org_membership_names_the_members_permission_instead_of_a_missing_permission(run) -> None:
    """組織のオーナーかを照会する権限がトークンに無い（403）ときは、許可が無いと言わず、組織の Members: read を示す。"""
    world = _world("ALLGREEN", org=True)
    _org_admins(world)
    apply = _permitted_b(run, world)
    for login in ("ndf-bot", "alice"):
        world.routes[("GET", f"/orgs/o/memberships/{login}")] = GitHubError("Forbidden", status=403)
    code, out = run(world, *apply)
    assert code == causes.exit_code("github") and "Members: read" in out["cause"]["detail"]
    assert "取り直す" not in out["cause"]["detail"] and _puts(world) == []


def test_5099_a_pinned_workflow_changed_after_the_permission_is_not_written(run) -> None:
    """固定先を開示した B で、許可の後に固定先のファイルが変わったら、提示の SHA で書かずに止まる。"""
    world = _world("ALLGREEN", org=True)
    world.routes[("GET", f"/repos/{PINNED}")]["visibility"] = "public"
    _org_admins(world)
    apply = _permitted_b(run, world)
    assert PIN_SHA in world.comments[(REPO, 5)][0]["body"]
    world.routes[("GET", f"/repos/{PINNED}/commits")] = [{"sha": "b" * 40}]
    code, _ = run(world, *apply)
    assert code == causes.exit_code("precondition") and _puts(world) == []


def test_5099_applying_change_b_reads_no_visibility_for_the_comments(run, monkeypatch) -> None:
    """意図と結果のコメントは、書き先の公開範囲を 1 回だけ読む（変更前の JSON はコメントへ載せないので、そのための照会はしない）。"""
    world = _world("ALLGREEN", org=True)
    _org_admins(world)
    apply = _permitted_b(run, world)
    asked: list[list[str]] = []
    original = SetupHub.visibilities
    monkeypatch.setattr(SetupHub, "visibilities", lambda self, repos: asked.append(sorted(repos)) or original(self, repos))
    code, out = run(world, *apply)
    assert code == 0, out
    assert asked.count([REPO]) == 1


def test_5099_a_different_before_json_of_the_same_change_does_not_overwrite_the_earlier_one(tmp_path, monkeypatch) -> None:
    """識別子は有効かどうか・迂回の設定を含まないので、同じ識別子で原文が違えば別のファイルに置き、前の原文を残す。"""
    monkeypatch.setattr(ci_setup, "_original_dir", lambda scope: tmp_path)
    scope = rp.Scope(REPO, None, 7)
    first = ci_setup_apply._save_before(scope, "c" * 16, {"enforcement": "active", "rules": []})
    second = ci_setup_apply._save_before(scope, "c" * 16, {"enforcement": "disabled", "rules": []})
    assert first.path != second.path and first.sha256 != second.sha256
    assert json.loads(Path(first.path).read_text(encoding="utf-8"))["enforcement"] == "active"


def test_5099_a_resume_on_another_clone_does_not_return_a_local_path_it_cannot_confirm(run, tmp_path) -> None:
    """打ち直した作業場所に、意図のハッシュと同じ原文が無ければ、絶対パスを返さず、相対パスと意図のコメントの URL を示す。"""
    world, apply, change = _permitted_a(run)
    world.fail_post = rp.APPLIED_MARK
    run(world, *apply)
    world.fail_post = None
    (saved,) = tmp_path.glob(f"{change}-*-before.json")
    saved.unlink()  # 別の端末やクローンから打ち直した
    code, out = run(world, *apply)
    assert code == 0, out
    before = out["outputs"]["applied"]["before"]
    assert before.startswith(".ndf/var/queue-setup/") and str(tmp_path) not in before
    (intent,) = [c["url"] for c in world.comments[(REPO, 5)] if c["body"].startswith(rp.INTENT_MARK)]
    assert intent in out["summary"]


def test_5099_an_unreadable_repository_permission_is_not_taken_as_a_missing_permission(run) -> None:
    """リポジトリの管理者かを照会できない（403）ときは、許可を取り直す案内でなく、要る権限を示す。"""
    world, apply, _ = _permitted_a(run)
    world.permission_error = GitHubError("Forbidden", status=403)
    code, out = run(world, *apply)
    assert code == causes.exit_code("github") and "Metadata: read" in out["cause"]["detail"]
    assert "取り直す" not in out["cause"]["detail"] and _puts(world) == []


def test_5099_a_rate_limited_owner_lookup_is_a_transient_stop_without_a_permission_hint(run) -> None:
    """組織のオーナーかの照会が API の上限に当たったときは、トークンの権限を変える案内でなく、打ち直しを返す。"""
    world = _world("ALLGREEN", org=True)
    _org_admins(world)
    apply = _permitted_b(run, world)
    world.routes[("GET", "/orgs/o/memberships/ndf-bot")] = GitHubError("rate limit", status=403, quota="rest")
    code, out = run(world, *apply)
    assert code == causes.exit_code("transient") and "Members" not in out["cause"]["detail"]
    assert out["next"]["argv"][3:] == apply and _puts(world) == []


def _resume_requests(run, number: int) -> tuple[int, int]:
    """証跡を PR `number` に置いて、期待値と違う打ち直しを打ち、証跡のコメントの REST の GET と GraphQL の要求の回数を返す。"""
    world = _world("HEADGREEN")
    apply = _gate_permission(run, world, APPROVED_GATE, number=number)
    world.after_put = lambda stored: stored.update(enforcement="disabled")
    run(world, *apply)
    evidence = next(c for c in world.comments[(REPO, number)] if c["author"].login == "alice")
    world.sent.clear()
    run(world, *apply)
    return world.sent.count(("GET", f"/repos/{REPO}/issues/comments/{evidence['id']}")), world.sent.count(("GRAPHQL", "nodes"))


def test_5099_one_apply_reads_the_same_gate_evidence_once(run) -> None:
    """意図があり今の状態が期待値と違う打ち直しでも、突き合わせと許可の確かめで同じ証跡のコメントを読み直さない。証跡が許可と同じ
    PR にあれば、記録の一覧と同じ GraphQL の要求で編集の情報を読み、証跡のための要求を足さない。"""
    (same_gets, same_graphql), (other_gets, other_graphql) = _resume_requests(run, 5), _resume_requests(run, 6)
    assert (same_gets, other_gets) == (0, 1) and other_graphql == same_graphql + 1


def test_5099_a_broken_before_json_kept_under_the_same_name_stops_before_the_write(run, tmp_path) -> None:
    """同じ名前で前に置いた変更前の JSON が壊れていれば、確保できていないので書き込まない。"""
    world, apply, change = _permitted_a(run)
    original = json.dumps(world.routes[("GET", f"/repos/{REPO}/rulesets/7")], ensure_ascii=False, indent=2, sort_keys=True)
    sha = hashlib.sha256(original.encode()).hexdigest()
    (tmp_path / f"{change}-{sha}-before.json").write_text("broken", encoding="utf-8")
    code, _ = run(world, *apply)
    assert code == causes.exit_code("precondition") and _puts(world) == []


@pytest.mark.parametrize("where", ["evidence", "put"])
def test_5099_a_rate_limit_while_reading_evidence_or_writing_is_a_transient_stop(run, monkeypatch, where) -> None:
    """API の上限は、証跡が無い・権限が足りないとは扱わず、同じ --apply で打ち直せる transient にする。"""
    world = _world("HEADGREEN")
    apply = _gate_permission(run, world, APPROVED_GATE, number=6)
    limited = GitHubError("rate limit", status=403, quota="rest")
    if where == "put":
        world.put_error = limited
    else:
        evidence = next(c for c in world.comments[(REPO, 6)] if c["author"].login == "alice")["id"]
        read = SetupHub.comment

        def comment(self, comment_id: int):
            if comment_id == evidence:
                raise limited
            return read(self, comment_id)

        monkeypatch.setattr(SetupHub, "comment", comment)
    code, out = run(world, *apply)
    assert code == causes.exit_code("transient") and out["next"]["argv"][3:] == apply
    assert "Administration" not in out["cause"]["detail"] and _bodies(world, rp.APPLIED_MARK) == []
    # 書き込みの失敗は、前の送信が反映されていることがあるので「変えていない」と言い切らない
    assert ("変えていない" in out["cause"]["detail"]) is (where == "evidence")


def test_5099_a_rate_limit_while_resuming_does_not_claim_the_ruleset_is_unchanged(run, monkeypatch) -> None:
    """書き込みの後に結果を書けなかった適用の打ち直しで、証跡の読み取りが上限に当たっても、ルールセットを変えていないとは報告しない。"""
    world = _world("HEADGREEN")
    apply = _gate_permission(run, world, APPROVED_GATE, number=6)
    world.fail_post = rp.APPLIED_MARK
    run(world, *apply)
    world.fail_post = None
    evidence = next(c for c in world.comments[(REPO, 6)] if c["author"].login == "alice")["id"]
    read = SetupHub.comment

    def comment(self, comment_id: int):
        if comment_id == evidence:
            raise GitHubError("rate limit", status=403, quota="rest")
        return read(self, comment_id)

    monkeypatch.setattr(SetupHub, "comment", comment)
    code, out = run(world, *apply)
    assert code == causes.exit_code("transient") and out["next"]["argv"][3:] == apply
    assert "変えていない" not in out["cause"]["detail"] and "適用済みかは確かめられていない" in out["cause"]["detail"]
    assert len(_puts(world)) == 1
