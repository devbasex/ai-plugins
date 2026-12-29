"""ラチェットの基準の衝突を、`ndf run` が AI を呼ばずに作り直す設定（#7581）。"""

from __future__ import annotations

import json
import shlex
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugins/ndf/src"))
from ndf.checks import ratchet, run  # noqa: E402


def test_ラチェットの基準を作り直すコマンドは_基準と比べる規則をすべて選ぶ() -> None:
    rows = json.loads((ROOT / ".ndf/project.json").read_text(encoding="utf-8"))["workflow"]["regenerate"]
    (command,) = [r["command"] for r in rows if f"plugins/ndf/{ratchet.RATCHET_REL}" in r["paths"]]
    words = shlex.split(command)
    assert words[:2] == ["plugins/ndf/bin/ndf", "check"] and "--write-spec" in words
    assert {rule for flag, rule in zip(words, words[1:], strict=False) if flag == "--only"} == set(run.RATCHETED)
