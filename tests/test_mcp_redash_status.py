"""mcp-redash の /redash status が .env と環境変数をどう判定するかを確かめる。"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "plugins/mcp/mcp-redash/scripts/redash-mcp-config.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node が無い")


def run_status(project: Path, env_vars: dict[str, str]) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("REDASH_")}
    env.update(env_vars)
    env["PROJECT_ROOT"] = str(project)
    result = subprocess.run(["node", str(SCRIPT), "status"], cwd=project, env=env, capture_output=True, text=True, check=True)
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
