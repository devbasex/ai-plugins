"""検証用のリポジトリ（`verify.environments.<名前>.writable_repos`。#7429）: 設定が許したリポジトリだけを手順の AI と確かめの AI へ渡し、
名前で指しても環境変数で指しても同じにする。使えない環境変数は、名前だけを出してその 1 件を許さない。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf import contracts
from ndf.domains.queue import verify_plan, verify_run
from ndf.domains.run.spend import Spend

from .test_queue_verify import ENVIRONMENTS, RESTART

VARIABLE = "NDF_TEST_SANDBOX_REPO"
SANDBOX, OTHER = "example-org/sandbox", "example-org/other"
BASE = ENVIRONMENTS["trial-session"]


def _prompts(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, environment: dict[str, Any]) -> list[str]:
    """手順の AI と確かめの AI へ渡る指示。途中の記録のパスだけは呼び出しごとに違うので除く。"""
    prompts: list[str] = []

    def call_ai(prompt: str, _main: Path, _seconds: float, schema: str, *_args: Any) -> Any:
        prompts.append("\n".join(line for line in prompt.splitlines() if verify_run.KEPT not in line))
        return ({"steps": []} if schema == verify_run.PLAN_SCHEMA else {"rows": []}), Spend(), None

    monkeypatch.setattr(verify_run, "call_ai", call_ai)
    monkeypatch.setattr(verify_run, "verify_folder", lambda main: tmp_path / "verify")
    real = object.__new__(verify_run.RealOutside)
    real.main, real.spent = tmp_path, Spend()
    real.plan("trial-session", environment, [{"text": RESTART}])
    real.step("trial-session", environment, {"do": "見る", "rows": [RESTART]})
    return prompts


def test_許したリポジトリの名前は_手順の_AI_と確かめの_AI_の両方に渡り_名前でも環境変数でも同じ指示になる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(VARIABLE, SANDBOX)
    by_name = _prompts(monkeypatch, tmp_path, {**BASE, "writable_repos": [{"repo": SANDBOX}]})
    by_variable = _prompts(monkeypatch, tmp_path, {**BASE, "writable_repos": [{"env": VARIABLE}]})
    assert len(by_name) == 2 and all(SANDBOX in p for p in by_name)
    assert by_name == by_variable


def test_使えない環境変数は_値を出さずに名前だけを両方の指示に出し_ほかの件の許しは残す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "https://github.com/example-org/secret"
    monkeypatch.setenv(VARIABLE, secret)
    prompts = _prompts(monkeypatch, tmp_path, {**BASE, "writable_repos": [{"env": VARIABLE}, {"repo": OTHER}]})
    assert len(prompts) == 2 and all(VARIABLE in p and OTHER in p and secret not in p for p in prompts)


def test_確かめの_AI_は_棚卸しの道具を絞った後も_コマンドを絞らない同じ道具で起動される(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    launched: list[Any] = []

    def call_ai(*args: Any) -> Any:
        launched.append(args[-1])
        return {"rows": []}, Spend(), None

    monkeypatch.setattr(verify_run, "call_ai", call_ai)
    monkeypatch.setattr(verify_run, "verify_folder", lambda main: tmp_path / "verify")
    real = object.__new__(verify_run.RealOutside)
    real.main, real.spent = tmp_path, Spend()
    real.step("trial-session", BASE, {"do": "見る", "rows": [RESTART]})
    assert [(launch.tools, launch.allowed) for launch in launched] == [("Bash,Read,Grep,Glob", None)]


def test_許しの無い環境では_一覧が空になる() -> None:
    assert verify_plan.writable_repos(BASE, {VARIABLE: SANDBOX}) == ([], [])
    assert verify_plan.writable_repos({**BASE, "writable_repos": []}, {VARIABLE: SANDBOX}) == ([], [])


@pytest.mark.parametrize(
    "environ", [{}, {VARIABLE: ""}, {VARIABLE: "sandbox"}, {VARIABLE: f"{SANDBOX},{OTHER}"}, {VARIABLE: f"{SANDBOX}\n"}]
)
def test_環境変数が無い_空_形が違うときは_その件だけを許さない(environ: dict[str, str]) -> None:
    environment = {**BASE, "writable_repos": [{"env": VARIABLE}, {"repo": OTHER}]}
    assert verify_plan.writable_repos(environment, environ) == ([OTHER], [VARIABLE])


def test_手で直して形の崩れた件は許さない() -> None:
    broken = [{"repo": "example-org/*"}, {"repo": SANDBOX, "env": VARIABLE}, {}]
    assert verify_plan.writable_repos({**BASE, "writable_repos": broken}, {VARIABLE: SANDBOX}) == ([], [])


def _errors(one: dict[str, Any]) -> Any:
    written = {"version": 1, "verify": {"environments": {"trial-session": {**BASE, "writable_repos": [one]}}}}
    return contracts.schema_errors(written, contracts.schema_path("ndf-settings/scoped-settings"))


@pytest.mark.parametrize("one", [{"repo": SANDBOX}, {"env": VARIABLE}])
def test_設定は_名前か環境変数の名前のどちらか_1_つを受ける(one: dict[str, Any]) -> None:
    assert not _errors(one)


@pytest.mark.parametrize(
    "one",
    [
        {},
        {"repo": SANDBOX, "env": VARIABLE},
        {"name": SANDBOX},
        {"repo": "example-org/*"},
        {"repo": "example-org"},
        {"repo": f"https://github.com/{SANDBOX}"},
        {"env": "$SANDBOX"},
    ],
)
def test_設定は_形の違う件を断る(one: dict[str, Any]) -> None:
    assert _errors(one)
