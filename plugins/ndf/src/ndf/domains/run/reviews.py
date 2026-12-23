"""`ndf run` のレビューの工程（`review`）。`steps.ACTIONS` から選ばれる。

コードの差分を AI に読ませ、工程の `must` の重要度の指摘を直す工程へ渡す。設計の文書は後で書くので、文書のレビュー（`doc_review`）が見る。
初期開発（`prototype`）では、見分けの工程（`need_review`）が必要と決めた差分だけをレビューする（#6873）。
リポジトリの `.ndf/review.json` に観点（`focus`）があれば、どのモードの指示にも載せる。
レビューの AI は読むだけの Tool で起動し（`Outside.review`）、差分は指示に載せる。それでも作業場所が変われば、変更を捨てて止まる（`_review_untouched`）。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.adapters.git import Git, GitError
from ndf.adapters.secret_lines import redact
from ndf.contracts import facts, limits
from ndf.core import places
from ndf.domains.run import destination, need_review
from ndf.domains.run.flow import Job, definition_file, diff_text, restart_review
from ndf.domains.run.outside import Failed, Review

# 指示の大きさの上限（バイト数）の方針
PROMPT_LIMIT = "run.review-prompt"
# 文書の簡易レビューが直しへ渡したコードの指摘と、指摘したときの tree を持つ記録の項目（読み直すと空に戻る。#7032）
HANDED = "review_handed"


def review_line(f: Mapping[str, Any]) -> str:
    place = f["path"] if f["line"] is None else f"{f['path']}:{f['line']}"
    return f"- [{f['severity']}] {place}（{f['aspect']}）{f['body']}"


def _focus(job: Job) -> str:
    """指示に載せる、リポジトリのレビューの観点（`.ndf/review.json` の `focus`）。設定か観点が無ければ空。"""
    path = places.file_path("review", job.tree)
    found = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if "focus" not in found or not found["focus"]:
        return ""
    rows = "".join(f"  - {f}\n" for f in found["focus"])
    return f"- このリポジトリの次の観点は必ず確かめる。指摘にする範囲と重要度は、ほかの決まりのとおりに決める\n{rows}"


def prompt_fits(prompt: str) -> bool:
    """レビューの指示が上限（`PROMPT_LIMIT`）に収まるか。"""
    return len(prompt.encode()) <= int(limits.value(PROMPT_LIMIT, "count"))


def check_fits(prompt: str, diff: str) -> None:
    """レビューの指示 `prompt` が上限（`PROMPT_LIMIT`）を超えたら、AI を呼ばずに `Failed` で止まる（#6922）。`diff` は指示に載せた差分。

    直しの AI に渡しても差分は小さくならないので、`log` を持たせずに人へ返す。"""
    if not prompt_fits(prompt):
        size, most = len(prompt.encode()), int(limits.value(PROMPT_LIMIT, "count"))
        raise Failed(
            f"レビューの指示が {size:,} バイト（うち差分が {len(diff.encode()):,} バイト）で、モデルが読める量を超えそうなので"
            f"（上限 {most:,} バイト）、AI を呼ばずに止まった。Issue を分けるか、作業場所の差分から不要な変更を除いて、もう一度実行する"
        )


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
    """AI にコードの差分を読ませ、`must` の重要度の指摘を直させる。`rounds` 回目にも残れば、初期開発なら PR に残して進み、ほかは止まる。

    2 回目からは前の回の指摘と、前の回のレビューから直した差分を指示に載せる。指摘は回の番号（`round`）を付けて記録の
    `review_findings` へ足していき、どの回の指摘も PR に残す。
    レビューを終えたら（指摘が無い・上限に当たった）記録の `review_done` を立て、直した後や CI の直しから戻っても読み直さない。
    止まった後に再実行すると、指摘を PR に残して進む。strict へ上げた・却下で作り直したときだけ、`review_start` の後を新しい 1 回目にする。
    工程が `reread`（直した後に読み直す重要度）を持てば（`prototype`）、前の回の指摘にその重要度が無ければ読み直さずに終える。
    最後の回にも残れば初期開発でも止まり、`review_done` を立てないので、再実行でも読み直して、消えるまで進まない。
    """
    if job.data.get("review_done"):
        return
    if need_review.why_not(job.data) is not None:
        job.skip()
        return
    rounds = job.data["reviews"] + 1
    here = rounds - job.data["review_start"]  # 今のレビューの何回目か
    past = job.data["review_findings"]
    if "reread" in step and here > 1 and not _needs_reread(job, step, [f for f in past if f["round"] == rounds - 1], here):
        job.save(review_done=True)
        return
    diff = job.worktree_diff()
    earlier = _previous_note(Git(job.tree), job.data, past, here)
    prompt = job.prompt(step, worktree=job.tree, focus=_focus(job), diff=diff, previous=earlier)
    check_fits(prompt, diff)
    found, tree = _review_untouched(job, step, prompt)
    must = must_of(found.findings, step)
    kept = [*past, *({**f, "round": rounds} for f in found.findings)]
    job.charge(found.spent, found.account, reviews=rounds, review_findings=kept, review_tree=tree, **{HANDED: None})
    if must and here < step["rounds"]:
        job.save(review_fixes=job.data["review_fixes"] + 1, review_fixed=[*_fixed_rounds(job.data), rounds])
        raise _to_fix(must)
    _end_review(job, step, must, here)


def _needs_reread(job: Job, step: Mapping[str, Any], last: Sequence[Mapping[str, Any]], here: int) -> bool:
    """前の回の指摘 `last` に、直した後に読み直す重要度（`reread`）があるか。`last` をまだ直す工程へ渡していなければ、渡し直す失敗を送出する。"""
    if here <= step["rounds"] and not _handed(job.data, step):  # 直す工程が落ちたか、その前に止まっていた。読まずに直しへ渡し直す
        raise _to_fix(must_of(last, step))
    return any(f["severity"] in step["reread"] for f in last)


def _end_review(job: Job, step: Mapping[str, Any], must: Sequence[Mapping[str, Any]], here: int) -> None:
    """`here` 回目でレビューを終える。直すべき指摘 `must` が残れば、重要度とマージ先のフェーズで、PR に残して進むか止まるかを決める。"""
    grave = [f for f in must if "reread" in step and f["severity"] in step["reread"]]
    if grave:
        raise Failed(
            f"{here} 回レビューしても {'・'.join(step['reread'])} の指摘が {len(grave)} 件残ったので、マージせずに止まる。"
            f"作業場所で直してもう一度実行すると読み直す:\n{finding_lines(grave)}"
        )
    job.save(review_done=True)
    if not must:
        return
    if not destination.guarded(destination.base_phase(job)):
        job.say(f"{here} 回レビューしても直すべき指摘が {len(must)} 件残った → PR に残して進む")
        return
    raise Failed(
        f"{here} 回レビューしても直すべき指摘が {len(must)} 件残った。直すか、もう一度実行して PR に残して進める:\n{finding_lines(must)}"
    )


def must_of(findings: Sequence[Mapping[str, Any]], step: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """指摘のうち、工程が直させる重要度（`must`）のもの。"""
    return [f for f in findings if f["severity"] in step["must"]]


def finding_lines(findings: Sequence[Mapping[str, Any]]) -> str:
    return "\n".join(review_line(f) for f in findings)


def _to_fix(must: Sequence[Mapping[str, Any]]) -> Failed:
    """指摘 `must` を直す工程へ渡す失敗。"""
    return Failed(f"レビューで直すべき指摘が {len(must)} 件ある", f"レビューの指摘（直した後の検査から進め直す）:\n{finding_lines(must)}")


def _handed(data: Mapping[str, Any], step: Mapping[str, Any]) -> bool:
    """最後にレビューの工程 `step` を行った後に、直す工程が通ったか（記録の `times` の最後は、今の工程）。"""
    for t in reversed(data["times"][:-1]):
        if t["step"] == step["repair"] and t["ok"]:
            return True
        if t["step"] == step["id"]:
            return False
    return False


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


def reopen(data: Mapping[str, Any], findings: Sequence[Mapping[str, Any]], tree: str, reason: str) -> dict[str, Any]:
    """文書の段階で見つかったコードの指摘 `findings` を直した後に、レビューの工程でもう一度読ませる記録の値（#7032）。

    `tree` は指摘したときの作業場所の tree。レビューしないと見分けていた差分も、`reason` を理由にレビューする。"""
    needed = {need_review.KEY: {"needed": True, "reason": reason, "changes": None}} if need_review.why_not(data) is not None else {}
    return {**needed, **restart_review(data), HANDED: {"findings": list(findings), "tree": tree}}


def _previous_note(git: Git, data: Mapping[str, Any], past: list[dict[str, Any]], here: int) -> str:
    """指示に載せる前の回の指摘と、そこから直した差分。1 回目なら、文書の簡易レビューから渡された指摘（`HANDED`）があればそれを載せる。"""
    if here > 1:
        last = [f for f in past if f["round"] == data["reviews"]]
        return _earlier_text(git, f"{data['reviews']} 回目の指摘", last, data["review_tree"] if "review_tree" in data else None)
    handed = data.get(HANDED)
    return (
        "無し（1 回目のレビュー）" if handed is None else _earlier_text(git, "文書の簡易レビューの指摘", handed["findings"], handed["tree"])
    )


def _earlier_text(git: Git, title: str, findings: Sequence[Mapping[str, Any]], tree: Optional[str]) -> str:
    lines = finding_lines(findings) or "（指摘は無かった）"
    try:
        fixed = "" if tree is None else diff_text(git, "--staged", tree)
    except GitError:  # 前のレビューの tree が残っていない。指摘だけでも読み直せるので止めない
        fixed = ""
    return f"{title}:\n{lines}\n\n直した差分:\n```diff\n{fixed or '（読めない）'}\n```"


def review_note(data: Mapping[str, Any]) -> str:
    """PR の本文に載せる、差分のレビューの回数・した理由・どの回の指摘も。見分けてレビューしなかったなら、しなかった理由。どちらでもなければ空。

    指摘の本文と理由は AI の文で秘密を含みうるので、行ごとに伏せ字の処理（`redact`）を通してから載せる。
    """
    if not data["reviews"]:
        reason = need_review.why_not(data)
        return "" if reason is None else f"Review: していない（{redacted_lines(reason)}）\n\n"
    reason = need_review.why(data)
    told = "" if reason is None else f"。レビューした理由: {redacted_lines(reason)}"
    head = f"Review: {data['reviews']} 回（指摘を直した {data['review_fixes']} 回）{told}"
    left = data["review_findings"]
    lines = "\n".join(redacted_lines(f"{review_line(f)}（{f['round']} 回目）") for f in left)
    return f"{head}。指摘:\n{lines}\n\n" if left else f"{head}。指摘は無い\n\n"


def redacted_lines(text: str) -> str:
    """AI の文を PR の本文へ載せる前に、秘密の形に当たる行を伏せる（#6236）。"""
    return "\n".join(redact(line) for line in text.splitlines())
