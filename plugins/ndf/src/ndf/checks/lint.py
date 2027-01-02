"""ruff で数える兆候（docs/ndf/detail/settings.md の「決めたことと理由」: 既存の規則で見られるものを自作しない）。

`rules.json` の `smells` のうち `by` が `ruff` の規則を、見るファイルすべてへ 1 回の起動で当てる。
しきい値は `rules.json` の `ruff.config` にあり、`--config` で 1 つずつ渡す。ruff の `# noqa` は読ませない
（`--ignore-noqa`）。抑制コメントは NDF の形で、`suppressions` が規則ごとに効くかを決めるためである。
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from collections import defaultdict
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from ndf.checks import astwalk
from ndf.checks.suppressions import EXCEPT_RULES
from ndf.checks.model import CheckError, Source

# ruff の終了コード: 0 は指摘なし、1 は指摘あり。ほかは起動や設定の誤り
EXIT_FOUND = 1


def codes(rules: dict[str, Any]) -> list[str]:
    """ruff で数える規則の名前。"""
    return sorted(code for code, rule in rules["smells"].items() if rule.get("by") == "ruff")


def command(rules: dict[str, Any], paths: list[Path]) -> list[str]:
    conf = rules["ruff"]
    settings = [f"--config={key} = {json.dumps(value)}" for key, value in sorted(conf["config"].items())]
    flags = ["--preview"] if conf["preview"] else []
    select = ",".join(codes(rules))
    head = [sys.executable, "-m", "ruff", "check", "--isolated", "--no-cache", "--ignore-noqa", "--output-format=json"]
    return [*head, *flags, f"--select={select}", *settings, *map(str, paths)]


def scan(sources: list[Source], rules: dict[str, Any]) -> dict[Path, list[tuple[int, str]]]:
    """ファイルごとの `(行, 規則)`。ruff を起動できない・結果を読めないときは `CheckError`。"""
    if not sources:
        return {}
    return collect(run_ruff(rules, [s.path for s in sources]), sources)


def run_ruff(rules: dict[str, Any], paths: list[Path]) -> list[dict[str, Any]]:
    """ruff を起動し、JSON の結果（指摘の並び）を返す。無い・起動できない・止まった・読めないときは `CheckError`。

    `python -m ruff` は ruff が無くても終了コード 1（指摘ありと同じ）で終わるため、起動の前に同じインタプリタで探す（#5081）。
    """
    if find_spec("ruff") is None:
        raise CheckError(f"ruff が無い: {sys.executable} の環境に ruff を入れる")
    try:
        done = subprocess.run(command(rules, paths), capture_output=True, text=True, check=False)
    except OSError as exc:
        raise CheckError(f"ruff を起動できない: {exc}") from exc
    if done.returncode not in (0, EXIT_FOUND):
        raise CheckError(f"ruff が終了コード {done.returncode} で止まった: {done.stderr.strip()[:300]}")
    try:
        return json.loads(done.stdout)
    except ValueError as exc:
        raise CheckError(f"ruff の結果を読めない: {exc}") from exc


def collect(found: list[dict[str, Any]], sources: list[Source]) -> dict[Path, list[tuple[int, str]]]:
    """ruff の指摘をファイルごとの `(行, 規則)` へまとめる。`except` の見出しの行は `except` の行へ寄せる。"""
    by_path = {s.path.resolve(): s for s in sources}
    headers: dict[Path, dict[int, int]] = {}
    hits: dict[Path, list[tuple[int, str]]] = defaultdict(list)
    for item in found:
        path, row, code = Path(item["filename"]).resolve(), item["location"]["row"], item["code"]
        if code in EXCEPT_RULES and path in by_path:
            if path not in headers:
                headers[path] = handler_rows(by_path[path])
            if row in headers[path]:
                row = headers[path][row]
        hits[path].append((row, code))
    return hits


def handler_rows(src: Source) -> dict[int, int]:
    """`except` の見出し（`except` から本体の前まで）の各行 → `except` の行。

    ruff は BLE001 を例外の型の式の位置に置くため、複数行の `except (` では抑制コメントを書く `except` の行とずれる。
    """
    rows: dict[int, int] = {}
    for node in astwalk.nodes(src.tree):
        if isinstance(node, ast.ExceptHandler):
            end = max(node.lineno, node.body[0].lineno - 1)
            rows.update(dict.fromkeys(range(node.lineno, end + 1), node.lineno))
    return rows
