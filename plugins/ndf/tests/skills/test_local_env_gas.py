"""GAS の検証用のスクリプト（`skills/local-env/assets/gas/verify.mjs`）を、偽の clasp で確かめる。

偽の clasp は、本物（3.4.1）と同じく、作ると今のフォルダの `.clasp.json` に書く。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Callable

import pytest

from ndf import identity

SCRIPT = identity.ROOT / "skills" / "local-env" / "assets" / "gas" / "verify.mjs"
NODE = shutil.which("node")
PRODUCTION = {"scriptId": "production", "rootDir": "src", "projectId": "gcp-production", "parentId": "sheet-production"}

pytestmark = pytest.mark.skipif(NODE is None, reason="node が無い")

FAKE_CLASP = """#!/bin/sh
echo "$*" >> "{calls}"
if [ "$1" = create-script ]; then echo '{{"scriptId":"verify","rootDir":"","parentId":"sheet-verify"}}' > .clasp.json; fi
"""


@pytest.fixture
def verify(tmp_path: Path) -> Callable[..., subprocess.CompletedProcess[str]]:
    (tmp_path / "bin").mkdir()
    clasp = tmp_path / "bin/clasp"
    clasp.write_text(FAKE_CLASP.format(calls=tmp_path / "calls"), encoding="utf-8")
    clasp.chmod(0o755)
    (tmp_path / "calls").touch()
    (tmp_path / "repo").mkdir()
    (tmp_path / "repo/.clasp.json").write_text(json.dumps(PRODUCTION), encoding="utf-8")
    env = {**os.environ, "PATH": f"{clasp.parent}{os.pathsep}{os.environ['PATH']}"}
    return lambda *args: subprocess.run(
        [str(NODE), str(SCRIPT), *args], cwd=tmp_path / "repo", env=env, capture_output=True, text=True, check=False
    )


def test_create_and_push_never_touch_the_production_script(tmp_path: Path, verify: Callable) -> None:
    assert verify("create", "見本 検証用").returncode == 0
    made = json.loads((tmp_path / "repo/.clasp.verify.json").read_text(encoding="utf-8"))
    assert made == {"scriptId": "verify", "rootDir": "src", "parentId": "sheet-verify"}
    assert json.loads((tmp_path / "repo/.clasp.json").read_text(encoding="utf-8")) == PRODUCTION

    pushed = verify("push")
    assert (pushed.returncode, "id=sheet-verify" in pushed.stdout) == (0, True)
    assert (tmp_path / "calls").read_text(encoding="utf-8").splitlines()[-1] == "--project .clasp.verify.json push --force"


def test_push_stops_when_the_verify_script_is_the_production_one(tmp_path: Path, verify: Callable) -> None:
    (tmp_path / "repo/.clasp.verify.json").write_text(json.dumps(PRODUCTION), encoding="utf-8")
    assert verify("push").returncode == 1
    assert (tmp_path / "calls").read_text(encoding="utf-8") == ""


def test_create_does_not_make_a_second_sheet(tmp_path: Path, verify: Callable) -> None:
    assert verify("create", "見本").returncode == 0
    assert verify("create", "見本").returncode == 1
    assert len((tmp_path / "calls").read_text(encoding="utf-8").splitlines()) == 1
