"""人だけが回答する承認の資料を書く AI へ渡す材料を、Issue と PR の番号から集める（#7658）。AI は呼ばず、判断もしない。

読めない項目は、読めなかった理由を書いて続ける。材料が 1 つ欠けても、承認の質問を人へ出せるようにするためである。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ndf.adapters import ci, github, github_queue
from ndf.domains.run.issue_trail import lf

# 1 つの章に渡す文字の上限。要点を書くのに必要な始めの部分を残し、呼び出し 1 回の量を抑える
CHARS = 24_000
# 並べるファイルと PR の上限（件）
ROWS = 60
_THREADS = "reviewThreads(first: 100) { nodes { isResolved } pageInfo { hasNextPage } }"


def first_part(text: str, most: int = CHARS) -> str:
    """長い文の始めの `most` 文字。省いた字数を書く。"""
    text = lf(text).strip()
    return text if len(text) <= most else f"{text[:most]}\n…（後ろの {len(text) - most} 文字を省いた）"


def pull_material(hub: github.GitHub, number: int) -> str:
    """PR の状態・変更ファイル・CI・未解決の指摘・枝を切った後に入った PR・差分。"""
    try:
        pull = hub.pull(number)
    except github.GitHubError as exc:  # GitHub: PR を読めなくても、Issue の材料だけで資料を書く
        return f"- 読めなかった: {exc}"
    state = "マージ済み" if pull.merged else pull.state
    clash = {True: "衝突なし", False: "衝突あり", None: "衝突の有無は計算中"}[pull.mergeable]
    head = [f"- 題: {pull.title}", f"- 状態: {state}・宛て先 {pull.base_ref}・{clash}・先頭のコミット {pull.head_sha[:12]}"]
    rows: list[Mapping[str, Any]] = []

    def files() -> str:
        rows.extend(github_queue.pull_file_rows(hub, number))
        return file_lines(rows)

    return "\n".join(
        [
            *head,
            _fact_line("CI", lambda: check_line(ci.latest(hub.check_runs(pull.head_sha)))),
            _fact_line("レビューの未解決の指摘", lambda: thread_line(hub.nodes([number], "pullRequest", _THREADS)[number])),
            _fact_line("枝を切った後に宛て先へ入った PR", lambda: _later_pulls(hub, pull.head_sha, pull.base_ref)),
            _fact_line("宛て先との差分（変更ファイル）", files),
            f"- 差分の中身:\n{first_part(patch_text(rows))}",
        ]
    )


def _fact_line(name: str, call: Callable[[], str]) -> str:
    """材料の 1 項目。"""
    try:
        return f"- {name}: {call()}"
    except github.GitHubError as exc:  # GitHub: 1 項目を読めなくても、ほかの材料は渡す
        return f"- {name}: 読めなかった（{exc}）"


def file_lines(rows: Sequence[Mapping[str, Any]]) -> str:
    """変更ファイルの一覧。"""
    if not rows:
        return "差分は無い"
    shown = [f"  - {r['filename']}（{r['status']}・+{r['additions']} -{r['deletions']}）" for r in rows[:ROWS]]
    rest = [f"  - ほか {len(rows) - ROWS} 件"] if len(rows) > ROWS else []
    return "\n".join([f"{len(rows)} 件", *shown, *rest])


def check_line(checks: Sequence[ci.Check]) -> str:
    """CI のチェックの件数と、通っていないものの名前。"""
    if not checks:
        return "チェックは 0 件（CI の結果は無い）"
    counts = Counter(c.conclusion if c.state == ci.State.DONE else c.state for c in checks)
    failed = [c.name for c in checks if c.failed]
    told = "・".join(f"{name} {n} 件" for name, n in sorted(counts.items()))
    return f"{len(checks)} 件（{told}）" + (f"。失敗: {'・'.join(failed)}" if failed else "")


def thread_line(node: Mapping[str, Any]) -> str:
    """レビューの指摘のうち、解決していないものの数。"""
    threads = node["reviewThreads"]
    count = sum(not t["isResolved"] for t in threads["nodes"])
    return f"{count} 件" + ("以上" if threads["pageInfo"]["hasNextPage"] else "")


def _later_pulls(hub: github.GitHub, head: str, base: str) -> str:
    commits = [c["sha"] for c in hub.compare_commits(head, base)]
    named = hub.commits_pulls(commits) if commits else {}
    pulls = sorted({n for found in named.values() for n in (found if found is not None else ())})
    shown = "・".join(f"#{n}" for n in pulls[-ROWS:])
    return f"{len(pulls)} 件" + (f"（{shown}）" if pulls else "")


def patch_text(rows: Sequence[Mapping[str, Any]]) -> str:
    """変更ファイルの差分。GitHub が差分を返さないファイル（大きい・バイナリ）は、そう書く。"""
    return "\n".join(f"### {r['filename']}\n{r['patch'] if 'patch' in r else '（差分は GitHub が返さない）'}" for r in rows) or "（無い）"
