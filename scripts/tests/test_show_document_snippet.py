"""document-style のルール 13 のコマンドを実行し、nd-doc の有無と失敗で示すものが変わることを確かめる。"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2] / "plugins/ndf/skills/document-style/SKILL.md"
PLACEHOLDER = "<見せるファイル>"
URL = "https://docs.example.com/abc"


def snippet() -> str:
    blocks = re.findall(r"```bash\n(.*?)```", SKILL.read_text(encoding="utf-8"), re.DOTALL)
    [block] = [b for b in blocks if PLACEHOLDER in b]
    return block.replace(PLACEHOLDER, "'report 1.md'")


@pytest.mark.parametrize(
    ("nd_doc", "shows_url"),
    [
        pytest.param(f'[ "$1" = publish ] && [ -f "$2" ] && echo {URL}', True, id="published"),
        pytest.param("echo 'no location' >&2; exit 1", False, id="location-undecided"),
        pytest.param(None, False, id="no-command"),
    ],
)
def test_shows_url_or_falls_back_to_path(tmp_path, nd_doc, shows_url):
    report = tmp_path / "report 1.md"
    report.write_text("# 報告\n", encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # 手元に本物の nd-doc があっても呼ばないよう、PATH には使うコマンドだけを置く
    (bin_dir / "realpath").symlink_to(shutil.which("realpath"))
    if nd_doc is not None:
        command = bin_dir / "nd-doc"
        command.write_text(f"#!/bin/sh\n{nd_doc}\n", encoding="utf-8")
        command.chmod(0o755)

    done = subprocess.run(
        [shutil.which("bash"), "-c", snippet()],
        cwd=tmp_path,
        env={"PATH": str(bin_dir)},
        capture_output=True,
        text=True,
        check=True,
    )

    assert done.stdout.strip() == (URL if shows_url else str(report.resolve()))
