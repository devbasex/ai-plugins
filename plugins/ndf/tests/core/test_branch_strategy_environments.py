"""ブランチ戦略の設定の環境と配る対象の種類（#5465）の単体テスト。"""

from __future__ import annotations

from strategy_fixture import KINDS, section

from ndf.core import branch_strategy as bs
from ndf.core.production_delivery import fits_context


def _with_environments() -> dict:
    """web-develop（本番 main・ベース develop）に開発・検証・本番の環境と、1 つのアプリの 4 つの対象と別リポジトリの IaC を足す。"""
    s = section("web-develop")
    s["deploy_environments"] = [
        {"name": "dev", "role": "development", "branch": "dev"},
        {"name": "stg", "role": "verify", "channel": "base", "url": "https://stg.example.com/health"},
        {"name": "prod", "role": "production", "channel": "production", "url": "https://example.com/health"},
    ]
    row = {"kind": "auto", "versioned": False, "channel": "production", "environment": "prod", "app": "shop"}
    s["release"]["deliveries"] = [
        {**row, "target": "shop-web", "trigger": "deploy-web.yml", "type": "web"},
        {**row, "target": "shop-worker", "trigger": "deploy-worker.yml", "type": "worker"},
        {**row, "target": "shop-batch", "trigger": "deploy-batch.yml", "type": "batch"},
        {**row, "target": "shop-migrate", "trigger": "migrate.yml", "type": "migration"},
        {
            **row,
            "target": "shop-infra",
            "trigger": "terraform apply",
            "kind": "manual",
            "type": "iac",
            "repo": {"name": "acme/infra", "path": "envs/prod"},
        },
    ]
    return s


def test_environments_and_typed_deliveries_pass_the_schema():
    assert bs.validate(_with_environments()) == []


def test_an_environment_needs_a_branch_or_a_channel():
    s = _with_environments()
    del s["deploy_environments"][0]["branch"]
    assert {"rule": "shape", "pointer": "/deploy_environments/0"} in bs.validate(s)


def test_a_delivery_must_name_a_defined_environment():
    s = _with_environments()
    s["release"]["deliveries"][0]["environment"] = "nowhere"
    assert bs.validate(s) == [{"rule": "R11", "pointer": "/release/deliveries/0/environment"}]


def test_environment_names_are_unique():
    s = _with_environments()
    s["deploy_environments"][0]["name"] = "stg"
    assert {"rule": "R11", "pointer": "/deploy_environments/1/name"} in bs.validate(s)


def test_a_merge_to_the_verify_environment_is_not_counted_as_approval():
    st = bs.Strategy(_with_environments())
    assert st.merge_approval("develop") == (False, "/deploy_environments/1/role")
    assert st.merge_approval("dev") == (False, "/deploy_environments/0/role")
    assert st.merge_approval("main") == (True, "/deploy_environments/2/role")


def test_an_explicit_approval_overrides_the_role():
    s = _with_environments()
    s["deploy_environments"][1]["approval"] = True
    assert bs.Strategy(s).merge_approval("develop") == (True, "/deploy_environments/1/approval")


def test_without_environments_nothing_changes():
    for kind in KINDS:
        st = bs.Strategy(section(kind))
        assert st.environments == []
        assert st.merge_approval(st.base) is None
        assert st.merge_approval(st.production) is None


def test_typed_rows_still_fit_the_workflow_context():
    for row in _with_environments()["release"]["deliveries"]:
        assert fits_context(row)
