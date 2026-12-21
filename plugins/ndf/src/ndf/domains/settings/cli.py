"""サブコマンド `ndf settings`: 設定の定義と今効いている値を返し（`schema`・`list`・`get`。`scopes` が受け持つ。#6247）、
1 つのスコープへ値を書き（`set`・`unset`・`receive`。`write` が受け持つ）、
利用者の設定（`.ndf/`）を改名表に従って書き換える（キーの改名 #3613・項目の削除 #4882）。

    ndf settings schema                                            キーの定義の一覧
    ndf settings list [--scope <スコープ>] [--root <リポジトリ>]    効いている値・決めたスコープ・使わなかった値
    ndf settings get <キー> [--root <リポジトリ>]                   1 つのキーの同じもの
    ndf settings set <キー> <値> --scope <スコープ> [--if-revision <ハッシュ>] [--by <人>] [--root <リポジトリ>]
    ndf settings unset <キー> --scope <スコープ> [--if-revision <ハッシュ>] [--by <人>] [--root <リポジトリ>]
    ndf settings receive --scope user|pc [--by <人>] < コピーの全体

    ndf settings migrate --root <リポジトリ>                       差分と差分のハッシュを示す（書かない）
    ndf settings migrate --root <リポジトリ> --apply <差分のハッシュ>  示した差分を承認した後に書く

承認は対話の確認で受けない。差分を示す実行と書く実行に分け、書く実行は今の差分を作り直して、渡したハッシュと一致し、
変換した中身が新しいスキーマに通るときだけ書く（利用者が見ていない差分を書かない）。差分は設定ファイルごとの
JSON Patch（RFC 6902）の操作の列で、`move`・`replace`・`remove` の直前に元の位置の今の値を持つ `test` を置く。

終了コード: 0 = 書き換えるものが無い・書いた / 10 = 差分を示した（gate。exit-codes.json の承認ゲートの区分）/ 1 = ハッシュが一致しない・スキーマに通らない
（種類 `refused`）/ 2 = 設定を読めない・書けない・引数の誤り（種類 `invalid`）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ndf import cli, contracts
from ndf.contracts import result
from ndf.core import settings as core
from ndf.domains.records import jsonfile
from ndf.domains.settings import renames, scopes, write
from ndf.testing import capacity  # noqa: F401 マシンから決まる既定（`resources.test_slots.*`）を設定の部品へ登録する
from ndf.values import SHA256_HEX

TOOL = cli.tool_of(__name__)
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


def _targets(root: Path) -> list[Target]:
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


def _digest(targets: list[Target]) -> str:
    """差分を並べた JSON の sha256。根の絶対パスを入れない（同じ中身なら別の clone でも同じハッシュ）。"""
    rows = [{"file": t.file, "path": t.rel, "patch": t.patch} for t in targets if t.patch]
    return hashlib.sha256(json.dumps(rows, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def _read_stop(root: Path, exc: Exception) -> dict[str, Any]:
    return result.stopped(TOOL, "invalid", f"設定を読めない（{root}）: {exc}")


def plan(root: Path) -> dict[str, Any]:
    """改名表に当たる設定ファイルごとの差分と差分のハッシュを結果 JSON にする。ファイルを書かない。"""
    try:
        targets = _targets(root)
    except (jsonfile.JsonFileError, OSError, UnicodeDecodeError) as exc:
        return _read_stop(root, exc)
    changed = [t for t in targets if t.patch]
    if not changed:
        return result.result(TOOL, result.OK, "書き換えるものが無い", metrics={"files": 0})
    items = [
        {
            "kind": "settings-file",
            "file": t.file,
            "path": t.rel,
            "old_keys": t.old,
            "patch": t.patch,
            "reindent": write.settings_text(json.loads(t.text)) != t.text,
        }
        for t in changed
    ]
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
        targets = _targets(root)
    except (jsonfile.JsonFileError, OSError, UnicodeDecodeError) as exc:
        return _read_stop(root, exc)
    changed = [t for t in targets if t.patch]
    if not changed or _digest(targets) != digest:
        detail = f"示した差分（{digest[:12]}…）と今の差分が違う。ndf settings migrate --root {root} で差分を示し直し、承認を取り直す"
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


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=f"ndf {TOOL}", description="設定の定義と今効いている値を返し、値を書き、旧いキーを書き換える（改名と削除）"
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("migrate", help="改名表に従い、旧いキーを持つ設定の差分を示す（--apply で承認した差分を書く）")
    m.add_argument("--root", required=True, help="リポジトリの根")
    m.add_argument("--apply", help="承認した差分のハッシュ（migrate が示した 64 桁の 16 進）")
    sub.add_parser("schema", help="この NDF が知る全部のキーの定義（型・既定・説明・置けるスコープ・重ね方・効く時点）を返す")
    here = "リポジトリの根。省けば今の場所。リポジトリの外なら、リポジトリと個人設定の無い結果を返す"
    ls = sub.add_parser("list", help="今効いている値と、決めたスコープ・使わなかった値を返す")
    ls.add_argument("--scope", choices=core.SCOPES, help="このスコープに書いてある値だけを返す")
    ls.add_argument("--root", default=".", help=here)
    g = sub.add_parser("get", help="1 つのキーの値と、決めたスコープ・使わなかった値を返す")
    g.add_argument("key", help="キーの名前（例: worktree.disk.free_floor_gib）")
    g.add_argument("--root", default=".", help=here)
    # 廃止したコンテナのスコープも受け、移す先を案内して断る（#6435）
    writable = [s for s in core.SCOPES if s not in (core.DEFAULT, core.LAUNCH, core.USER)] + [core.CONTAINER]
    revision = "list が返したファイルの中身のハッシュ（SHA-256）。読んだ後にファイルが変わっていれば書かずに断る"
    by = "書いた人として記録に残す名前。省けば OS の利用者の名前"
    st = sub.add_parser("set", help="1 つのキーの値を、1 つのスコープのファイルへ確かめてから書く")
    st.add_argument("key", help="キーの名前（例: worktree.follow_branch）")
    st.add_argument("value", help="値。文字列のキーならそのまま、ほかは JSON として読む")
    un = sub.add_parser("unset", help="1 つのキーの値を、1 つのスコープのファイルから消す")
    un.add_argument("key", help="キーの名前（例: worktree.follow_branch）")
    for one in (st, un):
        one.add_argument("--scope", required=True, choices=writable, help="書くスコープ")
        one.add_argument("--if-revision", help=revision)
        one.add_argument("--by", help=by)
        one.add_argument("--root", default=".", help=here)
    rc = sub.add_parser("receive", help="ユーザーか所有PC の設定のコピーの全体を標準入力から受け取って置き換える")
    rc.add_argument("--scope", required=True, choices=[core.USER, core.PC], help="置き換えるコピーのスコープ")
    rc.add_argument("--by", help=by)
    return p


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    if args.cmd == "schema":
        return result.emit(scopes.schema())
    if args.cmd == "receive":
        return result.emit(write.receive_copy(args.scope, sys.stdin.buffer.read(), args.by))
    root = Path(args.root)
    if args.cmd == "list":
        return result.emit(scopes.value_list(root, args.scope))
    if args.cmd == "get":
        return result.emit(scopes.got(root, args.key))
    if args.cmd == "set":
        return result.emit(write.set_value(root, args.key, args.value, args.scope, args.if_revision, args.by))
    if args.cmd == "unset":
        return result.emit(write.unset_value(root, args.key, args.scope, args.if_revision, args.by))
    if args.apply is None:
        return result.emit(plan(root))
    if not SHA256_HEX.fullmatch(args.apply):
        return result.emit(result.stopped(TOOL, "invalid", f"--apply の値は 64 桁の小文字の 16 進: {args.apply[:16]}"))
    return result.emit(apply(root, args.apply))
