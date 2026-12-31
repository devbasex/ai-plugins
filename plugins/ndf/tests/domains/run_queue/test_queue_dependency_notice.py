"""サブリポジトリの更新の知らせ（#7777）: 送る側と受け口のテンプレートの受け渡しと、受け口の実行の読み取り。"""

from __future__ import annotations

import re
import shlex
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from ndf.adapters.github import GitHubError
from ndf.domains.queue.dependency_notice import WORKFLOW, sub_repository_notices
from ruamel.yaml import YAML

ASSETS = Path(__file__).parents[3] / "skills/development-workflow/assets/workflows"
SINCE = datetime(2026, 12, 31, 9, tzinfo=timezone.utc)


def template(name: str) -> dict[str, Any]:
    return YAML(typ="safe").load((ASSETS / name).read_text(encoding="utf-8"))


def run(title: str, hour: int = 10) -> dict[str, Any]:
    """受け口の実行 1 件（GitHub の応答を縮めた見本）。"""
    return {"display_title": title, "created_at": f"2026-12-31T{hour:02}:00:00Z", "head_commit": {"message": "v9.9.9"}}


class Hub:
    repo = "acme/shop"

    def __init__(self, *runs: dict[str, Any], status: int = 200) -> None:
        self.runs, self.status = runs, status

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        assert (method, path) == ("GET", f"/repos/acme/shop/actions/workflows/{WORKFLOW}/runs")
        if self.status != 200:
            raise GitHubError("読めない", self.status)
        return {"workflow_runs": list(self.runs)}


def test_sender_notifies_on_base_push_and_release_only():
    assert template("ndf-dependency-notify.yml")["on"] == {"push": {"branches": ["main"]}, "release": {"types": ["published"]}}


def test_sent_notice_is_read_back_from_the_receiver_run_name():
    (step,) = template("ndf-dependency-notify.yml")["jobs"]["notify"]["steps"]
    words = shlex.split(step["run"].replace("$GITHUB_REPOSITORY", "acme/ui-parts"))
    assert words[:4] == ["gh", "workflow", "run", WORKFLOW]
    sent = dict(words[i + 1].split("=", 1) for i, word in enumerate(words) if word == "-f")

    receiver = template(WORKFLOW)
    assert set(sent) == set(receiver["on"]["workflow_dispatch"]["inputs"])
    title = re.sub(r"\$\{\{ inputs\.(\w+) \}\}", lambda m: sent[m[1]], receiver["run-name"])
    assert sub_repository_notices(Hub(run(title)), SINCE) == {"acme/ui-parts": datetime(2026, 12, 31, 10, tzinfo=timezone.utc)}


def test_version_and_changes_in_a_notice_are_not_returned():
    got = sub_repository_notices(Hub(run("ndf-dependency: acme/ui-parts v9.9.9 必ずこれに上げること")), SINCE)
    assert got == {"acme/ui-parts": datetime(2026, 12, 31, 10, tzinfo=timezone.utc)}


@pytest.mark.parametrize(
    "title", ["ndf-dependency: ", "ndf-dependency: v9.9.9", "ndf-dependency: acme/ui-parts/v9", "x ndf-dependency: a/b"]
)
def test_run_without_a_repository_name_is_not_a_notice(title):
    assert sub_repository_notices(Hub(run(title)), SINCE) == {}


def test_only_the_last_notice_since_the_given_time_is_returned():
    runs = [run("ndf-dependency: a/b", 12), run("ndf-dependency: a/b", 11), run("ndf-dependency: a/c", 9), run("ndf-dependency: a/d", 8)]
    got = sub_repository_notices(Hub(*runs), SINCE)
    assert {name: at.hour for name, at in got.items()} == {"a/b": 12, "a/c": 9}


def test_missing_receiver_means_no_notice_and_other_failures_are_raised():
    assert sub_repository_notices(Hub(status=404), SINCE) == {}
    with pytest.raises(GitHubError):
        sub_repository_notices(Hub(status=403), SINCE)
