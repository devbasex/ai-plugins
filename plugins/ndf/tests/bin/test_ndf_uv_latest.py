"""エントリポイント `bin/ndf` は、PATH に uv が無ければ最新の uv を入れ、入れられなければ手元の uv で続ける（#6507）。

PATH には uv を置かず、取得（curl）を偽物に替える。偽の uv は受けた引数を出して終わる。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from ndf import identity

ROOT = identity.ROOT
# bin/ndf と偽物が使うコマンド（uv は置かない）
COMMANDS = (
    "bash",
    "sh",
    "env",
    "python3",
    "mktemp",
    "find",
    "touch",
    "mv",
    "rm",
    "mkdir",
    "dirname",
    "readlink",
    "tail",
    "grep",
    "cat",
    "chmod",
)
FAILING_CURL = '#!/bin/sh\necho "$*" >> "$CURL_LOG"\necho "curl: (6) Could not resolve host: astral.sh" >&2\nexit 6\n'
# -o の先へ、UV_UNMANAGED_INSTALL の保存先に偽の uv を作るインストーラを書く
WORKING_CURL = """#!/bin/sh
echo "$*" >> "$CURL_LOG"
while [ "$#" -gt 0 ]; do [ "$1" = "-o" ] && out="$2"; shift; done
printf '%s\\n' 'mkdir -p "$UV_UNMANAGED_INSTALL"' "printf '#!/bin/sh\\\\necho new uv \\"\\$*\\"\\\\n' > \\"\\$UV_UNMANAGED_INSTALL/uv\\"" \
  'chmod +x "$UV_UNMANAGED_INSTALL/uv"' > "$out"
"""
OLD_UV = '#!/bin/sh\necho "old uv $*"\n'
DAY = 24 * 60 * 60


class Launch:
    """プラグインの写し・キャッシュ・PATH を持ち、`bin/ndf` を打つ。"""

    def __init__(self, tmp: Path, curl: str) -> None:
        self.plugin = tmp / "plugin"
        shutil.copytree(ROOT / "bin", self.plugin / "bin")
        (self.plugin / ".claude-plugin").mkdir(parents=True)
        shutil.copy2(ROOT / ".claude-plugin" / "plugin.json", self.plugin / ".claude-plugin" / "plugin.json")
        shutil.copy2(ROOT / "uv.lock", self.plugin / "uv.lock")
        self.cache = tmp / "cache"
        self.uv = self.cache / "ndf" / "uv" / "latest" / "uv"
        self.log = tmp / "curl.log"
        self.tools = tmp / "tools"
        self.tools.mkdir()
        for name in COMMANDS:
            (self.tools / name).symlink_to(shutil.which(name))
        (self.tools / "curl").write_text(curl)
        (self.tools / "curl").chmod(0o755)

    def keep_uv(self, age: float) -> None:
        """手元に古い uv を置く（`age` 秒前に入れた）。"""
        self.uv.parent.mkdir(parents=True, exist_ok=True)
        self.uv.write_text(OLD_UV)
        self.uv.chmod(0o755)
        then = time.time() - age
        os.utime(self.uv, (then, then))

    def fetches(self) -> int:
        return len(self.log.read_text().splitlines()) if self.log.exists() else 0

    def __call__(self) -> subprocess.CompletedProcess[str]:
        env = {"PATH": str(self.tools), "HOME": str(self.cache.parent), "XDG_CACHE_HOME": str(self.cache), "UV_NO_SYNC": "1"}
        env["CURL_LOG"] = str(self.log)
        return subprocess.run([str(self.plugin / "bin" / "ndf"), "check"], env=env, capture_output=True, text=True, timeout=60)


@pytest.fixture
def failing(tmp_path: Path) -> Launch:
    return Launch(tmp_path, FAILING_CURL)


def test_最新を取れなくても_手元の_uv_で続け_次の取得は_1_日後にする(failing: Launch) -> None:
    failing.keep_uv(age=2 * DAY)
    done = failing()
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("old uv run ")
    assert "手元の uv で続ける" in done.stderr
    assert failing.fetches() == 1
    # 次の起動は取得を待たない
    assert failing().stdout.startswith("old uv run ")
    assert failing.fetches() == 1


def test_入れて_1_日たたない_uv_は取得せずに使う(failing: Launch) -> None:
    failing.keep_uv(age=60)
    done = failing()
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("old uv run ")
    assert failing.fetches() == 0


def test_手元に_uv_が無く最新も取れなければ_deps_missing_で止まる(failing: Launch) -> None:
    done = failing()
    assert done.returncode != 0
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert (result["status"], result["cause"]["kind"]) == ("stopped", "deps_missing")
    assert "Could not resolve host" in result["summary"]


def test_古い_uv_は最新に入れ直し_バージョンを固定していた頃の保存先を片付ける(tmp_path: Path) -> None:
    launch = Launch(tmp_path, WORKING_CURL)
    launch.keep_uv(age=2 * DAY)
    pinned = launch.cache / "ndf" / "uv" / "0.13.7"
    pinned.mkdir(parents=True)
    done = launch()
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("new uv run ")
    assert launch.fetches() == 1
    assert "https://astral.sh/uv/install.sh" in launch.log.read_text()
    assert not pinned.exists()
