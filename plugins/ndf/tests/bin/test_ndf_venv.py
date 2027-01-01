"""エントリポイント `bin/ndf` は、動いているプロセスが使う仮想環境を、呼び出し元の変数と作業場所のコードで変えない（#7647）。

PATH に偽の uv を置く。偽の uv は、受けたサブコマンド・仮想環境の保存先・Python のバージョンを選ぶ変数を 1 行ずつ記録する。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from ndf import identity

ROOT = identity.ROOT
VERSION = str(identity.version_of(ROOT))
CHOICE = ("UV_PYTHON", "UV_PYTHON_PREFERENCE", "UV_MANAGED_PYTHON", "UV_NO_MANAGED_PYTHON")
FAKE_UV = f"""#!/usr/bin/env python3
import json, os, sys
names = {CHOICE!r}
row = {{"command": sys.argv[1], "venv": os.path.basename(os.environ["UV_PROJECT_ENVIRONMENT"])}}
row["choice"] = {{n: os.environ[n] for n in names if n in os.environ}}
row["held"] = {{n: os.environ["NDF_CALLER_" + n] for n in names if "NDF_CALLER_" + n in os.environ}}
open(os.environ["UV_LOG"], "a").write(json.dumps(row) + "\\n")
"""


def _plugin(root: Path, lock: str = "lock") -> Path:
    shutil.copytree(ROOT / "bin", root / "bin")
    (root / ".claude-plugin").mkdir()
    shutil.copy2(ROOT / ".claude-plugin" / "plugin.json", root / ".claude-plugin" / "plugin.json")
    (root / "uv.lock").write_text(lock)
    return root


def _launch(tmp: Path, plugin: Path, **extra: str) -> list[dict]:
    """`bin/ndf` を打ち、偽の uv が受けた呼び出し（sync と run）を返す。"""
    tools, log = tmp / "tools", tmp / "uv.log"
    tools.mkdir(exist_ok=True)
    (tools / "uv").write_text(FAKE_UV)
    (tools / "uv").chmod(0o755)
    log.unlink(missing_ok=True)
    env = {"PATH": f"{tools}:{os.environ['PATH']}", "HOME": str(tmp), "XDG_CACHE_HOME": str(tmp / "cache"), "UV_LOG": str(log)}
    done = subprocess.run([str(plugin / "bin" / "ndf"), "check"], cwd=tmp, env={**env, **extra}, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return [json.loads(line) for line in log.read_text().splitlines()]


def test_Python_のバージョンを選ぶ変数を_uv_へ渡さず_子へ戻す値として保存する(tmp_path: Path) -> None:
    caller = {name: "3.13" if name == "UV_PYTHON" else "" for name in CHOICE}
    calls = _launch(tmp_path, _plugin(tmp_path / VERSION), **caller)
    assert [c["command"] for c in calls] == ["sync", "run"]
    assert [c["choice"] for c in calls] == [{}, {}]
    assert calls[-1]["held"] == caller


def test_作業場所の_ndf_は_同じバージョンの導入済みの_ndf_と別の仮想環境を使う(tmp_path: Path) -> None:
    def venv(plugin: Path) -> str:
        [name] = {c["venv"] for c in _launch(tmp_path, plugin)}
        return name

    assert venv(_plugin(tmp_path / "cache-of-plugins" / VERSION)) == VERSION
    first = venv(_plugin(tmp_path / "a" / "ndf"))
    assert first.startswith(f"{VERSION}+src.")
    # 依存が同じ作業場所どうしは共用し、違えば分ける
    assert venv(_plugin(tmp_path / "b" / "ndf")) == first
    assert venv(_plugin(tmp_path / "c" / "ndf", lock="other")) not in (first, VERSION)


def test_同期の失敗の理由は_後ろに長い出力が続いても_error_の行だけを載せる(tmp_path: Path) -> None:
    # #7999: grep が先に読み終えると、パイプで渡す側が SIGPIPE で落ち、最終行まで理由に混ざっていた
    plugin, tools = _plugin(tmp_path / VERSION), tmp_path / "tools"
    tools.mkdir()
    (tools / "uv").write_text(
        "#!/usr/bin/env python3\nimport sys\n"
        "sys.stderr.write('error: Failed to download\\n' + 'detail of the failure\\n' * 50000 + 'hint: last line\\n')\nsys.exit(1)\n"
    )
    (tools / "uv").chmod(0o755)
    env = {"PATH": f"{tools}:{os.environ['PATH']}", "HOME": str(tmp_path), "XDG_CACHE_HOME": str(tmp_path / "cache")}
    done = subprocess.run([str(plugin / "bin" / "ndf"), "check"], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    cause = json.loads(done.stdout)["cause"]
    assert cause["kind"] == "deps_missing"
    assert cause["detail"].endswith(": error: Failed to download")
