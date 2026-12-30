"""改名表に従う設定の書き換え（`ndf settings migrate`）: 差分とハッシュを示す `plan` と、示した差分を書く `apply`。

差分は設定ファイルごとの JSON Patch（RFC 6902）の操作の列である。`ndf settings upgrades`（`upgrades`）も同じ差分を読み、同じ関数で書く。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ndf import contracts
from ndf.adapters import secret_lines
from ndf.contracts import result
from ndf.core.canonical_digest import sha256_of
from ndf.domains.ask import setting_choice, window_kind
from ndf.domains.records import jsonfile
from ndf.domains.settings import renames, write
from ndf.domains.settings.scopes import TOOL

# 設定を読めないときの例外
UNREADABLE = (jsonfile.JsonFileError, OSError, UnicodeDecodeError)
# 書き換えの対象の設定のスキーマの保存先（contracts/schemas/ からの相対）
SCHEMA_DIR = "ndf-settings"


@dataclass(frozen=True)
class Target:
    """改名表に当たる設定ファイル 1 つの差分。"""

    file: str
    path: Path
    rel: str
    text: str
    migrated: dict[str, Any]
    patch: list[dict[str, Any]]
    old: int


def read_targets(root: Path) -> list[Target]:
    """改名表に当たり、実在する設定ファイルごとの差分（ファイルの ID の順）。読めなければ `JsonFileError`・`OSError`。"""
    out: list[Target] = []
    for file in sorted({r.file for r in renames.load()}):
        rel = renames.relpath(file)
        path = root / rel
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        data = jsonfile.read_object(path)
        migrated, patch = renames.migrate(file, data)
        out.append(Target(file, path, rel, text, migrated, patch, len(renames.old_keys(file, data))))
    return out


def patch_rows(targets: list[Target]) -> list[dict[str, Any]]:
    """差分のある設定ファイルごとの、ファイルと操作の列（ハッシュの入力）。"""
    return [{"file": t.file, "path": t.rel, "patch": t.patch} for t in targets if t.patch]


def _digest(targets: list[Target]) -> str:
    """差分を並べた JSON の sha256。根の絶対パスを入れない（同じ中身なら別の clone でも同じハッシュ）。"""
    return sha256_of(patch_rows(targets))


def read_stop(root: Path, exc: Exception) -> dict[str, Any]:
    return result.stopped(TOOL, "invalid", f"設定を読めない（{root}）: {exc}")


def patch_items(changed: list[Target]) -> list[dict[str, Any]]:
    """差分のある設定ファイルごとの、結果 JSON の項目。秘密の形の値は伏せる（差分のハッシュは、伏せる前の差分から作る）。"""
    return [
        {
            "kind": "settings-file",
            "file": t.file,
            "path": t.rel,
            "old_keys": t.old,
            "patch": [{**op, "value": secret_lines.masked_value(op["value"])} if "value" in op else op for op in t.patch],
            "reindent": write.settings_text(json.loads(t.text)) != t.text,
        }
        for t in changed
    ]


def plan(root: Path) -> dict[str, Any]:
    """改名表に当たる設定ファイルごとの差分と差分のハッシュを結果 JSON にする。ファイルを書かない。"""
    try:
        targets = read_targets(root)
    except UNREADABLE as exc:
        return read_stop(root, exc)
    changed = [t for t in targets if t.patch]
    if not changed:
        return result.result(TOOL, result.OK, "書き換えるものが無い", metrics={"files": 0})
    items = patch_items(changed)
    digest = _digest(targets)
    summary = f"{len(changed)} 件の設定に旧いキーがある。差分を示して承認を取ってから --apply で書き換える"
    routes = {"approved": result.command(TOOL, "migrate", "--root", str(root), "--apply", digest)}
    return result.result(TOOL, result.GATE, summary, items, {"files": len(changed), "digest": digest}, routes=routes)


def _schema_errors(targets: list[Target]) -> list[str]:
    errs: list[str] = []
    for t in targets:
        errs += [f"{t.rel}: {e}" for e in contracts.schema_errors(t.migrated, contracts.schema_path(f"{SCHEMA_DIR}/{t.file}"))]
        errs += [f"{t.rel}: 旧いキー {k.old} と新しいキー {k.new} の両方がある" for k in renames.old_keys(t.file, t.migrated)]
    return errs


def apply(root: Path, digest: str) -> dict[str, Any]:
    """今の差分のハッシュが `digest` と一致し、変換した中身が新しいスキーマに通るときだけ書く。"""
    try:
        targets = read_targets(root)
    except UNREADABLE as exc:
        return read_stop(root, exc)
    changed = [t for t in targets if t.patch]
    if not changed or _digest(targets) != digest:
        detail = f"示した差分（{digest[:12]}…）と今の差分が違う。ndf settings migrate --root {root} で差分を示し直し、承認を取り直す"
        return result.stopped(TOOL, "refused", detail)
    return write_targets(changed)


def write_targets(changed: list[Target]) -> dict[str, Any]:
    """変換した中身が新しいスキーマに通るときだけ、設定ファイルを書く。人が選ぶ設定（`setting_choice`）の中を変えるものは、AI の中からは書かない。"""
    touched = any(t.file == "project" and setting_choice.touches_guarded(op["path"]) for t in changed for op in t.patch)
    if touched and window_kind.ai_session(os.environ):
        detail = "phase か branch_strategy の旧いキーを変えるので、AI の中からは書かない。設定は変えていない。人が差分を見て、自分の端末で同じコマンドを打つ"
        return result.stopped(TOOL, "refused", detail)
    errs = _schema_errors(changed)
    if errs:
        return result.stopped(TOOL, "refused", "書き換えた設定がスキーマに通らないため書かない: " + "; ".join(errs))
    written: list[dict[str, Any]] = []
    for t in changed:
        try:
            write.replace_file(t.path, write.settings_text(t.migrated))
        except OSError as exc:
            done = "、".join(w["path"] for w in written) or "無し"
            return result.stopped(TOOL, "invalid", f"{t.rel} を書けない: {exc}。書き終えたファイル: {done}", items=written)
        written.append({"kind": "settings-file", "file": t.file, "path": t.rel, "operations": len(t.patch)})
    return result.result(TOOL, result.OK, f"{len(written)} 件の設定を書き換えた", written, {"files": len(written)})
