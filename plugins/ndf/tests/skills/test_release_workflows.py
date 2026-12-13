"""配る workflow の定義を YAML として読む（動かさない。#4795 の詳細設計の「workflow の定義」の単体テストの観点）。"""

from __future__ import annotations

from ruamel.yaml import YAML

from ndf import identity


# --- merge の承認の ID（#4795 の Task 10） ---

TEMPLATE = identity.ROOT / "skills" / "release" / "assets" / "workflows" / "ndf-release.yml"
REUSABLE = identity.ROOT.parents[1] / ".github" / "workflows" / "ndf-release-reusable.yml"


def _yaml(path) -> dict:
    return YAML(typ="safe").load(path.read_text(encoding="utf-8"))


def _merge_job() -> dict:
    return _yaml(REUSABLE)["jobs"]["merge"]


def test_the_approval_reaches_release_steps_merge_through_env_only() -> None:
    """共通の workflow: `inputs.approval` を `run:` へ式で展開せず `env:` から渡し、数字だけかの確かめが `release-steps merge` より前にある。"""
    job = _merge_job()
    assert job["env"]["APPROVAL"] == "${{ inputs.approval }}"
    runs = [str(s.get("run", "")) for s in job["steps"]]
    assert all("inputs.approval" not in r for r in runs)
    check = next(i for i, r in enumerate(runs) if "^[0-9]+$" in r)
    merge = next(i for i, r in enumerate(runs) if "release-steps merge" in r)
    assert check < merge and job["steps"][check]["if"] == "env.APPROVAL != ''"
    assert '--approval "$APPROVAL"' in runs[merge]


def test_the_record_step_is_skipped_for_an_approval_run_and_the_done_record_is_uploaded() -> None:
    """承認の ID を受けた実行では `release-steps record` を打たず、`done_comment` があるときだけ成果物を上げる。"""
    steps = _merge_job()["steps"]
    record = next(s for s in steps if "release-steps record" in str(s.get("run", "")))
    assert "inputs.approval == ''" in record["if"]
    upload = next(s for s in steps if str(s.get("uses", "")).startswith("actions/upload-artifact"))
    assert upload["if"] == "steps.merge.outputs.done_comment != ''"
    assert upload["with"]["name"] == "ndf-release-merge-done-${{ steps.merge.outputs.done_comment }}"


def test_the_template_passes_the_approval_and_names_the_merge_run() -> None:
    """テンプレート: `inputs.approval` が呼び出すジョブの `with.approval` を通り、共通の workflow の入力へつながる。実行の名前は
    PR・承認・起動の要求を持ち、呼び出すジョブの権限は共通の workflow の `merge` のジョブの権限をすべて含む。`concurrency` は無い。"""
    doc = _yaml(TEMPLATE)
    dispatch = doc[True]["workflow_dispatch"]["inputs"] if True in doc else doc["on"]["workflow_dispatch"]["inputs"]
    assert {"approval", "dispatch"} <= set(dispatch)
    job = doc["jobs"]["release"]
    assert job["with"]["approval"] == "${{ inputs.approval || '' }}" and "dispatch" not in job["with"]
    reusable = _yaml(REUSABLE)
    called = reusable[True]["workflow_call"]["inputs"] if True in reusable else reusable["on"]["workflow_call"]["inputs"]
    assert called["approval"]["default"] == ""
    assert "ndf merge pr={0} approval={1} dispatch={2}" in doc["run-name"]
    assert set(_merge_job()["permissions"].items()) <= set(job["permissions"].items())
    assert "concurrency" not in doc and "concurrency" not in job


def test_merge_runs_are_grouped_by_pull_and_approval() -> None:
    group = _yaml(REUSABLE)["concurrency"]["group"]
    assert "ndf-merge-" in group and "inputs.pr" in group and "inputs.approval" in group
