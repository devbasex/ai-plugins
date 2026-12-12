"""未公開環境の定義の範囲を担当へ渡し、PR へ書く文から定義の値を伏せる（#5037 の受け入れ条件 10・14）。

公開の経路は、本物の口（`cli._github_hub`）の下の GitHub だけを偽物にして確かめる（子のプロセスも HTTP も起動しない）。
"""

from __future__ import annotations

import contextlib
import json
import types
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Optional

import pytest

from ndf.adapters import write_gate
from ndf.adapters.github import GitHubError, Viewer
from ndf.core import production_merge
from ndf.domains.crossreview import cli, cli_report, criteria_decide, masking, report_decide, repo, store
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview.settings import RunConfig
from ndf.domains.records import environments
from ndf.domains.records import environments_decide as ed

from ._repos import run_cli
from .conftest import PRINCIPLES, FakeHub, masked
from .test_crossreview_run import IMPACT, Recording, _run

HEAD = "a" * 40
HOST = "db.dev.example.test"
OLD = "old.dev.example.test"
Cause = ed.UnreadableCause


def defined(*private: str, commit: str = "c1") -> ed.Definition:
    env = {"name": "開発環境", "stage": "development", "targets": ["開発の DB"], "private": list(private)}
    return ed.definition_of(json.dumps({"version": 1, "unreleased": [env]}).encode(), base="main", commit=commit)


def unread(cause: Cause = Cause.query_failed, base: str = "", commit: str = "") -> ed.Definition:
    return ed.Definition(ed.UNREADABLE, (), base, commit, cause=cause)


ABSENT = ed.definition_of(None, base="main", commit="c1")


# --- 指示 -------------------------------------------------------------------------------


def test_every_prompt_carries_the_scope_without_an_approved_mvv(hub: FakeHub, wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """条件 10: 承認済みの MVV が無くても、相手役・修正担当・判定役の指示に当たる範囲と定義が載る。定義は 1 回だけ読む。"""
    d, reads = defined(HOST), []
    shared = masking.Masking(lambda: reads.append(1) or d, lambda *_: (None, {}))
    hub.masked = lambda: shared
    finding = {"text": "止まる", "severity": "major", "impact": IMPACT, "path": "doc.md", "line": 5}
    fake = Recording(tmp_path / "st", {"codex": [[finding], []], "kiro": [[], []]})
    code, got = _run(capsys, monkeypatch, fake, wt)
    assert (code, got["status"]) == (0, "ok")
    scope = "\n".join(criteria_decide.scope_block(ed.block(PRINCIPLES, d)))
    assert "環境 0: 開発環境" in scope and ed.SCOPE_HEADING in scope
    for agent in ("codex", "kiro", "claude"):
        assert scope in next(p for a, _, p in fake.prompts if a == agent)
    assert len(fake.judged) == 1 and scope in fake.judged[0].argv[-1]
    assert reads == [1]


def test_prompts_say_everything_applies_when_the_definition_cannot_be_read(tmp_path: Path) -> None:
    """定義を読めない・口を作れない実行は止まらず、C1〜C4 がすべて当たると伝え、伏せていない文を返さない。"""

    def broken() -> masking.Masking:
        raise RuntimeError("認証が無い")

    for made in (None, broken, lambda: masked(unread())):
        run: Any = types.SimpleNamespace(clean=list)
        masking.attach_definition(run, made)
        assert run.definition.state == ed.UNREADABLE and run.basis is None and ed.ALL_APPLY in run.scope
        with pytest.raises(masking.DefinitionUnread):
            run.clean([HOST])


def test_attach_keeps_the_basis_and_masks_after_the_given_cleaning() -> None:
    run: Any = types.SimpleNamespace(clean=lambda texts: [t.replace("秘密", "***") for t in texts])
    masking.attach_definition(run, lambda: masked(defined(HOST)))
    assert run.clean([f"秘密は {HOST} の devDependencies"]) == ["***は ［定義の値］ の devDependencies"]
    assert run.basis == ed.basis_of(defined(HOST))
    masking.attach_definition(run, lambda: masked())
    assert run.basis is None


# --- PR へ書く口 ---------------------------------------------------------------------------


def _node(number: int, body: str, path: str, line: int) -> dict:
    """GraphQL の応答のスレッド 1 つ。"""
    first = {"databaseId": number, "body": body, "author": {"login": "bot"}}
    place = {"id": f"T{number}", "isResolved": False, "path": path, "line": line}
    return {**place, "comments": {"nodes": [first]}, "replies": {"nodes": []}}


class GitHubFake:
    """GitHub の REST と GraphQL の偽物。書き込みの本文をすべて残す。"""

    repo = "o/r"

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, dict]] = []
        # 前の実行が書いた、返信する相手のスレッド（`World.write` の r1-2）
        self.threads: list[dict] = [_node(900, "前からある", "a.py", 5)]

    def visibilities(self, repos: Sequence[str]) -> dict[str, str]:
        return dict.fromkeys(repos, "PRIVATE")

    def viewer(self) -> Viewer:
        return Viewer("bot", 1)

    def rest(self, method: str, path: str, payload: Optional[dict] = None, params: Optional[dict] = None) -> Any:
        if method == "GET":
            return [{"filename": "a.py"}] if path.endswith("/files") else []
        payload = payload if payload is not None else {}
        self.sent.append((method, path, payload))
        number = len(self.sent)
        for c in payload.get("comments", ()):
            self.threads.append(_node(number, c["body"], c["path"], c["line"]))
        made = f"https://github.com/o/r/pull/7#issuecomment-{number}"
        return {"id": number, "number": number, "html_url": made, "updated_at": "2027-01-01T00:00:00Z"}

    def repository(self, query: str, variables: dict) -> dict:
        page = {"nodes": self.threads, "pageInfo": {"hasNextPage": False, "endCursor": None}}
        pull = {"state": "OPEN", "baseRefName": "main", "headRefName": "feat/x", "headRefOid": HEAD, "reviewThreads": page}
        return {"pullRequest": pull}

    def graphql(self, query: str, variables: dict) -> dict:
        return {}

    @property
    def written(self) -> str:
        return json.dumps([p for _, _, p in self.sent], ensure_ascii=False)


class World:
    """本物の口と、その下の偽の GitHub と、`current`・`recheck` の台本。"""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.github = GitHubFake()
        self.state_dir = tmp_path / "st"
        self.now: list[ed.Definition] = [ABSENT]
        self.reads = 0
        self.rechecks: list[tuple[str, tuple[str, ...], Optional[str]]] = []
        self.past: Callable[[str], ed.Definition] = lambda key: ABSENT
        self.recheck_fails = False
        monkeypatch.setattr(write_gate, "gate_path", lambda: tmp_path / "write-gate.json")
        monkeypatch.setattr(write_gate, "pr_lock", lambda slug, pr: contextlib.nullcontext())
        gh = types.SimpleNamespace(GitHub=lambda *a, **_: self.github, client=lambda **_: None, GitHubError=GitHubError)
        monkeypatch.setattr(cli, "load_github", lambda: gh)
        monkeypatch.setattr(repo, "resolve_target_repo", lambda *a: repo.RepoTarget("o/r", repo.ARG))
        monkeypatch.setattr(cli, "HUB", cli._github_hub)
        monkeypatch.setattr(environments, "current", self._current)
        monkeypatch.setattr(environments, "recheck", self._recheck)

    def _current(self, hub: Any) -> ed.Definition:
        self.reads += 1
        return self.now.pop(0) if len(self.now) > 1 else self.now[0]

    def _recheck(self, hub: Any, before: ed.Definition, commits: Sequence[str] = (), until: Optional[str] = None) -> Any:
        self.rechecks.append((before.base, tuple(commits), until))
        if self.recheck_fails:
            return None, {}
        past = {sha: self.past(sha) for sha in commits}
        return self.now[0], past | ({"until": self.past("until")} if until is not None else {})

    def write(self, **more: Any) -> None:
        row = {"by": "codex", "round": 1, "severity": "major", "impact": f"{HOST} が止まる", "path": "a.py", "line": 5}
        state = {
            "pr": 7,
            "target_repo": "o/r",
            "rounds": [{"round": 1, "head": HEAD, "verdict": fin.CONVERGED}],
            "findings": [
                {**row, "id": "r1-1", "outcome": fin.UNRESOLVED, "text": f"api.{HOST} へ直に書く"},
                {**row, "id": "r1-2", "outcome": fin.SKIPPED, "reason": f"{HOST} は別で決める", "text": "前からある"},
                {
                    **row,
                    "id": "r1-3",
                    "outcome": fin.UNRESOLVED,
                    "parked": True,
                    "check": {"tracks": ["delivered"]},
                    "text": f"{HOST} の古い行",
                },
            ],
            # 前の実行のスレッドを持つ指摘が閉じたので、返信する
            "threads": {"r1-2": {"comment": 900, "replied": False, "resolved": False}},
            **more,
        }
        store.write_object(self.path, state)

    @property
    def path(self) -> Path:
        return store.state_pr(self.state_dir, 7).path

    @property
    def state(self) -> dict:
        return store.read_object(self.path)

    def report(self, capsys) -> tuple[int, dict]:
        return run_cli(capsys, "report", "--state-dir", str(self.state_dir), "--pr", "7")

    def after_run(self, start: ed.Definition) -> tuple[list[dict], list[str]]:
        """実行の始めに定義 `start` を読んだ `run` の終わりの公開。返すのは結果の items と注意。"""
        self.now.insert(0, start)
        made = cli._github_hub(None, None, Path("."))
        run: Any = types.SimpleNamespace(clean=list)
        masking.attach_definition(run, lambda: made.masked)
        cfg = RunConfig(self.state_dir, "feat/x", "origin/main", 7, self.state_dir, False, ("codex",))
        got: Any = types.SimpleNamespace(review=fin.Review(fin.CONVERGED, 1, ()), warnings=(), reused=False)
        return cli._report(store.Held(7, -1, Path()), cfg, got, lambda: made)


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    made = World(tmp_path, monkeypatch)
    # 起票先を GitHub にした、対象と同じリポジトリのメインディレクトリとして読ませる
    monkeypatch.setattr(cli_report, "_main_of_cwd", lambda: tmp_path)
    monkeypatch.setattr(cli_report, "_filing_target", lambda data, main: ("github", None))
    made.write()
    return made


def test_a_private_value_reaches_no_text_of_the_pull_request(world: World, capsys) -> None:
    """単独の `cross-review report` でも、インラインの指摘・返信・記録のコメント・起票のどれにも値が載らず、ほかの文は残る。
    定義の照会は 1 回だけ。"""
    world.now = [defined(HOST)]
    code, got = world.report(capsys)
    assert (code, got["status"], world.reads, world.rechecks) == (0, "ok", 1, [])
    paths = [path.rsplit("/", 1)[-1] for _, path, _ in world.github.sent]
    assert {"reviews", "replies", "comments", "issues"} <= set(paths)
    assert HOST not in world.github.written
    assert "api.［定義の値］ へ直に書く" in world.github.written and "［定義の値］ は別で決める" in world.github.written
    titles = [p["title"] for _, _, p in world.github.sent if "title" in p]
    assert titles == ["［定義の値］ の古い行"]


def test_without_a_definition_the_texts_are_published_as_they_are(world: World, capsys) -> None:
    code, _ = world.report(capsys)
    assert code == 0 and f"api.{HOST} へ直に書く" in world.github.written and masking.HELD_KEY not in world.state


def test_the_run_shares_the_definition_read_at_the_start(world: World) -> None:
    items, warnings = world.after_run(defined(HOST))
    assert world.reads == 1 and HOST not in world.github.written and any(i["kind"] == "comment" for i in items)


def test_a_query_that_recovers_before_publishing_is_published_in_the_same_run(world: World) -> None:
    world.now = [defined(HOST)]
    world.after_run(unread())
    assert world.reads == 2 and world.github.sent and HOST not in world.github.written
    assert masking.HELD_KEY not in world.state


@pytest.mark.parametrize(
    ("cause", "kind", "says"),
    [
        (Cause.query_failed, "transient", masking.HELD),
        (Cause.settings_broken, "invalid", production_merge.PROJECT_FILE),
        (Cause.base_missing, "invalid", "branches.base"),
        (Cause.definition_invalid, "invalid", "ndf records environments check"),
    ],
)
def test_an_unreadable_definition_withholds_every_text(world: World, capsys, cause: Cause, kind: str, says: str) -> None:
    """読めなければ、単独の `report` でも `run` の終わりでも何も書かず、保留の記録を置いて公開済みの記録を外す。"""
    world.write(**{report_decide.PUBLISHED_KEY: "前の要約", report_decide.REPORT_PR: 7})
    world.now = [unread(cause)]
    code, got = world.report(capsys)
    assert code != 0 and got["cause"]["kind"] == kind and says in got["cause"]["detail"]
    items, warnings = world.after_run(unread(cause))
    assert world.github.sent == [] and items == []
    [warning] = warnings
    assert says in warning and "ndf cross-review report" not in warning
    assert report_decide.PUBLISHED_KEY not in world.state
    assert {h["cause"] for h in world.state[masking.HELD_KEY]} == {cause.value}


def _hold(world: World, **over: Any) -> None:
    world.write(**{masking.HELD_KEY: [{"cause": "query_failed", "at": "2027-01-10T00:00:00Z", "base": "main", "commit": "", **over}]})


def test_the_next_run_publishes_the_held_texts_with_the_values_of_the_held_time(world: World) -> None:
    """保留した後に環境を定義から消しても、保留した時点の値は載らない。照会は、その時刻までの起点の定義を含む 1 回。"""
    _hold(world)
    world.past = lambda key: defined(HOST)
    world.after_run(defined(OLD, commit="c9"))
    assert world.rechecks == [("main", (), "2027-01-10T00:00:00Z")]
    assert world.github.sent and HOST not in world.github.written
    assert masking.HELD_KEY not in world.state and report_decide.PUBLISHED_KEY in world.state


def test_the_held_commit_is_read_without_another_query_for_the_current_definition(world: World, capsys) -> None:
    _hold(world, commit="c5", cause="definition_invalid")
    world.past = lambda key: ed.definition_of(json.dumps({"unreleased": [{"private": [HOST]}]}).encode(), base="main", commit=key)
    code, _ = world.report(capsys)
    assert code == 0 and (world.reads, world.rechecks) == (0, [("main", ("c5",), None)])
    assert world.github.sent and HOST not in world.github.written


def test_a_hold_without_the_base_reads_the_current_base_first(world: World, capsys) -> None:
    _hold(world, base="")
    world.past = lambda key: defined(HOST)
    assert world.report(capsys)[0] == 0
    assert world.reads == 1 and world.rechecks == [("main", (), "2027-01-10T00:00:00Z")]


@pytest.mark.parametrize(
    ("past", "fails", "says"),
    [
        (unread(), False, masking.HELD),
        (ABSENT, True, masking.HELD),
        (ed.definition_of(b"{", base="main", commit="c5"), False, masking.PAST_UNKNOWN),
    ],
    ids=["past-unread", "query-failed", "past-not-json"],
)
def test_the_hold_continues_when_the_held_time_cannot_be_checked(world: World, past: ed.Definition, fails: bool, says: str) -> None:
    """保留した時点の範囲を確かめられなければ、今の定義を読めても投稿しない。この実行の定義のコミットも保留に足す。"""
    _hold(world, commit="c5")
    world.past, world.recheck_fails = (lambda key: past), fails
    items, warnings = world.after_run(defined(OLD, commit="c9"))
    assert world.github.sent == [] and items == [] and says in warnings[0]
    assert [h["commit"] for h in world.state[masking.HELD_KEY]] == ["c5", "c9"]


def test_several_holds_are_all_checked(world: World, capsys) -> None:
    world.write(
        **{masking.HELD_KEY: [{"cause": "query_failed", "at": at, "base": "main", "commit": ""} for at in ("2027-01-10", "2027-01-11")]}
    )
    world.past = lambda key: defined(HOST)
    assert world.report(capsys)[0] == 0
    assert [until for _, _, until in world.rechecks] == ["2027-01-10", "2027-01-11"] and HOST not in world.github.written


def test_a_hold_stays_until_every_thread_is_written(world: World, capsys, monkeypatch) -> None:
    """スレッドを書き切れなかった公開では、保留の記録を残す（次の公開も保留した時点の値を伏せる）。"""
    _hold(world, commit="c5")
    world.past = lambda key: defined(HOST)

    def refuse(query: str, variables: dict) -> dict:
        raise GitHubError("読めない")

    monkeypatch.setattr(world.github, "repository", refuse)
    code, got = world.report(capsys)
    assert code == 0 and got["warnings"] and masking.HELD_KEY in world.state and HOST not in world.github.written
