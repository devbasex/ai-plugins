"""cross-refactoring の当たらない判定（`exempted`。#5037 の条件 10・14）。

担当の回答の受け取り・提案と項目の結び付け・実行点の確かめ直し・続きからの再開・伏せた出力を、担当と GitHub の代わりで通す。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest

from ndf.adapters import agents, git, github
from ndf.domains.crossrefactor import cli, collect, drive, drive_report, items_decide, launch, report_decide, store, tests_decide, verify
from ndf.domains.crossrefactor.drive_types import Snapshot
from ndf.domains.crossrefactor.symbols_decide import Touched, resolve_symbol
from ndf.domains.records import environments_decide as ed
from ndf.progress import model

from ._drive_world import (
    BRANCH,
    NEW,
    PR,
    Comments,
    Definitions,
    FakeAgents,
    FakeHub,
    Watched,
    World,
    base_acts,
    commit_at,
    commit_in,
    fake_ci,
    make_world,
    ports,
    sh,
)

HOST, ACCOUNT = "app.example.test", "000000000000"
OLD, NOW = "a" * 40, "b" * 40


def definition(*, ended: bool = False, private: tuple[str, ...] = (HOST, ACCOUNT), target: str = "開発の DB") -> str:
    env: dict[str, Any] = {"name": "dev-alpha", "stage": "development", "targets": [target, "検証の API"], "private": list(private)}
    if ended:
        env["ended"] = {"on": "2026-12-12", "reason": "published"}
    return json.dumps({"version": 1, "unreleased": [env]})


GOOD = {
    "item": "C4", "environment": "dev-alpha", "target": 0, "operation": "delete", "matched_by": "host", "restore": "regenerate",
}  # fmt: skip
KEPT = {**GOOD, "environment": 0, "matched": True}
BAD = {"item": "C3", "matched": False}
PROPOSAL = {"path": "src/geo.py", "symbol": "area", "title": "式に名前を付ける", "reason": f"接続先 {HOST} を消す", "exempted": [GOOD]}
PLANNED = {"path": "src/geo.py", "symbol": "area", "title": "式に名前を付ける", "reason": "r", "from": ["P-001"], "tier": "high"}


def same(texts: Any) -> list[str]:
    return list(texts)


# --- 関数の解決と、提案との結び付け ---


@pytest.mark.parametrize(
    ("names", "symbol", "want"),
    [
        ({"Worker.run"}, "run", "Worker.run"),
        ({"Worker.run"}, "Worker.run", "Worker.run"),
        ({"Worker.run", "Other.run"}, "run", None),
        ({"Worker.run"}, "Worker", None),
        ({"area"}, "other", None),
    ],
)
def test_a_symbol_resolves_to_the_only_touched_function_it_names(names, symbol, want) -> None:
    assert resolve_symbol("a.py", symbol, Touched({"a.py": frozenset(names)})) == want


def test_a_file_without_a_syntax_tree_resolves_nothing() -> None:
    assert resolve_symbol("a.go", "run", Touched({}, ("a.go",))) is None


TOUCHED = Touched({"a.py": frozenset({"Worker.run", "other"})}, ("m.go",))


def proposals(*rows: dict[str, Any]) -> list[dict[str, Any]]:
    full = [{"path": "a.py", "title": f"t{n}", "reason": "r", **r} for n, r in enumerate(rows)]
    return items_decide.merge_proposals({"codex": full})[0]


def planned(held: list[dict[str, Any]], **over: Any) -> dict[str, Any]:
    row = {"path": "a.py", "symbol": "Worker.run", "title": "t", "reason": "r", **over}
    items, _ = items_decide.plan_items([row], TOUCHED, held)
    return items[0]


HELD = {"symbol": "run", "exempted": [KEPT], "exempted_commit": OLD}


def test_the_judgement_of_a_proposal_survives_a_planner_that_drops_it() -> None:
    got = planned(proposals(HELD), **{"from": ["P-001"]})
    assert (got["exempt_state"], got["exempted"], got["exempted_commit"], got["status"]) == ("accepted", [KEPT], OLD, "open")


def test_two_merged_proposals_keep_both_judgements_even_when_one_is_not_named() -> None:
    second = {**KEPT, "target": 1}
    got = planned(proposals(HELD, {**HELD, "symbol": "Worker.run", "exempted": [second]}), **{"from": ["P-001"]})
    assert got["exempted"] == [KEPT, second] and got["exempt_state"] == "accepted"


def test_the_same_proposal_of_two_runtimes_lists_both_judgements() -> None:
    row = {"path": "a.py", "title": "t", "reason": "r", **HELD}
    (got,), _ = items_decide.merge_proposals({"codex": [row], "kiro": [{**row, "exempted": [BAD]}]})
    assert got["exempted"] == [KEPT, BAD] and got["by"] == ["codex", "kiro"]


def test_an_unmatched_judgement_of_a_proposal_defers_the_item() -> None:
    got = planned(proposals({**HELD, "exempted": [BAD]}), **{"from": ["P-001"]})
    assert (got["exempt_state"], got["status"]) == ("unmatched", "deferred")
    assert "C3" in got["reason"]


@pytest.mark.parametrize(
    "over",
    [{}, {"from": []}, {"from": ["P-001", "P-999"]}, {"from": ["P-001", "P-002"]}, {"symbol": "other", "from": ["P-001"]}],
    ids=["from が無い", "空", "知らない番号", "別の関数の番号も含む", "別の関数の提案だけ"],
)
def test_an_item_that_cannot_be_bound_to_the_judged_proposal_is_deferred(over) -> None:
    got = planned(proposals(HELD, {"symbol": "other"}), **over)
    assert (got["exempt_state"], got["status"]) == ("unbound", "deferred")
    assert got["reason"] == items_decide.EXEMPT_REASONS[items_decide.ExemptState.UNBOUND]


def test_a_judged_proposal_whose_function_is_ambiguous_defers_items_of_the_same_file() -> None:
    touched = Touched({"a.py": frozenset({"Worker.run", "Other.run", "other"})})
    rows = [{"path": "a.py", "symbol": "other", "title": "t", "reason": "r", "from": ["P-002"]}]
    items, _ = items_decide.plan_items(rows, touched, proposals(HELD, {"symbol": "other"}))
    assert items[0]["exempt_state"] == "unbound"


@pytest.mark.parametrize("row", [{"path": "m.go", "symbol": "run"}, {"symbol": "Worker"}, {"from": ["P-999"]}])
def test_without_any_judgement_only_the_range_check_decides(row) -> None:
    got = planned(proposals({"symbol": "run"}, {"symbol": "other"}), **row)
    assert got["status"] == "open" and "exempt_state" not in got


def test_the_state_written_by_the_planner_is_not_taken() -> None:
    assert "exempt_state" not in planned(proposals({"symbol": "run"}), exempt_state="accepted")


# --- 回答の保存の形 ---


def _received(row: dict[str, Any], *values: str) -> dict[str, Any]:
    return items_decide.kept_row(row, TOUCHED, ed.masker(values), lambda raw: [KEPT], OLD)


def test_received_keeps_the_names_to_run_and_masks_the_shown_ones() -> None:
    got = _received({"path": "a.py", "symbol": "Worker.run", "title": f"{HOST} を直す", "note": "知らない欄"}, HOST, "Worker.run")
    assert got == {
        "path": "a.py", "shown_path": "a.py", "symbol": "Worker.run", "shown_symbol": ed.MASKED, "title": f"{ed.MASKED} を直す",
    }  # fmt: skip


@pytest.mark.parametrize("row", [{"path": HOST, "symbol": "run"}, {"path": "m.go", "symbol": HOST}, {"path": "a.py", "symbol": HOST}])
def test_received_masks_names_that_are_not_needed_to_run(row) -> None:
    assert HOST not in json.dumps(_received({**row, "shown_path": HOST, "shown_symbol": HOST, "exempt_state": HOST}, HOST))


def test_received_replaces_the_values_of_fixed_fields_that_do_not_fit() -> None:
    got = _received({"tier": "秘密", "technique": "秘密", "tests": "秘密", "from": ["P-001", "秘密", 3]})
    assert got == {"from": ["P-001", "", ""]}


# --- 表示 ---


def _state(*items: dict[str, Any], **more: Any) -> dict[str, Any]:
    base = {"path": "a.py", "symbol": "run", "title": "t", "reason": f"理由 {HOST}", "status": "deferred"}
    return {"items": [{"id": f"I-{n:03d}", **base, **i} for n, i in enumerate(items, 1)], **more}


def test_only_accepted_judgements_are_listed_and_their_reason_is_not_shown() -> None:
    accepted = {"exempt_state": "accepted", "exempted": [KEPT], "exempted_commit": OLD, "status": "adopted"}
    revoked = {"exempt_state": "revoked", "exempted": [{**KEPT, "target": 1}], "exempted_commit": NOW}
    unmatched = {"exempt_state": "unmatched", "exempted": [BAD], "exempted_commit": NOW}
    state = _state(accepted, revoked, unmatched, {"exempt_state": "unbound"})
    for text in (report_decide.plan_comment(7, state, "完了", repo="o/r"), report_decide.report(7, state, "完了", repo="o/r")):
        assert text.count(model.exempt_text(KEPT)) == 2  # 表の理由の欄と、受理した判定の一覧
        assert f"https://github.com/o/r/blob/{OLD}/.ndf/environments.json" in text and NOW not in text
        for kept in ("UNMATCHED", "REVOKED", "UNBOUND"):
            assert items_decide.EXEMPT_REASONS[items_decide.ExemptState[kept]] in text
        assert HOST not in text.split("## 見送り")[0]


def test_outputs_mask_values_in_every_free_text_and_the_stop_reason() -> None:
    judged = [{"by": "codex", "feasible": False, "reason": HOST, "evidence": ACCOUNT}]
    shown = {"shown_path": ed.MASKED, "path": "以前の値", "symbol": HOST, "title": ACCOUNT, "feasibility": judged}
    state = _state(shown, skipped=[{"path": HOST, "reason": HOST}], flaky_fixes=[{"key": f"u:{HOST}", "result": "kept", "commit": None}])
    clean = ed.masker([HOST, ACCOUNT])
    outcome = f"push の失敗: {HOST}"
    for text in (report_decide.plan_comment(7, state, outcome, clean), report_decide.report(7, state, outcome, clean)):
        assert HOST not in text and ACCOUNT not in text and "以前の値" not in text and ed.MASKED in text
    assert state["items"][0]["symbol"] == HOST  # 元の状態は書き換えない


def test_the_snapshot_reuses_the_mask_while_the_values_stay_the_same() -> None:
    first = Snapshot.of(ed.definition_of(definition().encode(), commit=OLD))
    again = Snapshot.of(ed.definition_of(definition(target="別の対象").encode(), commit=NOW), first)
    wider = Snapshot.of(ed.definition_of(definition(private=("x",)).encode(), commit=NOW), again)
    assert again.mask is first.mask and again.definition.commit == NOW and wider.mask is not first.mask


# --- 担当の起動の保存境界 ---


def _dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> launch.Dirs:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    for work in (tmp_path / "work", tmp_path / "read" / "codex"):
        work.mkdir(parents=True)
        git_sandbox.sh(work, "init", "-q", "-b", "main")
        git_sandbox.sh(work, "commit", "-q", "--allow-empty", "-m", "初め")
    return launch.Dirs(tmp_path / "read", tmp_path / "work", tmp_path / "logs", tmp_path / "raw")


def _everything(root: Path) -> str:
    return "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in root.rglob("*") if p.is_file() and ".git" not in p.parts)


SECRET = "独自の形の認証情報-9f3"


@pytest.mark.parametrize(("phase", "runtime"), [("implement", "claude"), ("propose", "codex")])
def test_nothing_the_agent_wrote_stays_outside_the_sanitized_answer(tmp_path, monkeypatch, phase, runtime) -> None:
    dirs = _dirs(tmp_path, monkeypatch)
    req = launch.Request(phase, runtime, "する", "I-001", key="proposals" if phase == "propose" else "")
    where = launch.location_of(req, dirs)
    seen: list[agents.Launch] = []

    def launcher(spec: agents.Launch) -> agents.AgentStatus:
        seen.append(spec)
        answer = {"proposals": [{"note": SECRET}], "note": SECRET}
        spec.paths.out.write_text(json.dumps(answer), encoding="utf-8")
        spec.paths.err.write_text(f"Error: {SECRET}\n", encoding="utf-8")
        for path in (spec.paths.progress, Path(where.submit)):
            assert path is not None
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(answer), encoding="utf-8")
        return agents.AgentStatus(spec.agent, agents.AgentState.USAGE_LIMIT, 1, f"quota exceeded {SECRET}", ("stderr",))

    got, status = launch.run(req, dirs, launcher, launch.Sanitizer(lambda answer: {"kept": len(answer)}, same))
    assert got is not None and set(got) == {"kept"}
    assert json.loads(Path(where.collect).read_text(encoding="utf-8")) == got
    assert SECRET not in _everything(tmp_path) and SECRET not in repr(status)
    assert not dirs.raw.exists() and seen[0].private and seen[0].paths.out.is_relative_to(dirs.raw)
    log = [json.loads(line) for line in agents.AgentPaths.at(dirs.logs / f"{runtime}-{phase}-I-001").out.read_text().splitlines()]
    assert {e["event"] for e in log} == {"answer", "exit", "warning", "stream"}
    assert {e["kind"] for e in log if e["event"] == "warning"} == {"stderr", "usage_limit"}


def test_an_interrupted_launch_clears_the_raw_output(tmp_path, monkeypatch) -> None:
    dirs = _dirs(tmp_path, monkeypatch)

    def launcher(spec: agents.Launch) -> agents.AgentStatus:
        spec.paths.out.write_text(SECRET, encoding="utf-8")
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        launch.run(launch.Request("implement", "claude", "する", "I-001"), dirs, launcher)
    assert SECRET not in _everything(tmp_path)


# --- 1 回の実行 ---


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    monkeypatch.setattr(git.Git, "remote_repo", lambda self, remote=None: "o/r")
    return make_world(tmp_path, monkeypatch)


def _acts(**over: Any) -> dict[str, Any]:
    acts = base_acts()
    acts.update(propose=lambda spec, submit: {"proposals": [PROPOSAL]}, plan=lambda spec, submit: {"items": [PLANNED]})
    return {**acts, **{k.replace("_", "-"): v for k, v in over.items()}}


class Run:
    """1 つの世界での実行。`defs` の応答で定義を変える。"""

    def __init__(self, world: World, text: Optional[str] = None) -> None:
        self.world = world
        self.defs = Definitions({OLD: definition() if text is None else text}, OLD)
        self.fake = FakeAgents({})
        self.comments = Comments()
        self.ci = fake_ci(Watched(None))

    def __call__(self, acts: Optional[dict[str, Any]] = None, *, ci: Any = None, **over: Any) -> drive.Finish:
        self.fake = FakeAgents(acts if acts is not None else _acts())
        self.ci = ci if ci is not None else fake_ci(Watched(None))
        self.defs.queries = 0
        hub = FakeHub("clean", definitions=self.defs)
        return drive.drive(self.world.config(**over), ports(self.fake, hub, self.comments, self.ci))

    def at(self, query: int, change: Callable[[], None]) -> None:
        """次の実行の `query` 番目の照会で `change` を動かす。"""
        self.defs.script = [lambda: None] * (query - 1) + [change]

    def end(self) -> None:
        self.defs.texts[NOW], self.defs.tip = definition(ended=True), NOW

    def fail(self) -> None:
        raise github.GitHubError("一時的な失敗", 502)

    @property
    def state(self) -> dict[str, Any]:
        return store.load(store.path_of(self.world.root()))

    @property
    def item(self) -> dict[str, Any]:
        return self.state["items"][0]

    @property
    def phases(self) -> list[str]:
        return [phase for _, phase, _, _ in self.fake.seen]

    def head(self) -> str:
        """作業ディレクトリの HEAD（完了して片付けた後は、最終ゲートが送った PR のブランチの先頭）。"""
        work = self.world.root() / "work"
        return sh(work, "rev-parse", "HEAD") if work.exists() else sh(self.world.origin, "rev-parse", f"refs/heads/{BRANCH}")


# 受理した項目 1 件の実行での照会の順番（1 は実行の始めの定義）
ADD, COLLECT, RUN_ADDED, IMPLEMENT, VERIFY, GATE = 2, 3, 4, 5, 6, 7


def test_an_accepted_item_runs_and_its_judgement_is_shown_without_values(world, capsys) -> None:
    run = Run(world)
    got = run()
    assert got.kind == "ok", got.detail
    assert (run.item["status"], run.item["exempt_state"], run.item["exempted_commit"]) == ("adopted", "accepted", OLD)
    assert run.defs.queries == GATE
    (comment,) = run.comments.bodies
    assert model.exempt_text(KEPT) in comment and f"/blob/{OLD}/" in comment
    saved = _everything(world.root() / "logs") + json.dumps(run.state, ensure_ascii=False) + json.dumps(got.as_json(), ensure_ascii=False)
    for text in (comment, saved, capsys.readouterr().err):
        assert HOST not in text and "dev-alpha" not in text
    told = dict(run.fake.prompts)
    for phase in ("propose", "plan", "add-tests", "implement"):
        assert ed.SCOPE_HEADING in told[phase] and "dev-alpha" in told[phase]
    assert model.exempt_text(KEPT) in told["plan"] and "P-001" in told["plan"]
    assert f"records environments recheck --commit {OLD} --environment 0 --target 0" in told["implement"]


CAUSES = {
    "query_failed": ("github", None),
    "settings_broken": ("invalid", "settings"),
    "definition_invalid": ("invalid", "{"),
}


@pytest.mark.parametrize("cause", CAUSES)
def test_an_unreadable_definition_stops_before_any_agent(world, monkeypatch, cause) -> None:
    kind, text = CAUSES[cause]
    run = Run(world, text if cause == "definition_invalid" else None)
    if cause == "query_failed":
        run.at(1, run.fail)
    if cause == "settings_broken":
        broken = ed.Definition(ed.UNREADABLE, (), "", OLD, ("壊れている",), ed.UnreadableCause.settings_broken)
        monkeypatch.setattr("ndf.domains.records.environments.current", lambda hub: broken)
    got = run()
    assert got.kind == kind and "実行し直す" in got.detail
    assert run.fake.seen == [] and run.comments.bodies == []


def test_a_judgement_that_does_not_match_defers_the_item_without_using_the_budget(world) -> None:
    other = {**PLANNED, "title": "もう 1 つ", "exempted": [{**GOOD, "environment": HOST}]}
    run = Run(world)
    got = run(
        _acts(
            propose=lambda spec, submit: {"proposals": [{**PROPOSAL, "exempted": []}]},
            plan=lambda spec, submit: {"items": [other, {**PLANNED, "exempted": []}]},
        )
    )
    assert got.kind == "ok", got.detail
    by_title = {i["title"]: i for i in run.state["items"]}
    deferred = by_title["もう 1 つ"]
    assert (deferred["status"], deferred["exempt_state"]) == ("deferred", "unmatched") and "estimate" not in deferred
    assert by_title["式に名前を付ける"]["status"] == "adopted"
    assert run.defs.queries == 1  # 受理した判定が無ければ確かめ直さない
    assert HOST not in json.dumps(run.state) and deferred["reason"] in run.comments.bodies[0]


def test_proposals_used_as_items_are_bound_to_themselves_and_keep_the_shown_names(world) -> None:
    run = Run(world)
    assert run(_acts(plan=lambda spec, submit: None)).kind == "ok"
    assert (run.item["exempt_state"], run.item["status"], run.item["from"]) == ("accepted", "adopted", ["P-001"])
    assert (run.item["shown_path"], run.item["shown_symbol"]) == ("src/geo.py", "area")


@pytest.mark.parametrize(
    ("query", "launched"),
    [(ADD, []), (COLLECT, ["add-tests"]), (RUN_ADDED, ["add-tests"]), (IMPLEMENT, ["add-tests"]), (VERIFY, ["add-tests", "implement"])],
)
def test_an_environment_released_before_a_checkpoint_undoes_the_item(world, monkeypatch, query, launched) -> None:
    ran: list[str] = []
    monkeypatch.setattr(collect, "collected", lambda *a: ran.append("collect") or tests_decide.CollectVerdict((), (), ()))
    monkeypatch.setattr(verify, "tests_failing", lambda *a: ran.append("run-added") or frozenset())
    monkeypatch.setattr(verify, "failing", lambda *a: ran.append("verify") or frozenset())
    run = Run(world)
    run.at(query, run.end)
    got = run()
    assert got.kind == "ok", got.detail
    assert [p for p in run.phases if p not in ("propose", "plan")] == launched
    assert (run.item["status"], run.item["exempt_state"], run.item["exempted"]) == ("deferred", "revoked", [KEPT])
    assert run.head() == run.item["start"]
    assert ran == {ADD: [], COLLECT: [], RUN_ADDED: ["collect"]}.get(query, ["collect", "run-added"])
    assert items_decide.EXEMPT_REASONS[items_decide.ExemptState.REVOKED] in run.comments.bodies[0]
    assert model.exempt_text(KEPT) not in run.comments.bodies[0]


@pytest.mark.parametrize(
    ("query", "point", "launched", "ran"),
    [
        (COLLECT, "collect", ["implement"], ["collect", "run-added", "verify"]),
        (RUN_ADDED, "run-added", ["implement"], ["run-added", "verify"]),
        (IMPLEMENT, "implement", ["implement"], ["verify"]),
        (VERIFY, "verify", [], ["verify"]),
    ],
)
def test_a_run_stopped_by_an_unreachable_check_continues_from_the_same_point(world, monkeypatch, query, point, launched, ran) -> None:
    seen: list[str] = []
    tests: list[Any] = []
    monkeypatch.setattr(
        collect, "collected", lambda w, t, *a: (seen.append("collect"), tests.append(t)) and tests_decide.CollectVerdict((), (), ())
    )
    monkeypatch.setattr(verify, "tests_failing", lambda w, f, t: (seen.append("run-added"), tests.append(t)) and frozenset())
    monkeypatch.setattr(verify, "failing", lambda *a: seen.append("verify") or frozenset())
    run = Run(world)
    run.at(query, run.fail)
    got = run()
    assert got.kind == "github"
    assert (run.item["status"], run.item["resume"]["point"], run.item["resume"]["head"]) == ("open", point, run.head())
    assert run.head() != run.item["start"]
    assert "tests/test_geo.py" not in json.dumps(run.item["resume"])
    seen.clear()
    again = run()
    assert again.kind == "ok", again.detail
    assert run.phases == launched and seen == ran
    assert (run.item["status"], "resume" in run.item) == ("adopted", False)
    assert all(t == ["tests/test_geo.py"] for t in tests)
    # 再開の照会は、実行の始め・止まった実行点から後の実行点・最終ゲートの 1 回ずつ
    assert run.defs.queries == 1 + GATE - query + 1


def test_a_commit_added_after_the_stop_restarts_the_item_from_its_start(world) -> None:
    run = Run(world)
    run.at(IMPLEMENT, run.fail)
    assert run().kind == "github"
    commit_in(world.root() / "work", {"src/extra.py": "x = 1\n"}, "止まった後のコミット")
    assert run().kind == "ok"
    assert run.phases == ["add-tests", "implement"]
    assert not (world.root() / "work" / "src" / "extra.py").exists()


def test_the_failures_found_before_a_stop_are_not_run_again(world, monkeypatch) -> None:
    """検証の後、起点のコードで打つ前に止まっても、落ちたキーを番号で引き継ぎ、担当が付けたファイルの名前を状態に残さない。"""
    name = f"tests/test_{SECRET}.py"
    key = f"unit:{name}"
    ran: list[str] = []

    def failing(work: Path, found: Any, picked: Any) -> frozenset[str]:
        ran.append("verify" if not picked else "again")
        return frozenset({key}) if ran.count("verify") == 1 and ran[-1] == "verify" else frozenset()

    monkeypatch.setattr(verify, "targets", lambda *a: {})
    monkeypatch.setattr(verify, "tests_failing", lambda *a: frozenset())
    monkeypatch.setattr(verify, "failing", failing)
    monkeypatch.setattr(verify, "at_commit", lambda *a: ran.append("start") or frozenset())
    acts = _acts(add_tests=commit_at({name: "def test_a():\n    pass\n"}, "足す", {"tests": [f"{name}::test_a", HOST]}))
    run = Run(world)
    run.at(VERIFY + 1, run.fail)
    assert run(acts).kind == "github"
    assert run.item["resume"]["point"] == "verify-start" and ran == ["verify"]
    logs = _everything(world.root() / "logs")
    assert SECRET not in json.dumps(run.state, ensure_ascii=False) + logs and HOST not in logs
    run.at(3, run.fail)  # 起点のコードの後、もう一度打つ前
    assert run(_acts()).kind == "github"
    assert run.item["resume"]["point"] == "verify-again" and ran == ["verify", "start"]
    monkeypatch.setattr(drive, "_flaky_fix", lambda run: None)
    assert run(_acts()).kind == "ok"
    assert ran == ["verify", "start", "again"] and run.item["status"] == "adopted"
    assert run.state["flaky_requested"] == [key]


def test_a_stop_before_a_fix_keeps_the_history_and_the_number_of_fixes(world, monkeypatch) -> None:
    results = [frozenset({"unit:src/geo.py"}), frozenset({"unit:src/geo.py"}), frozenset()]
    monkeypatch.setattr(verify, "targets", lambda *a: {})
    monkeypatch.setattr(verify, "tests_failing", lambda *a: frozenset())
    monkeypatch.setattr(verify, "failing", lambda *a: results.pop(0))
    monkeypatch.setattr(verify, "at_commit", lambda *a: frozenset())
    fixed = {"src/geo.py": NEW["src/geo.py"].replace("product", "size")}
    run = Run(world)
    run.at(VERIFY + 3, run.fail)  # verify・verify-start・verify-again の次
    assert run(_acts(fix=commit_at(fixed, "直す"))).kind == "github"
    resume = run.item["resume"]
    assert resume["point"] == "fix" and resume["carry"]["fixes"] == 0 and len(resume["carry"]["history"]) == 1
    got = run(_acts(fix=commit_at(fixed, "直す")))
    assert got.kind == "ok" and run.phases == ["fix"]
    assert run.item["status"] == "adopted" and got.metrics["fix_rounds"] == 1


def test_queued_flaky_fixes_wait_until_the_resumed_item_is_closed(world, monkeypatch) -> None:
    order: list[str] = []
    monkeypatch.setattr(drive, "_flaky_fix", lambda run: order.append("flaky"))
    run = Run(world)
    run.at(IMPLEMENT, run.fail)
    assert run().kind == "github"
    order.clear()
    act = commit_at(NEW, "直す")
    assert run(_acts(implement=lambda spec, submit: order.append("implement") or act(spec, submit))).kind == "ok"
    assert order == ["implement", "flaky"]


@pytest.mark.parametrize("held", [[GOOD], []])
def test_an_agent_that_needs_the_user_undoes_the_item(world, held) -> None:
    def stopped(spec: agents.Launch, submit: Path) -> dict[str, Any]:
        commit_in(spec.cwd, {"src/extra.py": "x = 1\n"}, "途中")
        return {"needs_user": f"{HOST} を消す承認"}

    run = Run(world)
    assert run(_acts(propose=lambda spec, submit: {"proposals": [{**PROPOSAL, "exempted": held}]}, implement=stopped)).kind == "ok"
    assert run.item["status"] == "deferred" and run.head() == run.item["start"]
    assert run.item.get("exempt_state") == ("revoked" if held else None)
    assert HOST not in _everything(world.root() / "logs")


def test_an_adopted_item_released_before_the_final_gate_stops_without_pushing(world) -> None:
    run = Run(world)
    before = sh(world.origin, "rev-parse", f"refs/heads/{BRANCH}")
    run.at(GATE, run.end)
    got = run()
    assert got.kind == "needs_human" and "I-001" in got.detail
    assert run.ci.waited == [] and sh(world.origin, "rev-parse", f"refs/heads/{BRANCH}") == before


def test_the_final_gate_continues_from_the_round_that_could_not_check(world) -> None:
    fixed = {"src/geo.py": NEW["src/geo.py"].replace("product", "size")}
    acts = _acts(**{"final-fix": commit_at(fixed, "直す")})
    failed = Watched("test_failed", ("pytest",))
    run = Run(world)
    run.at(GATE + 1, run.fail)  # 直しの後の周の push の前
    assert run(acts, ci=fake_ci(failed), max_fix=1).kind == "github"
    final = run.state["final"]
    assert (final["status"], final["rounds"], final["head"]) == ("recheck_unreachable", 1, run.head())
    # 残りの直しは 0 回なので、落ちたらそのまま止まる
    assert run(acts, ci=fake_ci(failed), max_fix=1).kind == "test_failed"
    assert run.phases == [] and len(run.ci.waited) == 1


def test_the_final_gate_starts_over_when_a_commit_was_added_after_the_stop(world) -> None:
    run = Run(world)
    failed = Watched("test_failed", ("pytest",))
    acts = _acts(**{"final-fix": commit_at({"src/geo.py": NEW["src/geo.py"].replace("product", "size")}, "直す")})
    run.at(GATE + 1, run.fail)
    assert run(acts, ci=fake_ci(failed), max_fix=1).kind == "github"
    commit_in(world.root() / "work", {"src/geo.py": NEW["src/geo.py"]}, "止まった後のコミット")
    assert run(acts, ci=fake_ci(failed), max_fix=1).kind == "test_failed"
    assert run.phases == ["final-fix"] and len(run.ci.waited) == 2


def test_the_final_fixer_that_needs_the_user_stops_the_run_and_loses_its_commits(world) -> None:
    def stopped(spec: agents.Launch, submit: Path) -> dict[str, Any]:
        commit_in(spec.cwd, {"src/extra.py": "x = 1\n"}, "途中")
        return {"needs_user": True}

    run = Run(world)
    got = run(_acts(**{"final-fix": stopped}), ci=fake_ci(Watched("test_failed", ("pytest",))), max_fix=1)
    assert got.kind == "needs_human"
    assert not (world.root() / "work" / "src" / "extra.py").exists()
    assert f"records environments recheck --commit {OLD}" in dict(run.fake.prompts)["final-fix"]


def test_the_output_left_by_a_killed_run_is_cleared_before_the_next_run(world) -> None:
    run = Run(world)
    run.at(IMPLEMENT, run.fail)
    assert run().kind == "github"
    left = world.root() / "raw" / "claude-implement-I-001.out"
    left.parent.mkdir()
    left.write_text(SECRET, encoding="utf-8")
    run.at(1, run.fail)  # 定義を読めずに止まる実行でも、先に消す
    assert run().kind == "github"
    assert not left.parent.exists()


def test_values_added_later_are_masked_and_removed_values_do_not_come_back(world, capsys, monkeypatch) -> None:
    run = Run(world)
    acts = _acts(
        propose=lambda spec, submit: {"proposals": [{**PROPOSAL, "exempted": [], "title": f"{HOST} の qa-bar"}]}, plan=lambda s, p: None
    )
    assert run(acts).kind == "ok"
    run.defs.texts[OLD] = definition(private=("qa-bar", "area"))  # 前の値を外し、新しい値を足した
    again = run({})
    assert again.kind == "ok" and run.fake.seen == []
    hub = FakeHub("clean", definitions=run.defs)
    monkeypatch.setattr(drive.Ports, "github", lambda self, work: hub)
    commands = ["state", "--pr", str(PR), "--work", str(world.main)]
    run.defs.queries = 0
    assert cli.main(commands) == 0
    assert run.defs.queries == 1
    out = capsys.readouterr().out
    shown = json.loads(out.splitlines()[-1])
    row = next(i for i in shown["items"] if i["kind"] == "item")
    assert row["title"] == f"{ed.MASKED} の {ed.MASKED}" and row["symbol"] == ed.MASKED and "warnings" not in shown
    for text in (out, json.dumps(again.as_json(), ensure_ascii=False)):
        assert HOST not in text and "qa-bar" not in text
    run.at(1, run.fail)
    assert cli.main(commands) == 0
    unread = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert unread["warnings"] == [drive_report.UNREAD_NOTE] and HOST not in json.dumps(unread, ensure_ascii=False)
