"""PR の本文を GitHub の上限に収める（#6111）。"""

from __future__ import annotations

from ndf.domains.run.pr_text import Part, docs_line, within_limit


def test_文書が少なければ_Docs_の行はそのまま() -> None:
    assert docs_line("docs/a.md, docs/b.md") == "docs/a.md, docs/b.md"
    assert docs_line("文書だけの変更") == "文書だけの変更"


def test_文書が多ければ先頭のディレクトリごとの数にする() -> None:
    paths = [f"docs/{i}.md" for i in range(2_327)] + ["plugins/x/README.md", "issues/7/ を消した"]
    assert docs_line(", ".join(paths)) == "docs/ 2,327 件, issues/ 1 件, plugins/ 1 件"


def test_上限に収まる本文は変えない() -> None:
    parts = [Part("Issue: x\n\n", keep=True), Part("要約\n\n"), Part("Closes #1\n", keep=True)]
    assert within_limit(parts) == "Issue: x\n\n要約\n\nCloses #1\n"


def test_上限を超えたら長いセクションから縮め_残すセクションは落とさない() -> None:
    parts = [Part("Issue: x\n\n", keep=True), Part("a" * 500), Part("b" * 100), Part("Refs #1\n", keep=True)]
    body = within_limit(parts, limit=400)
    assert len(body) <= 400
    assert body.startswith("Issue: x\n\naaa") and "b" * 100 in body
    assert body.endswith("PR の本文が GitHub の上限を超えるので、長いセクションを縮めた。\n\nRefs #1\n")
