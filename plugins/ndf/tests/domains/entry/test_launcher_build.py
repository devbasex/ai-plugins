"""ランチャーのパッケージ（plugins/ndf/cli）を、`[build-system]` の uv_build で本当にビルドする確かめ（#7881）。

ほかの導入のテストは uv を偽物に差し替えるので、uv_build のバージョンを上げて壊れたことはここだけで分かる。
"""

from __future__ import annotations

import configparser
import subprocess
import tomllib
import zipfile
from pathlib import Path

from packaging.requirements import Requirement

LAUNCHER = Path(__file__).resolve().parents[3] / "cli"


def test_launcher_builds_with_the_declared_uv_build_and_ships_the_ndf_command(tmp_path):
    done = subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(tmp_path), str(LAUNCHER)], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr

    (wheel,) = tmp_path.glob("*.whl")
    with zipfile.ZipFile(wheel) as archive:
        texts = {Path(n).name: archive.read(n).decode() for n in archive.namelist() if ".dist-info/" in n}
    scripts = configparser.ConfigParser()
    scripts.read_string(texts["entry_points.txt"])
    assert scripts["console_scripts"]["ndf"] == "ndf_cli.launch:main"

    (required,) = tomllib.loads((LAUNCHER / "pyproject.toml").read_text(encoding="utf-8"))["build-system"]["requires"]
    (built_by,) = [line.split()[-1] for line in texts["WHEEL"].splitlines() if line.startswith("Generator: uv ")]
    assert Requirement(required).specifier.contains(built_by)
