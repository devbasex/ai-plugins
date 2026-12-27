"""現状固定: `spec_render.args_schema` が引数の木から作る JSON Schema（#6382 のリファクタリングの前に固定する）と、
`spec_render.page_commands` が引数 1 つを書く文（#7444 のリファクタリングの前に固定する）。"""

from __future__ import annotations

import pytest
from ndf.checks.spec_args import Arg, ArgTree
from ndf.checks.spec_model import INTERNAL, CommandSpec, SpecModel
from ndf.checks.spec_render import args_schema, page_commands


def _arg(name: str, **kw) -> Arg:
    return Arg(name=name, positional=False, type="str", required=kw.pop("required", False), **kw)


def _command(tree: ArgTree) -> CommandSpec:
    return CommandSpec(name="demo", module="ndf.demo", args=tree, extracted=True, manual=False, result_schema=None, surface="")


def test_a_tree_without_subcommands_has_one_branch_without_subcommand_or_required():
    got = args_schema(_command(ArgTree(options=(_arg("x"),))))
    assert got == {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "schemas/io/demo.args.schema.json",
        "title": "ndf demo の引数",
        "description": "ndf demo が受ける引数。キーは引数の名前（オプションは -- の名前、位置引数は名前）。規約の生成が作り、手で直さない",
        "oneOf": [{"type": "object", "additionalProperties": False, "properties": {"x": {"type": "str"}}}],
    }


def test_each_kind_of_dependency_is_written_on_the_branch_of_its_subcommand():
    top = (_arg("all", required=True),)
    one = (
        _arg("a", requires=("b",)),
        _arg("b", excludes=("c",)),
        _arg("c", one_of=("c", "d")),
        _arg("d", one_of=("c", "d")),
    )
    two = (_arg("e", one_of=("e", "f")), _arg("f", one_of=("e", "f")), _arg("g", one_of=("g", "h")), _arg("h", one_of=("g", "h")))
    got = args_schema(_command(ArgTree(options=top, subcommands={"one": ArgTree(options=one), "two": ArgTree(options=two)})))
    sub = {"description": "下位の命令（入れ子は空白でつなぐ）"}
    one_branch = {
        "type": "object",
        "additionalProperties": False,
        "properties": {"subcommand": {"const": "one", **sub}, **{n: {"type": "str"} for n in ("all", "a", "b", "c", "d")}},
        "required": ["subcommand", "all"],
        "dependentRequired": {"a": ["b"]},
        "dependentSchemas": {"b": {"not": {"anyOf": [{"required": ["c"]}]}}},
        "oneOf": [{"required": ["c"]}, {"required": ["d"]}],
    }
    two_branch = {
        "type": "object",
        "additionalProperties": False,
        "properties": {"subcommand": {"const": "two", **sub}, **{n: {"type": "str"} for n in ("all", "e", "f", "g", "h")}},
        "required": ["subcommand", "all"],
        "allOf": [{"oneOf": [{"required": ["e"]}, {"required": ["f"]}]}, {"oneOf": [{"required": ["g"]}, {"required": ["h"]}]}],
    }
    assert got["oneOf"] == [one_branch, two_branch]
    # 生成物の JSON の字面はキーの順で決まるので、順も固定する
    assert [list(b) for b in got["oneOf"]] == [list(one_branch), list(two_branch)]


@pytest.mark.parametrize(
    ("arg", "said"),
    [
        (_arg("--x"), "`--x`（str・任意）"),
        (_arg("--x", required=True, help="説明"), "`--x`（str・必須）: 説明"),
        (_arg("--x", aliases=("-x", "-y")), "`--x（-x・-y）`（str・任意）"),
        (_arg("--x", items="str"), "`--x`（array of str・任意）"),
        (_arg("--x", items="str", repeated=True), "`--x`（array of array of str・任意）"),
        (_arg("--x", required=True, one_of=("--x", "--y")), "`--x`（str・`--y` とどちらか一方が必須）"),
        (_arg("--x", one_of=("--x", "--y", "--z")), "`--x`（str・`--y`・`--z` と合わせてどれか 1 つが必須）"),
        (_arg("--x", one_of=("--x",)), "`--x`（str・任意）"),
        (_arg("--x", excludes=("--y", "--z")), "`--x`（str・任意・`--y`・`--z` と一緒に指定しない）"),
        (_arg("--x", default=0), "`--x`（str・任意・既定 `0`）"),
        (_arg("--x", choices=("a", "b")), "`--x`（str・任意・値 `a`・`b`）"),
        (
            Arg("x", True, "str", True, "a", ("a", "b"), "説明", excludes=("--y",)),
            '`x`（str・必須・位置・`--y` と一緒に指定しない・既定 `"a"`・値 `a`・`b`）: 説明',
        ),
    ],
)
def test_the_commands_page_says_each_part_of_an_argument(arg: Arg, said: str):
    command = CommandSpec("demo", "ndf.demo", ArgTree(options=(arg,)), True, False, None, INTERNAL)
    model = SpecModel((), (command,), (), (), {}, (), (), (), (), (), (), (), (), ())
    row = next(line for line in page_commands(model).splitlines() if line.startswith("| `ndf demo`"))
    assert row == f"| `ndf demo` | {said} |"
