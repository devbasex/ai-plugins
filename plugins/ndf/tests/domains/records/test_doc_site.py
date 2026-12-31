"""文書を目次と図つきの HTML のサイトにする（`ndf records docs html`。#6172）。

mermaid の図は描くコマンドを差し替えて確かめる（本物の mermaid-cli はブラウザを起動するので CI の Pages の workflow で打つ）。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from ndf.domains.records import cli as records_cli

DESIGN = """---
covers:
  - "src/**"
---

# 設計書

始めの段落。[詳細](detail/run.md#工程) と [指針](../guideline.md) と [外](https://example.com/x)。

## 工程

| 工程 | すること |
| --- | --- |
| prepare | 作業場所を作る |

```mermaid
flowchart LR
    A --> B
```

### 工程

同じ見出しの 2 つ目。
"""

RUN = """# 実行

## 工程

[設計へ戻る](../design.md)
"""

# 本物の mmdc と同じ引数（-i <元> -o <SVG> -I <id>）を受け、先頭に <?xml ...?> の行を持つ SVG を書く
FAKE_MMDC = """
import sys
args = sys.argv[1:]
src, out, ident = args[args.index("-i") + 1], args[args.index("-o") + 1], args[args.index("-I") + 1]
code = open(src, encoding="utf-8").read()
with open(__file__ + ".log", "a", encoding="utf-8") as f:
    f.write("start\\n")
if "fail" in code:
    sys.stderr.write("parse error")
    sys.exit(1)
with open(out, "w", encoding="utf-8") as f:
    f.write('<?xml version="1.0"?>\\n<svg id="' + ident + '" xmlns="http://www.w3.org/2000/svg"><text>' + code.split()[-1] + "</text></svg>")
"""


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "docs/app/detail").mkdir(parents=True)
    (root / "docs/app/fragments/design").mkdir(parents=True)
    (root / "docs/app/fragments/design/00100.md").write_text("# 設計書\n", encoding="utf-8")
    (root / "docs/app/design.md").write_text(DESIGN, encoding="utf-8")
    (root / "docs/app/detail/run.md").write_text(RUN, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def _mmdc(tmp_path: Path) -> str:
    script = tmp_path / "fake_mmdc.py"
    script.write_text(FAKE_MMDC, encoding="utf-8")
    return f"{sys.executable} {script}"


def _html(root: Path, out: Path, *extra: str) -> int:
    """終了コード。"""
    return records_cli.main(["--cwd", str(root), "docs", "html", str(root / "docs/app"), "--out", str(out), *extra])


def test_mermaid_is_drawn_as_inline_svg_and_the_page_has_no_script(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _repo(tmp_path)
    out = tmp_path / "site"
    assert _html(root, out, "--mermaid", _mmdc(tmp_path), "--version", "abc1234") == 0
    got = json.loads(capsys.readouterr().out)
    assert got["status"] == "ok"
    assert {i["path"] for i in got["items"]} == {"design.html", "detail/run.html", "index.html"}  # 断片は文書にしない
    page = (out / "design.html").read_text(encoding="utf-8")
    assert '<figure class="diagram"><svg id="mermaid-1"' in page and "B</text></svg>" in page
    assert "<?xml" not in page and "flowchart LR" not in page
    assert "<script" not in page.lower()  # JavaScript を止めても読める
    assert "covers:" not in page  # frontmatter は本文に出さない
    assert "<table>" in page and "<th>工程</th>" in page


def test_page_has_band_toc_and_links_between_pages(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _repo(tmp_path)
    out = tmp_path / "site"
    url = "https://github.com/o/r/blob/abc"
    assert _html(root, out, "--source-url", url, "--version", "abc1234", "--title", "app の文書") == 0
    capsys.readouterr()
    design = (out / "design.html").read_text(encoding="utf-8")
    # 見出しの帯: 種類（入力の直下は語幹）・題・SSOT（断片のディレクトリ）とバージョン
    assert '<span class="kind">design</span>設計書' in design
    assert f'href="{url}/docs/app/fragments/design/"' in design and "abc1234" in design
    # 左の目次と見出しのアンカー（GitHub と同じ形。重なりは -1）
    assert 'href="#工程"' in design and 'href="#工程-1"' in design and 'id="工程-1"' in design
    # 文書の間は HTML のリンク、入力の外は SSOT の URL、外部はそのまま
    assert 'href="detail/run.html#%E5%B7%A5%E7%A8%8B"' in design
    assert f'href="{url}/docs/guideline.md"' in design and 'href="https://example.com/x"' in design
    # 図を描くコマンドが無ければ、図の元をコードブロックで残す
    assert 'class="mermaid-source"' in design and "flowchart LR" in design
    run = (out / "detail/run.html").read_text(encoding="utf-8")
    assert '<span class="kind">detail</span>実行' in run
    assert 'href="../design.html"' in run and 'href="../index.html"' in run  # 前の文書と全体の目次
    index = (out / "index.html").read_text(encoding="utf-8")
    assert 'href="design.html"' in index and 'href="detail/run.html"' in index and "app の文書" in index


def test_a_diagram_that_cannot_be_drawn_stops(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _repo(tmp_path)
    (root / "docs/app/detail/run.md").write_text("# 実行\n\n```mermaid\nfail\n```\n", encoding="utf-8")
    assert _html(root, tmp_path / "site", "--mermaid", _mmdc(tmp_path)) != 0
    got = json.loads(capsys.readouterr().out)
    assert got["status"] == "stopped" and "detail/run.md" in got["summary"] and "parse error" in got["summary"]


def _starts(tmp_path: Path) -> int:
    """描くコマンドを起動した回数（FAKE_MMDC が 1 回に 1 行を記録する）。"""
    return len((tmp_path / "fake_mmdc.py.log").read_text(encoding="utf-8").splitlines())


def _repo_with_two_diagrams(tmp_path: Path) -> Path:
    root = _repo(tmp_path)
    (root / "docs/app/detail/run.md").write_text("# 実行\n\n```mermaid\nflowchart LR\n    C --> D\n```\n", encoding="utf-8")
    return root


def _files(out: Path) -> dict[str, bytes]:
    return {f.relative_to(out).as_posix(): f.read_bytes() for f in out.rglob("*") if f.is_file()}


def test_saved_diagrams_are_reused_and_the_site_is_the_same(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root, mermaid = _repo_with_two_diagrams(tmp_path), ("--mermaid", _mmdc(tmp_path))
    store = ("--mermaid-store", str(tmp_path / "store"))
    assert _html(root, tmp_path / "plain", *mermaid) == 0
    assert _html(root, tmp_path / "first", *mermaid, *store) == 0
    assert _starts(tmp_path) == 4
    capsys.readouterr()
    assert _html(root, tmp_path / "second", *mermaid, *store) == 0
    assert _starts(tmp_path) == 4
    metrics = json.loads(capsys.readouterr().out)["metrics"]
    assert (metrics["drawn"], metrics["reused"]) == (0, 2)
    assert _files(tmp_path / "second") == _files(tmp_path / "first") == _files(tmp_path / "plain")


def test_only_the_changed_diagram_is_drawn_again(tmp_path: Path) -> None:
    root = _repo_with_two_diagrams(tmp_path)
    options = ("--mermaid", _mmdc(tmp_path), "--mermaid-store", str(tmp_path / "store"))
    assert _html(root, tmp_path / "site", *options) == 0
    (root / "docs/app/design.md").write_text(DESIGN.replace("A --> B", "A --> X"), encoding="utf-8")
    assert _html(root, tmp_path / "site", *options) == 0
    assert _starts(tmp_path) == 3
    assert "X</text></svg>" in (tmp_path / "site/design.html").read_text(encoding="utf-8")


def test_every_diagram_is_drawn_again_when_the_command_version_changes(tmp_path: Path) -> None:
    root = _repo_with_two_diagrams(tmp_path)
    options = ("--mermaid", _mmdc(tmp_path), "--mermaid-store", str(tmp_path / "store"))
    for version in ("12.2.0", "12.3.0"):
        (tmp_path / "package.json").write_text(json.dumps({"version": version}), encoding="utf-8")
        assert _html(root, tmp_path / "site", *options) == 0
    assert _starts(tmp_path) == 4


def test_every_diagram_is_drawn_each_time_without_a_store(tmp_path: Path) -> None:
    root, mermaid = _repo_with_two_diagrams(tmp_path), ("--mermaid", _mmdc(tmp_path))
    for starts in (2, 4):
        assert _html(root, tmp_path / "site", *mermaid) == 0
        assert _starts(tmp_path) == starts


def test_a_diagram_that_cannot_be_drawn_stops_every_time_with_a_store(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _repo(tmp_path)
    (root / "docs/app/detail/run.md").write_text("# 実行\n\n```mermaid\nfail\n```\n", encoding="utf-8")
    for _ in range(2):
        assert _html(root, tmp_path / "site", "--mermaid", _mmdc(tmp_path), "--mermaid-store", str(tmp_path / "store")) != 0
        got = json.loads(capsys.readouterr().out)
        assert got["status"] == "stopped" and "detail/run.md" in got["summary"] and "parse error" in got["summary"]
