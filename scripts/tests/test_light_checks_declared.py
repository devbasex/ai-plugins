"""必須のチェックのうち軽いスクリプトの検査を、`ndf run` が push の前に手元で流す設定（#6069）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ("glossary.yml", "lint.yml", "script-structure.yml", "runtime-plugin-validate.yml")
# 差分の範囲・PR の宛先・GitHub の読み取りが必要で、push の前には流せない検査
CI_ONLY = ("scripts/plugin-deps.py", "scripts/check-required-checks.py")
RUNNERS = ("python3 scripts/", "bash scripts/", "plugins/ndf/bin/ndf ")


def _ci_commands(name: str) -> list[str]:
    """ワークフロー `name` の 1 行の `run:` のうち、このリポジトリの検査のコマンド。`--ratchet-base` は PR の差分が前提なので外す。"""
    lines = (ROOT / ".github/workflows" / name).read_text(encoding="utf-8").splitlines()
    runs = [line.split("run:", 1)[1].strip() for line in lines if line.strip().removeprefix("- ").startswith("run:")]
    return [r.split(" --ratchet-base")[0] for r in runs if r.startswith(RUNNERS) and not any(c in r for c in CI_ONLY)]


@pytest.mark.parametrize("name", WORKFLOWS)
def test_CI_の軽い検査は_すべて手元の検査に載っている(name: str) -> None:
    suites = json.loads((ROOT / ".ndf/project.json").read_text(encoding="utf-8"))["test"]["suites"]
    local = {s["command"] for s in suites if s.get("kind") == "lint"}
    commands = _ci_commands(name)
    assert commands
    assert [c for c in commands if c not in local] == []
