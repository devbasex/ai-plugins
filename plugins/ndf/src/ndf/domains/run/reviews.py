"""`ndf run` のレビューの工程（`review`）。`steps.ACTIONS` から選ばれる。

設計の文書とコードの差分をまとめて AI に読ませ、工程の `must` の重要度の指摘を直す工程へ渡す。設計の観点を足すのは工程が `rules` を持つ strict だけ。
レビューの AI は読むだけの Tool で起動し（`Outside.review`）、差分は指示に載せる。それでも作業場所が変われば、変更を捨てて止まる（`_review_untouched`）。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, NamedTuple, Optional

from ndf.adapters.git import Git
from ndf.adapters.secret_lines import redact
from ndf.contracts import facts
from ndf.domains.run import destination
from ndf.domains.run.flow import Job, definition_file
from ndf.domains.run.outside import Failed, Review


def review_line(f: Mapping[str, Any]) -> str:
    place = f["path"] if f["line"] is None else f"{f['path']}:{f['line']}"
    return f"- [{f['severity']}] {place}（{f['aspect']}）{f['body']}"


def _review_untouched(job: Job, step: Mapping[str, Any], prompt: str) -> tuple[Review, str]:
    """差分を index に載せた作業場所で AI にレビューさせ、指摘と、レビューした内容の tree を返す。

    読むだけの Tool で起動しても、後で作業場所（index に載る全ファイル）が変わっていれば、レビューの前の tree へ戻して止まる。
    変えたファイルが直しの工程や PR に入らないためである。
    """
    git = Git(job.tree)
    tree = git.run("write-tree").strip()
    found = job.outside.review(prompt, job.tree, step, definition_file(step["schema"]))
    git.run("add", "-A")
    if git.run("write-tree").strip() != tree:
        job.charge(found.spent, found.account)
        git.run("read-tree", "-u", "--reset", tree)
        raise Failed("レビューの AI が作業場所を変えたので、変更を捨てて止まった")
    return found, tree


def review(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """AI に設計とコードの差分を読ませ、`must` の重要度の指摘を直させる。`rounds` 回目にも残れば、初期開発なら PR に残して進み、ほかは止まる。

    2 回目からは前の回の指摘と、前の回のレビューから直した差分を指示に載せる。指摘は回の番号（`round`）を付けて記録の
    `review_findings` へ足していき、どの回の指摘も PR に残す。
    レビューを終えたら（指摘が無い・上限に当たった）記録の `review_done` を立て、直した後や CI の直しから戻っても読み直さない。
    止まった後に再実行すると、指摘を PR に残して進む。strict へ上げた・却下で作り直したときだけ、`review_start` の後を新しい 1 回目にする。
    """
    if job.data.get("review_done"):
        return
    rounds = job.data["reviews"] + 1
    here = rounds - job.data["review_start"]  # 今のレビューの何回目か
    past = job.data["review_findings"]
    diff = job.worktree_diff()
    earlier = _earlier_round(Git(job.tree), job.data, past) if here > 1 else "無し（1 回目のレビュー）"
    rules = step["rules"] if "rules" in step else ""
    prompt = job.prompt(step, worktree=job.tree, rules=rules, diff=diff, previous=earlier)
    found, tree = _review_untouched(job, step, prompt)
    must = [f for f in found.findings if f["severity"] in step["must"]]
    kept = [*past, *({**f, "round": rounds} for f in found.findings)]
    job.charge(found.spent, found.account, reviews=rounds, review_findings=kept, review_tree=tree)
    text = "\n".join(review_line(f) for f in must)
    if must and here < step["rounds"]:
        job.save(review_fixes=job.data["review_fixes"] + 1, review_fixed=[*_fixed_rounds(job.data), rounds])
        raise Failed(f"レビューで直すべき指摘が {len(must)} 件ある", f"レビューの指摘（直した後の検査から進め直す）:\n{text}")
    job.save(review_done=True)
    if not must:
        return
    if not destination.guarded(destination.base_phase(job)):
        job.say(f"{here} 回レビューしても直すべき指摘が {len(must)} 件残った → PR に残して進む")
        return
    raise Failed(f"{here} 回レビューしても直すべき指摘が {len(must)} 件残った。直すか、もう一度実行して PR に残して進める:\n{text}")


class Reviewed(NamedTuple):
    """済んだレビューの回数・指摘を直した回の番号・指摘（回の番号 `round` 付き）。承認の材料（`material`）が読む。"""

    rounds: int
    fixed: list[int]
    findings: list[dict[str, Any]]


def _fixed_rounds(data: Mapping[str, Any]) -> list[int]:
    """`must` の指摘を直す工程へ渡した回の番号。番号を残さない前の形の記録は、1 回目から続けて直した分とする。"""
    return list(data["review_fixed"]) if "review_fixed" in data else list(range(1, data["review_fixes"] + 1))


# 見当違いに数えるレビューの指摘の重さ（重さの表で、直すまでマージを止めるもの: critical・major。#6567）
WRONG = frozenset(r["id"] for r in facts.rows("severities", blocking=True))


def wrong_findings(data: Mapping[str, Any]) -> int:
    """記録のレビューの指摘のうち、見当違いに数える重さ（`WRONG`）のものの数（A/B テストの見当違いの数。#6567）。"""
    return sum(1 for f in data["review_findings"] if f["severity"] in WRONG)


def code_reviewed(data: Mapping[str, Any]) -> Optional[Reviewed]:
    """差分のレビューの結果。していなければ None。"""
    return Reviewed(data["reviews"], _fixed_rounds(data), data["review_findings"]) if data["reviews"] else None


def _earlier_round(git: Git, data: Mapping[str, Any], past: list[dict[str, Any]]) -> str:
    """指示に載せる前の回の指摘と、前の回のレビューから直した差分。"""
    last = [f for f in past if f["round"] == data["reviews"]]
    lines = "\n".join(review_line(f) for f in last) or "（指摘は無かった）"
    fixed = git.attempt("diff", "--staged", data["review_tree"]).stdout if "review_tree" in data else ""
    return f"{data['reviews']} 回目の指摘:\n{lines}\n\n直した差分:\n```diff\n{fixed or '（読めない）'}\n```"


def review_note(data: Mapping[str, Any]) -> str:
    """PR の本文に載せる、差分のレビューの回数とどの回の指摘も。レビューしていなければ空。

    指摘の本文は AI の文で秘密を含みうるので、行ごとに伏せ字の処理（`redact`）を通してから載せる。
    """
    if not data["reviews"]:
        return ""
    head = f"Review: {data['reviews']} 回（指摘を直した {data['review_fixes']} 回）"
    left = data["review_findings"]
    lines = "\n".join(redact(line) for f in left for line in f"{review_line(f)}（{f['round']} 回目）".splitlines())
    return f"{head}。指摘:\n{lines}\n\n" if left else f"{head}。指摘は無い\n\n"
