"""mcp-playwright の SessionStart フック（ensure-playwright.js）の振る舞いを、偽の npm・npx で確かめる。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ensure-playwright.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node が無い")

FAKE_TOOL = """#!/bin/sh
echo "$(basename "$0") $*" >> "$CALLS_LOG"
if [ "$(basename "$0")" = npm ]; then
  [ -n "$NPM_FAIL" ] && { echo "network unreachable" >&2; exit 1; }
  echo '{"playwright": "'"$NPM_PLAYWRIGHT"'"}'
fi
if [ "$(basename "$0")" = npx ]; then
  for dir in $NPX_INSTALLS; do mkdir -p "$PLAYWRIGHT_BROWSERS_PATH/$dir"; done
fi
exit 0
"""


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("npm", "npx"):
        tool = bin_dir / name
        tool.write_text(FAKE_TOOL)
        tool.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    return {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(home),
        "PLAYWRIGHT_BROWSERS_PATH": str(tmp_path / "browsers"),
        "CALLS_LOG": str(tmp_path / "calls.log"),
        "NPM_PLAYWRIGHT": "1.50.0",
    }


def run(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["node", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=60)


def calls(env: dict[str, str]) -> list[str]:
    log = Path(env["CALLS_LOG"])
    return log.read_text().splitlines() if log.exists() else []


def write_flag(env: dict[str, str], checked_at: datetime, version: str = "1.50.0", owned: list[str] | None = None) -> Path:
    flag = Path(env["HOME"]) / ".claude-playwright-installed"
    data = {
        "installed": checked_at.isoformat(),
        "checkedAt": checked_at.isoformat(),
        "browserPath": env["PLAYWRIGHT_BROWSERS_PATH"],
        "playwrightVersion": version,
    }
    if owned is not None:
        data["ownedBrowserDirs"] = owned
    flag.write_text(json.dumps(data))
    return flag


def browser_dirs(env: dict[str, str]) -> set[str]:
    root = Path(env["PLAYWRIGHT_BROWSERS_PATH"])
    return {p.name for p in root.iterdir()} if root.exists() else set()


def test_first_run_installs_with_setup_message_and_second_run_is_silent(env):
    first = run(env)
    assert first.returncode == 0, first.stderr
    assert "インストール中" in first.stdout
    assert any(c.startswith("npx -y playwright@1.50.0 install chromium") for c in calls(env))

    Path(env["CALLS_LOG"]).unlink()
    second = run(env)
    assert second.returncode == 0, second.stderr
    assert second.stdout == ""
    assert calls(env) == []


def test_recently_checked_flag_skips_registry(env):
    write_flag(env, datetime.now(timezone.utc) - timedelta(hours=1))
    result = run(env)
    assert result.returncode == 0
    assert result.stdout == ""
    assert calls(env) == []


def test_stale_flag_with_same_version_checks_registry_silently_and_refreshes(env):
    flag = write_flag(env, datetime.now(timezone.utc) - timedelta(days=2))
    result = run(env)
    assert result.returncode == 0
    assert result.stdout == ""
    assert [c.split()[0] for c in calls(env)] == ["npm"]
    checked_at = datetime.fromisoformat(json.loads(flag.read_text())["checkedAt"].replace("Z", "+00:00"))
    assert datetime.now(timezone.utc) - checked_at < timedelta(hours=1)


def test_stale_flag_with_new_version_reinstalls(env):
    write_flag(env, datetime.now(timezone.utc) - timedelta(days=2), version="1.49.0")
    result = run(env)
    assert result.returncode == 0
    assert "インストール中" in result.stdout
    assert any(c.startswith("npx -y playwright@1.50.0") for c in calls(env))


def test_offline_with_installed_browser_continues_with_one_line(env):
    write_flag(env, datetime.now(timezone.utc) - timedelta(days=2), version="1.49.0")
    env["NPM_FAIL"] = "1"
    result = run(env)
    assert result.returncode == 0
    assert len(result.stdout.splitlines()) == 1
    assert "1.49.0 で続けます" in result.stdout
    assert not any(c.startswith("npx") for c in calls(env))


def test_offline_without_install_fails(env):
    env["NPM_FAIL"] = "1"
    result = run(env)
    assert result.returncode == 1
    assert "インストールに失敗しました" in result.stderr


def test_upgrade_removes_old_browsers_installed_by_plugin_and_keeps_others(env):
    old = ["chromium-1148", "chromium_headless_shell-1148", "ffmpeg-1011"]
    env["NPX_INSTALLS"] = " ".join(old)
    env["NPM_PLAYWRIGHT"] = "1.49.0"
    assert run(env).returncode == 0
    # ほかのツールが同じパスに入れたブラウザ
    other = Path(env["PLAYWRIGHT_BROWSERS_PATH"]) / "chromium-1140"
    other.mkdir()

    flag = Path(env["HOME"]) / ".claude-playwright-installed"
    data = json.loads(flag.read_text())
    data["checkedAt"] = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    flag.write_text(json.dumps(data))
    # 新しい版は chromium だけリビジョンが上がり、ffmpeg は同じものを使う
    env["NPX_INSTALLS"] = "chromium-1155 chromium_headless_shell-1155"
    env["NPM_PLAYWRIGHT"] = "1.50.0"
    result = run(env)

    assert result.returncode == 0, result.stderr
    assert browser_dirs(env) == {"chromium-1140", "chromium-1155", "chromium_headless_shell-1155", "ffmpeg-1011"}
    assert json.loads(flag.read_text())["ownedBrowserDirs"] == [
        "chromium-1155",
        "chromium_headless_shell-1155",
        "ffmpeg-1011",
    ]


def test_upgrade_without_owned_record_removes_nothing(env):
    root = Path(env["PLAYWRIGHT_BROWSERS_PATH"])
    root.mkdir()
    (root / "chromium-1148").mkdir()
    write_flag(env, datetime.now(timezone.utc) - timedelta(days=2), version="1.49.0")
    env["NPX_INSTALLS"] = "chromium-1155"
    result = run(env)
    assert result.returncode == 0, result.stderr
    assert browser_dirs(env) == {"chromium-1148", "chromium-1155"}
