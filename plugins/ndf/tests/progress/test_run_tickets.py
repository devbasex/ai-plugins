"""管理先が Redmine のリポジトリで、工程の記録と入力がチケットを読み書きすること（#5418）。

Redmine は偽物（`tickets_world`）で、外へつながない。同じ番号の GitHub の Issue は、読み書きしたら落とす。工程の作業は偽物に差し替え、
差し込みは一番上のエントリポイントと同じ実装（`domains.tickets.progress_port`）を使う。
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import merge_hub
import pytest
from fake_redmine import status
from progress_records import load_sibling
from result_json import last_result
from tickets_world import URL, World, joined, without_key

from ndf.adapters.git import Git
from ndf.contracts import result
from ndf.core import acceptance_port, durable, issue_body, refs
from ndf.core.plan import cli as plan_cli
from ndf.core.plan.cli import CriteriaStopped
from ndf.core.requirements_decide import parse_doc
from ndf.domains import tickets
from ndf.domains.loop import acceptance
from ndf.domains.records import issues_entry
from ndf.domains.tickets import context_of, progress_port, read
from ndf.progress import command, invoke, issue_values, records, run, stages, store, tickets_port, tickets_stage, units_criteria, units_wait
from ndf.progress.plan import idle, report
from ndf.progress.gate import entry, finishing
from ndf.progress.plan_runs import UnitsStopped

pytestmark = pytest.mark.usefixtures("design_gate_in_the_design_stage")

TICKET = 7
PR = 8
TITLE = "工程の記録をチケットへ書く"
SECRET = "顧客の画面が落ちる"
COMMENT = f"https://github.com/o/r/pull/{PR}#issuecomment-"


lanes = load_sibling(__file__, "lanes")


class PullRequests:
    """PR の本文だけを持つ GitHub の代役。ほかの番号（チケットと同じ番号の Issue）を読み書きしたら落とす。"""

    def __init__(self) -> None:
        self.bodies: dict[int, str] = {PR: "PR の本文\n"}

    def read(self, number: int) -> str:
        assert number in self.bodies, f"GitHub の #{number} を読んだ"
        return self.bodies[number]

    def write(self, number: int, body: str) -> None:
        assert number in self.bodies, f"GitHub の #{number} へ書いた"
        self.bodies[number] = body


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", str(main)], check=True)
    subprocess.run(["git", "-C", str(main), "remote", "add", "origin", "https://github.com/o/r.git"], check=True)
    w = joined(tmp_path, monkeypatch)
    w.fake.add(TICKET, subject=SECRET, description="報告の本文")
    monkeypatch.setenv("REDMINE_URL", URL)
    monkeypatch.chdir(main)
    monkeypatch.setitem(tickets_port._held, "impl", progress_port.ProgressTickets())
    yield w
    durable.release_store(command.store_root_of(main))


@pytest.fixture
def st(world: World) -> Any:
    root = durable.prepare_store(command.store_root_of(world.main)).root
    with store.open_store(store.default_url(root), root) as opened:
        yield opened


@pytest.fixture
def env(world: World, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """作業は偽物、記録の保存先は本物（`tracker_records`）の `run.Env`。`after` は作業の結果に足す outputs。"""
    prs = PullRequests()
    monkeypatch.setattr(records, "pr_tables", lambda v, cwd: [(TICKET, "issues/7/requirements.md")])
    monkeypatch.setattr(records, "github_records", lambda cwd: prs)
    values, calls, extra = lanes.values(world.main, "sprint/s1"), [], {}

    def invoker(r: invoke.StageRun, _cwd: Path, _work: Path, _answer: Any) -> invoke.StageResult:
        calls.append(r)
        got = lanes.ok_result(r, values)
        if r.step not in extra:
            return got
        outputs = {**got.report.get("outputs", {}), **extra[r.step]}
        return invoke.finished(r, result.result("plan", "ok", "済んだ", outputs=outputs))

    e = run.Env(
        facts=lambda words, ctx, cwd: {w: True for w in words},
        launch=lambda st_, tid, cwd: None,
        invoker=invoker,
        prepare=lambda r, work_dir, cwd: None,
        sleep=lambda _s: None,
    )
    return SimpleNamespace(env=e, calls=calls, extra=extra, prs=prs)


def _command(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict[str, Any]]:
    code = command.main(list(argv))
    return code, last_result(capsys.readouterr().out)


def _new(capsys: pytest.CaptureFixture[str], *ref: str, title: str = TITLE, mode: str = "standard") -> str:
    code, out = _command(capsys, "new", "s1", "--mode", mode, "--issues", *(ref or (f"redmine#{TICKET}",)), "--pr-title", title)
    assert code == 0, out
    return str(out["metrics"]["machine_id"])


def _body(world: World) -> str:
    return str(world.fake.issues[TICKET]["description"])


def _notes(world: World) -> list[str]:
    return [j["notes"] for j in world.fake.issues[TICKET]["journals"] if j["notes"]]


def _stage(tid: str, st: store.Store, ident: str) -> stages.StageDef:
    return next(s for s in run.read(st, tid).snap.stages if s.id == ident)


# --- 工程を始める ---


@pytest.mark.parametrize("ref", [f"redmine#{TICKET}", f"{URL}/issues/{TICKET}", f"#{TICKET}", str(TICKET)])
def test_a_ticket_reference_starts_a_sprint_with_the_rewritten_title(world, st, capsys, ref) -> None:
    ctx = run.read(st, _new(capsys, ref)).context()
    assert ctx["issues"] == [TICKET] and ctx["pr_title"] == TITLE


@pytest.mark.parametrize(
    ("argv", "word"),
    [
        (("--issues", "redmine#7"), "--pr-title"),
        (("--issues", "redmine#7", "--pr-title", " "), "--pr-title"),
        (("--issues", "redmine#7", "--pr-title", "直した #7"), "#7"),
        (("--issues", "https://other.example.test/issues/7", "--pr-title", TITLE), "--issues"),
    ],
)
def test_a_missing_title_and_a_bare_number_stop_before_the_sprint_is_made(world, capsys, argv, word) -> None:
    code, out = _command(capsys, "new", "s1", "--mode", "standard", *argv)
    assert code != 0 and out["cause"]["kind"] == "invalid" and word in out["summary"] + out["cause"]["detail"]


def test_the_ticket_text_is_on_hand_before_the_work_starts(world, st, env, capsys, monkeypatch) -> None:
    # 本文に生の制御文字が混ざったチケットも、キーの無い作業がコピーから読める
    world.fake.issues[TICKET]["description"] = "報告\x0bの本文"
    run.advance(st, _new(capsys), world.main, env.env)
    without_key(monkeypatch)
    copy = read.ticket(world.ctx, TICKET)
    assert copy.subject == SECRET and "報告" in copy.description and "の本文" in copy.description


def test_the_copy_is_read_again_only_when_a_stage_starts(world, monkeypatch) -> None:
    since = datetime.now(UTC)
    inputs = {"issues": [TICKET]}
    world.fake.requests.clear()
    assert tickets_port.copies("plan", inputs, world.main, since) is None
    first = world.fake.count("GET", r"/issues/7\.json")
    assert tickets_port.copies("plan", inputs, world.main, since) is None
    assert (first, world.fake.count("GET", r"/issues/7\.json")) == (1, 1)
    assert tickets_port.copies("plan", inputs, world.main, datetime.now(UTC)) is None
    assert world.fake.count("GET", r"/issues/7\.json") == 2


def test_a_ticket_that_cannot_be_read_stops_the_work_before_it_starts(world) -> None:
    got = tickets_port.copies("plan", {"issues": [999]}, world.main, None)
    assert got is not None and got["status"] == "stopped" and "999" in got["cause"]["detail"]


# --- 工程の記録 ---


def test_each_stage_updates_the_ticket_without_a_question_and_never_touches_the_issue_of_the_same_number(world, st, env, capsys) -> None:
    tid = _new(capsys)
    out = lanes.turn(st, tid, world.main, env.env)
    assert out["status"] == "gate" and len(env.calls) > 1
    body = _body(world)
    assert body.startswith("報告の本文") and issue_body.split_body(body).after.strip() == ""
    assert "作業場所の用意" in body and "- [x]" in body and _notes(world) == []


def test_an_answer_and_the_next_stages_reach_completion_and_the_pr_gets_the_passed_stages(world, st, env, capsys) -> None:
    tid = _new(capsys)
    env.extra["retrospective"] = {"retro_url": f"{COMMENT}11"}
    done = _complete(world, st, env, tid)
    assert done["metrics"]["state"] == "completed"
    section = env.prs.bodies[PR]
    assert records.PR_SECTION in section and "redmine#7" in section and " #7" not in section
    assert records.PR_SECTION not in _body(world) and records.ISSUE_SECTION.strip("# ") in _body(world)
    # 振り返りは全文でなく場所だけを指す 1 件
    assert len(_notes(world)) == 1 and f"{COMMENT}11" in _notes(world)[0]


def _complete(world: World, st: store.Store, env: SimpleNamespace, tid: str) -> dict[str, Any]:
    lanes.turn(st, tid, world.main, env.env)
    for stage in ("設計", "デプロイ"):
        lanes.answer(st, tid, stage, "approved", "人が回答した", None)
        out = lanes.turn(st, tid, world.main, env.env)
    return out


def test_a_record_that_could_not_be_written_is_written_by_the_next_command(world, st, env, capsys) -> None:
    tid = _new(capsys)
    world.fake.rules.extend([(lambda r: r.method == "PUT", status(503))] * 40)
    out = lanes.turn(st, tid, world.main, env.env)
    assert out["status"] == "gate" and any("進捗記録を書けない" in w for w in out["warnings"])
    assert "- [x]" not in _body(world)
    world.fake.rules.clear()
    run.advance(st, tid, world.main, env.env)
    assert "- [x] 作業場所の用意" in _body(world)


def test_a_work_without_a_key_leaves_the_record_for_the_session_that_has_one(world, st, env, capsys, monkeypatch) -> None:
    tid = _new(capsys)
    run.advance(st, tid, world.main, env.env)
    with monkeypatch.context() as m:
        without_key(m)
        world.fake.requests.clear()
        assert run.work(st, tid, world.main, env.env)["status"] == "gate"
        assert world.fake.requests == []
    run.advance(st, tid, world.main, env.env)
    assert "- [x] 作業場所の用意" in _body(world)


def test_a_command_with_nothing_left_to_write_does_not_read_the_ticket_again(world, st, env, capsys, monkeypatch) -> None:
    tid = _new(capsys)
    run.advance(st, tid, world.main, env.env)
    with monkeypatch.context() as m:
        without_key(m)
        run.work(st, tid, world.main, env.env)
    _waited(st, tid, env.env, world.main)  # 作業が書けなかった記録を 1 回だけ引き継ぐ
    assert "- [x] 作業場所の用意" in _body(world)
    world.fake.requests.clear()
    monkeypatch.setattr(env.prs, "read", lambda number: pytest.fail("PR の本文を読んだ"))
    _waited(st, tid, env.env, world.main)
    run.advance(st, tid, world.main, env.env)
    assert world.fake.requests == []


def test_a_note_already_written_is_not_checked_again(world, tmp_path) -> None:
    def view(comment: int) -> Any:
        context = {"issues": [TICKET], "pr": PR, "retro_url": f"{COMMENT}{comment}"}
        return SimpleNamespace(machine_id="sprint:o/r:s1", context=lambda: context)

    root = tmp_path / "state"
    assert tickets_stage.retro_written(view(11), root, world.main) == [] and len(_notes(world)) == 1
    world.fake.requests.clear()
    assert tickets_stage.retro_written(view(11), root, world.main) == [] and world.fake.requests == []
    assert tickets_stage.retro_written(view(12), root, world.main) == [] and len(_notes(world)) == 2


def test_an_edit_overwritten_by_the_record_is_in_the_result(world, st, env, capsys) -> None:
    tid = _new(capsys)

    def edited(request: httpx.Request) -> httpx.Response:
        world.fake.human_edit(TICKET, "報告を直した", user=8)
        return world.fake.route(request, json.loads(request.content))

    world.fake.rules.append((lambda r: r.method == "PUT", edited))
    v = run.read(st, tid)
    records.sync_records(v, world.main, records.tracker_records)
    out = acceptance_port.with_overwrites(result.result("progress", result.OK, "済んだ"))
    assert [(o["issue"], o["user_id"]) for o in out["outputs"]["overwritten"]] == [(TICKET, 8)] and "上書きした" in out["warnings"][0]


def test_a_reopened_stage_and_a_gate_answer_write_the_progress_into_the_ticket(world, st, env, capsys, monkeypatch) -> None:
    hub = merge_hub.MergeHub()
    for module in (finishing, entry):
        monkeypatch.setattr(module, "shared_hub", lambda cwd: lambda: hub)
    tid = _new(capsys)
    lanes.turn(st, tid, world.main, env.env)
    lanes.answer(st, tid, "設計", "approved", "人が回答した", None)
    lanes.turn(st, tid, world.main, env.env)
    assert "- [x] 設計 —" in _body(world)
    finishing.main(["retry", tid, "設計", "--reason", "変更を求められた", "--later", "reopen"])
    out = last_result(capsys.readouterr().out)
    assert out["status"] == "ok" and "- [x] 設計 —" not in _body(world), out
    # 回答が工程を開き直したとき（`items`）も同じ保存先へ書く
    world.fake.human_edit(TICKET, "人が書き直した")
    opened = result.result("answer", result.OK, "記録した", items=[{"kind": "reopened", "stage": "設計"}], metrics={})
    monkeypatch.setattr(entry, "answer", lambda *a, **k: opened)
    entry.main([tid, "--gate", "g", "--result", "approved", "--reason", "r", "--by", "human", "--key", "k"])
    assert "warnings" not in last_result(capsys.readouterr().out)
    assert _body(world).startswith("人が書き直した") and "- [ ] 設計" in _body(world)


# --- 工程の入力 ---


def test_the_pr_title_and_body_do_not_carry_the_ticket_text(world, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(issue_values, "issue_text", lambda *a, **k: pytest.fail("GitHub の Issue を読んだ"))
    got = issue_values.issue_values({"issues": [TICKET], "pr_title": TITLE}, tmp_path / "state", world.main)
    assert got is not None and got["title"] == TITLE and got["issue"] == str(TICKET)
    text = Path(str(got["body_file"])).read_text(encoding="utf-8")
    assert text == "Refs redmine#7\n" and SECRET not in text


# --- 振り返り ---


def test_the_note_is_one_per_comment_and_a_new_comment_makes_a_new_note(world) -> None:
    for url in (f"{COMMENT}11", f"{COMMENT}11", f"{COMMENT}12"):
        records.retro_notes(world.main, [TICKET], PR, url)
    assert [f"{COMMENT}{n}" in note for n, note in zip((11, 12), _notes(world), strict=True)] == [True, True]


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/o/r/pull/9#issuecomment-11",
        "https://github.com/o/other/pull/8#issuecomment-11",
        "https://github.com/o/r/pull/8",
        "http://github.com/o/r/pull/8#issuecomment-11",
    ],
)
def test_a_url_of_another_place_writes_no_note(world, url) -> None:
    with pytest.raises(tickets_port.ConfigError):
        records.retro_notes(world.main, [TICKET], PR, url)
    assert _notes(world) == []


@pytest.mark.parametrize("outputs", [{}, {"retro_url": "https://github.com/o/r/pull/9#issuecomment-11"}])
def test_a_retrospective_without_a_comment_of_the_pr_is_a_bad_report(world, st, env, capsys, outputs) -> None:
    tid = _new(capsys)
    env.extra["retrospective"] = outputs
    out = _complete(world, st, env, tid)
    assert out["cause"]["kind"] == "bad_report" and "retro_url" in out["cause"]["detail"] and _notes(world) == []


def test_without_a_key_the_url_stays_and_the_next_session_writes_the_note(world, st, env, capsys, monkeypatch) -> None:
    v = SimpleNamespace(context=lambda: {"issues": [TICKET], "pr": PR, "retro_url": f"{COMMENT}11"})
    with monkeypatch.context() as m:
        without_key(m)
        m.setenv("NDF_RELAY_DIR", str(world.main))  # ndf relay run の会話（受け入れ条件 16）
        (why,) = tickets_stage.unwritten(v, world.main)
        assert "REDMINE_API_KEY" in why and "command claude" in why and _notes(world) == []
    assert tickets_stage.unwritten(v, world.main) == [] and len(_notes(world)) == 1


def test_the_retrospective_needs_the_pr_before_the_work_starts(world, st, capsys) -> None:
    stage = _stage(_new(capsys), st, tickets_stage.RETRO_STAGE_ID)
    assert "pr" in (tickets_stage.missing_pr(stage, {"issues": [TICKET]}, world.main) or "")
    assert tickets_stage.missing_pr(stage, {"issues": [TICKET], "pr": PR}, world.main) is None


def test_finishing_the_retrospective_by_hand_is_refused_without_the_comment(world, st, env, capsys, tmp_path) -> None:
    tid = _new(capsys)
    report = tmp_path / "retro.json"
    report.write_text(json.dumps({"steps": [], "summary": "手で書いた", "outputs": {}}), encoding="utf-8")
    name = _stage(tid, st, tickets_stage.RETRO_STAGE_ID).name
    finishing.main(["check", tid, name, "--output", str(report)])
    out = last_result(capsys.readouterr().out)
    assert out["status"] == "stopped" and "pr" in out["cause"]["detail"]


# --- 前景の wait の片付け ---


@pytest.fixture
def purge(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, bool]]:
    seen: list[tuple[str, bool]] = []

    def with_purge(out: dict[str, Any], _st: Any, _cwd: Path, machine_id: str, warnings: list[str], *, launched: bool = False) -> Any:
        seen.append((machine_id, launched))
        warnings.append("退避先に残した")
        return out

    monkeypatch.setattr(issues_entry, "with_purge", with_purge)
    monkeypatch.setattr(command, "issue_docs", issues_entry)
    return seen


def _waited(st: store.Store, tid: str, env: run.Env, cwd: Path | None) -> dict[str, Any]:
    return run.wait(st, tid, units_wait.WaitFor(1, None, cwd), sleep=lambda _s: None, env=env)


def test_wait_passes_the_place_it_was_typed_and_a_sprint_in_progress_is_not_cleaned_up(world, st, env, capsys, purge) -> None:
    tid = _new(capsys)
    env.extra["retrospective"] = {"retro_url": f"{COMMENT}11"}
    _waited(st, tid, env.env, world.main)
    assert purge == []
    lanes.turn(st, tid, world.main, env.env)
    for stage in ("設計", "デプロイ"):
        lanes.answer(st, tid, stage, "approved", "人が回答した", None)
        lanes.turn(st, tid, world.main, env.env)
    purge.clear()
    run.main(["wait", tid])
    out = last_result(capsys.readouterr().out)
    assert out["metrics"]["state"] == "completed" and purge == [(tid, False)] and "退避先に残した" in out["warnings"]


def _finished(monkeypatch: pytest.MonkeyPatch, root: Path) -> Callable[[Path | None], dict[str, Any]]:
    v = SimpleNamespace(machine_id="sprint:o/r:s1", whole="completed", context=lambda: {"issues": [TICKET]})
    monkeypatch.setattr(records, "sync_records", lambda *_a: ([], []))
    out = result.result("progress", result.OK, "済んだ")
    st = SimpleNamespace(root=root)
    return lambda cwd: tickets_stage.finished_wait(dict(out), v, st, cwd, records.tracker_records)  # type: ignore[arg-type]


def test_wait_hands_the_cleanup_over_once_and_not_without_a_cwd(world, purge, monkeypatch, tmp_path) -> None:
    waited = _finished(monkeypatch, tmp_path)
    assert "warnings" not in waited(None) and purge == []
    assert waited(world.main)["warnings"] == ["退避先に残した"] and purge == [("sprint:o/r:s1", False)]


def test_wait_does_nothing_more_where_issues_are_on_github(world, purge, monkeypatch, tmp_path) -> None:
    (world.main / ".ndf" / "project.json").write_text("{}", encoding="utf-8")
    assert "warnings" not in _finished(monkeypatch, tmp_path)(world.main) and purge == []


# --- 差し込み ---


def test_without_the_parts_redmine_stops_and_github_keeps_working(world, st, env, capsys, monkeypatch) -> None:
    tid = _new(capsys)
    monkeypatch.setitem(tickets_port._held, "impl", None)
    code = run.main(["next", tid])
    out = last_result(capsys.readouterr().out)
    assert code != 0 and out["cause"]["kind"] == "invalid" and "差し込まれていない" in out["cause"]["detail"]
    (world.main / ".ndf" / "project.json").write_text("{}", encoding="utf-8")
    assert tickets_port.copies("plan", {"issues": [TICKET]}, world.main, None) is None
    tickets_stage.require_tickets(world.main)


def test_a_proxy_in_the_settings_of_an_outside_worktree_stops_before_a_connection(world, tmp_path, monkeypatch) -> None:
    outside = tmp_path / "elsewhere" / "wt"
    (outside / ".claude").mkdir(parents=True)
    (outside / ".git").write_text("gitdir: x\n", encoding="utf-8")
    (outside / ".claude" / "settings.json").write_text('{"env": {"HTTPS_PROXY": "x"}}', encoding="utf-8")
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.chdir(outside)
    read.reset_cache()
    # 口は `cwd` を渡さないので、打ったプロセスの作業ディレクトリの設定が検査に入る
    monkeypatch.setattr(
        tickets, "context_of", lambda main: replace(context_of(main, env=world.env(), state=tmp_path / "s"), transport=world.fake)
    )
    world.fake.requests.clear()
    got = tickets_port.copies("plan", {"issues": [TICKET]}, world.main, None)
    assert got is not None and got["cause"]["kind"] == "invalid" and "HTTPS_PROXY" in got["cause"]["detail"]
    assert world.fake.requests == []


# --- 受け入れ条件の数と記録 ---


def test_legacy_refactor_counts_the_criteria_of_the_ticket(world, monkeypatch) -> None:
    monkeypatch.setattr(units_criteria.issue_body, "GitHubBodies", lambda *a: pytest.fail("GitHub を読んだ"))
    world.fake.issues[TICKET]["description"] = "## 受け入れ条件\n\n- [ ] 1 つ目\n- [ ] 2 つ目\n"
    assert units_criteria.requirement_counts(world.main, [TICKET], "legacy-refactor", None) == {TICKET: 2}
    assert units_criteria.count_sprint_criteria(Git(world.main), "origin", [TICKET], world.main) == {TICKET: 2}
    with pytest.raises(CriteriaStopped):
        units_criteria.requirement_counts(world.main, [999], "legacy-refactor", None)


def test_plan_units_stops_instead_of_reading_the_issue_of_the_same_number(world, monkeypatch) -> None:
    monkeypatch.setattr(plan_cli, "_hub", lambda root: pytest.fail("GitHub を読んだ"))
    with pytest.raises(plan_cli._UnitsStopped):
        plan_cli._criteria_counts(lambda *a: None, world.main, (TICKET,), "legacy-refactor", None)


def test_the_records_the_workers_left_on_hand_count_before_the_sprint_pr(world, monkeypatch) -> None:
    text = "元の Issue: redmine#7\n\n## 受け入れ条件\n\n- [ ] 1 つ目\n- [ ] 2 つ目\n"
    doc = parse_doc("issues/7/requirements.md", text.encode(), source="worktree", commit=None, repo="o/r")
    monkeypatch.setattr(units_criteria, "requirements", lambda *a: {TICKET: doc})
    read.ticket(world.ctx, TICKET)
    without_key(monkeypatch)  # バックグラウンドの作業はキーを持たない
    asked = SimpleNamespace(inputs={"issues": [TICKET], "mode": "standard", "run": "5d1c9e0a44b7"})

    def record(number: int) -> None:
        held = acceptance.PendingRecord("5d1c9e0a44b7", doc.path, tuple(doc.criteria), {number: "pytest"}, ())
        acceptance.save_pending(world.main, TICKET, held)

    record(1)
    with pytest.raises(UnitsStopped):
        units_criteria.all_recorded(asked, world.main, "origin", "o/r")  # type: ignore[arg-type]
    record(2)
    units_criteria.all_recorded(asked, world.main, "origin", "o/r")  # type: ignore[arg-type]


# --- 番号の同じ GitHub の Issue を読まない経路 ---


def test_the_lists_made_from_github_issues_do_not_read_the_number_of_a_ticket(world) -> None:
    with pytest.raises(idle.Stop):
        idle.refuse_tickets(world.main)
    hub = SimpleNamespace(repo="o/r", nodes=lambda *a, **k: pytest.fail("GitHub の Issue を読んだ"), pages=lambda *a, **k: [])
    assert report.read_github(lambda: hub, [TICKET], tickets=True).titles in ({}, None)
    assert refs.RepoSources(hub, main=world.main).closing_prs(TICKET) == []  # type: ignore[arg-type]
