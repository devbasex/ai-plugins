"""設定を読むリポジトリの根を、1 回の判定の中で作業場所ごとに 1 回だけ求め、根の設定のファイルを読む（#4513）。

工程の条件の判定（`ndf.progress.command`）は、ブランチ戦略の設定と `docs`・`test` の設定を同じ作業場所の根から読む。
"""

from __future__ import annotations

import contextlib
import contextvars
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Optional

from ndf import contracts
from ndf.adapters.git import Git

# `roots_once` の中で求めた根: 作業場所 → 根。範囲の外では None で、覚えない
_ROOTS: contextvars.ContextVar[Optional[dict[Path, Path]]] = contextvars.ContextVar("roots", default=None)


@contextlib.contextmanager
def roots_once() -> Iterator[None]:
    """この中の `settings_root` は、同じ作業場所の根を 1 回だけ求める（外の範囲の中なら、外で求めた根を引き継ぐ。#4513）。

    工程の条件の判定は、ブランチ戦略の設定と `docs`・`test` の設定を同じ作業場所の根から読む。1 回の判定の中で
    `git rev-parse --show-toplevel` を読む設定の数だけ打たない。
    """
    if _ROOTS.get() is not None:
        yield
        return
    token = _ROOTS.set({})
    try:
        yield
    finally:
        _ROOTS.reset(token)


def settings_root(cwd: Path) -> Path:
    """設定を読むリポジトリの根（`Git.toplevel`）。`GitError` はそのまま上げる。

    `cwd` に `.ndf/project.json` があっても根とはみなさない。サブディレクトリに別の設定を置いたリポジトリで、そこから打っても
    リポジトリの根の設定を読む（#4513）。`roots_once` の中では、同じ作業場所で先に求めた根を使う（git を打ち直さない）。
    """
    held = _ROOTS.get()
    if held is None:
        return Git(cwd).toplevel()
    key = cwd.resolve()  # パスの解決は使い回す範囲の中だけで打つ（範囲の外では git の起動のほかに増やさない）
    if key not in held:
        held[key] = Git(cwd).toplevel()
    return held[key]


def read_json(path: Path, failure: str = "を JSON として読めない") -> Any:
    """`path` の JSON。読めなければ `"{path} {failure}: 理由"` の `ContractError`。"""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise contracts.ContractError(f"{path} {failure}: {exc}") from exc


def ndf_settings_path(cwd: Path, name: str) -> Path:
    """リポジトリの根の設定のファイルのパス。"""
    return settings_root(cwd) / name


def settings_file_at(path: Path) -> dict[str, Any]:
    raw = read_json(path, "を読めない") if path.exists() else {}
    return raw if isinstance(raw, dict) else {}


def ndf_settings(cwd: Path, name: str) -> dict[str, Any]:
    """リポジトリの根の設定のファイル。無いか、オブジェクトでなければ空。JSON として読めなければ `ContractError`。"""
    return settings_file_at(ndf_settings_path(cwd, name))


def ndf_settings_in(root: Path, name: str) -> dict[str, Any]:
    """解決済みのリポジトリの根 `root` の設定のファイル（`ndf_settings` と同じ読み方で、根を git で求め直さない）。"""
    return settings_file_at(root / name)


def declared_stages(cwd: Path, project_file: str) -> dict[str, Any]:
    """設定 `project_file`（`.ndf/project.json`）の `workflow.stages`（工程の名前 → 有効と理由）。ファイルか項目が無ければ空。"""
    path = ndf_settings_path(cwd, project_file)
    raw = settings_file_at(path)
    workflow = raw.get("workflow")
    declared = workflow.get("stages") if isinstance(workflow, dict) else None
    if not isinstance(declared, dict):
        return {}
    errs = [f"workflow.stages.{name}: {e}" for name, value in declared.items() for e in _ndf_settings_errors(value)]
    if errs:
        raise contracts.ContractError(f"{path} の設定が形に合わない: {'; '.join(errs)}")
    return declared


def _ndf_settings_errors(value: Any) -> list[str]:
    """工程の設定 1 つの形 `{"enabled": 真偽, "reason": 理由（無効のとき必須）}` を破る理由。"""
    if not isinstance(value, dict):
        return ['{"enabled": 真偽, "reason": 理由} の形でない']
    if not isinstance(value.get("enabled"), bool):
        return ["enabled が真偽でない"]
    reason = value.get("reason")
    if not value["enabled"] and not (isinstance(reason, str) and reason):
        return ["無効にするときの reason が空か文字列でない"]
    return []
