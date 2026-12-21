"""確かめの環境の手段に要る環境変数（`verify.environments.<名前>.needs_env`。#6665）: 渡っていない環境の行は AI に渡さず、
確かめの Issue も作らずに待たせ、足りないことを環境ごとに 1 回だけ知らせ、渡った後の周で流す。値はどこにも出さない。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional
from collections.abc import Mapping

import pytest
from ndf.core import settings
from ndf.domains.queue import plan, verify_cycle, verify_plan, verify_run
from ndf.domains.run import start_conditions

from .test_queue_plan import MAIN, _close, _quick_rest, _turn_with_wish  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_verify import ENVIRONMENTS, RESTART, SCREEN, STATUS, _body
from .test_queue_verify_cycle import Outside, Verifying, _dbos_closed, _verify_issues, _waiting  # noqa: F401

TOKEN, OTHER = "NDF_TEST_SESSION_TOKEN", "NDF_TEST_SESSION_HOST"
SECRET = "s3cr3t-value-never-shown"
NEEDING = {**ENVIRONMENTS, "trial-session": {**ENVIRONMENTS["trial-session"], "needs_env": [TOKEN, OTHER]}}


def _needing_world() -> Verifying:
    world = Verifying()
    world.verify_settings = lambda main: (True, NEEDING)
    return world


def test_要る環境変数が無い環境の行だけなら_AI_を起動せず確かめの_Issue_も作らず_渡った後の周で流す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(TOKEN, raising=False)
    monkeypatch.delenv(OTHER, raising=False)
    world = _needing_world()
    _waiting(world, {101: _body(RESTART), 102: _body(STATUS)})
    plan.turn(tmp_path, world, [MAIN])
    assert (world.sorted_calls, world.of("file_verify"), world.of("verify")) == (0, [], [])
    monkeypatch.setenv(TOKEN, SECRET)
    monkeypatch.setenv(OTHER, "host")
    plan.turn(tmp_path, world, [MAIN])  # 流すものが無くて終えた計画を、次の確かめで始め直す
    assert world.sorted_calls == 1
    assert [c[1:3] for c in world.of("file_verify")] == [("trial-session", (101, 102))]
    assert len(world.of("verify")) == 1


def test_足りない変数の知らせは環境ごとに_1_回だけ出て_値は記録にも知らせにも出ない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(TOKEN, SECRET)  # 1 つは渡り、1 つが足りない
    monkeypatch.delenv(OTHER, raising=False)
    world = _needing_world()
    _waiting(world, {101: _body(RESTART), 102: _body(STATUS), 103: _body(SCREEN)})
    state = plan.turn(tmp_path, world, [MAIN])
    _turn_with_wish(tmp_path, world, "続ける")
    told = [text for _kind, text in world.notices if "trial-session" in text]
    assert len(told) == 1 and OTHER in told[0] and TOKEN not in told[0]
    assert [c[1] for c in world.of("file_verify")] == ["staging-screen"]  # 変数が必要ない環境は今までどおり流す
    assert verify_cycle.verify_of(state["repos"][MAIN])["missing_env"] == {"trial-session": [OTHER]}
    shown = json.dumps([state, world.calls, world.notices], ensure_ascii=False) + capsys.readouterr().err
    shown += "".join(p.read_text(errors="ignore") for p in tmp_path.rglob("*") if p.is_file())
    assert SECRET not in shown


def test_needs_env_の無い設定は足りない環境を持たない() -> None:
    assert verify_plan.missing_env(ENVIRONMENTS, {}) == {}
    assert verify_plan.missing_env(NEEDING, {TOKEN: "x", OTHER: ""}) == {"trial-session": [OTHER]}  # 空の値も渡っていないとする


class _Needing(Outside):
    def environment(self, name: str) -> Optional[Mapping[str, Any]]:
        return NEEDING.get(name)


@pytest.mark.usefixtures("_dbos_closed")
def test_ndf_verify_は要る環境変数が無ければ手順の_AI_を呼ばず_理由に変数の名前だけを書く(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(TOKEN, SECRET)
    monkeypatch.delenv(OTHER, raising=False)
    issues = _verify_issues()
    outside = _Needing(issues, [{"kind": "ai", "do": "見る", "rows": [RESTART, STATUS]}])
    got = verify_run.run_verify(tmp_path, 201, outside)
    assert (outside.planned, outside.asked) == (0, [])
    assert {r["result"] for r in got["metrics"]["verify"]["results"]} == {"unverified"}
    assert OTHER in issues.bodies[101] and SECRET not in json.dumps([got, issues.bodies, issues.notes], ensure_ascii=False)


# このリポジトリの設定（#6771）。コンテナの起動で始まった計画には中継が子へ渡す NDF_RELAY_DIR が無い（devbasex/nd-factory#1731）
REPO_ROOT = Path(__file__).resolve().parents[5]


def test_このリポジトリの環境_nd_factory_は_NDF_RELAY_DIR_が無くても手段が無いにならない() -> None:
    found = settings.Settings(REPO_ROOT, REPO_ROOT, {})
    _enabled, environments = verify_plan.configured(found)
    factory = environments["nd-factory"]
    assert "NDF_RELAY_DIR" not in factory["needs_env"] and "NDF_RELAY_DIR" not in factory["reach"]
    assert "nd-factory" not in verify_plan.missing_env(environments, {"ND_RELAY_CONTAINER_NAME": "session"})
    assert verify_plan.missing_env(environments, {})["nd-factory"] == ["ND_RELAY_CONTAINER_NAME"]  # コンテナの名前は今も必要


def test_このリポジトリの環境_github_actions_の行は_手段が足りないから仕分け直され確かめの_Issue_にまとまる() -> None:
    _enabled, environments = verify_plan.configured(settings.Settings(REPO_ROOT, REPO_ROOT, {}))
    text = "check: github-actions: main-checks.yml の定期の回が 3 回起動したことを見る"
    condition = start_conditions.condition_of(f"- {text}")
    assert condition is not None
    rows = verify_plan.checkable_rows([{"issue": 6833, "awaiting": [{**condition, "met": False}]}])
    answer = {"sort": verify_plan.VERIFIABLE, "reason": "gh で読める"}
    key = verify_plan.line_key(rows[0])
    before = {key: verify_plan.settle_sort(rows[0], answer, {})}  # 環境が設定に無かったときの仕分け（#6847）
    assert before[key]["sort"] == verify_plan.LACKING
    assert verify_plan.unsorted_rows(rows, before, environments) == rows
    after = {key: verify_plan.settle_sort(rows[0], answer, environments)}
    assert verify_plan.by_environment(rows, after) == {"github-actions": rows}
    assert "github-actions" not in verify_plan.missing_env(environments, {})
