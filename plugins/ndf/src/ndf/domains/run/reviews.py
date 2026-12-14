"""`ndf run` のレビューの工程: 設計のレビュー（`design_review`）と差分のレビュー（`review`）。`steps.ACTIONS` から選ばれる。

どちらも AI の指摘のうち工程の `must` の重要度のものを直す工程へ渡し、結果を記録に残して、直した後や戻った後に読み直さない。
レビューの AI は読むだけの Tool で起動し（`Outside.review`）、差分は指示に載せる。それでも作業場所が変われば、変更を捨てて止まる（`_review_untouched`）。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, NamedTuple, Optional, Sequence

from ndf.adapters.git import Git
from ndf.adapters.secret_lines import redact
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
        job.charge(found.usd, found.account)
        git.run("read-tree", "-u", "--reset", tree)
        raise Failed("レビューの AI が作業場所を変えたので、変更を捨てて止まった")
    return found, tree


def design_review(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """設計を AI に 1 回だけレビューさせ、`must` の重要度の指摘を設計の直し（工程の `repair`）へ渡す。

    直した後はレビューをやり直さない。例外は `recheck` の重要度と観点の指摘が出たときで、直した後に 1 回だけ確かめる。
    結果は記録の `design_review`（回数・最後の回の指摘）に残し、承認の材料に載せる。終えたら直した後や却下の後に戻っても読み直さない。
    """
    if "design_review" not in job.data:
        job.save(design_review={"rounds": 0, "findings": [], "done": False})
    record = job.data["design_review"]
    if record["done"]:
        return
    git = Git(job.tree)
    git.run("add", "-A")  # 新しい文書も差分に載せる
    found, _tree = _review_untouched(job, step, job.prompt(step, worktree=job.tree, diff=git.run("diff", "--staged", "HEAD")))
    must = [f for f in found.findings if f["severity"] in step["must"]]
    recheck = step["recheck"]
    again = record["rounds"] == 0 and any(f["severity"] in recheck["severity"] and f["aspect"] in recheck["aspect"] for f in must)
    record = {**record, "rounds": record["rounds"] + 1, "findings": found.findings, "done": not again}
    job.charge(found.usd, found.account, design_review=record)
    if must and record["rounds"] == 1:
        text = "\n".join(review_line(f) for f in must)
        raise Failed(f"設計のレビューで直すべき指摘が {len(must)} 件ある", f"設計のレビューの指摘（直して、設計の文書へ反映する）:\n{text}")


def review(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """AI に差分を読ませ、`must` の重要度の指摘を直させる。`rounds` 回目にも残れば、初期開発なら PR に残して進み、ほかは止まる。

    2 回目からは前の回の指摘と、前の回のレビューから直した差分を指示に載せる。指摘は回の番号（`round`）を付けて記録の
    `review_findings` へ足していき、どの回の指摘も PR に残す。
    レビューを終えたら（指摘が無い・上限に当たった）記録の `review_done` を立て、直した後や CI の直しから戻っても読み直さない。
    止まった後に再実行すると、指摘を PR に残して進む。
    """
    if job.data.get("review_done"):
        return
    git = Git(job.tree)
    git.run("add", "-A")
    since = git.merge_base(f"{job.data['remote']}/{job.data['base']}", "HEAD")
    rounds = job.data["reviews"] + 1
    past = job.data["review_findings"]
    prompt = job.prompt(step, worktree=job.tree, diff=git.run("diff", "--staged", since), previous=_earlier_round(git, job.data, past))
    found, tree = _review_untouched(job, step, prompt)
    must = [f for f in found.findings if f["severity"] in step["must"]]
    kept = [*past, *({**f, "round": rounds} for f in found.findings)]
    job.charge(found.usd, found.account, reviews=rounds, review_findings=kept, review_tree=tree)
    text = "\n".join(review_line(f) for f in must)
    if must and rounds < step["rounds"]:
        job.save(review_fixes=job.data["review_fixes"] + 1)
        raise Failed(f"レビューで直すべき指摘が {len(must)} 件ある", f"レビューの指摘（直した後の検査から進め直す）:\n{text}")
    job.save(review_done=True)
    if not must:
        return
    if not destination.guarded(destination.base_phase(job)):
        job.say(f"{rounds} 回レビューしても直すべき指摘が {len(must)} 件残った → PR に残して進む")
        return
    raise Failed(f"{rounds} 回レビューしても直すべき指摘が {len(must)} 件残った。直すか、もう一度実行して PR に残して進める:\n{text}")


class Reviewed(NamedTuple):
    """済んだレビューの回数・直した回数・指摘（回の番号 `round` 付き）。承認の材料（`material`）が読む。"""

    rounds: int
    fixes: int
    findings: list[dict[str, Any]]


def design_reviewed(data: Mapping[str, Any], must: Sequence[str]) -> Optional[Reviewed]:
    """設計のレビューの結果。していなければ None。直しへ渡すのは 1 回目の `must` の重要度だけで、記録には最後の回の指摘だけが残る。"""
    record = data.get("design_review")
    if record is None:
        return None
    fixes = 1 if record["rounds"] > 1 or any(f["severity"] in must for f in record["findings"]) else 0
    return Reviewed(record["rounds"], fixes, [{**f, "round": record["rounds"]} for f in record["findings"]])


def code_reviewed(data: Mapping[str, Any]) -> Optional[Reviewed]:
    """差分のレビューの結果。していなければ None。"""
    return Reviewed(data["reviews"], data["review_fixes"], data["review_findings"]) if data["reviews"] else None


def _earlier_round(git: Git, data: Mapping[str, Any], past: list[dict[str, Any]]) -> str:
    """指示に載せる前の回の指摘と、前の回のレビューから直した差分。1 回目なら無いと書く。"""
    if not data["reviews"]:
        return "無し（1 回目のレビュー）"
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
