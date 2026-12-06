"""規則 legacy-entry: 古いエントリポイントの名前が、表の除く箇所の外の範囲に現れることを違反にする（#5214 の決定 7）。

探す正規表現（`check.patterns`）・範囲（`check.paths`。リポジトリの根からの相対）・除くファイル（`check.allowed_paths`）は
表 `entry-legacy` の `check` が持ち、ここに写さない。範囲の下の通常のファイルだけを読み、シンボリックリンクはその先を読まない。
走査から除くディレクトリ（`SKIP_DIRS`）の下も読まない。Git のプロセスは起動しない。

- プラグインの下: 検査が集めた `scope.sources` の本文と、集めたときにたどったパス `scope.walked`（集めない拡張子のファイル）
- プラグインの外（`README.md`・`.claude/skills`）: `scope.repo_files` のグロブで引く

集めたファイルは本文を文字列で、ほかのファイルと UTF-8 で読めない本文はバイナリも飛ばさずにバイト列で探す。範囲の外のファイルは
読まない（この規則だけを `--only` で選んだときは、構文の確かめも打たない）。本文を読んだファイルは `scope.scanned` に足す。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ndf.checks.model import CONTRACTS, SKIP_DIRS, CheckError, Finding, Scope
from ndf.contracts import facts

RULE = "legacy-entry"
KEYS = ("patterns", "paths", "allowed_paths")


def table_file() -> str:
    """古いエントリポイントの表のファイル（`contracts/` からの相対。表の名前は片付けの `entry.legacy` と同じ）。"""
    return facts.location("entry-legacy")


def _table_exists(scope: Scope) -> bool:
    """表がプラグインの中の通常のファイルとしてあるか。プラグインの根から表までの道筋（親のディレクトリを含む）にリンクがあるか、
    解いた先がプラグインの外なら、読む前に `CheckError`。

    `--only legacy-entry` は全体の検査がするコントラクトの保存先の確かめ（`run._require_own_contracts`）を通らないので、ここで確かめる。
    """
    path, root = scope.plugin_root / CONTRACTS / table_file(), scope.plugin_root.resolve()
    walked = scope.plugin_root
    for part in path.relative_to(scope.plugin_root).parts:
        walked /= part
        if walked.is_symlink():
            raise CheckError(f"古いエントリポイントの表の道筋がシンボリックリンクである: {walked}")
    if not path.resolve().is_relative_to(root):
        raise CheckError(f"古いエントリポイントの表がプラグインの外を指す: {path}")
    return path.is_file()


def _check_settings(scope: Scope) -> dict[str, list[str]] | None:
    """表の検査の設定。表を持たないプラグインは None（古いエントリポイントを持たない）、表が読めない・設定が無ければ `CheckError`。"""
    if not _table_exists(scope):
        return None
    table = scope.contract(table_file(), "古いエントリポイントの表を読めない")
    found = table.get("check") if isinstance(table, dict) else None
    if not isinstance(found, dict) or not all(isinstance(found.get(k), list) and all(isinstance(v, str) for v in found[k]) for k in KEYS):
        raise CheckError(f"古いエントリポイントの表に検査の設定（check の {'・'.join(KEYS)}）が無い: {table_file()}")
    return {k: found[k] for k in KEYS}


def _under(rel: str, paths: list[str]) -> bool:
    return any(rel == p or rel.startswith(p.rstrip("/") + "/") for p in paths)


def _plain(path: Path, repo: Path) -> bool:
    """リポジトリの根からの道筋にシンボリックリンクを通らない通常のファイルか。"""
    rel = path.relative_to(repo)
    return not path.is_symlink() and path.is_file() and (repo.resolve() / rel).resolve() == repo.resolve() / rel


def _legacy_lines(pattern: re.Pattern, body: str | bytes) -> list[int]:
    """本文（文字列かバイト列）で `pattern` が現れる行番号（1 始まり・重複なし・昇順）。"""
    newline = "\n" if isinstance(body, str) else b"\n"
    return sorted({body.count(newline, 0, m.start()) + 1 for m in pattern.finditer(body)})


def _targeted(scope: Scope, path: Path, rel: str, paths: list[str], allowed: set[str]) -> bool:
    """検査の対象（範囲の下・除く箇所の外・通常のファイル）か。対象なら `scope.scanned` に足す。"""
    if _under(rel, paths) and rel not in allowed and _plain(path, scope.repo_root):
        scope.scanned.append(path)
        return True
    return False


def _outside(scope: Scope, paths: list[str]) -> list[Path]:
    """範囲のうちプラグインの外のファイル。ディレクトリは下のすべてのファイルを引き、`SKIP_DIRS` の下を除く。"""
    found: list[Path] = []
    for rel in paths:
        target = scope.repo_root / rel
        if target.is_relative_to(scope.plugin_root):
            continue
        if target.is_dir() and not target.is_symlink():
            found += [p for p in scope.repo_files(f"{rel}/**/*") if not SKIP_DIRS & set(p.relative_to(scope.repo_root).parts)]
        elif target.exists() or target.is_symlink():
            found.append(target)
    return found


def check(scope: Scope, rules: dict[str, Any]) -> list[Finding]:
    """範囲の下の通常のファイルに、表の除く箇所の外で古い名前が現れる行を違反にする。"""
    settings = _check_settings(scope)
    if settings is None:
        return []
    text_pat = re.compile("|".join(f"(?:{p})" for p in settings["patterns"]))
    byte_pat = re.compile(text_pat.pattern.encode())
    paths, allowed = settings["paths"], set(settings["allowed_paths"])
    summary = rules[RULE]["summary"]
    found: list[Finding] = []
    held = set()
    for src in scope.sources:
        held.add(src.path)
        if _targeted(scope, src.path, src.rel, paths, allowed):
            try:
                lines = _legacy_lines(text_pat, src.text)
            except UnicodeDecodeError:  # 構文の確かめ（`unparsable`）を通らずに来たときは、読めない本文をバイト列で探す
                lines = _legacy_lines(byte_pat, src.path.read_bytes())
            found += [Finding(RULE, src.rel, n, summary) for n in lines]
    rest = [p for p in scope.walked if p not in held] + _outside(scope, paths)
    for path in rest:
        rel = scope.rel(path)
        if _targeted(scope, path, rel, paths, allowed):
            found += [Finding(RULE, rel, n, summary) for n in _legacy_lines(byte_pat, path.read_bytes())]
    return sorted(found, key=lambda f: (f.path, f.line))
