"""文書の断片から文書を組み立てる（#6088）: 分けて組み立て直すと元に戻る・並行した書き足しが衝突しない・網羅の知らせ。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from ndf.domains.records import cli as records_cli
from ndf.domains.records import doc_parts
from ndf.domains.records import doc_parts_decide as dp

DOC = """---
covers:
  - "src/**"
---

# 自動開発

始めの段落。
2 行目。

## 工程

| 工程 | すること |
| --- | --- |
| prepare | 作業場所を作る |
| build | 書く |

```mermaid
flowchart LR

    A --> B
```

- 1 つ目
  続き
- 2 つ目

1. 番号の 1
2. 番号の 2
"""


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    base = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "init.defaultBranch=main"]
    return subprocess.run([*base, *args], cwd=root, check=False, capture_output=True, text=True)


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "docs/app").mkdir(parents=True)
    (root / "docs/app/detail").mkdir()
    (root / "docs/app/detail/run.md").write_text(DOC, encoding="utf-8")
    _git(root, "init", "-q")
    return root


def test_split_then_join_gives_back_the_document() -> None:
    parts = dp.split_parts(DOC)
    assert dp.join_parts(parts) == DOC
    assert "| prepare | 作業場所を作る |\n" in parts and "- 1 つ目\n  続き\n" in parts  # 表の 1 行・箇条書きの 1 項目
    assert any(p.startswith("```mermaid") and "A --> B" in p for p in parts)  # コードブロックは中の空行で切らない


@pytest.mark.parametrize(
    "text",
    [
        "| a |\n| --- |\n| 1 |\n\n| b |\n| --- |\n| 2 |\n",  # 空行で分かれた隣り合う 2 つの表
        "---\ncovers:\n  - x\n---\n# 題\n\n本文\n",  # frontmatter の直後に空行が無い
        "---\na: 1\n---\n| a |\n| --- |\n| 1 |\n",
    ],
)
def test_split_then_join_gives_back_tables_and_frontmatter_as_they_were(text: str) -> None:
    assert dp.join_parts(dp.split_parts(text)) == text
    assert dp.roundtrip_gap(text) is None


def test_split_refuses_a_document_that_does_not_come_back_and_says_why(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _repo(tmp_path)
    (root / "docs/app/loose.md").write_text("- a\n\n- b\n", encoding="utf-8")  # 空行を挟む箇条書きは組み立てで詰まる
    records_cli.main(["--cwd", str(root), "docs", "split", "docs/app/loose.md", "docs/app/detail/run.md"])
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "stopped"
    assert out["items"][0]["path"] == "docs/app/loose.md" and "2 行目" in out["items"][0]["reason"]
    assert (root / "docs/app/loose.md").read_text(encoding="utf-8") == "- a\n\n- b\n"
    assert not (root / "docs/app/fragments/loose").exists()
    assert (root / "docs/app/fragments/detail/run").is_dir()  # 元に戻る文書は分ける


def test_order_key_sorts_by_number_and_rejects_other_names() -> None:
    assert dp.ordered(["00200.md", "00150-6088.md", "00100.md", "00150-6001.md"]) == [
        "00100.md",
        "00150-6001.md",
        "00150-6088.md",
        "00200.md",
    ]
    with pytest.raises(dp.PartsError):
        dp.order_key("memo.md")


def test_split_writes_parts_and_build_writes_the_same_document(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    written = doc_parts.split_doc(root, "docs/app/detail/run.md")
    assert written[0]["path"] == "docs/app/fragments/detail/run/00100.md"
    assert not (root / "docs/app/detail/run.md").exists()
    assert doc_parts.build_docs(root, check=False) == [{"path": "docs/app/detail/run.md"}]
    assert (root / "docs/app/detail/run.md").read_text(encoding="utf-8") == DOC
    assert doc_parts.chapter_head(root / "docs/app/fragments/detail/run").startswith("---\ncovers:")


def test_two_branches_adding_to_the_same_section_merge_without_conflict(tmp_path: Path) -> None:
    """同じセクション（工程の表）へ 2 つの Issue が並行して行を足しても、マージで衝突せず、組み立てた文書に両方が入る。"""
    root = _repo(tmp_path)
    doc_parts.split_doc(root, "docs/app/detail/run.md")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "断片")
    section = root / "docs/app/fragments/detail/run"
    row = next(p.name for p in sorted(section.iterdir()) if p.read_text(encoding="utf-8").startswith("| build"))
    order = dp.order_key(row)[0] + 50
    for issue, text in {"101": "| check | 検査 |\n", "102": "| review | レビュー |\n"}.items():
        _git(root, "checkout", "-q", "-b", f"run/{issue}", "main")
        (section / f"{order:05d}-{issue}.md").write_text(text, encoding="utf-8")
        _git(root, "add", "-A")
        _git(root, "commit", "-q", "-m", issue)
    _git(root, "checkout", "-q", "main")
    assert _git(root, "merge", "-q", "--no-edit", "run/101").returncode == 0
    merged = _git(root, "merge", "-q", "--no-edit", "run/102")
    assert merged.returncode == 0, merged.stdout + merged.stderr
    doc_parts.build_docs(root, check=False)
    built = (root / "docs/app/detail/run.md").read_text(encoding="utf-8")
    assert "| build | 書く |\n| check | 検査 |\n| review | レビュー |\n" in built


def test_uncovered_reports_steps_and_modules_without_a_part(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    doc_parts.split_doc(root, "docs/app/detail/run.md")
    (root / "flow").mkdir()
    (root / "flow/light.json").write_text(json.dumps({"steps": [{"id": "prepare"}, {"id": "build"}, {"id": "merge"}]}))
    (root / "src").mkdir()
    for name in ("__init__.py", "prepare.py", "merge.py"):
        (root / "src" / name).write_text("")
    rules = [
        {"what": "工程", "chapter": "detail/run", "from": {"files": "flow/*.json", "ids": "steps"}},
        {"what": "モジュール", "chapter": "detail/run", "from": {"files": "src/*.py", "except": ["__init__.py"]}},
    ]
    (root / "docs/app/fragments/coverage.json").write_text(json.dumps({"rules": rules}), encoding="utf-8")
    assert doc_parts.uncovered(root) == [
        {"path": "docs/app/fragments/detail/run", "term": "merge", "reason": "工程の断片が無い"},
        {"path": "docs/app/fragments/detail/run", "term": "merge.py", "reason": "モジュールの断片が無い"},
        {"path": "docs/app/fragments/detail/run", "term": "prepare.py", "reason": "モジュールの断片が無い"},
    ]


def test_docs_build_command_stops_when_a_part_is_missing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _repo(tmp_path)
    doc_parts.split_doc(root, "docs/app/detail/run.md")
    rules = [{"what": "工程", "chapter": "detail/run", "from": {"files": "flow.json", "ids": "steps"}}]
    (root / "docs/app/fragments/coverage.json").write_text(json.dumps({"rules": rules}), encoding="utf-8")
    (root / "flow.json").write_text(json.dumps({"steps": [{"id": "build"}]}))
    assert records_cli.main(["--cwd", str(root), "docs", "build", "--check"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "ok"
    (root / "flow.json").write_text(json.dumps({"steps": [{"id": "build"}, {"id": "deploy"}]}))
    records_cli.main(["--cwd", str(root), "docs", "build", "--check"])
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "stopped" and out["items"][0]["term"] == "deploy"
