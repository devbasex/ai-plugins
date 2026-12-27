"""AI の指示に載せる差分。マージで作り直すファイル（設定の `workflow.regenerate`）の中身を省き、大きすぎる指示は AI を呼ぶ前に止める（#7434）。

見分けの工程（`need_review`）・レビューの工程（`reviews`）・文書の簡易レビュー（`doc_review`）が使う。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import NamedTuple

from ndf.adapters.git import Git
from ndf.contracts import limits
from ndf.domains.records.mvv_material_decide import DiffError, unquote_path
from ndf.domains.run import regenerate
from ndf.domains.run.docs import changed_files
from ndf.domains.run.flow import Job
from ndf.domains.run.outside import Failed

# 指示の大きさの上限（バイト数）の方針
PROMPT_LIMIT = "run.review-prompt"
# 省いた生成物と、大きいファイルを挙げる件数の上限
LISTED = 10


class _Lines(NamedTuple):
    """1 つのファイルの、追加した行数と削除した行数（バイナリは 0 と 0）。"""

    path: str
    plus: int
    minus: int


def job_diff(job: Job, only: Sequence[str] = ()) -> str:
    """指示に載せる、この Issue の変更の差分。`only` があればそのパスだけにする。"""
    return diff_since(job, job.changed_since(), only)


def diff_since(job: Job, since: str, only: Sequence[str] = ()) -> str:
    """指示に載せる、`since` から作業場所までの差分。生成物は中身の代わりに、数と行数と主なパスを載せる。ほかのファイルは全文を載せる。"""
    git = Git(job.tree)
    git.run("add", "-A")
    files = only or changed_files(git, since)
    kept = regenerate.without_generated(job, files)
    made = set(files) - set(kept)
    # 1 つも残らなければ git を呼ばない（パスを渡さない git diff は、全部のファイルの差分を返す）
    shown = job.worktree_diff(kept if made else only, since) if kept else ""
    return f"{_made_note(git, since, made)}{shown}" if made else shown


def _made_note(git: Git, since: str, made: set[str]) -> str:
    """中身を省いた生成物 `made` の、数と行数と主なパス。`- ` で始まる行は、見分け直しの判定（`docs.changes_hash`）にも入る。"""
    raw = git.run("diff", "--staged", "--numstat", "--no-renames", "-z", since)
    rows = sorted((r for r in map(_numstat_row, raw.split("\0")[:-1]) if r.path in made), key=lambda r: (-(r.plus + r.minus), r.path))
    listed = "\n".join(f"- {r.path}（+{r.plus:,} 行・-{r.minus:,} 行）" for r in rows[:LISTED])
    return (
        "（コマンドで作り直す生成物の差分は、中身を省いた。中身を確かめるときだけ、ファイルを Read で読む）\n"
        f"- 省いた生成物: {len(rows):,} ファイル（+{sum(r.plus for r in rows):,} 行・-{sum(r.minus for r in rows):,} 行）。"
        f"増減の大きい順に {min(len(rows), LISTED)} 件:\n{listed}\n\n"
    )


def _numstat_row(row: str) -> _Lines:
    """`git diff --numstat -z` の 1 件。"""
    plus, minus, path = row.split("\t", 2)
    return _Lines(path, 0, 0) if plus == "-" else _Lines(path, int(plus), int(minus))


def prompt_fits(prompt: str) -> bool:
    """差分を載せた指示が上限（`PROMPT_LIMIT`）に収まるか。"""
    return len(prompt.encode()) <= int(limits.value(PROMPT_LIMIT, "count"))


def check_fits(prompt: str, diff: str) -> None:
    """差分を載せた指示 `prompt` が上限（`PROMPT_LIMIT`）を超えたら、AI を呼ばずに `Failed` で止まる（#6922）。`diff` は指示に載せた差分。

    直しの AI に渡しても差分は小さくならないので、`log` を持たせずに人へ返す。"""
    if not prompt_fits(prompt):
        size, most = len(prompt.encode()), int(limits.value(PROMPT_LIMIT, "count"))
        raise Failed(
            f"AI への指示が {size:,} バイト（うち差分が {len(diff.encode()):,} バイト）で、モデルが読める量を超えそうなので"
            f"（上限 {most:,} バイト）、AI を呼ばずに止まった。Issue を分けるか、作業場所の差分から不要な変更を除くか、"
            f"コマンドで作り直せるファイルなら設定の workflow.regenerate に足して、もう一度実行する。差分の大きいファイル:\n{_largest(diff)}"
        )


def _largest(diff: str) -> str:
    """差分 `diff` の中で大きいファイルと、その差分のバイト数。"""
    parts = re.split(r"^diff --git ", diff, flags=re.MULTILINE)[1:]  # 中身の行は空白・+・- で始まるので、見出しだけに当たる
    sizes = sorted(((len(p.encode()), _shown_path(p.partition("\n")[0])) for p in parts), reverse=True)
    return "\n".join(f"- {path}（{size:,} バイト）" for size, path in sizes[:LISTED])


def _shown_path(header: str) -> str:
    """`diff --git` の後ろの `a/<パス> b/<パス>` の、変更後のパス。git が引用符で囲んで 8 進で書いた日本語などは元の字へ戻す。"""
    if not header.endswith('"'):
        return header.rpartition(" b/")[2]
    quoted = header.rpartition(' "b/')[2]
    try:
        return unquote_path(f'"{quoted}')
    except DiffError:  # UTF-8 でない名前。停止理由の文なので、git の書いた形のまま挙げる
        return quoted[:-1]
