"""サブコマンドの引数の定義を取り出す（規約の生成の入力。#3518 の決定 3）。

サブコマンドのモジュールを変えずに、`main([])` を argparse が引数を読む呼び出し（`parse_known_args`。`parse_args` も
これを通る）で止め、その時点の parser から引数の木を作る。下位の命令（`_SubParsersAction` の選択肢）を辿り、
下位の命令ごとの引数まで載せる。argparse を使わないサブコマンドは、手書きの引数の表（`manual-args`）の行から木を作る。

argparse には引数の定義を読む公開の API が無く、`_actions` と `_SubParsersAction` の内部の属性を読む。Python の
バージョンの上げで属性が変われば `CheckError` で止まり、`tests/checks/test_spec_args.py` も落ちる。
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import io
from dataclasses import dataclass, field, replace
from typing import Any

from ndf.checks.model import CheckError

_SKIPPED = (argparse._HelpAction, argparse._VersionAction, argparse._SubParsersAction)
# 値を 0 個から取れる nargs（位置引数でも省略できる。REMAINDER は残りの引数の配列）
_OPTIONAL_NARGS = ("?", "*", argparse.REMAINDER)
# 値を配列で取る nargs
_ARRAY_NARGS = ("*", "+", argparse.REMAINDER)


@dataclass(frozen=True)
class Arg:
    """引数 1 つ。`name` は位置引数なら dest、オプションなら最も長い `--` の名前。"""

    name: str
    positional: bool
    type: str
    required: bool
    default: Any = None
    choices: tuple[str, ...] | None = None
    help: str = ""
    items: str | None = None
    aliases: tuple[str, ...] = ()
    # オプションが後ろから取る値の語の数（`None` は次のオプションまでの語をすべて）
    takes: int | None = 1
    # 位置引数が残りの語をすべて取る（`nargs=argparse.REMAINDER`）
    remainder: bool = False
    # 繰り返すたびに値の配列を 1 つ足す（`action="append"` と複数の値の `nargs`。値は配列の配列）
    repeated: bool = False
    # この引数を渡すときに一緒に要る引数の名前（action の属性 `ndf_requires`。argparse は引数の依存を表せない）
    requires: tuple[str, ...] = ()
    # この引数を含み、どれか 1 つだけを渡す引数の名前の組（action の属性 `ndf_one_of`。argparse は位置引数とオプションの排他を表せない）
    one_of: tuple[str, ...] = ()
    # この引数を含み、2 つ以上を同時に渡せない引数の名前の組（argparse の `add_mutually_exclusive_group`）
    apart: tuple[str, ...] = ()
    # この引数を渡すときに、どれか 1 つ以上が一緒に要る引数の名前（action の属性 `ndf_requires_any`）
    requires_any: tuple[str, ...] = ()
    # 値が満たす正規表現（action の属性 `ndf_pattern`。argparse の `type` の確かめを規約にも写す）
    pattern: str | None = None


@dataclass(frozen=True)
class ArgTree:
    """1 つの parser（サブコマンドか下位の命令）の引数と、下位の命令の木。"""

    options: tuple[Arg, ...] = ()
    subcommands: dict[str, ArgTree] = field(default_factory=dict)
    # argparse が足す `-h` / `--help` の名前（`add_help=False` の parser と手書きの表は空）。引数としては取り出さない
    help_flags: tuple[str, ...] = ()


class _Captured(Exception):
    """`parse_known_args` に達した parser を運ぶ（`main` の残りを流さない）。"""

    def __init__(self, parser: argparse.ArgumentParser) -> None:
        super().__init__("captured")
        self.parser = parser


def extract(module_path: str) -> ArgTree | None:
    """サブコマンドのモジュールの `main([])` を引数を読む直前で止め、その parser の引数の木を返す。

    parser に達せずに `main` が戻るか、`_Captured` 以外の例外（`SystemExit` を含む）で終われば `None`。
    import できなければ `CheckError`。
    """
    try:
        module = importlib.import_module(module_path)
    except Exception as exc:  # サブコマンドのモジュールの import の失敗を config_broken にする（送出し直す）
        raise CheckError(f"サブコマンドのモジュールを読めない: {module_path}: {type(exc).__name__}: {exc}") from exc
    original = argparse.ArgumentParser.parse_known_args

    def capture(self: argparse.ArgumentParser, *args: Any, **kwargs: Any) -> Any:
        raise _Captured(self)

    argparse.ArgumentParser.parse_known_args = capture  # type: ignore[method-assign]
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            module.main([])
    except _Captured as got:
        return tree_of(got.parser)
    except BaseException:  # noqa: BLE001, NDF401 外部コマンド: parser に達しないサブコマンドは手書きの引数の表へ回す（決定 3）
        return None
    finally:
        argparse.ArgumentParser.parse_known_args = original  # type: ignore[method-assign]
    return None


def tree_of(parser: argparse.ArgumentParser) -> ArgTree:
    """parser の `_actions` を辿り、引数（定義の順）と下位の命令（名前の昇順）の木を作る。"""
    try:
        actions = list(parser._actions)
        groups = _groups(parser)
        options = tuple(
            _with_group(a, groups[id(x)]) if id(x) in groups else a for x, a in ((x, arg_of(x)) for x in actions) if a is not None
        )
        choices = {name: sub for a in actions if isinstance(a, argparse._SubParsersAction) for name, sub in a.choices.items()}
        helps = tuple(s for a in actions if isinstance(a, argparse._HelpAction) for s in a.option_strings)
    except AttributeError as exc:
        raise CheckError(f"argparse の定義を読めない（内部の属性が変わった）: {exc}") from exc
    return ArgTree(options, {name: tree_of(choices[name]) for name in sorted(choices)}, helps)


def _groups(parser: argparse.ArgumentParser) -> dict[int, tuple[bool, tuple[str, ...]]]:
    """action の id から、その action が入る排他のグループ（どれか 1 つが必須か、引数の名前の組）。"""
    out: dict[int, tuple[bool, tuple[str, ...]]] = {}
    for group in parser._mutually_exclusive_groups:
        names = tuple(_name_and_aliases(a)[0] for a in group._group_actions)
        out |= {id(a): (bool(group.required), names) for a in group._group_actions}
    return out


def _with_group(arg: Arg, group: tuple[bool, tuple[str, ...]]) -> Arg:
    """排他のグループを引数に載せる。必須のグループはどれか 1 つだけ（`one_of`）、省けるグループは同時に渡さない（`apart`）。

    `ndf_one_of` で既に組を持つ引数はそのまま（位置引数とオプションの排他など、argparse のグループで表せない組を優先する）。"""
    required, names = group
    if arg.one_of:
        return arg
    return replace(arg, one_of=names) if required else replace(arg, apart=names)


def _type_word(action: argparse.Action) -> str:
    """値の型の語（JSON Schema の type）。"""
    if isinstance(action, (argparse._StoreTrueAction, argparse._StoreFalseAction, argparse.BooleanOptionalAction)):
        return "boolean"
    if isinstance(action, argparse._CountAction) or action.type is int:
        return "integer"
    return "number" if action.type is float else "string"


def _is_array(action: argparse.Action) -> bool:
    return (
        isinstance(action, (argparse._AppendAction, argparse._ExtendAction))
        or action.nargs in _ARRAY_NARGS
        or isinstance(action.nargs, int)
    )


def _is_repeated(action: argparse.Action) -> bool:
    """繰り返しごとに値の配列を取る（`action="append"` で `nargs` が `*`・`+`・数）。値は 1 回分の配列の配列になる。"""
    return isinstance(action, argparse._AppendAction) and (action.nargs in ("*", "+") or isinstance(action.nargs, int))


def _takes(action: argparse.Action, word: str) -> int | None:
    """オプションが後ろから取る値の語の数。真偽の旗と数える旗は 0、`nargs` が数ならその数、可変なら `None`。"""
    if word == "boolean" or isinstance(action, argparse._CountAction) or action.nargs == 0:
        return 0
    if isinstance(action.nargs, int):
        return action.nargs
    return None if action.nargs in _ARRAY_NARGS else 1


def _default(action: argparse.Action) -> Any:
    """既定値。値が無い・真偽の旗の既定（store_true の偽など）は `None`。"""
    value = action.default
    flag_default = isinstance(action, (argparse._StoreTrueAction, argparse._StoreFalseAction))
    if value is None or value is argparse.SUPPRESS or flag_default:
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)) and value and all(isinstance(v, (str, int, float, bool)) for v in value):
        return list(value)
    return None if isinstance(value, (list, tuple)) else str(value)


def _name_and_aliases(action: argparse.Action) -> tuple[str, tuple[str, ...]]:
    """名前と別名。位置引数は dest で別名を持たず、オプションは最も長い `--` の名前（無ければ最初の名前）で残りが別名。"""
    if not action.option_strings:
        return action.dest, ()
    longs = [o for o in action.option_strings if o.startswith("--")]
    name = max(longs, key=len) if longs else action.option_strings[0]
    return name, tuple(o for o in action.option_strings if o != name)


def arg_of(action: argparse.Action) -> Arg | None:
    """1 つの action を `Arg` にする。help・version・下位の命令の action は `None`。"""
    if isinstance(action, _SKIPPED):
        return None
    positional = not action.option_strings
    name, aliases = _name_and_aliases(action)
    word = _type_word(action)
    array = _is_array(action) and word != "boolean"
    required = bool(action.required) if not positional else action.nargs not in _OPTIONAL_NARGS
    choices = tuple(str(c) for c in action.choices) if action.choices is not None else None
    help_text = "" if action.help in (None, argparse.SUPPRESS) else str(action.help)
    return Arg(
        name=name,
        positional=positional,
        type="array" if array else word,
        required=required,
        default=_default(action),
        choices=choices,
        help=help_text,
        items=word if array else None,
        aliases=aliases,
        takes=_takes(action, word),
        remainder=positional and action.nargs == argparse.REMAINDER,
        repeated=array and _is_repeated(action),
        requires=tuple(getattr(action, "ndf_requires", ())),
        requires_any=tuple(getattr(action, "ndf_requires_any", ())),
        pattern=getattr(action, "ndf_pattern", None),
        one_of=tuple(getattr(action, "ndf_one_of", ())),
    )


def from_manual(rows: list[dict[str, Any]]) -> ArgTree:
    """手書きの引数の表（`manual-args`）の、1 つのサブコマンドの行（呼び方ごとに 1 行）から引数の木を作る。

    行の列 `path` は下位の命令の道（無ければサブコマンドそのもの）、列 `args` は `<名前>:<型>:<required か optional>:<説明>`
    の並び（型は JSON Schema の type）。
    """
    top: tuple[Arg, ...] = ()
    subs: dict[str, ArgTree] = {}
    for row in rows:
        args = tuple(_manual_arg(spec) for spec in (row["args"] if "args" in row else []))
        if "path" in row:
            subs[row["path"]] = ArgTree(args)
        else:
            top = args
    return ArgTree(top, dict(sorted(subs.items())))


def _manual_arg(spec: str) -> Arg:
    name, kind, need, help_text = spec.split(":", 3)
    takes = 0 if kind == "boolean" else 1
    return Arg(name=name, positional=not name.startswith("-"), type=kind, required=need == "required", help=help_text, takes=takes)
