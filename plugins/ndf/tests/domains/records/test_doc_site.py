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
