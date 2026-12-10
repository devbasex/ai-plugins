"""画面モックのテストが共有する、Issue のフォルダと設計書の本文の組み立て。"""

from __future__ import annotations

from ndf.core.plan import inputs_decide

FOLDER = "issues/5459"


def design(section: str = "", files: str = "`plugins/ndf/src/ndf/cli.py`", issue: int = 5459) -> str:
    """「設計の結果」の表と、任意の「画面モック」のセクションを持つ設計書の本文。"""
    head = f"| {inputs_decide.ISSUE_COLUMN} | {inputs_decide.HANDLING_COLUMN} | 統合先 | {inputs_decide.FILES_COLUMN} |"
    results = f"{inputs_decide.RESULTS_HEADING}\n\n{head}\n| --- | --- | --- | --- |\n| #{issue} | 直す | — | {files} |\n"
    mock = f"\n## 画面モック\n\n{section}\n" if section else ""
    return f"# 設計\n\n{results}{mock}"


def rules(found) -> list[tuple[str, str]]:
    return [(item["rule"], item["name"]) for item in found]
