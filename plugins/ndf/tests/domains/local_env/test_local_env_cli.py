"""`ndf local-env` を打って確かめる。

見本の Web アプリ（`skills/local-env/assets/web`）は、環境の無いリポジトリに写し、Skill の手順と同じコマンドだけで、本物の Docker に
立ち上げて消すまでを通す。Docker が無ければ飛ばし、CI（環境変数 `CI`）では落とす。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Callable

import pytest

from ndf.checks import spec_model
from ndf.domains.local_env import cli, engine

SAMPLE = Path(__file__).resolve().parents[3] / "skills/local-env/assets/web"
ND_STATUS = {
    "name": "shop",
    "state": "running",
    "reason": None,
    "memory_mb": {"total": 540, "db": 60},
    "storage_mb": {"data": 1229, "rebuildable": 4505},
    "urls": {"local": "http://shop.localhost:18081", "tailnet": None},
    "code_at": "2026-12-27T03:10:00Z",
}
Command = Callable[..., dict[str, Any]]


@pytest.fixture
def command(capsys: pytest.CaptureFixture[str]) -> Command:
    """操作を打ち、結果 JSON を返す。"""

    def run(operation: str) -> dict[str, Any]:
        cli.main([operation])
        out: dict[str, Any] = json.loads(capsys.readouterr().out.splitlines()[-1])
        return out

    return run


def _put_nd_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: dict[str, Any]) -> Path:
    """`nd-factory` の `nd-app` の代わりを PATH に置く。打たれた引数を書き、`status --json` には `status` を返す。"""
    folder = tmp_path / "bin"
    folder.mkdir()
    calls = folder / "calls"
    program = folder / "nd-app"
    program.write_text(f"#!/bin/sh\necho \"$*\" >> '{calls}'\necho '{json.dumps(status)}'\n", encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    return calls


@pytest.fixture
def nd_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """設計の見本に、後から足した項目を 1 つ付けて返す `nd-app`。"""
    return _put_nd_app(tmp_path, monkeypatch, {**ND_STATUS, "added_later": 1})


def test_nd_app_is_used_when_it_exists(nd_app: Path, command: Command) -> None:
    got = command("up")
    assert (got["status"], got["metrics"]) == ("ok", ND_STATUS)
    assert nd_app.read_text(encoding="utf-8").splitlines() == ["up", "status --json"]


def _fits_the_schema(metrics: dict[str, Any]) -> bool:
    validator = spec_model.result_validator("local-env")
    assert validator is not None
    return validator.is_valid({"tool": "local-env", "metrics": metrics})


@pytest.mark.parametrize(
    "sizes",
    [
        pytest.param({"memory_mb": None, "storage_mb": None}, id="not-measured"),
        pytest.param({"memory_mb": {"total": 0, "db": 0}, "storage_mb": {"data": 0, "rebuildable": 0}}, id="zero"),
    ],
)
def test_sizes_not_measured_yet_stay_distinct_from_zero(
    sizes: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: Command
) -> None:
    """立ち上げた直後の `nd-app` は、測る前の大きさに null を返す。"""
    _put_nd_app(tmp_path, monkeypatch, {**ND_STATUS, **sizes})
    got = command("status")
    assert (got["status"], got["metrics"]) == ("ok", {**ND_STATUS, **sizes})
    assert _fits_the_schema(got["metrics"])


@pytest.mark.parametrize("broken", [{"memory_mb": {"total": 540}}, {"storage_mb": {"data": None, "rebuildable": 4505}}])
def test_measured_sizes_keep_their_shape(broken: dict[str, Any]) -> None:
    """null を許しても、値があるときは 2 つの整数がそろっていなければスキーマに合わない。"""
    assert _fits_the_schema(ND_STATUS)
    assert not _fits_the_schema({**ND_STATUS, **broken})


@pytest.fixture
def without_nd_app(monkeypatch: pytest.MonkeyPatch) -> None:
    """PATH に本物の `nd-app` があっても、無い PC と同じ道を通す。PATH を削ると同じ場所の docker まで消えるので、探す名前を変える。"""
    monkeypatch.setattr("ndf.domains.local_env.nd_app.COMMAND", "nd-app-not-installed")


@pytest.mark.usefixtures("without_nd_app")
def test_up_without_a_definition_points_to_the_skill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: Command) -> None:
    docker = tmp_path / "docker"
    docker.write_text("#!/bin/sh\n", encoding="utf-8")
    docker.chmod(0o755)
    monkeypatch.setenv("NDF_DOCKER_COMMAND", str(docker))
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.chdir(tmp_path)
    got = command("up")
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")
    assert ".ndf/local-env.json" in got["summary"]


@pytest.fixture
def sample(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: Command, without_nd_app: None) -> Iterator[Path]:
    """環境の無いリポジトリに写した見本。終わりに必ず消す。名前とポートは、並列の実行で重ならないものにする。"""
    if shutil.which("docker") is None or subprocess.run(["docker", "info"], capture_output=True, check=False).returncode != 0:
        assert "CI" not in os.environ, "CI で Docker が使えない"
        pytest.skip("Docker が無い")
    repo = tmp_path / f"sample-{os.getpid()}"
    shutil.copytree(SAMPLE, repo)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    monkeypatch.chdir(repo)
    first = 18200 + 20 * int(os.environ.get("PYTEST_XDIST_WORKER", "gw0").removeprefix("gw"))
    monkeypatch.setattr(engine, "PORTS", range(first, first + 20))
    try:
        yield repo
    finally:
        command("remove")


def _get(url: str, host: str = "") -> tuple[int, str]:
    """名前の引き方に左右されないよう 127.0.0.1 につなぎ、開く名前は Host で渡す（ブラウザーは `*.localhost` を 127.0.0.1 と読む）。"""
    name, _, rest = url.removeprefix("http://").partition("/")
    port = name.rpartition(":")[2]
    asked = urllib.request.Request(f"http://127.0.0.1:{port}/{rest}", headers={"Host": host if host else name})
    try:
        with urllib.request.urlopen(asked) as answer:
            return answer.status, answer.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, ""


def _logs(repo: Path) -> str:
    return subprocess.run(["docker", "logs", f"local-env-{repo.name}-web-1"], capture_output=True, text=True, check=True).stdout


def test_the_sample_starts_opens_stops_and_disappears(sample: Path, command: Command) -> None:
    up = command("up")
    assert (up["status"], up["metrics"]["state"]) == ("ok", "running"), up["summary"]
    url = command("open")["metrics"]["urls"]["local"]
    assert url.startswith(f"http://{sample.name}.localhost:")
    assert "ローカル検証環境の見本" in _get(url)[1]
    assert json.loads(_get(f"{url}/api/visits")[1]) == {"visits": 1}
    assert (_get(url, "my-pc.tail1234.ts.net")[0], _get(url, "evil.example")[0]) == (200, 403)

    assert command("stop")["metrics"]["reason"] == "user"
    assert command("open")["status"] == "stopped"

    # もう一度の立ち上げ: 直したコードが映り、消したファイルは無く、依存は入れ直さず、DB のデータは残る
    (sample / "index.html").write_text("直した画面", encoding="utf-8")
    (sample / "extra.txt").write_text("x", encoding="utf-8")
    again = command("up")
    assert again["metrics"]["urls"]["local"] == url
    assert "直した画面" in _get(url)[1]
    assert json.loads(_get(f"{url}/api/visits")[1]) == {"visits": 2}
    assert "up to date" in _logs(sample).split("added ")[-1]
    (sample / "extra.txt").unlink()
    command("up")
    listed = subprocess.run(["docker", "exec", f"local-env-{sample.name}-web-1", "ls", "/app"], capture_output=True, text=True, check=True)
    assert "extra.txt" not in listed.stdout and "index.html" in listed.stdout

    assert command("remove")["status"] == "ok"
    for kind in (["ps", "-a"], ["volume", "ls"], ["network", "ls"]):
        left = subprocess.run(["docker", *kind], capture_output=True, text=True, check=True).stdout
        assert f"local-env-{sample.name}" not in left


def test_a_dockerfile_for_another_user_gets_only_tracked_files_and_can_write(sample: Path, command: Command) -> None:
    """root でない利用者のイメージでも、写したコードと `caches` に書ける。無視しているファイルは、組み立てにもコードにも入らない。"""
    (sample / ".env").write_text("REAL=1\n", encoding="utf-8")
    (sample / "Dockerfile").write_text("FROM node:24-slim\nCOPY . /baked\nUSER node\n", encoding="utf-8")
    script = "touch /app/written /cache/written && ls -A /baked /app > /app/seen && exec node -e \"require('http').createServer((q, r) => r.end(require('fs').readFileSync('/app/seen'))).listen(3000)\""  # fmt: skip  # noqa: E501
    web = {"dockerfile": "Dockerfile", "command": ["sh", "-c", script], "port": 3000, "code": "/app", "caches": {"work": "/cache"}}
    (sample / ".ndf/local-env.json").write_text(json.dumps({"version": 1, "open": "web", "services": {"web": web}}), encoding="utf-8")
    up = command("up")
    assert up["status"] == "ok", up["summary"]
    seen = _get(up["metrics"]["urls"]["local"])[1].split()
    assert "vite.config.js" in seen and "written" in seen and ".env" not in seen


def test_a_crashing_app_reports_its_output(sample: Path, command: Command) -> None:
    web = {"image": "node:24-slim", "command": ["sh", "-c", "echo broken-config; exit 3"], "port": 3000}
    (sample / ".ndf/local-env.json").write_text(json.dumps({"version": 1, "open": "web", "services": {"web": web}}), encoding="utf-8")
    got = command("up")
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "check_failed")
    assert "broken-config" in got["summary"]
    assert command("status")["metrics"]["state"] in ("failed", "preparing")
