"""環境変数を値ごと並べる呼び出しの guard（#6219）。

`env` の出力を名前の前方一致で絞る・`docker inspect` の `.Config.Env` を awk で絞るといった呼び出しで、絞り込みを誤ると
秘密の値が会話の記録に残る。値を出す必要が無い呼び出しなので、並べる形そのものを止め、名前だけを出す形を返す。

- 止めるのは、引数の無い `env`・`printenv`・`export`（`export -p`）・`declare`（`declare -x`。`typeset` も同じ）、
  `docker inspect`（書式なしか、書式が `.Config.Env`・`.Config` の全体・`.` の全体を出す）、`docker compose config`
  （名前の一覧だけを出すオプションを除く）、`/proc/<pid>/environ` を読む呼び出し
- ラッパー（`timeout` など）の後ろ、コマンド置換の中、`bash -c` 系・`eval`・`ssh`・`docker exec` の中も見る
- パイプラインの後ろのステージに値を落とす `cut -d= -f1` があれば通す。`env NAME=値 コマンド`・`env -u NAME コマンド` は
  コマンドを起動するだけなので通す。`printenv NAME` のように 1 つの名前を指す形も通す
- 止めた理由の文には、呼び出しの字面を入れない（`env NAME=値` の値を会話と記録へ写さない）
"""

from __future__ import annotations

import os
import re
import shlex
from typing import Any, Optional

from ndf.domains.hooks.context import _INNER_DEPTH, _command, _inner_scripts, _redirect, shell_tree, wrapper_options
from ndf.domains.hooks.verdict import Verdict, deny

_HELP = (
    '名前だけなら compgen -e か env | cut -d= -f1、1 つの変数の有無なら test -n "${NAME:+x}" && echo set、'
    "コンテナの変数の名前なら docker inspect --format '{{range .Config.Env}}{{println (index (split . \"=\") 0)}}{{end}}' <コンテナ> を使う"
)
_ENVIRON = re.compile(r"/proc/[^/\s]+/environ\b")
# docker inspect の書式のうち、環境変数を値ごと出すもの（`.Config.Env`・`.Config` の全体・`.` の全体・`json` の書式）
_LEAKING_FORMAT = re.compile(r"\.Config\.Env|\.Config\s*}}|(?:^|[\s{(])\.\s*[})]|^\s*json\s*$")
# `.Config.Env` の各行から `=` の前（名前）だけを取る書式（止めた文が勧める形）
_NAMES_ONLY_FORMAT = re.compile(r'index\s*\(\s*split\s+\.\s+"="\s*\)\s*0')
# docker の全体のオプションのうち値を取るもの
_DOCKER_VALUES = frozenset("-c --context -H --host --config -l --log-level --tlscacert --tlscert --tlskey".split())
# docker compose のオプションのうち値を取るもの
_COMPOSE_VALUES = frozenset("-f --file -p --project-name --env-file --profile --project-directory --ansi --progress --parallel".split())
# docker compose config の、名前の一覧だけを出すオプション
_COMPOSE_NAMES_ONLY = frozenset("--services --volumes --images --profiles --networks --hash -q --quiet".split())
# docker exec のオプションのうち値を取るもの
_EXEC_VALUES = frozenset("-e --env --env-file -u --user -w --workdir --detach-keys".split())
_EXEC_SHORT_VALUES = "euw"
# ssh の値を取る短いオプション
_SSH_VALUES = "BbcDEeFIiJLlmOopQRSWw"
# docker inspect の書式のオプション（`--format 値`・`--format=値`・`-f 値`・`-f値`）
_FORMAT_OPTION = re.compile(r"--format(?:=(?P<long>.*))?|-f(?P<short>.+)?", re.DOTALL)
# `export`・`declare`・`typeset` の文の先頭の語と、名前を持たないときに並べる形の名前
_DECLARATIONS = {"export": "export -p", "declare": "declare -x", "typeset": "declare -x"}


def dump_form(text: str, depth: int = 0) -> Optional[str]:
    """シェルの文のうち、環境変数を値ごと並べる最初の形の名前（固定の字面）。無ければ None。"""
    stack = [shell_tree(text).root_node]
    while stack:
        node = stack.pop()
        found = _command_listing(node, depth) if node.type == "command" else _declaration(node)
        if found:
            return found
        stack.extend(reversed(node.children))
    return None


def _declaration(node: Any) -> Optional[str]:
    """名前を持たない `export`・`declare`・`typeset`（`-f`・`-F` で関数を並べる形を除く）なら、その形の名前。"""
    if node.type != "declaration_command" or not node.children or node.children[0].type not in _DECLARATIONS:
        return None
    args = [child.text.decode("utf-8") for child in node.children[1:]]
    if not all(arg.startswith("-") and "f" not in arg.lower() for arg in args) or _dropped(node):
        return None
    return _DECLARATIONS[node.children[0].type]


def _command_listing(node: Any, depth: int) -> Optional[str]:
    cmd = _command(node)
    form = _form(cmd) or _environ(cmd, node)
    if form and not _dropped(node):
        return form
    if depth >= _INNER_DEPTH:
        return None
    for script in _inner_scripts(cmd) + _nested_scripts(cmd.body_argv):
        found = dump_form(script, depth + 1)
        if found:
            return found
    return None


def _form(cmd: Any) -> Optional[str]:
    """単純なコマンド 1 つが並べる形の名前。並べなければ None。"""
    body, _, applied = wrapper_options(cmd.argv, cmd.source)
    if not body:
        # 最後のラッパーが env で、起動するコマンドが無い（`env -S` はコマンドを文字列で渡す形なので外す）
        last = max((i for i, (_, flag, _) in enumerate(applied) if not flag), default=None)
        tail = applied[last:] if last is not None else []
        split = any(flag in ("-S", "--split-string") for _, flag, _ in tail)
        return "env" if tail and tail[0][0] == "env" and not split else None
    name, args = os.path.basename(body[0]), list(body[1:])
    names = [arg for arg in args if not arg.startswith("-")]
    if name == "printenv" and not names:
        return "printenv"
    if name == "docker":
        return _docker(args)
    if name == "docker-compose":
        return _compose_config(["compose", *args])
    return None


def _docker(args: list[str]) -> Optional[str]:
    sub = _skip_options(args, _DOCKER_VALUES)
    if sub[:1] == ["container"]:
        sub = sub[1:]
    if sub[:1] == ["inspect"]:
        return "docker inspect" if _inspect_leaks(sub[1:]) else None
    return _compose_config(sub)


def _compose_config(sub: list[str]) -> Optional[str]:
    if sub[:1] != ["compose"]:
        return None
    rest = _skip_options(sub[1:], _COMPOSE_VALUES)
    if rest[:1] == ["config"] and not _COMPOSE_NAMES_ONLY.intersection(rest[1:]):
        return "docker compose config"
    return None


def _skip_options(args: list[str], values: frozenset[str]) -> list[str]:
    """先頭のオプション（`values` は次の語を値に取る）を外した残り。"""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in values else 1
    return args[i:]


def _inspect_leaks(args: list[str]) -> bool:
    """docker inspect の引数の書式が環境変数を値ごと出すか（書式が無ければ全体を出す）。"""
    formats = []
    for i, arg in enumerate(args):
        m = _FORMAT_OPTION.fullmatch(arg)
        if m is not None:
            inline = m.group("long") if m.group("long") is not None else m.group("short")
            formats.append(inline if inline is not None else (args[i + 1] if i + 1 < len(args) else ""))
    return not formats or any(_LEAKING_FORMAT.search(text) and not _NAMES_ONLY_FORMAT.search(text) for text in formats)


def _environ(cmd: Any, node: Any) -> Optional[str]:
    """`/proc/<pid>/environ` を引数かリダイレクトの先に持てば、その形の名前。"""
    stage = node.parent if node.parent is not None and node.parent.type == "redirected_statement" else node
    targets = [_redirect(child).target for child in stage.children if child.type == "file_redirect"]
    return "/proc/<pid>/environ" if any(_ENVIRON.search(word) for word in [*cmd.argv, *targets]) else None


def _dropped(node: Any) -> bool:
    """パイプラインの後ろのステージに、値を落とす `cut -d= -f1` があるか。"""
    stage = node.parent if node.parent is not None and node.parent.type == "redirected_statement" else node
    pipeline = stage.parent
    if pipeline is None or pipeline.type != "pipeline":
        return False
    later = pipeline.children[pipeline.children.index(stage) + 1 :]
    for part in later:
        found = part if part.type == "command" else next((c for c in part.children if c.type == "command"), None)
        if found is not None and _drops_values(_command(found).body_argv):
            return True
    return False


def _drops_values(argv: tuple[str, ...]) -> bool:
    """`cut` の区切りが `=` で、取る欄が 1 つ目だけか。"""
    if not argv or os.path.basename(argv[0]) != "cut":
        return False
    options = _cut_options(list(argv[1:]))
    return options.get("d") == "=" and options.get("f") == "1"


def _cut_options(args: list[str]) -> dict[str, str]:
    longs = {"--delimiter": "d", "--fields": "f"}
    got: dict[str, str] = {}
    i = 0
    while i < len(args):
        arg = args[i]
        name, eq, value = arg.partition("=")
        if name in longs:
            got[longs[name]] = value if eq else (args[i + 1] if i + 1 < len(args) else "")
            i += 1 if eq else 2
            continue
        if arg[:2] in ("-d", "-f"):
            got[arg[1]] = arg[2:] or (args[i + 1] if i + 1 < len(args) else "")
            i += 1 if arg[2:] else 2
            continue
        i += 1
    return got


def _nested_scripts(argv: tuple[str, ...]) -> list[str]:
    """`ssh` の遠くで打つ文と、`docker exec` でコンテナの中で打つ文。無ければ空。"""
    if not argv:
        return []
    name = os.path.basename(argv[0])
    if name == "ssh":
        return _ssh(list(argv[1:]))
    if name == "docker":
        sub = _skip_options(list(argv[1:]), _DOCKER_VALUES)
        if sub[:1] == ["container"]:
            sub = sub[1:]
        if sub[:1] == ["exec"]:
            return _exec(sub[1:])
    return []


def _ssh(args: list[str]) -> list[str]:
    i = 0
    while i < len(args) and args[i].startswith("-"):
        word = args[i]
        i += 1
        if word == "--":
            break
        takes = next((j for j, ch in enumerate(word[1:], start=1) if ch in _SSH_VALUES), None)
        if takes is not None and takes == len(word) - 1:
            i += 1
    rest = args[i + 1 :]
    return [" ".join(rest)] if rest else []


def _exec(args: list[str]) -> list[str]:
    i = 0
    while i < len(args) and args[i].startswith("-"):
        word = args[i]
        i += 1
        if word in _EXEC_VALUES or (not word.startswith("--") and word[-1] in _EXEC_SHORT_VALUES):
            i += 1
    rest = args[i + 1 :]
    return [shlex.join(rest)] if rest else []


def check(ctx, svc) -> Verdict | None:
    form = dump_form(ctx.command)
    if form is None:
        return None
    return deny(f"環境変数を値ごと並べる呼び出し（{form}）を止めた。値が会話の記録に残り、秘密なら作り直しが必要になるため。{_HELP}")
