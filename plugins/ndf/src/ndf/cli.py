"""サブコマンドの表から各パッケージの `main` を呼ぶ。

サブコマンドを足す子 Issue は、`COMMANDS` へ 1 行（サブコマンドの名前 → `main(argv: list[str]) -> int` を持つモジュール）を足す。
モジュールは呼ぶときだけ読む（ほかのサブコマンドの依存を起動のたびに読まない）。

サブコマンドを呼ぶ前に、状態の保存先を 1 回用意する（`identity.prepare_state_dir`。サブコマンドの書き手が `format.json` の無い
保存先を作り、後の用意がそれを旧い保存先と見なして退避するのを防ぐ）。旧い保存先を退避したら、元と先を 1 件 1 行で
標準エラーへ書く。用意に失敗したらサブコマンドを呼ばず、`stopped` の結果 JSON で止める（種類は `IdentityError.kind`。旧いラッパーが
動いていれば `store_in_use`、退避先が既にあれば `precondition`、ほかは `config_broken`）。
使い方の表示（サブコマンドなし・`--help`）と知らないサブコマンドは保存先に触れない。

結果の形の明示 `--output-format=json|text`（`--output-format json` も可）は、サブコマンドの名前より前に置いたものだけをエントリポイントで
1 回読み、`result.choose_format` へ渡す（#4003）。サブコマンドの後ろは読まない（`ndf relay claude` などは後ろの引数を子の
`claude` へそのまま渡し、`claude` も同じ名前の引数を持つ）。明示が無ければ、標準出力が端末のときは文、ほかは結果 JSON で出す。

どのサブコマンドも結果 JSON を 1 行出して終わる（`NO_RESULT_COMMANDS` を除く）。内部データの読み書きの例外は `stopped`（種類は `InternalError.kind`）、ほかの
サブコマンドが捕まえない例外は `stopped`（種類 `unknown`）、使い方の誤り
（argparse の終了コード 2 の `SystemExit`）は `stopped`（種類 `invalid`）の結果 JSON をここで出す（#3394）。

サブコマンドを子プロセスで打つ argv と、その出力を読む文字コードは `ndf.child_command` にある（エントリポイントのこのモジュールに
依存させずに、どの層からも使えるようにする）。
"""

from __future__ import annotations

import importlib
import logging
import os
import sys

from ndf import contracts, identity
from ndf.contracts import internal, result

log = logging.getLogger(__name__)

# argparse が使い方の誤りで終わるときの終了コード
ARGPARSE_USAGE_EXIT = 2
# ランチャー（cli/src/ndf_cli）が起動のたびに渡す、自分のパッケージの .py のファイルすべてのダイジェストの環境変数
LAUNCHER_DIGEST_ENV = identity.env_name("launcher-digest")
# ランチャーの食い違いの確かめを持つモジュール
ENTRY_MODULE = "ndf.domains.entry.cli"
# 状態の保存先を用意せずに呼ぶサブコマンド。`self` は保存先を使わず、`--dry-run` と `status` が保存先を作り・退避しないようにする
UNPREPARED = frozenset({"self"})
# 結果 JSON の tool の名前（サブコマンドへ渡す前に止まったとき）
TOOL = "cli"

# サブコマンドの名前 → モジュールのパス
COMMANDS: dict[str, str] = {
    "answer": "ndf.progress.gate",
    "check": "ndf.checks.run",
    "ci": "ndf.ci_cli",
    "contracts": "ndf.contracts.cli",
    "cross-review": "ndf.domains.crossreview.cli",
    "delegate-run": "ndf.domains.settings.delegate_run_cli",
    "document-rebuild": "ndf.domains.docrebuild.cli",
    "gws": "ndf.domains.gws.cli",
    "hooks": "ndf.domains.hooks.cli",
    "issues": "ndf.domains.backlog.cli",
    "lanes": "ndf.progress.plan.cli",
    "manifests": "ndf.domains.manifests.cli",
    "materials": "ndf.domains.materials.cli",
    "models": "ndf.domains.records.models_cli",
    "launch-args": "ndf.adapters.cli",
    "launch-config": "ndf.domains.settings.launch_config_cli",
    "loop": "ndf.domains.loop.cli",
    "notify": "ndf.adapters.notify",
    "places": "ndf.domains.places.cli",
    "plan": "ndf.core.plan.cli",
    "progress": "ndf.progress.gate.progress_cli",
    "project": "ndf.domains.project.cli",
    "records": "ndf.domains.records.cli",
    "refactor": "ndf.domains.crossrefactor.cli",
    "relay": "ndf.domains.relay.cli",
    "release-steps": "ndf.domains.release.cli",
    "route": "ndf.core.route",
    "samples": "ndf.domains.samples.cli",
    "self": "ndf.domains.entry.cli",
    "settings": "ndf.domains.settings.cli",
    "statusline": "ndf.domains.statusline.cli",
    "test-slot": "ndf.testing.command",
    "training": "ndf.adapters.training",
    "worker": "ndf.core.worker",
    "worktree": "ndf.domains.worktree.cli",
}
# サブコマンドの `main` へキーワードで渡す、上の層の部品（引数の名前 → `<モジュール>:<属性>`）。サブコマンドのモジュールが
# 依存の向き（`checks/children.json`）で直に読めないものを、すべてのサブコマンドを振り分けるここで組む
PARTS: dict[str, dict[str, str]] = {
    "plan": {"requirement_counts": "ndf.progress.units_criteria:requirement_counts"},
}
# NDF 自身の開発のサブコマンド（使い方の表示に出さない。名前で呼べば動く。#3617 の決定 11）
DEVELOPER_COMMANDS = frozenset({"check", "manifests", "samples"})
# 結果 JSON を出さないサブコマンド（標準出力を置き換えた CLI に渡し、失敗は標準エラーだけに書く。#1959 の `ndf delegate-run`）
NO_RESULT_COMMANDS = frozenset({"delegate-run"})
# ok の結果 JSON をテストで 1 度は確かめるサブコマンド（テストの全体の実行の終わりと、ok の出力を確かめる CI のジョブが使う）
RESULT_COMMANDS = frozenset(COMMANDS) - NO_RESULT_COMMANDS
# モジュールのパス → サブコマンドの名前（`tool_of` の引き。2 つの名前が同じモジュールを指すときは表の先の名前）
_TOOL_OF: dict[str, str] = {path: name for name, path in reversed(COMMANDS.items())}


def tool_of(module: str) -> str:
    """モジュールのパス（サブコマンドのモジュールの `__name__`）からサブコマンドの名前を求める。

    サブコマンドの結果 JSON の `tool` はこの名前にする（各サブコマンドは `TOOL = cli.tool_of(__name__)` で引き、名前を写さない）。
    表に無いモジュールは `LookupError`。
    """
    if module not in _TOOL_OF:
        raise LookupError(f"サブコマンドの表（cli.COMMANDS）に無いモジュール: {module}")
    return _TOOL_OF[module]


# 結果の形を明示する引数（サブコマンドの名前より前にだけ置ける）の使い方の書き方
FORMAT_USAGE = "[--output-format=json|text]"


def _usage(name: str) -> str:
    lines = [f"使い方: {name} {FORMAT_USAGE} <サブコマンド> [引数...]", "サブコマンド:"]
    lines += [f"  {cmd}" for cmd in sorted(COMMANDS) if cmd not in DEVELOPER_COMMANDS]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    fmt, args, bad = _output_format(args)
    result.choose_format(fmt)
    try:
        if bad is not None:
            return _stop(TOOL, "invalid", bad)
        return _run(args)
    except contracts.ContractError as exc:
        # コントラクトの表（停止理由・終了コード）そのものが読めないときは、表を使わずに config_broken を出す
        return result.emit_unchecked(TOOL, "config_broken", f"コントラクトのファイルが読めない: {exc}")
    finally:
        result.choose_format(None)


def _output_format(args: list[str]) -> tuple[str | None, list[str], str | None]:
    """サブコマンドの名前より前の `--output-format` を読む。明示の形（無ければ None）・残りの引数・誤りの文（無ければ None）。

    名前は `claude` の同じ名前の引数とそろえたが、NDF の引数で別の事実なので、`adapters.claude` の定数とは共有しない。"""
    option = "--output-format"
    fmt: str | None = None
    rest = list(args)
    while rest and rest[0].partition("=")[0] == option:
        head = rest.pop(0)
        value = head.partition("=")[2] if "=" in head else (rest.pop(0) if rest else "")
        if value not in result.FORMATS:
            return None, rest, f"{option} の値は {' か '.join(result.FORMATS)}（渡された値: {value or '無し'}）"
        fmt = value
    return fmt, rest, None


def _stop(tool: str, kind: str, detail: str, items: list[dict[str, str]] | None = None) -> int:
    """止まった結果 JSON を出し、その終了コードを返す。"""
    return result.emit(result.stopped(tool, kind, detail, items=items))


def _print_retired(items: list[dict[str, str]]) -> None:
    for item in items:
        print(identity.RETIRED_LINE.format(**item), file=sys.stderr)


def _unknown(ident: identity.PluginIdentity, name: str) -> int:
    print(f"知らないサブコマンド: {name}", file=sys.stderr)
    print(_usage(ident.name), file=sys.stderr)
    return _stop(TOOL, "invalid", f"知らないサブコマンド: {name}")


def _not_prepared(exc: Exception, kind: str, items: list[dict[str, str]]) -> int:
    """状態の保存先を用意できなかった結果を出す。退避の途中か後で失敗しても、それまでに退避した元と先を残す（標準エラーと items の両方）。"""
    _print_retired([item for item in items if "retired_from" in item])
    return _stop(TOOL, kind, f"状態の保存先を用意できない: {exc}", items=items)


def _prepare(ident: identity.PluginIdentity) -> int | None:
    """状態の保存先を用意し、退避した元と先を標準エラーへ書く。用意できなければ止まった結果の終了コード。"""
    try:
        ready = identity.prepare_state_dir(ident)
    except identity.IdentityError as exc:
        return _not_prepared(exc, exc.kind, exc.items())
    except OSError as exc:
        return _not_prepared(exc, "config_broken", [])
    _print_retired(ready.items())
    return None


def _launcher_hint(ident: identity.PluginIdentity, digest: str | None) -> None:
    """入れたランチャーがプラグインのランチャーと違えば、入れ直しの 1 行を標準エラーへ書く（#5214 の決定 3）。"""
    if digest is None:  # ランチャーを通さない起動では確かめのモジュールを読まない
        return
    # 上の層のモジュールは名前で読む（`_call` と同じ。依存の向き: checks/children.json）
    hint = importlib.import_module(ENTRY_MODULE).launcher_hint(ident.root, digest, ident.name, str(ident.manifest["version"]))
    if hint is not None:
        print(hint, file=sys.stderr)


def _run(args: list[str]) -> int:
    # ランチャーが渡す値は読んだ直後に自分の環境から外す（子の ndf へ引き継がない）
    digest = os.environ.pop(LAUNCHER_DIGEST_ENV, None)
    try:
        ident = identity.load()
    except identity.IdentityError as exc:
        return _stop(TOOL, "config_broken", str(exc))
    _launcher_hint(ident, digest)
    if args == ["--version"]:
        print(f"{ident.name} {ident.manifest['version']}")
        return 0
    if not args or args[0] in ("-h", "--help"):
        print(_usage(ident.name))
        return 0
    module = COMMANDS.get(args[0])
    if module is None:
        return _unknown(ident, args[0])
    stopped = None if args[0] in UNPREPARED else _prepare(ident)
    if stopped is not None:
        return stopped
    return _call(args[0], module, args[1:], ident)


def _wired_parts(name: str) -> dict[str, object]:
    """`PARTS` の、サブコマンド `name` へ渡す部品。"""
    found = {key: path.partition(":") for key, path in (PARTS[name] if name in PARTS else {}).items()}
    return {key: getattr(importlib.import_module(module), attr) for key, (module, _, attr) in found.items()}


def _call(name: str, module: str, argv: list[str], ident: identity.PluginIdentity | None = None) -> int:
    """サブコマンドの `main` を呼ぶ。結果 JSON を出さずに抜けた例外と使い方の誤りも、結果 JSON にして返す。

    状態の保存先を用意しないサブコマンド（`UNPREPARED`）には、入口で読んだ `ident` を渡す（`plugin.json` を読み直させない）。
    """
    given = {"ident": ident} if ident is not None and name in UNPREPARED else {}
    try:
        return importlib.import_module(module).main(argv, **_wired_parts(name), **given)
    except SystemExit as exc:
        if exc.code != ARGPARSE_USAGE_EXIT:
            raise
        return _stop(name, "invalid", f"{name} の引数の誤り（使い方は標準エラーに出した）")
    except contracts.ContractError:
        raise
    except internal.InternalError as exc:  # 内部データの形が違う・種類が無い・新しいバージョン（種類は例外が持つ）
        return _stop(name, exc.kind, str(exc))
    except Exception as exc:  # サブコマンドが捕まえない例外も結果 JSON（stopped/unknown）で終える
        log.exception("サブコマンドが捕まえない例外で止まった: %s", name)
        return _stop(name, "unknown", f"{name} が捕まえない例外で止まった: {type(exc).__name__}: {exc}")
