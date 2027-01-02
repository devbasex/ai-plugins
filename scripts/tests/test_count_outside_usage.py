"""`scripts/count-outside-usage.py` を、偽の `gh` で確かめる（#8192）。"""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "count-outside-usage.py"
# 検索の絞りごとに違う件数を返し、受け取った引数を残す
GH = """#!/bin/sh
echo "$*" >> "$GH_CALLS"
case "$*" in
  *repo:acme/broken*) echo "boom" >&2; exit 1 ;;
  *is:merged*) echo 7 ;;
  *head:run/*) echo 9 ;;
  *is:open*) echo 2 ;;
  *"ndf: waiting"*) echo 4 ;;
  *"repo:devbasex/ai-plugins is:issue label:bug label:shop-needs"*) echo 3 ;;
  *) exit 1 ;;
esac
"""


def _count(tmp_path: Path, *repos: str) -> subprocess.CompletedProcess[str]:
    gh = tmp_path / "bin/gh"
    gh.parent.mkdir()
    gh.write_text(GH, encoding="utf-8")
    gh.chmod(0o755)
    path = f"{gh.parent}{os.pathsep}{os.environ['PATH']}"
    env = {**os.environ, "PATH": path, "GH_CALLS": str(tmp_path / "calls"), "NDF_USAGE_DAYS": "14"}
    return subprocess.run([sys.executable, str(SCRIPT), *repos], env=env, capture_output=True, text=True, check=False)


def test_進めた件数と止まった件数と不具合の件数を_設定の期間で数える(tmp_path: Path) -> None:
    done = _count(tmp_path, "acme/shop")
    assert "| acme/shop | 9 | 7 | 4 | 2 | 3 |" in done.stdout
    day = (datetime.now(timezone.utc) - timedelta(days=14)).strftime("%Y-%m-%d")
    calls = (tmp_path / "calls").read_text(encoding="utf-8").splitlines()
    assert len(calls) == 5 and all(f"created:>={day}T" in call for call in calls)


def test_数えられないリポジトリがあれば_欠けた表を出さずに落ちる(tmp_path: Path) -> None:
    done = _count(tmp_path, "acme/shop", "acme/broken")
    assert (done.returncode, done.stdout) == (1, "")
