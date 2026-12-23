"""mcp-redash の値の渡し方と、/redash status が .env と環境変数をどう判定するかを確かめる。"""

import json
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/mcp/mcp-redash"
SCRIPT = PLUGIN / "scripts/redash-mcp-config.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node が無い")


def run_status(project: Path, env_vars: dict[str, str]) -> str:
    return run_script(project, env_vars, "status")


def run_script(project: Path, env_vars: dict[str, str], *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("REDASH_", "CODEX_"))}
    env.update(env_vars)
    env["PROJECT_ROOT"] = str(project)
    result = subprocess.run(["node", str(SCRIPT), *args], cwd=project, env=env, capture_output=True, text=True, check=True)
    return result.stdout


def test_value_only_in_dotenv_is_reported_as_not_delivered(tmp_path):
    (tmp_path / ".env").write_text("REDASH_URL=https://redash.example.com\nexport REDASH_API_KEY='secret-key'\n")

    out = run_status(tmp_path, {})

    assert "REDASH_URL は .env にありますが" in out
    assert "REDASH_API_KEY は .env にありますが" in out
    assert "未設定です" not in out
    assert "secret-key" not in out
    assert "redash.example.com" not in out


def test_value_in_neither_is_reported_as_unset(tmp_path):
    (tmp_path / ".env").write_text("# REDASH_URL=https://redash.example.com\nREDASH_API_KEY=\n")

    out = run_status(tmp_path, {})

    assert "REDASH_URL が未設定です" in out
    assert "REDASH_API_KEY が未設定です" in out
    assert ".env にありますが" not in out


def test_value_in_environment_has_no_warning(tmp_path):
    out = run_status(tmp_path, {"REDASH_URL": "https://redash.example.com", "REDASH_API_KEY": "k"})

    assert "⚠" not in out


def test_added_server_uses_suffixed_names(tmp_path):
    (tmp_path / ".mcp.json").write_text('{"mcpServers": {"redash-dev": {}}}\n')
    (tmp_path / ".env").write_text("REDASH_DEV_URL=https://dev.example.com\n")

    out = run_status(tmp_path, {"REDASH_URL": "u", "REDASH_API_KEY": "k"})

    assert "REDASH_DEV_URL は .env にありますが" in out
    assert "REDASH_DEV_API_KEY が未設定です" in out


SHELL_VALUES = {
    "REDASH_URL": "https://redash.example.com",
    "REDASH_API_KEY": "k",
    "REDASH_DEV_URL": "https://dev.example.com",
    "REDASH_DEV_API_KEY": "dev-k",
}


def claude_env(server: dict) -> dict[str, str]:
    """Claude Code は環境変数をすべて引き継ぎ、env の値の中の `${...}` を展開して重ねる。"""
    expanded = {k: re.sub(r"\$\{(\w+)\}", lambda m: SHELL_VALUES[m[1]], v) for k, v in server.get("env", {}).items()}
    return SHELL_VALUES | expanded


def codex_env(server: dict) -> dict[str, str]:
    """Codex は env_vars に書いた変数だけを引き継ぎ、env の値は展開せずに重ねる。"""
    return {name: SHELL_VALUES[name] for name in server.get("env_vars", [])} | server.get("env", {})


def received_by_server(tmp_path: Path, server: dict, env: dict[str, str]) -> list[str]:
    """定義のとおりに起動し、偽の npx が受け取った接続先と API キーを返す。"""
    npx = tmp_path / "bin" / "npx"
    npx.parent.mkdir()
    npx.write_text('#!/bin/sh\nprintf "%s\\n" "$REDASH_URL" "$REDASH_API_KEY" "$*"\n')
    npx.chmod(0o755)
    path = f"{npx.parent}{os.pathsep}{os.environ['PATH']}"
    # 子の PATH は実行ファイルの探索にも使われるので、偽の npx が当たる
    result = subprocess.run([server["command"], *server["args"]], env={**env, "PATH": path}, capture_output=True, text=True, check=True)
    return result.stdout.splitlines()


@pytest.mark.parametrize("runtime_env", [claude_env, codex_env], ids=["Claude Code", "Codex"])
def test_bundled_server_receives_shell_values(tmp_path, runtime_env):
    server = json.loads((PLUGIN / ".mcp.json").read_text())["mcpServers"]["redash"]

    received = received_by_server(tmp_path, server, runtime_env(server))

    assert received == ["https://redash.example.com", "k", "-y @suthio/redash-mcp"]


def test_added_server_receives_shell_values_on_claude_code(tmp_path):
    out = run_script(tmp_path, SHELL_VALUES, "add", "dev")
    server = json.loads((tmp_path / ".mcp.json").read_text())["mcpServers"]["redash-dev"]

    assert received_by_server(tmp_path, server, claude_env(server)) == ["https://dev.example.com", "dev-k", "-y @suthio/redash-mcp"]
    assert "Codex" not in out


@pytest.mark.parametrize("already_added", [False, True], ids=["新しく足す", "登録済み"])
def test_add_on_codex_shows_a_definition_that_receives_shell_values(tmp_path, already_added):
    codex = SHELL_VALUES | {"CODEX_THREAD_ID": "t"}
    if already_added:
        run_script(tmp_path, SHELL_VALUES, "add", "dev")

    out = run_script(tmp_path, codex, "add", "dev")

    assert "このままでは Codex から使えません" in out
    assert "dev-k" not in out
    server = tomllib.loads(out[out.index("[mcp_servers.") :])["mcp_servers"]["redash-dev"]
    assert received_by_server(tmp_path, server, codex_env(server)) == ["https://dev.example.com", "dev-k", "-y @suthio/redash-mcp"]
    assert "redash-dev" in json.loads((tmp_path / ".mcp.json").read_text())["mcpServers"]


def test_status_on_codex_warns_that_added_server_needs_config_toml(tmp_path):
    run_script(tmp_path, SHELL_VALUES, "add", "dev")

    assert "config.toml" in run_status(tmp_path, SHELL_VALUES | {"CODEX_THREAD_ID": "t"})
    assert "⚠" not in run_status(tmp_path, SHELL_VALUES)
