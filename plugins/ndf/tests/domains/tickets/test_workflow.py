"""要求から棚卸しまでの通し（#5418 の Task 15。受け入れ条件 2・14・23）。

Redmine は偽物（`fake_redmine`）で、実際のサーバーへは接続しない。GitHub へ出る HTTP の要求は 1 件でも出れば落とす。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from tickets_world import World

from ndf.contracts import result
from ndf.core import tracker
from ndf.core.requirements_decide import parse_doc
from ndf.domains.backlog import issues_redmine as backlog
from ndf.domains.loop import acceptance
from ndf.domains.loop import cli as loop_cli
from ndf.domains.tickets import cli as tickets_cli
from ndf.progress import issue_values

TICKET = 7
RUN = "5d1c9e0a44b7"
PATH = "issues/7/requirements.md"
TITLE = "顧客の画面が落ちる"
BODY = "報告の本文: 押すと落ちる"
TEXT = "元の Issue: redmine#7\n\n## 受け入れ条件\n\n- [ ] 1 つ目\n- [ ] 2 つ目\n"
DOC = parse_doc(PATH, TEXT.encode(), source="worktree", commit=None, repo="o/r")


@pytest.fixture
def github_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """GitHub へ向かう HTTP の要求を集める（1 件でもあれば、各テストの末尾で落とす）。"""
    seen: list[str] = []

    def refuse(self: Any, request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url}")
        raise AssertionError(f"GitHub へ出た: {request.method} {request.url}")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)
    return seen


@pytest.fixture
def flow(
    world: World,
    github_calls: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    last_result: Callable[[str], dict],
) -> Any:
    world.fake.add(TICKET, subject=TITLE, description=BODY)
    monkeypatch.setattr(acceptance, "find_docs", lambda cwd, ns, base: {n: DOC for n in ns})
    monkeypatch.setattr(acceptance, "_hub", lambda cwd: pytest.fail("GitHub を読んだ"))
    monkeypatch.setattr("ndf.core.places.prepare_locks", lambda cwd: world.root / "locks")
    monkeypatch.setattr(tickets_cli, "open_context", lambda: world.ctx)

    def tickets(*argv: object) -> dict[str, Any]:
        capsys.readouterr()
        code = tickets_cli.main([str(a) for a in argv])
        out = json.loads(capsys.readouterr().out.splitlines()[-1])
        assert (code == 0) == (out["status"] == "ok"), out
        # 質問は返さない（受け入れ条件 14）
        assert out["status"] in ("ok", "stopped") and "routes" not in out, out
        return out

    def loop(*argv: str) -> dict[str, Any]:
        loop_cli.main(["--cwd", str(world.main), "acceptance", *argv])
        got = last_result(capsys.readouterr().out)
        assert result.errors(got) == [] and "routes" not in got
        return got

    return tickets, loop


def _file(world: World, name: str, content: Any) -> Path:
    path = world.root / name
    path.write_text(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False), encoding="utf-8")
    return path


def test_the_whole_flow_runs_on_redmine_without_touching_github(world: World, flow: Any, github_calls: list[str], tmp_path: Path) -> None:
    tickets, loop = flow
    # 要求: チケットの題と本文が入力になり、GitHub へ出る PR の題と本文には原文が出ない
    shown = tickets("show", TICKET)
    assert TITLE in json.dumps(shown, ensure_ascii=False)
    values = issue_values.issue_values({"issues": [TICKET], "pr_title": "画面の不具合を直す"}, tmp_path / "state", world.main)
    assert values is not None
    sent = f"{values['title']}\n{Path(str(values['body_file'])).read_text(encoding='utf-8')}"
    assert TITLE not in sent and BODY not in sent and tracker.bare_refs(sent, [TICKET]) == () and "redmine#7" in sent

    # 記録: 受け入れ条件の確認がチケットの本文へ残り、注記（振り返り）も残る
    base = ("--issue", str(TICKET), "--run", RUN)
    rec = loop("record", *base, "--criteria-digest", DOC.criteria_digest, "--pre-merge", "1=pytest a", "--post-release", "2")
    assert rec["status"] == "ok"
    assert loop("check", *base)["status"] == "ok"
    note = _file(world, "retro.txt", "振り返りの文")
    assert tickets("note", TICKET, "--kind", "retro", "--key", "r1", "--file", note)["status"] == "ok"

    # 完了・クローズ: 設定の完了の状態になる
    assert tickets("status", TICKET, "done", "--key", "pr-8", "--note-file", note)["status"] == "ok"
    assert world.fake.issues[TICKET]["status_id"] == 5

    # 起票: 同じ由来のキーは 1 件になる
    content = _file(world, "c.json", {"subject": "別のチケット", "description": "範囲外の指摘"})
    for _ in range(2):
        assert tickets("create", "--file", content, "--key", "7-a")["status"] == "ok"
    made = [n for n in world.fake.issues if n != TICKET]
    assert len(made) == 1

    # 棚卸し: 開いているチケットを読み、本文の訂正とクローズを Redmine へ反映する
    assert [i["number"] for i in backlog.open_issues(world.ctx)] == made
    assert backlog.edit_body(world.ctx, made[0], "訂正した本文").sent
    assert backlog.close_with_comment(world.ctx, made[0], "もう必要ない").sent
    assert world.fake.issues[made[0]]["status_id"] == 6 and backlog.open_issues(world.ctx) == []

    # GitHub: Issue も PR も読まず書かず、HTTP の要求も 0 件
    assert github_calls == []


def test_a_github_issue_and_pr_with_the_same_number_are_not_read_as_the_ticket(world: World, flow: Any, github_calls: list[str]) -> None:
    tickets, _ = flow
    # GitHub の #7 は存在しうるが、番号だけではチケットとして読まれず、Redmine にある 7 だけが読まれる
    assert tracker.github_ref(TICKET) == "redmine#7"
    sent = "Fixes #7\nCloses #7"
    assert tracker.bare_refs(sent, [TICKET]) != () and tracker.bare_refs("Refs redmine#7", [TICKET]) == ()
    assert tickets("show", TICKET)["status"] == "ok" and github_calls == []
