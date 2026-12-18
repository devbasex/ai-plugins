"""現状固定: `spec_render.args_schema` が引数の木から作る JSON Schema（#6382 のリファクタリングの前に固定する）。"""

from __future__ import annotations

from ndf.checks.spec_args import Arg, ArgTree
from ndf.checks.spec_model import CommandSpec
from ndf.checks.spec_render import args_schema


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
