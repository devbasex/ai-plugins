"""PR の本文を GitHub の上限に収める（#6111）。ほかの Issue を閉じる closing keywords と、CI を飛ばすマーカーを外す（#6229）。"""

from __future__ import annotations

import pytest
from ndf.domains.run.pr_text import Part, docs_line, harmless, within_limit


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


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("- closed: devbasex/devbase#574", "- devbasex/devbase#574"),
        ("closed: #5778 と Resolves https://github.com/o/r/issues/5779", "#5778 と https://github.com/o/r/issues/5779"),
        ("fix Fixes #1", "#1"),
        ("Closes o/other#7", "o/other#7"),  # 番号が同じでもほかのリポジトリは閉じない
        (
            "Closes #7 と Fixes O/R#7 と closes https://github.com/o/r/issues/7",
            "Closes #7 と Fixes O/R#7 と closes https://github.com/o/r/issues/7",
        ),
        ("after: #5778", "after: #5778"),
    ],
)
def test_その_Issue_のほかを閉じる_closing_keywords_は外し_参照は残す(text: str, want: str) -> None:
    assert harmless(text, "o/r", 7) == want


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("題 [skip ci]", "題 skip ci"),
        ("[CI SKIP] [no ci] [skip actions] [actions skip]", "CI SKIP no ci skip actions actions skip"),
        ("題\n\n\nskip-checks: true\nRefs #7", "題\n\n\nRefs #7"),
        ("題\n\nskip-checks:true", "題\n\n"),
        ("skip-checks: false を書く", "skip-checks: false を書く"),
    ],
)
def test_CI_を飛ばすマーカーを外す(text: str, want: str) -> None:
    assert harmless(text, "o/r", 7) == want
