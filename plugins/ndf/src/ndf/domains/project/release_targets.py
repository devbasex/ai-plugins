"""手順 0 の解析（`ndf project measure`）が出す、環境と配る対象の候補（#5465）。

環境はリモートのブランチの構成と設定のブランチ戦略から、配る対象は `.github/workflows` のワークフローの名前と中身から推す
（compose のサービスから推す分は `compose.py`）。
候補は設定（`branch_strategy.deploy_environments`・`release.deliveries`）の形に合わせ、書くかは解析の回答で決める（ここは書かない）。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Optional

from ndf.core.branch_strategy import ENVIRONMENTS
from ndf.core.production_merge import DELIVERIES
from ndf.domains.project.check import KNOWN_BRANCHES
from ndf.domains.project.items import seq

WORKFLOWS = ".github/workflows/"
# 配る対象の種類と、ワークフローのファイル名で当てる語（上から先に当てる）
TYPE_WORDS = (
    ("migration", re.compile(r"migrat")),
    ("iac", re.compile(r"terraform|pulumi|\bcdk\b|cloudformation|infra|\biac\b")),
    ("batch", re.compile(r"batch|cron|schedule|\bbeat\b")),
    ("worker", re.compile(r"worker|queue|sidekiq|celery|horizon")),
    ("daemon", re.compile(r"daemon|receiver|listener|consumer")),
    ("web", re.compile(r"deploy|web|frontend|server")),
)
# 名前で当たらないときに中身で当てる語（`schedule:` はテストの定期実行にも使うので当てない）
CONTENT_WORDS = (("iac", re.compile(r"terraform|pulumi|cdk deploy")),)
# 別のリポジトリを取り出す行（`actions/checkout` の `repository:`）
OTHER_REPO = re.compile(r"(?m)^\s*repository\s*:\s*[\"']?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)")


def type_of(stem: str, text: str) -> Optional[str]:
    """配る対象の種類。名前で当て、当たらなければ中身で当てる。推せなければ None。"""
    name = stem.lower()
    for kind, words in TYPE_WORDS:
        if words.search(name):
            return kind
    return next((kind for kind, words in CONTENT_WORDS if words.search(text)), None)


def delivery_candidates(workflows: Mapping[str, str]) -> list[dict[str, Any]]:
    """ワークフロー（パス → 中身）から配る対象の候補を、種類の推せたものだけパスの順に並べる。"""
    out: list[dict[str, Any]] = []
    for path in sorted(workflows):
        name = path.rsplit("/", 1)[-1]
        stem = name.rsplit(".", 1)[0]
        kind = type_of(stem, workflows[path])
        if kind is None:
            continue
        row: dict[str, Any] = {"target": stem, "type": kind, "trigger": f"workflow {name}", "evidence": path}
        other = OTHER_REPO.search(workflows[path]) if kind == "iac" else None
        if other is not None:
            row["repo"] = {"name": other.group(1)}
        out.append(row)
    return out


def _declared_verify(branches: Mapping[str, Any]) -> list[str]:
    """ブランチ戦略の設定 `branches` の、クラウド検証環境にするブランチ（ベースブランチ・検証ブランチの順）。"""
    base = [branches["base"]] if isinstance(branches.get("base"), str) else []
    return base + [v["branch"] for v in seq(branches.get("verify")) if isinstance(v, Mapping) and isinstance(v.get("branch"), str)]


def _remote_branches(state: Mapping[str, Any]) -> tuple[Optional[str], list[str]]:
    """リモートのブランチの構成 `state` から推す、本番のブランチ（HEAD。読めなければ先頭の既知の名前）と、既知の名前のブランチ。"""
    present = [p for p in seq(state.get("present")) if isinstance(p, str)]
    head = state.get("head")
    known = [b for b in KNOWN_BRANCHES if b in present]
    return head if isinstance(head, str) else next(iter(known), None), known


def environment_candidates(state: Mapping[str, Any], section: Optional[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """環境の候補。設定のブランチ戦略があればそのブランチ（本番・ベース・検証ブランチ）、無ければリモートのブランチの構成
    （HEAD を本番、ほかの既知のブランチ名をクラウド検証環境）から推す。

    ベースブランチと検証ブランチはクラウド検証環境（承認に数えない）、本番ブランチは本番の環境にする。"""
    branches = section.get("branches") if isinstance(section, Mapping) else None
    if isinstance(branches, Mapping) and isinstance(branches.get("production"), str):
        production, verify = branches["production"], _declared_verify(branches)
    else:
        production, verify = _remote_branches(state)
    out: list[dict[str, Any]] = []
    if production is not None:
        out.append({"name": "production", "role": "production", "branch": production})
    for name in dict.fromkeys(v for v in verify if v != production):
        out.append({"name": name, "role": "verify", "branch": name})
    return out


def candidates(state: Mapping[str, Any], section: Optional[Mapping[str, Any]], workflows: Mapping[str, str]) -> dict[str, Any]:
    """環境と配る対象の候補（`deploy_environments`・`deliveries`）。"""
    return {ENVIRONMENTS: environment_candidates(state, section), DELIVERIES: delivery_candidates(workflows)}
