"""段階の行の守り（`guard`）が `block` の利用者と、子どものセッション（設定 `kids.stage`。#7510）の、外へ出る操作を止め、許す人に問う guard（#6703）。

ミッションのセッション（`NDF_MISSION_SESSION`）でも、子どもの会話では止める。ほかの利用者はこれまでどおり止めない。
止める操作の表は `contracts/beginner/outbound.json`、段階の行は `contracts/beginner/stages.json` にあり、段階の名前では分岐しない。
止めた操作ごとに守りの質問（`ndf-ask:guard`）を 1 つ残し、許されたら、同じ所でもう一度打った同じ操作を 1 回だけ通す。
字面だけで判定するので境界ではない（スクリプトの中の操作は見えない）。本当の境界は、会話を動かす環境が持つ。
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Optional

from ndf import place_paths
from ndf.adapters import git_layout, git_parse
from ndf.core import settings
from ndf.domains.ask import beginner_stage, files, kids, permit
from ndf.domains.hooks import tables
from ndf.domains.hooks.context import ShellCommand, shell_value
from ndf.domains.hooks.verdict import Verdict, deny

BLOCK = "block"
# 利用者のリポジトリを指すリモートの名前を持つ設定
REMOTE = "worktree.remote"
WAIT = (
    "利用者の段階では、外へ出る操作（{kinds}）を既定で止める。許す人への質問 {ident} を出してある。"
    "`ndf ask wait {ident}` を Bash の run_in_background で打って回答を待ち、許されたら同じ操作をそのままもう一度打つ（1 回だけ通る）。"
    "質問に自分で回答せず、別のコマンドで同じことをしない。待つ間は、ほかの作業を進める"
)
REFUSED = "許す人が、この操作（{kinds}）を許さなかった（質問 {ident} の回答: {said}）。この操作をせずに、別の進め方を選ぶ"


def check(ctx, svc) -> Optional[Verdict]:
    if svc.decided:  # 前の guard が止めた操作は問わない
        return None
    cwd = Path(ctx.cwd)
    opened = settings.opened_from(cwd, ctx.env)
    stage = beginner_stage.stage_row(opened, in_hook=True)
    audience = kids.audience_of(opened, permit.SOURCE)
    if audience is None and (ctx.env.get("NDF_MISSION_SESSION") or stage is None or stage["guard"] != BLOCK):
        return None
    table = tables.load("beginner/outbound.json")
    if ctx.tool == "Bash":
        hits = _command_hits(ctx.shell.waits, table, opened.resolve(REMOTE).value, cwd)
    else:
        hits = [(row, ctx.tool) for row in table["tools"] if re.fullmatch(row["name"], ctx.tool)]
    if not hits:
        return None
    kinds = tuple(dict.fromkeys(table["kinds"][row["kind"]] for row, _ in hits))
    typed = json.dumps(ctx.tool_input, ensure_ascii=False, sort_keys=True)
    op = permit.stopped_operation(kinds, _text_to_show(ctx, hits, typed), str(cwd), ctx.tool, ctx.command or typed)
    repo = opened.main if opened.main is not None else cwd
    return _judge_operation(svc.state_dir / place_paths.rel("ndf-ask"), op, repo, ctx.session_id, audience)


def _judge_operation(folder: Path, op: permit.Operation, repo: Path, session: str, audience: Optional[str]) -> Optional[Verdict]:
    """許しがあれば使って通し、無ければ止める。まだ問うていないか、前の会話で許されなかった操作は、質問を残す。"""
    question = permit.unspent_question(folder, op)
    if question is not None and permit.is_permitted(question) and permit.spend_permit(folder, question["id"]):
        return None
    kinds = "・".join(op.kinds)
    if (
        question is not None
        and question["state"] == files.ANSWERED
        and not permit.is_permitted(question)
        and question["session"] == session
    ):
        return deny(REFUSED.format(kinds=kinds, ident=question["id"], said=files.said(question["answer"])))
    if question is None or question["state"] == files.ANSWERED:
        question = permit.open_permit_question(folder, op, repo, session, audience)
    return deny(WAIT.format(kinds=kinds, ident=question["id"]))


def _text_to_show(ctx, hits: list[tuple[dict[str, Any], str]], typed: str) -> str:
    """許す人に見せる文。秘密の値を引数に持ちうる操作は、当たった語だけを見せる。"""
    if any(row.get("secret") for row, _ in hits):
        return f"{' / '.join(words for _, words in hits)}（引数は秘密の値を含みうるので載せていない）"
    return ctx.command or f"{ctx.tool} {typed}"


def _command_hits(commands: tuple[ShellCommand, ...], table: dict[str, Any], remote: str, cwd: Path) -> list[tuple[dict[str, Any], str]]:
    """表に当たった（行, 当たった語）。"""
    hits = []
    for cmd in commands:
        words = _without_runner([shell_value(text) for text in cmd.body_source], table["runners"])
        if not words:
            continue
        words = [os.path.basename(words[0]), *words[1:]]
        for row in table["bash"]:
            found = _match(words, row, table["valued"])
            if found is not None and _args_match(found[1], row, remote, cwd):
                hits.append((row, found[0]))
    return hits


def _without_runner(words: list[str], runners: list[list[str]]) -> list[str]:
    """後ろのコマンドを動かすだけの語（`npx`・`python3 -m` など）と、そのオプションを外した語。"""
    for runner in runners:
        if words[: len(runner)] == runner:
            rest = words[len(runner) :]
            while rest and rest[0].startswith("-"):
                rest = rest[1:]
            return _without_runner(rest, runners)
    return words


def _match(words: list[str], row: dict[str, Any], valued: list[str]) -> Optional[tuple[str, list[str]]]:
    """先頭の語が行の `words` に当たれば（当たった語, 残りの引数）。コマンドの名前の直後のオプション（`git -C <場所>`）は捨てる。"""
    rest, hit, args = list(words), [], []
    for want in row["words"]:
        while rest and rest[0].startswith("-"):
            taken = rest[: 2 if rest[0] in valued else 1]
            rest = rest[len(taken) :]
            args += taken if len(hit) > 1 else []
        if not rest or re.fullmatch(want, rest[0]) is None:
            return None
        hit.append(rest.pop(0))
    return " ".join(hit), [*args, *rest]


def _args_match(args: list[str], row: dict[str, Any], remote: str, cwd: Path) -> bool:
    text = f" {' '.join(args)} "
    if "with" in row and re.search(row["with"].replace("{own_remote}", re.escape(remote)), text, re.DOTALL) is None:
        return False
    if "without" not in row:
        return True
    pattern = row["without"]
    if "{own}" in pattern:
        own = _own_repo(cwd, remote)
        pattern = pattern.replace("{own}", re.escape(own) if own is not None else "(?!)")
    return re.search(pattern, text, re.DOTALL) is None


def _own_repo(cwd: Path, remote: str) -> Optional[str]:
    """`cwd` を含むリポジトリのリモート `remote` の `<所有者>/<名前>`（git を起動しない）。求められなければ None。"""
    root = next((b for b in (cwd, *cwd.parents) if (b / ".git").exists()), None)
    layout = git_layout.layout_of(root) if root is not None else None
    if layout is None:
        return None
    section = rf'\[remote "{re.escape(remote)}"\][^\[]*?\burl\s*=\s*(\S+)'
    found = re.search(section, (layout.common / "config").read_text(encoding="utf-8"))
    return git_parse.repo_of_url(found.group(1)) if found is not None else None
