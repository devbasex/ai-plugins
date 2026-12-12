"""worktree のクリーンアップ・追従・ローカル検証・テスト環境の判断（純粋な関数）と、書き込み先の推定。"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
import strategy_fixture

from ndf.core.branch_strategy import Strategy
from ndf.domains.worktree import localenv_decide, merged_decide, session_decide, testenv_decide


@pytest.mark.parametrize(
    ("branch", "kind", "contained", "kept"),
    [
        ("feat/a", "mobile", False, False),  # スプリントブランチでなければ残さない
        ("sprint/s1", "mobile", False, True),  # 選んで集めるリリース方式（release_branch）では本番に含まれるまで残す
        ("sprint/s1", "mobile", True, False),
        ("sprint/s1", "mobile", None, True),  # 含まれるかを確かめられなければ残す
        ("sprint/s1", "web-develop", False, False),  # merge_base_branch はベースブランチを丸ごと出す
        ("sprint/s1", "web-trunk", False, False),
        ("sprint/s1", "plugin", None, False),
    ],
)
def test_sprint_keep(tmp_path: Path, branch: str, kind: str, contained: bool | None, kept: bool) -> None:
    strategy = Strategy(strategy_fixture.section(kind))
    assert (merged_decide.sprint_keep(branch, strategy, contained, "origin", tmp_path) is not None) == kept


@pytest.mark.parametrize(("primary", "kept"), [("redmine", True), ("github", False)])
def test_sprint_keep_protects_the_work_branch_of_redmine(tmp_path: Path, primary: str, kept: bool) -> None:
    """`redmine` の `<branch_prefix><番号>-` のブランチも `sprint/` と同じく本番に含まれるまで残す（#5418 の受け入れ条件 20）。"""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    redmine = {"project": "ndf", "statuses": {"done": 5, "rejected": 6, "reopen": 2}, "branch_prefix": "feature/"}
    strategy_fixture.write(tmp_path, "mobile", {"issues": {"primary": primary, "redmine": redmine}})
    strategy = Strategy(strategy_fixture.section("mobile"))
    assert (merged_decide.sprint_keep("feature/123-x", strategy, False, "origin", tmp_path) is not None) == kept


def test_long_lived_keep() -> None:
    assert merged_decide.long_lived_keep("develop", "develop", "main") is not None  # リリースの PR の head はベースブランチ
    assert merged_decide.long_lived_keep("main", "develop", "main") is not None
    assert merged_decide.long_lived_keep("feat/a", "develop", "main") is None
    assert merged_decide.long_lived_keep("feat/a", None, None) is None


def test_pull_skip() -> None:
    assert merged_decide.pull_skip("develop", "develop") is None
    assert "detached" in str(merged_decide.pull_skip(None, "develop"))
    assert merged_decide.pull_skip("main", "develop") is not None


@pytest.mark.parametrize(
    ("dirty", "branches", "want"),
    [
        (True, ["feat/a"], (session_decide.FOLLOW_STAY, None)),
        (False, ["feat/a", None], (session_decide.FOLLOW_DETACH, "feat/a")),
        (False, ["feat/a", "feat/b"], (session_decide.FOLLOW_BASE, None)),
        (False, [], (session_decide.FOLLOW_BASE, None)),
    ],
)
def test_follow_target(dirty: bool, branches: list, want: tuple) -> None:
    assert session_decide.follow_target(dirty, branches) == want


def test_localenv_verify_separates_not_running_from_mismatch() -> None:
    assert localenv_decide.verify(" feat/a\n", "feat/a").result == localenv_decide.MATCH
    assert localenv_decide.verify("feat/b", "feat/a").result == localenv_decide.MISMATCH
    assert localenv_decide.verify(None, "feat/a").result == localenv_decide.NOT_RUNNING
    assert localenv_decide.verify("feat/a", None).result == localenv_decide.NOT_RUNNING


def test_localenv_mode() -> None:
    verdict, hits = localenv_decide.mode(["db/migrations/1.sql", "src/a.py", "db/x.sql"], ["db/migrations/*", "*.sql"])
    assert verdict.result == localenv_decide.ISOLATE
    assert hits == ["db/migrations/1.sql（db/migrations/*）", "db/x.sql（*.sql）"]
    assert localenv_decide.mode(["src/a.py"], ["*.sql"])[0].result == localenv_decide.SHARE
    assert localenv_decide.mode(["x.sql"], [])[0].result == localenv_decide.SHARE


def test_testenv_name_keeps_digest_and_length() -> None:
    a = testenv_decide.testenv_name("My_Repo", "feat/" + "x" * 80)
    b = testenv_decide.testenv_name("My_Repo", "feat/" + "x" * 80 + "y")
    assert len(a) <= testenv_decide.NAME_MAX and a.startswith("my-repo-wt-feat-x")
    assert a != b  # 先頭が同じ長い名前どうしでも要約値で分かれる
    assert testenv_decide.testenv_name("r", "feat/a") == testenv_decide.testenv_name("r", "feat/a")


def test_ports_and_slots() -> None:
    assert testenv_decide.ports([20000, 30000], 2, {"http": 1, "db": 2}) == {"http": 20041, "db": 20042}
    assert testenv_decide.ports(None, 2, {"http": 1}) == {}
    with pytest.raises(testenv_decide.PortsError):
        testenv_decide.ports([20000, 20030], 2, {"http": 1})
    assert testenv_decide.free_slot([0, 1, 3]) == 2
    assert testenv_decide.free_slot(range(testenv_decide.SLOTS)) is None


def test_compose_values_and_volumes() -> None:
    got = testenv_decide.compose_values("e", 3, "/w", "net", {"http-api": 20061})
    assert got == {"NDF_ENVIRONMENT": "e", "NDF_SLOT": "3", "NDF_WORKTREE": "/w", "NDF_SHARED_NETWORK": "net", "NDF_PORT_HTTP_API": "20061"}
    assert testenv_decide.discards_volumes(None) and testenv_decide.discards_volumes(True)
    assert not testenv_decide.discards_volumes(False) and not testenv_decide.discards_volumes("yes")


def test_store_prefix_is_stable_per_environment_and_differs_between_them() -> None:
    assert testenv_decide.store_prefix("repo-wt-feat-a-123abc") == testenv_decide.store_prefix("repo-wt-feat-a-123abc")
    assert testenv_decide.store_prefix("repo-wt-feat-a-123abc") != testenv_decide.store_prefix("repo-wt-feat-b-456def")


@pytest.mark.parametrize("environment", ["", "x" * 40, "repo-wt-feat-a-123abc"])
def test_store_prefix_has_a_fixed_shape(environment: str) -> None:
    got = testenv_decide.store_prefix(environment)
    assert len(got) == 14 and re.fullmatch(r"wt[0-9a-f]{12}", got)
    assert got.startswith(testenv_decide.STORE_PREFIX_HEAD) and testenv_decide.STORE_PREFIX_DIGEST == 12


def test_compose_values_names_the_network_by_the_constant() -> None:
    assert testenv_decide.SHARED_NETWORK_ENV == "NDF_SHARED_NETWORK"
    assert testenv_decide.compose_values("e", 0, "/w", "net", {})[testenv_decide.SHARED_NETWORK_ENV] == "net"
