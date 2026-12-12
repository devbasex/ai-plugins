"""公開を取り消されたコミットを設計 PR へ送らない push（`ndf records design push`。#4987）。

承認して公開したコミットがある工程の push のステップ（テンプレートの `push-design`）だけが打つ。送る SHA を最初に 1 回だけ読み、
確かめと push の両方に使う。設計 PR の先頭は取得の出力から読み、その SHA を push の期待値（lease）にする。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Optional

from ndf import cli
from ndf.adapters import git, git_remote, run_log
from ndf.contracts import causes, result

TOOL = cli.tool_of(f"{__package__}.cli")
_FROM_HEAD = "HEAD:"


def _design_tip(g: git.Git, remote: str, ref: str) -> Optional[str]:
    """`remote` の `ref` の先頭を取得して返す。ブランチが無ければ None、取得も照会もできなければ `GitError`。"""
    try:
        return git_remote.fetch_ref(g, remote, ref)
    except git.GitError:
        # 取得の失敗だけでは、ブランチが無いのか通信の失敗かを見分けられない
        if g.remote_head(remote, ref.removeprefix(git.HEADS)) is None:
            return None
        raise


def _unsendable(g: git.Git, sha: str, tip: Optional[str], ref: str, published: Sequence[str]) -> Optional[str]:
    """`sha` を送らない理由の文（送ってよければ None）。"""
    if tip is not None and not g.is_ancestor(tip, sha):
        return f"{ref} の先頭が送るコミットの祖先でないので送らない"
    sent = g.run("rev-list", sha, *([f"^{tip}"] if tip is not None else []))
    withdrawn = sorted(set(published) & set(sent.split()))
    return f"公開を取り消されたコミット {' '.join(withdrawn)} は送らない" if withdrawn else None


def run(g: git.Git, remote: str, refs: Sequence[str], published: Sequence[str]) -> dict[str, Any]:
    """`refs`（`HEAD:<git ref>`。最後が設計 PR）へ、確かめた SHA を 1 回の push で送る。"""
    targets = [ref.removeprefix(_FROM_HEAD) for ref in refs]
    if not all(ref.startswith(f"{_FROM_HEAD}{git.HEADS}") for ref in refs):
        return result.stopped(TOOL, "invalid", f"送る git ref は {_FROM_HEAD}{git.HEADS}<ブランチ> の形で渡す")
    design = targets[-1]
    try:
        sha = g.rev_parse("HEAD")
        tip = _design_tip(g, remote, design)
        refused = _unsendable(g, sha, tip, design, published)
        if refused is not None:
            return result.stopped(TOOL, causes.PUSH_REJECTED, refused)
        lease = f"--force-with-lease={design}:{tip if tip is not None else ''}"
        done = g.attempt("push", "--atomic", lease, "--", remote, *(f"{sha}:{ref}" for ref in targets))
    except git.GitError as exc:
        return result.stopped(TOOL, causes.PUSH_REJECTED, f"確かめられないので送らない: {run_log.redact(git.mask_urls(str(exc)))}")
    if done.returncode != 0:
        return result.stopped(TOOL, causes.PUSH_REJECTED, f"push が拒まれた: {run_log.redact(git.mask_urls(done.stderr.strip()))}")
    return result.result(TOOL, result.OK, f"{sha} を {len(targets)} つの git ref へ送った")
