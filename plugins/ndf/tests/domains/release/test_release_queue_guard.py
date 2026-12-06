"""PR 5319 の r1-1: まとめの PR を作る・入れる前に、キューの検査がまとめの PR の版数を確かめる構成かを確かめる。"""

from __future__ import annotations

import base64
from types import SimpleNamespace
from typing import Any

import pytest

from ndf import identity
from ndf.adapters.github import GitHubError
from ndf.core import merge_method
from ndf.domains.release import queue_guard

_FLOW_REPO, _FLOW_PATH, _FLOW_SHA = "o/flows", f".github/workflows/{merge_method.QUEUE_TEMPLATE_NAME}", "f" * 40
_NDF = "devbasex/ai-plugins"


def _rules(grouping: str = "ALLGREEN", required: bool = True, pinned: bool = True) -> list[dict]:
    rules: list[dict] = [{"type": "merge_queue", "parameters": {"merge_method": "MERGE", "grouping_strategy": grouping}}]
    if required:
        check = {"context": merge_method.QUEUE_CHECK, "integration_id": 15368}
        rules.append({"type": "required_status_checks", "parameters": {"required_status_checks": [check]}})
    if pinned:
        flow = {"repository_id": 1, "path": _FLOW_PATH, "sha": _FLOW_SHA}
        rules.append({"type": "workflows", "parameters": {"workflows": [flow]}})
    return rules


class _Hub:
    """github.com の API で、固定した定義（`flow`）と NDF のタグのソース（`sources`。タグ → 本文）を返す偽物。"""

    def __init__(self, flow: str, sources: dict[str, str]) -> None:
        self.api = SimpleNamespace(config=SimpleNamespace(base_url="https://api.github.com"))
        self.flow, self.sources = flow, sources

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        ref = (params or {}).get("ref")
        if path == "/repositories/1":
            return {"full_name": _FLOW_REPO}
        if path.startswith(f"/repos/{_FLOW_REPO}/contents/") and ref == _FLOW_SHA:
            return {"content": base64.b64encode(self.flow.encode()).decode()}
        if path.startswith(f"/repos/{_NDF}/git/ref/tags/") and path.rsplit("/", 1)[-1] in self.sources:
            return {"object": {"sha": "a" * 40}}
        if path.startswith(f"/repos/{_NDF}/contents/") and ref in self.sources:
            return {"content": base64.b64encode(self.sources[ref].encode()).decode()}
        raise GitHubError("無い（偽の 404）", status=404)


def _flow(tag: str) -> str:
    return (identity.ROOT / merge_method.QUEUE_TEMPLATE).read_text(encoding="utf-8").replace("NDF_TAG", tag)


_CHECKS_BUNDLES = "def bundle_refusal(hub, head_ref, group_head):\n"


def test_pr_5319_a_queue_check_pinned_to_a_bundle_aware_tag_passes() -> None:
    hub = _Hub(_flow("ndf--v11.3.0"), {"ndf--v11.3.0": _CHECKS_BUNDLES})
    assert queue_guard.bundle_check_problem(hub, _rules()) is None  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("rules", "flow", "sources", "why"),
    [
        # 必須のチェックが無い・定義を固定していない構成は、ALLGREEN でも先に並ぶ PR と合わせた版数を確かめない
        (_rules(required=False), _flow("ndf--v11.3.0"), {"ndf--v11.3.0": _CHECKS_BUNDLES}, merge_method.QUEUE_CHECK),
        (_rules(pinned=False), _flow("ndf--v11.3.0"), {"ndf--v11.3.0": _CHECKS_BUNDLES}, "workflows"),
        # まとめの PR より前のタグ（ndf--v11.2.0）の検査は版数を確かめない
        (_rules(), _flow("ndf--v11.2.0"), {"ndf--v11.2.0": "def queue_check(hub, args):\n"}, "ndf--v11.2.0"),
        # NDF のリリースタグでない ref・別のリポジトリから取得する定義は信頼しない
        (_rules(), _flow("main"), {"main": _CHECKS_BUNDLES}, "リリースタグ"),
        (_rules(), _flow("ndf--v11.3.0").replace(_NDF, "evil/ai-plugins"), {"ndf--v11.3.0": _CHECKS_BUNDLES}, "リリースタグ"),
    ],
)
def test_pr_5319_a_queue_check_that_does_not_check_bundles_is_refused(
    rules: list[dict], flow: str, sources: dict[str, str], why: str
) -> None:
    got = queue_guard.bundle_check_problem(_Hub(flow, sources), rules)  # type: ignore[arg-type]
    assert got is not None and why in got
