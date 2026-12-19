"""規則 tool-pins: NDF が一時実行するツールのバージョンの固定（`npx -y jscpd@4.3.0`・`uvx --from lizard==1.24.0` など）を違反にする。

NDF が使うツールは常に最新を使う（#6507。決まりは docs/development-guideline.md）。バージョンを固定する書き方を新しく足したときに
気づけるよう、プラグインの根の下の見るファイル（検査が集めた文字のファイル）の行を、規則のデータ `tool-pins.patterns` の
正規表現と照らす。規則の実装とそのテストのように、固定の書き方を例として持つのが役目のファイルは `tool-pins.exempt` で外す。
"""

from __future__ import annotations

import re
from typing import Any

from ndf.checks.model import CheckError, Finding, Scope

RULE = "tool-pins"


def _patterns(spec: dict[str, Any]) -> list[re.Pattern[str]]:
    try:
        return [re.compile(p) for p in spec["patterns"]]
    except (KeyError, TypeError, re.error) as exc:
        raise CheckError(f"規則のデータの {RULE}.patterns を読めない: {exc}") from exc


def check(scope: Scope, rules: dict[str, Any]) -> list[Finding]:
    """バージョンを固定してツールを一時実行する行を、1 行 1 件の指摘にする。"""
    spec = rules[RULE]
    patterns = _patterns(spec)
    exempt = frozenset(spec["exempt"])
    found = []
    for src in scope.sources:
        if scope.plugin_rel(src) in exempt:
            continue
        lines = src.text.splitlines()
        found += [Finding(RULE, src.rel, n, spec["summary"]) for n, line in enumerate(lines, 1) if any(p.search(line) for p in patterns)]
    return found
