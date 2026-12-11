"""並列開発計画の耐久ワークフローが持つ名前と番号（#4304）。形の番号 `durable.FORMAT` と、並列の進行の番号 `run.LANES_REVISION`。"""

from __future__ import annotations

import contextlib
from types import SimpleNamespace

import pytest

from ndf.core import durable
from ndf.progress.plan import run
from plan_decls import REPO


def test_the_app_version_name_and_the_format_stay_as_they_are():
    """実行の記録を引き継ぐ名前と形の番号は変えない（#4304 の退行テスト）。"""
    assert durable.FORMAT == 1
    assert durable.app_version("plan-p6") == "format-1-run-319290dd2f46e4f3a95767a69d09d414"
    assert durable.app_version("plan-p6", revision=0) == durable.app_version("plan-p6")


def test_the_lanes_revision_enters_the_app_version_and_the_workflow_id():
    """並列の進行の番号が違うバージョンは、前の実行を回復せず、新しい ID の耐久ワークフローを始める。"""
    key = run.durable_key("p6")
    revised = durable.app_version(key, run.LANES_REVISION)
    assert revised == f"format-{durable.FORMAT}-r{run.LANES_REVISION}-{durable.run_name(key)}"
    assert run.workflow_id("p6") == f"{durable.run_name(key)}-lanes-r{run.LANES_REVISION}"
    assert run.workflow_id("p6", 2) == f"{run.workflow_id('p6')}-2"


def test_advance_opens_the_durable_session_with_the_lanes_revision(monkeypatch, tmp_path):
    monkeypatch.setenv("NDF_LANES_RUN", "")
    monkeypatch.setattr(run.store, "open_store", lambda *a: contextlib.nullcontext())
    monkeypatch.setattr(run.store, "read", lambda st, body, deadline=None: body(None))
    monkeypatch.setattr(run.lane, "read_plan", lambda conn, pid: (SimpleNamespace(state="running"), None))
    seen = []

    def session(root, key, before=None, revision=0):
        seen.append((key, revision))
        raise RuntimeError("起動の前に止める")

    monkeypatch.setattr(run.durable, "session", session)
    with pytest.raises(RuntimeError):
        run.advance(run.Where(tmp_path, "sqlite://", REPO, tmp_path), "p6", run.Policy(poll=30.0, attempts=2))
    assert seen == [(run.durable_key("p6"), run.LANES_REVISION)]
