"""配る workflow の定義を YAML として読む（動かさない。#4795 の詳細設計の「workflow の定義」の単体テストの観点）。"""

from __future__ import annotations

from ruamel.yaml import YAML

from ndf import identity
from ndf.core import merge_method

QUEUE_CHECK = identity.ROOT / merge_method.QUEUE_TEMPLATE


def _load() -> dict:
    return YAML(typ="safe").load(QUEUE_CHECK.read_text(encoding="utf-8"))


def test_the_queue_check_runs_on_both_events_with_the_same_job_name() -> None:
    """キューの検査: `on` に `pull_request` と `merge_group` があり、どちらの起動でもジョブ名が `ndf-release-config`。"""
    doc = _load()
    assert set(doc["on"]) == {"pull_request", "merge_group"}
    (job,) = doc["jobs"].values()
    assert job["name"] == merge_method.QUEUE_CHECK and "if" not in job


def test_the_queue_check_runs_ndf_only_in_the_merge_group() -> None:
    """`merge_group` のときだけ `ndf ci queue-check` を打ち、`pull_request` では照らさずに成功で終える。照らす形は
    `ndf ci merge` が規則の定義と比べる形（`merge_method.workflow_shape`）と同じ。"""
    (job,) = _load()["jobs"].values()
    runs = [s for s in job["steps"] if "ndf ci queue-check" in str(s.get("run", ""))]
    assert len(runs) == 1 and runs[0]["if"] == "github.event_name == 'merge_group'"
    assert merge_method.template_shape() == (("merge_group", "pull_request"), True, True)


def test_a_definition_with_other_events_or_without_the_check_is_not_the_template() -> None:
    text = QUEUE_CHECK.read_text(encoding="utf-8")
    assert merge_method.workflow_shape(text.replace("  pull_request:\n", "")) != merge_method.template_shape()
    assert merge_method.workflow_shape(text.replace("name: ndf-release-config", "name: other")) != merge_method.template_shape()
    assert merge_method.workflow_shape("not: [valid") is None
