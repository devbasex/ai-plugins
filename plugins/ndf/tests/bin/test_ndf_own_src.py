"""エントリポイント `bin/ndf` は、自分の位置のプラグインの `src` を起動する（#4608）。

worktree で `plugins/ndf/bin/ndf check` を打つと、導入済みのプラグインでなく、その worktree のコードで検査する。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys

from ndf import identity

ROOT = identity.ROOT


def test_4608_the_entrypoint_runs_the_src_next_to_it(tmp_path):
    plugin = tmp_path / "worktree" / "plugins" / "ndf"
    shutil.copytree(ROOT / "bin", plugin / "bin")
    for name in ("pyproject.toml", "uv.lock", ".claude-plugin/plugin.json"):
        (plugin / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, plugin / name)
    (plugin / "src" / "ndf").mkdir(parents=True)
    (plugin / "src" / "ndf" / "__init__.py").write_text("")
    (plugin / "src" / "ndf" / "__main__.py").write_text(
        "import json, sys, ndf\nprint(json.dumps({'file': ndf.__file__, 'args': sys.argv[1:]}))\n"
    )
    # 依存の環境は、このテストを動かしている環境を使う（同期しない）
    meta = json.loads((plugin / ".claude-plugin" / "plugin.json").read_text())
    cache = tmp_path / "cache"
    venv = f"{meta['version']}+src.{hashlib.sha256((plugin / 'uv.lock').read_bytes()).hexdigest()[:16]}"
    (cache / meta["name"] / "venv").mkdir(parents=True)
    (cache / meta["name"] / "venv" / venv).symlink_to(sys.prefix)
    env = {**os.environ, "XDG_CACHE_HOME": str(cache), "UV_NO_SYNC": "1", "PYTHONPATH": str(ROOT / "src")}
    env.pop("VIRTUAL_ENV", None)
    done = subprocess.run(
        [str(plugin / "bin" / "ndf"), "check"], cwd=plugin.parent.parent, env=env, capture_output=True, text=True, timeout=120
    )
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout.strip().splitlines()[-1])
    assert out == {"file": str(plugin / "src" / "ndf" / "__init__.py"), "args": ["check"]}
