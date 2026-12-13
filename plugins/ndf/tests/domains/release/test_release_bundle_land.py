"""#5119: まとめの PR（上げるユニットが無いまとめたリリースの承認の対象）を、版数を変えないことを確かめてからマージする。

まとめの PR は `merge-queue` の設定だけを対象にし、merge queue へは入れない（#5664）。偽の GitHub で `Lander`・`cmd_merge` を確かめる。
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from typing import Any

import pytest

from ndf.core.branch_strategy import Strategy
from ndf.domains.release import land
from ndf.domains.release import cli as release_cli

from ._fakes import FakeHub, pull
from .test_release_assemble_pulls import TRUNK_PLUGIN

BUNDLE = "release/bundle-12"


@dataclass
class _Hub(FakeHub):
    """本番ブランチ（main）の先頭と、head が先頭を含むかを返す偽物。"""

    tip: str = ""
    behind: int = 0

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        if method == "GET" and path == "/repos/o/r/branches/main":
            return {"commit": {"sha": self.tip}}
        if method == "GET" and path.startswith("/repos/o/r/compare/"):
            return {"merge_base_commit": {"sha": self.tip}, "behind_by": self.behind}
        if method == "GET" and "/contents/" in path:
            return None
        return super().rest(method, path, payload, params)


def _strategy(method: str = "merge-queue", commit: str = "merge") -> Strategy:
    return Strategy({**TRUNK_PLUGIN, "merge": {**TRUNK_PLUGIN["merge"], "method": method, "commit": commit}})


def _updated(hub: FakeHub) -> bool:
    return any(m == "UPDATE_REF" for m, _, _ in hub.requests)


def test_issue_5119_bundle_pull_in_a_queue_setting_skips_the_branch_name_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """受け入れ条件 3: `merge-queue` の設定のまとめの PR は、ブランチ名の検査（リリースブランチの書式）で拒まれずに入れる手順へ進む
    （入れるかは `_gate` が決める）。"""
    hub = _Hub(pulls={7: pull(ref=BUNDLE)})
    entered: list[int] = []
    monkeypatch.setattr(
        land.Lander, "_land_production", lambda self, p, deadline: entered.append(p.number) or land.Landed(True, None, "ok")
    )
    assert land.Lander(hub, _strategy(), 60.0).land(7).merged and entered == [7]


@pytest.mark.parametrize(
    ("method", "commit", "why"),
    [("strict", "merge", "merge-queue"), ("direct", "merge", "merge-queue"), ("merge-queue", "squash", "merge.commit")],
)
def test_pr_5197_bundle_branch_name_is_refused_when_the_setting_does_not_bundle(method: str, commit: str, why: str) -> None:
    """ブランチ名がまとめの書式でも、設定が対象外なら、記録を省く例外を効かせずに拒む。PR 5197 の r1-6・r1-7・r1-21: `strict`・`direct` は
    本番ブランチの先頭と PR の HEAD を入るときに両方固定できないので、まとめの PR を入れない。"""
    hub = _Hub(pulls={7: pull(ref=BUNDLE)})
    done = land.Lander(hub, _strategy(method, commit), 60.0).land(7)
    assert not done.merged and done.kind == "refused" and why in done.detail
    assert not _updated(hub) and hub.merged == []


@pytest.mark.parametrize("grouping", ["ALLGREEN", "HEADGREEN"])
def test_5664_bundle_pull_is_never_queued(grouping: str) -> None:
    """まとめの PR は merge queue で扱わない（#5664）。グループの方式によらず、`_gate` が入れずに `refused` で止まる。"""
    hub = _Hub(pulls={7: pull(ref=BUNDLE)})
    queue = {"type": "merge_queue", "parameters": {"merge_method": "MERGE", "grouping_strategy": grouping}}
    hub.responses[("GET", "/repos/o/r/rules/branches/main")] = [queue]
    gate = land.Lander(hub, _strategy(), 60.0)._gate(hub.pull(7))
    assert gate.stop is not None and gate.stop.kind == "refused" and "merge queue へ入れない" in gate.stop.detail


def test_issue_5119_bundle_pull_writes_no_release_record_but_a_regular_pull_does() -> None:
    """`--approval` 付きでも、まとめの PR ではリリース記録を書かない（注入された関数も呼ばない）。版上げの PR では書く。PR 5197 の
    r1-20: 入れた後に設定を変えて実行し直しても（対象外の設定でも）、まとめの書式の PR では書かない（名前から版数を読めない）。"""
    calls: list[int] = []

    def record(p: Any, sha: Any) -> None:
        calls.append(p.number)

    for strategy in (_strategy(), _strategy("merge-queue", "squash")):
        lander = land.Lander(_Hub(), strategy, 60.0, approval=2, record=record)
        assert lander._record_release(pull(ref=BUNDLE), "d" * 40).reason is None and calls == []
    release_pull = pull(number=8, ref="release/v1.0.1")
    assert land.Lander(_Hub(), _strategy(), 60.0, approval=2, record=record)._record_release(release_pull, "d" * 40).reason is None
    assert calls == [8]


def _merge_args() -> argparse.Namespace:
    return argparse.Namespace(repo="o/r", root=".", pr=7, approval=None, budget=60.0)


@pytest.mark.parametrize(
    ("ref", "commit", "records"),
    [("release/bundle-12", "merge", False), ("release/v1.0.1", "merge", True), ("release/bundle-12", "squash", False)],
)
def test_issue_5119_cmd_merge_records_only_for_a_release_pull(
    monkeypatch: pytest.MonkeyPatch, ref: str, commit: str, records: bool
) -> None:
    """`outputs.records`: 版上げの PR では真、まとめの書式の PR では偽。入れた後に設定を変えて実行し直しても偽のまま（PR 5197 の r1-20。
    まとめの書式の名前からは版数を読めず、記録はどの設定でも書けない。対象外の設定のまとめの書式の PR は `Lander` が入れずに拒む）。"""
    sec = {**TRUNK_PLUGIN, "merge": {**TRUNK_PLUGIN["merge"], "commit": commit}}
    hub = FakeHub(pulls={7: pull(ref=ref)})
    hub.files = {"main": (json.dumps({"version": 1, "branch_strategy": sec}), "c1")}
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: hub)
    monkeypatch.setattr(land.Lander, "land", lambda self, number: land.Landed(True, None, "ok", production_sha="d" * 40))
    got = release_cli.cmd_merge(_merge_args())
    assert got["outputs"]["records"] is records
