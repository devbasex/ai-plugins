"""エントリポイント `bin/ndf` が、依存を用意する前・用意できないときに結果 JSON 1 行で止まる振る舞い（I-003 の固定）。

`stop_cwd_missing`（作業ディレクトリが読めない）と `stop_deps_missing`（uv を入れられない・依存を同期できない）は、
どちらも `python3 -I` で `bin/start.py` を読んで結果 JSON を出し、その終了コードで止まる。実際にシェルのスクリプトを打って確かめる。
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from ndf import identity
from ndf.contracts import causes

LAUNCHER = identity.ROOT / "bin" / "ndf"
BASH = shutil.which("bash") or "/bin/bash"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="bash のエントリポイント")


def _tools(tmp_path: Path, **extra: str) -> Path:
    """PATH に置く道具だけのディレクトリ。uv と curl は（`extra` で足さない限り）置かない。"""
    tools = tmp_path / "tools"
    tools.mkdir(exist_ok=True)
    for name in ("python3", "dirname", "readlink", "tail", "grep", "printf", "mkdir", "env"):
        found = sys.executable if name == "python3" else shutil.which(name)
        if found:
            (tools / name).symlink_to(found)
    for name, body in extra.items():
        path = tools / name
        path.write_text(f"#!{BASH}\n{body}\n", encoding="utf-8")
        path.chmod(0o755)
    return tools


def _env(tmp_path: Path, tools: Path, **more: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in {"UV_NO_SYNC", "PYTHONPATH"}}
    env.update(PATH=str(tools), HOME=str(tmp_path / "home"), XDG_CACHE_HOME=str(tmp_path / "cache"))
    env.update(more)
    return env


def _run(argv: list[str], env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, env=env, cwd=cwd, capture_output=True, text=True, timeout=60, check=False)


def _report(done: subprocess.CompletedProcess[str]) -> dict:
    lines = done.stdout.splitlines()
    assert len(lines) == 1, done.stdout + done.stderr
    return json.loads(lines[0])


def _plant_impostors(where: Path) -> None:
    """呼び出し元のディレクトリや PYTHONPATH に置かれた `start.py` を読まない（plugin.json を読む行は -I でないので json.py は置かない）ことを確かめる偽物。"""
    where.mkdir(parents=True, exist_ok=True)
    for name in ("start.py",):
        (where / name).write_text("raise SystemExit('impostor loaded')\n", encoding="utf-8")


def test_a_missing_cwd_stops_with_precondition_before_looking_for_uv(tmp_path):
    gone = tmp_path / "gone"
    gone.mkdir()
    _plant_impostors(tmp_path / "pp")
    seen = tmp_path / "uv-called"
    tools = _tools(tmp_path, uv=f"touch {shlex.quote(str(seen))}")
    # 入った後で消す。PWD は消えたパスのまま残る（PATH に rmdir は置かないので絶対パスで呼ぶ）
    rmdir = shutil.which("rmdir") or "/bin/rmdir"
    script = f"cd {shlex.quote(str(gone))} && {shlex.quote(rmdir)} {shlex.quote(str(gone))} && exec {shlex.quote(BASH)} {shlex.quote(str(LAUNCHER))} version"
    done = _run([BASH, "-c", script], _env(tmp_path, tools, PYTHONPATH=str(tmp_path / "pp")), tmp_path)
    report = _report(done)
    summary = f"作業ディレクトリ {gone} が無い。在るディレクトリへ移ってから実行し直す"
    assert (report["tool"], report["status"], report["summary"]) == ("cli", "stopped", summary)
    assert report["cause"] == {"kind": "precondition", "detail": summary}
    assert (report["items"], report["metrics"]) == ([], {})
    assert summary in done.stderr and "impostor" not in done.stderr
    assert done.returncode == causes.exit_code("precondition") == 3
    assert not seen.exists()  # uv を探す前・同期する前に止まる


def test_without_uv_and_curl_stops_with_deps_missing(tmp_path):
    work = tmp_path / "work"
    _plant_impostors(work)
    _plant_impostors(tmp_path / "pp")
    done = _run([BASH, str(LAUNCHER), "version"], _env(tmp_path, _tools(tmp_path), PYTHONPATH=str(tmp_path / "pp")), work)
    report = _report(done)
    detail = "uv が無く、入れるための curl も無い（https://docs.astral.sh/uv/ から uv 0.13.7 を入れる）"
    assert (report["tool"], report["status"], report["summary"]) == ("cli", "stopped", detail)
    assert report["cause"] == {"kind": "deps_missing", "detail": detail}
    assert detail in done.stderr and "impostor" not in done.stderr
    assert done.returncode == causes.exit_code("deps_missing") == 69
    assert not (work / "__pycache__").exists()


@pytest.mark.parametrize(
    "uv_out, shown",
    [
        (
            "echo 'warning: slow' >&2; echo 'error: Failed to download `ruff`' >&2; echo 'hint: retry' >&2",
            "error: Failed to download `ruff`",
        ),
        ("echo 'first' >&2; echo 'last line' >&2", "last line"),
    ],
)
def test_a_failed_sync_stops_with_deps_missing_and_the_error_line(tmp_path, uv_out, shown):
    work = tmp_path / "work"
    _plant_impostors(work)
    tools = _tools(tmp_path, uv=f"{uv_out}; exit 2")
    done = _run([BASH, str(LAUNCHER), "version"], _env(tmp_path, tools), work)
    report = _report(done)
    detail = f"依存を用意できない（ネットワークを確かめる）: {shown}"
    assert (report["status"], report["summary"], report["cause"]) == ("stopped", detail, {"kind": "deps_missing", "detail": detail})
    assert "impostor" not in done.stderr
    assert done.returncode == 69


def test_a_failing_emitter_passes_its_exit_code_through(tmp_path):
    # start.py が読めずに python3 が落ちれば、その終了コード（1）で止まる（set -e で途中で抜けず、exit "$code" まで届く）
    root = tmp_path / "plugin"
    shutil.copytree(identity.ROOT / ".claude-plugin", root / ".claude-plugin")
    (root / "bin").mkdir()
    shutil.copy2(LAUNCHER, root / "bin" / "ndf")
    work = tmp_path / "work"
    work.mkdir()
    done = _run([BASH, str(root / "bin" / "ndf"), "version"], _env(tmp_path, _tools(tmp_path)), work)
    assert done.returncode == 1 and done.stdout == ""
    assert "start" in done.stderr
