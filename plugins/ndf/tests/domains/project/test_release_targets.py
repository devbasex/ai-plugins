"""手順 0 の解析が出す環境と配る対象の候補（`release_targets`。#5465）の単体テスト。"""

from __future__ import annotations

import pytest
from strategy_fixture import section

from ndf.core import branch_strategy as bs
from ndf.domains.project import release_targets as rt


def test_workflows_become_typed_delivery_candidates():
    workflows = {
        ".github/workflows/ci.yml": "on: push\n",
        ".github/workflows/deploy-web.yml": "on: push\n",
        ".github/workflows/deploy-worker.yml": "on: push\n",
        ".github/workflows/nightly-batch.yml": "on:\n  schedule:\n    - cron: '0 0 * * *'\n",
        ".github/workflows/db-migrate.yml": "on: workflow_dispatch\n",
        ".github/workflows/apply.yml": "steps:\n  - uses: actions/checkout@v4\n    with:\n      repository: acme/infra\n  - run: terraform apply\n",
    }
    got = {r["target"]: r for r in rt.delivery_candidates(workflows)}
    assert {k: r["type"] for k, r in got.items()} == {
        "deploy-web": "web",
        "deploy-worker": "worker",
        "nightly-batch": "batch",
        "db-migrate": "migration",
        "apply": "iac",
    }
    assert got["apply"]["repo"] == {"name": "acme/infra"}


def test_environments_from_the_remote_branches():
    got = rt.environment_candidates({"head": "main", "present": ["develop", "main"]}, None)
    assert got == [
        {"name": "production", "role": "production", "branch": "main"},
        {"name": "develop", "role": "verify", "branch": "develop"},
    ]


def test_environments_from_the_declared_branches_and_their_approval():
    branches = {"production": "main", "base": "develop", "verify": [{"branch": "staging"}]}
    got = rt.environment_candidates({"head": "main", "present": []}, {"branches": branches})
    assert [e["branch"] for e in got] == ["main", "develop", "staging"]
    s = section("web-develop")
    s["deploy_environments"] = got
    assert bs.validate(s) == []


@pytest.mark.parametrize(
    ("state", "declared", "expected"),
    [
        ({"head": "trunk", "present": ["main", "develop", 3]}, None, [("production", "trunk"), ("verify", "main"), ("verify", "develop")]),
        ({"head": None, "present": ["develop", "main"]}, None, [("production", "main"), ("verify", "develop")]),
        ({"present": ["feature"]}, None, []),
        ({}, {"branches": {"production": None, "base": "develop"}}, []),
        ({"head": "x"}, {"branches": "main"}, [("production", "x")]),
        (
            {"head": "x", "present": ["develop"]},
            {
                "branches": {
                    "production": "main",
                    "base": None,
                    "verify": ["qa", {"branch": 1}, {"branch": "main"}, {"branch": "stg"}, {"branch": "stg"}],
                }
            },
            [("production", "main"), ("verify", "stg")],
        ),
    ],
)
def test_environments_skip_unreadable_and_repeated_branches(state, declared, expected):
    # 現状固定（#7324）: 本番が読めない設定はリモートの構成へ戻り、文字列でない値・重なりは候補にしない
    assert [(e["role"], e["branch"]) for e in rt.environment_candidates(state, declared)] == expected
