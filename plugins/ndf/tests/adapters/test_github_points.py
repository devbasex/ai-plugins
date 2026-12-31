"""GraphQL の点数の記録（`github_points`。#7856）: 要求ごとの用途と点数・用途ごとの合計・上限で断られたことの共有。"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import git_sandbox
import httpx
import pytest
from ndf import cli
from ndf.adapters import github, github_points, write_gate
from ndf.domains.records import usage

from ._github_helpers import offline_client

LONG_AGO = datetime(2026, 1, 1, tzinfo=UTC)
TITLE, BODY, SECRET = "題の目印", "本文の目印", "ghp_" + "x" * 36


class Server:
    """GraphQL の要求に `answer` を返し、送られたクエリを残す。"""

    def __init__(self, answer: dict[str, Any]) -> None:
        self.answer, self.queries = answer, list[str]()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.queries.append(json.loads(request.content)["query"])
        return httpx.Response(200, json=self.answer)


def _hub(folder: Path, answer: dict[str, Any]) -> tuple[github.GitHub, Server]:
    server = Server(answer)
    return github.GitHub("o/r", offline_client(server), gate=write_gate.WriteGate(folder / write_gate.GATE_FILE)), server


def _searched(points: int, **rest: Any) -> dict[str, Any]:
    return {"data": {github_points.COST: {"cost": points}, "search": {"issueCount": 4}, **rest}}


def _text(folder: Path) -> str:
    return "".join(p.read_text(encoding="utf-8") for p in folder.rglob("*") if p.is_file())


def test_要求ごとに用途と点数を残し_合計の多い順に並べる(tmp_path: Path) -> None:
    hub, server = _hub(tmp_path, _searched(2))
    assert [usage.closed_count(hub, "x") for _ in range(2)] == [4, 4]
    dear, _ = _hub(tmp_path, _searched(9))
    assert dear.graphql("query { search { issueCount } }", {}) == {"search": {"issueCount": 4}}  # 足した選択は呼び手へ返さない
    assert "rateLimit { cost }" in server.queries[0]
    rows = github_points.totals(tmp_path, LONG_AGO)
    assert [(r["purpose"], r["points"], r["request_count"]) for r in rows] == [
        (github_points.UNKNOWN, 9, 1),
        ("records.usage.closed_count", 4, 2),
    ]
    assert github_points.totals(tmp_path, datetime.now(UTC) + timedelta(minutes=1)) == []


def test_mutation_には点数の選択を足さず_点数の分からない要求として数える(tmp_path: Path) -> None:
    hub, server = _hub(tmp_path, {"data": {"convertPullRequestToDraft": {"clientMutationId": None}}})
    hub.graphql(github.DRAFT_MUTATION, {"id": "x"})
    assert server.queries == [github.DRAFT_MUTATION]
    (row,) = github_points.totals(tmp_path, LONG_AGO)
    assert (row["points"], row["request_count"], row["unmeasured"], row["refused"]) == (0, 1, 1, 0)


@pytest.mark.parametrize(
    "errors", [None, [{"type": "FORBIDDEN", "message": f"{TITLE} {SECRET}"}], [{"type": "RATE_LIMITED", "message": SECRET}]]
)
def test_記録に題も本文も秘密の値も入らない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, errors: Any) -> None:
    monkeypatch.setattr("sys.argv", ["/x/pytest", SECRET])
    answer = _searched(1, issue={"title": TITLE, "body": BODY})
    hub, _ = _hub(tmp_path, answer if errors is None else {**answer, "errors": errors})
    try:
        hub.graphql(f'query($q: String!) {{ search(query: $q, other: "{BODY}") {{ issueCount }} }}', {"q": f"{TITLE} {BODY} {SECRET}"})
    except github.GitHubError:
        assert errors is not None
    (line,) = (p.read_text(encoding="utf-8") for p in (tmp_path / github_points.POINTS_DIR).iterdir())
    assert set(json.loads(line)) == {"at", "command", "purpose", "points", "refused"}
    assert not any(word in _text(tmp_path) for word in (TITLE, BODY, SECRET))


def test_上限で断られたことを残し_確かめの間に新しく断られていれば消さない(tmp_path: Path) -> None:
    refused, _ = _hub(tmp_path, {"data": None, "errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded"}]})
    seen = []
    for _ in range(2):
        with pytest.raises(github.GitHubError):
            refused.graphql("query { viewer { login } }", {})
        seen.append(github_points.refused_at(tmp_path))
    assert None not in seen
    github_points.clear_refused(tmp_path, str(seen[0]))
    assert github_points.refused_at(tmp_path) == seen[1]
    github_points.clear_refused(tmp_path, str(seen[1]))
    assert github_points.refused_at(tmp_path) is None
    (row,) = github_points.totals(tmp_path, LONG_AGO)
    assert (row["points"], row["request_count"], row["refused"]) == (0, 2, 2)


def test_保持の日数を超えた日の記録は_その日の最初の要求で消える(tmp_path: Path) -> None:
    old = tmp_path / github_points.POINTS_DIR / "2026-01-01.jsonl"
    old.parent.mkdir()
    old.write_text("")
    _hub(tmp_path, _searched(1))[0].graphql("query { search { issueCount } }", {})
    assert not old.exists() and len(list(old.parent.iterdir())) == 1


def test_記録を書けなくても要求の結果を返す(tmp_path: Path) -> None:
    (tmp_path / github_points.POINTS_DIR).write_text("")
    assert usage.closed_count(_hub(tmp_path, _searched(1))[0], "x") == 4


def test_コマンドで用途ごとの合計を読める(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any, last_result: Any) -> None:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    git_sandbox.sh(tmp_path, "init", "-q", str(tmp_path / "r"))
    monkeypatch.setattr(write_gate, "gate_path", lambda: tmp_path / write_gate.GATE_FILE)
    usage.closed_count(_hub(tmp_path, _searched(3))[0], "x")
    assert cli.main(["records", "--cwd", str(tmp_path / "r"), "usage", "graphql"]) == 0
    got = last_result(capsys.readouterr().out)
    assert [(i["purpose"], i["points"]) for i in got["items"]] == [("records.usage.closed_count", 3)]
    assert "合計 3（要求 1 回" in got["summary"]
