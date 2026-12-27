"""`ndf run` の、文書の簡易レビューの工程（`review_docs`）。`steps.ACTIONS` から選ばれる（#7032）。

読むだけの AI が、文書の差分と、設計と仕様の変化の説明（書いたモードだけ）を、コードの差分と Issue の受け入れ条件に照らして 1 回だけ読む。
見る観点を足すモード（`standard`・`strict` の設計の観点）は、工程が `rules` を持つ（#7033）。文書も説明も書かず、文書を書いた AI が
受け入れ条件と違う所も返していない Issue では、AI を呼ばない。指摘の渡し先は次の順に決める。

1. コードの `critical`: AI が選んだ戻り先へ渡す。`fix` はコードを直して検査とレビューから進め直し、`build` は実装からやり直す
2. 文書の、工程の `must` の重要度: 文書を直す工程へ渡す。直した後は文書の検査だけを通し、読み直さない
3. ほか: 直さずに、PR の本文と承認の材料に残す

読んだ結果は記録の `KEY` に残し、直してから戻っても読み直さない。人の却下・Issue の書き換え・モードの切り替えの後は読み直す（`flow.restart_docs`）。直す工程が落ちたら、再実行で同じ指摘を渡し直す。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.adapters.git import Git
from ndf.domains.run import prompt_diff, reviews
from ndf.domains.run.docs import FIXES, MISMATCHES, changed_files, doc_files, explanation, unmet_here
from ndf.domains.run.flow import DOCS_READ, DOCS_REPAIR, DocsFailed, Edited, Job, definition_file
from ndf.domains.run.outside import Failed
from ndf.testing.related import is_test_file

# 読んだ結果を残す記録の項目: `findings`・`back`・`back_reason`（AI の回答）・`tree`（読んだ作業場所の tree）・
# `docs_must`（文書の工程へ渡す重要度）・`told`（読ませた、文書を書いた AI が返した受け入れ条件と違う所）・`code_at`・`docs_at`（コードと文書の指摘を直しへ渡したときの `times` の長さ。まだなら None）
KEY = DOCS_READ
# コードの問題を表す観点と、コードを直しへ渡す重要度
CODE, GRAVE = "code", "critical"
# AI が選ぶ戻り先の、実装からやり直す側の値
BUILD = "build"
Finding = Mapping[str, Any]


class Rebuilt(Edited):
    """文書のレビューの指摘で実装からやり直す。文書のレビューは 1 回だけなので、作り直した後も結果を持ち続ける。"""

    docs_read = True

    def __reduce__(self) -> tuple[Any, ...]:
        return (Rebuilt, (self.reason,))  # 工程の失敗として記録へ書き、回復で読み戻す


def review_docs(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """まだ読んでいなければ文書の差分を読ませ、直すべき指摘のうちまだ直していないものを、コード・文書の順に直しへ渡す。"""
    asked = job.data.get(KEY) is None
    if asked and not _read(job, step):
        job.skip()
        return
    found = job.data[KEY]
    grave, must = _grave(found["findings"]), _docs_must(found)
    if grave and not _took_over(job, found["code_at"], step["repair"], found["back"] == BUILD):
        _hand_code(job, found, grave)
    if must and not _took_over(job, found["docs_at"], step[DOCS_REPAIR]):
        job.save(**{KEY: {**found, "docs_at": len(job.data["times"])}})
        raise DocsFailed(
            f"文書の簡易レビューで直すべき指摘が {len(must)} 件ある", f"文書の簡易レビューの指摘:\n{reviews.finding_lines(must)}"
        )
    if not asked:
        job.skip()


def _read(job: Job, step: Mapping[str, Any]) -> bool:
    """AI に読ませて結果を記録に残す。読む文書も説明も、受け入れ条件と違う所も無ければ、読ませずに偽。"""
    git = Git(job.tree)
    git.run("add", "-A")
    changed = changed_files(git, job.changed_since())
    docs = doc_files(changed)
    told = _told_mismatches(job.data)
    if not docs and explanation(job.data) is None and not told:
        return False
    code = [f for f in changed if f not in set(docs) and not is_test_file(f)]  # テストの差分は文書と照らさない（#7196）
    diff = prompt_diff.job_diff(job, only=docs) if docs else "（文書は変えていない）"
    prompt = _docs_prompt(job, step, diff, prompt_diff.job_diff(job, only=code) if code else "（テストのほかのコードは変えていない）")
    if not prompt_diff.prompt_fits(prompt):  # 文書を読むには足りるので、コードはファイルの名前だけを渡して自分で読ませる
        names = "\n".join(code)
        prompt = _docs_prompt(job, step, diff, f"差分が大きいので載せない。変えたファイルを Read で読む:\n{names}")
    prompt_diff.check_fits(prompt, diff)
    answer, spent, account = job.outside.decide(prompt, job.tree, step, definition_file(step["schema"]))
    job.charge(spent, account, **{KEY: {**answer, **_first_marks(step, git.run("write-tree").strip()), "told": told}})
    return True


def _first_marks(step: Mapping[str, Any], tree: str) -> dict[str, Any]:
    """回答と一緒に記録に残す値の始まり。"""
    return {"tree": tree, "docs_must": step["must"], "code_at": None, "docs_at": None}


def _docs_prompt(job: Job, step: Mapping[str, Any], docs: str, code: str) -> str:
    return job.prompt(
        step,
        worktree=job.tree,
        docs=docs,
        code=code,
        rules=step["rules"] if "rules" in step else "",
        left=unmet_here(job.data),
        explained=explanation(job.data) or "（書いていない）",
        mismatches="\n".join(f"- {m}" for m in _told_mismatches(job.data)) or "- 無い",
    )


def _told_mismatches(data: Mapping[str, Any]) -> list[str]:
    """文書を書いた AI が見つけた、コードが受け入れ条件と違う所。"""
    return list(data[MISMATCHES]) if MISMATCHES in data else []


def _grave(findings: Sequence[Finding]) -> list[Finding]:
    """コードの直しへ渡す指摘。"""
    return [f for f in findings if f["aspect"] == CODE and f["severity"] == GRAVE]


def _docs_must(found: Mapping[str, Any]) -> list[Finding]:
    """文書を直す工程へ渡す指摘。"""
    return [f for f in found["findings"] if f["aspect"] != CODE and f["severity"] in found["docs_must"]]


def _took_over(job: Job, at: Optional[int], repair: str, kept: bool = False) -> bool:
    """`at` で渡した指摘を、直す工程 `repair` が受け取ったか。`kept` は、渡した理由を記録が持ち続ける（実装からのやり直し）か。"""
    return at is not None and (kept or any(t["step"] == repair and t["ok"] for t in job.data["times"][at:]))


def _hand_code(job: Job, found: Mapping[str, Any], grave: Sequence[Finding]) -> None:
    """コードの重大な指摘を、AI の選んだ戻り先へ渡す。どちらでも、直したコードはレビューの工程がもう一度読む。"""
    why = f"文書の簡易レビューでコードの {GRAVE} の問題が {len(grave)} 件見つかった"
    lines = reviews.finding_lines(grave)
    again = reviews.reopen(job.data, grave, found["tree"], why)
    if found["back"] == BUILD:  # 作り直したコードは、直した所だけでなく全体を読ませる
        again[reviews.HANDED] = None
    job.save(**{KEY: {**found, "code_at": len(job.data["times"])}}, **again)
    if found["back"] == BUILD:
        raise Rebuilt(f"{why}。作り方からやり直す理由: {found['back_reason']}\n{lines}")
    raise Failed(why, f"{why}（直した後の検査から進め直す）:\n{lines}")


def docs_review_note(data: Mapping[str, Any]) -> str:
    """PR の本文に載せる、簡易レビューの指摘ごとの扱いと、文書を直した中身。読んでいなければ空。AI の文は伏せ字の処理を通す。"""
    found = data.get(KEY)
    if found is None:
        return ""
    rows = [f"{reviews.review_line(f)} → {_finding_result(found, f)}" for f in found["findings"]]
    fixes = [f"- 文書を直した中身: {summary}" for summary in (data[FIXES] if FIXES in data else [])]
    head = "文書の簡易レビュー: 1 回。" + ("指摘:" if rows else "指摘は無い")
    late = [f"- 受け入れ条件と違う所: {m} → レビューの後に見つかったので直さずに残した" for m in _late_mismatches(data, found)]
    return reviews.redacted_lines("\n".join([head, *rows, *late, *fixes])) + "\n\n"


def _late_mismatches(data: Mapping[str, Any], found: Mapping[str, Any]) -> list[str]:
    """レビューの後に書き直した回で見つかり、レビューの AI が読んでいない、受け入れ条件と違う所。"""
    read = found["told"] if "told" in found else []
    return [m for m in _told_mismatches(data) if m not in read]


def left_risks(data: Mapping[str, Any]) -> list[str]:
    """直さずに残した指摘と、レビューの後に見つかった受け入れ条件と違う所（承認の材料の、未検証の危険に載せる）。"""
    found = data.get(KEY)
    if found is None:
        return []
    handed = [*_grave(found["findings"]), *_docs_must(found)]
    rows = [f"残した文書のレビューの指摘: {reviews.review_line(f)[2:]}" for f in found["findings"] if f not in handed]
    return [*rows, *(f"受け入れ条件と違う所: {m}" for m in _late_mismatches(data, found))]


def _finding_result(found: Mapping[str, Any], finding: Finding) -> str:
    """指摘 1 件の扱い。"""
    if finding["aspect"] == CODE:
        if finding["severity"] != GRAVE:
            return "コードの指摘なので直さずに残した"
        return f"{'実装からやり直した' if found['back'] == BUILD else 'コードを直した'}（{found['back_reason']}）"
    return "文書の工程で直した" if finding in _docs_must(found) else "直さずに残した"
