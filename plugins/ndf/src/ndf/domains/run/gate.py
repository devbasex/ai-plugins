"""`ndf run` の本番へのマージの承認の材料と、承認の工程（#5851）。

承認が必要なリポジトリだけで、本番ブランチへのマージの前に人の承認を取る（明示の設定が無ければフェーズで決める。`destination.production_guarded`）。
材料は、含む PR と実物の差分・設計と仕様の変化の説明（`material`）・検証環境での確かめの結果（検証ブランチのデプロイの URL）・未検証の危険で、無い材料は「無し」でなく名前で書く。
人が一度で判断でき、空の欄を「問題なし」と読まないようにするためである（11 系の `ndf-release-approval-materials.md` を継承）。
承認の工程（`approve_merge`）は承認した先頭を記録の `merge_approved_head` に残し、マージの工程はその先頭でだけマージする。
先頭が進んでいれば `hold_to_approved` が `Unapproved` を上げて承認へ戻す。
ただし、承認した先頭と今の先頭でマージ先から変えた中身（`_change_lines`）が同じなら、足したのはマージ先のマージと衝突の解消だけなので、
承認を今の先頭へ引き継ぐ。違えば、違う所だけを `reask` に添えて聞き直す（#6350）。
承認を取る PR・承認の取り方・マージする主体は、ブランチ戦略の設定の `approval.target`・`approval.via`・`merge.actor` に従う（#6011）。
GitHub の上の承認かマージを待つときは、材料の `on_github` に何を待つかを書いて止まり、次の実行が GitHub を読み直して続ける（`on_github`）。
必須の CI の検査が落ちている先頭では承認を求めず、直す工程へ渡す。承認の後にマージを CI で断られたら、承認を有効なまま直す工程へ渡し、
直した後の先頭へ承認を移して聞き直さない（#6391）。
"""

from __future__ import annotations

import difflib
from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.adapters import github
from ndf.adapters.git import Git
from ndf.adapters.github_limits import GitHubError
from ndf.adapters.github_pulls import pull_url
from ndf.domains.run import destination, material, on_github
from ndf.domains.run.ai import Failed
from ndf.domains.run.flow import KEPT_APPROVAL, Job, Rejected, Unapproved, Waiting, take_answer
from ndf.testing import means
from ndf.domains.run.reviews import review_line

# 危険が 1 つも無いときも、空の欄にせず何を確かめたかを書く
NO_RISK = "未検証の危険: 残したレビューの指摘・満たしていない受け入れ条件・検証環境で確かめていない変更のどれも無い"
NO_DEPLOY = "検証環境で確かめた結果は無い（理由は risks）"
# 聞き直すときに見せる、承認した差分から変わった所の行数の上限
SHOWN_LINES = 80


def into(branch: str) -> str:
    return f"承認すると {branch} へマージし、本番へ反映され得る"


def _listed(data: Mapping[str, Any], key: str) -> list[Any]:
    """記録の一覧の値。書く前に止まった記録には無い。"""
    found = data.get(key)
    if not found:
        return []
    return list(found)


def _verify_rows(data: Mapping[str, Any]) -> dict[str, Any]:
    """記録の検証ブランチごとの進み（`verify`）。検証ブランチの工程を通っていない記録には無い。"""
    found = data.get("verify")
    if not found:
        return {}
    return dict(found)


def _named(lines: list[str], absent: str) -> list[str]:
    """空の欄にせず、何が無いかを書いた 1 行にする。"""
    if lines:
        return lines
    return [absent]


def _landing_items(head: str, base: str, deploys: list[str], risks: list[str]) -> dict[str, Any]:
    """Issue の PR と版上げの PR に共通の材料: 承認する先頭・マージ先・確かめの結果・未検証の危険。"""
    return {"head": head, "into": into(base), "deploys_checked": _named(deploys, NO_DEPLOY), "risks": _named(risks, NO_RISK)}


def merge_material(job_data: Mapping[str, Any], repo: str, what: str, head: str, targets: Sequence[str]) -> dict[str, Any]:
    """Issue の PR を本番ブランチへマージする前に読む材料。`targets` は設定の検証ブランチ（設定が無ければ空）。"""
    data, mode = job_data, job_data.get("mode")
    deploys, risks, done = [], [], _verify_rows(job_data)
    if not targets:
        risks.append("検証環境での確かめ: 検証ブランチ（branches.verify）の設定が無いので、検証環境で確かめていない")
    for name in targets:
        row = done.get(name)
        if row is None:
            risks.append(f"検証環境での確かめ: モード {mode} は検証ブランチの工程を持たないので、{name} で確かめていない")
        elif row.get("deploy"):
            deploys.append(f"{name}: デプロイが通った {row['deploy']}（PR {pull_url(repo, row['pr'])}）")
        else:
            risks.append(f"検証環境での確かめ: {name} へマージしたが、deploy の workflow の設定が無いのでデプロイを確かめていない")
    if not data.get("reviews"):
        risks.append(f"差分のレビュー: モード {mode} はレビューの工程を持たないので、レビューしていない")
    order = data.get("test_commit")
    if order is not None and "reason" in order:
        risks.append(f"テストの順序: テストが実装より前のコミットにあるかを確かめられない（{order['reason']}）")
    risks += [f"残したレビューの指摘: {review_line(f)[2:]}" for f in _listed(data, "review_findings")]
    risks += [f"満たしていない受け入れ条件: {u}" for u in _listed(data, "unmet")]
    out = {
        "what": what,
        "pulls": [pull_url(repo, data["pr"])],
        "diff": f"{pull_url(repo, data['pr'])}/files",
        **_landing_items(head, data["base"], deploys, risks),
    }
    if data.get("reask"):
        out["reask"] = data["reask"]
    return out


def _merge_waiting(job: Job, what: str, head: str, targets: Sequence[str], asked_by: Optional[str] = None) -> Waiting:
    """承認の材料へ、変わる動作・影響する範囲・確認結果などの項目（`material`）を足して待つ。
    Issue の指定で待つときは、その出どころ（ラベルか当たった本文の文）を `asked_by` に出す（#6359）。"""
    out = merge_material(job.data, job.outside.repo, what, head, targets)
    risks = [r for r in out["risks"] if r != NO_RISK]
    asked = {"asked_by": asked_by} if asked_by else {}
    return Waiting({**out, **asked, **material.merge_items(job, head, risks)})


def release_material(
    what: str, pull: github.Pull, repo: str, numbers: Sequence[int], records: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """版上げの PR `pull` を本番ブランチへマージする前に読む材料。`numbers` は含む PR、`records` は `ndf run` の記録（`report.issue_records`）。"""
    by_pr = {r["pr"]: r for r in records if r.get("pr") is not None}
    deploys, risks = [], []
    for number in numbers:
        data = by_pr.get(number)
        if data is None:
            risks.append(f"#{number}: ndf run の記録が無いので、検証環境で確かめたかが分からない")
            continue
        urls = [v["deploy"] for v in _verify_rows(data).values() if v.get("deploy")]
        if urls:
            deploys.append(f"#{number}: デプロイが通った {', '.join(urls)}")
        else:
            risks.append(f"#{number}: 検証環境のデプロイの記録が無い")
        risks += [f"#{number} の満たしていない受け入れ条件: {u}" for u in _listed(data, "unmet")]
    return {
        "what": what,
        "pr": pull_url(repo, pull.number),
        "pulls": _named([pull_url(repo, n) for n in numbers], "含む PR は見つからなかった（版上げのコミットだけ）"),
        **_landing_items(pull.head_sha, pull.base_ref, deploys, risks),
    }


def hold_draft(job: Job) -> None:
    """PR を下書きにし、`ndf run` が下書きにした PR の番号を記録の `drafted` に残す。もう下書きなら何もしない（人が下書きにしたものを自分のものと数えない。#6361）。

    下書きにする前に記録する。操作の後に通信が失敗してリトライしても、自分が下書きにしたことを失わないためである。"""
    pr = job.data["pr"]
    if job.outside.is_draft(pr):
        return
    job.save(drafted=pr)
    job.outside.set_draft(pr, True)


def _release_draft(job: Job) -> None:
    """`ndf run` が下書きにした PR（記録の `drafted`）なら、下書きを外す。人が下書きにした PR は外さない（#6361）。"""
    pr = job.data["pr"]
    if job.data.get("drafted") == pr:
        job.outside.set_draft(pr, False)
        job.save(drafted=None)


def refuse_draft(job: Job) -> None:
    """下書きの PR は、マージの順番と CI を待つ前に理由を示して止める。人がマージする設定では、下書きを外すのもその人なので止めない（#6361）。"""
    pr = job.data["pr"]
    if destination.merges_by_human(job) or not job.outside.is_draft(pr):
        return
    raise Failed(
        f"PR #{pr} は下書きなのでマージしない（ndf run が下書きにした記録が無いので、自動では外さない）。"
        f"マージしてよければ、下書きを外して（gh pr ready {pr}）ndf run {job.number} を実行し直す"
    )


def approve_merge(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """承認が必要なリポジトリ（`destination.production_guarded`）で本番ブランチへマージする前に、承認を待つ。承認した先頭（記録の `merge_approved_head`）がそのままなら、もう一度は求めない。

    回答の後に作業ブランチの先頭が、止まったときに見せた先頭（記録の `approval.head`）から進んでいれば、承認にせず、もう一度承認を求める。
    工程の `explicit` が真（初期開発のモード）なら、フェーズを見ず、承認の明示の設定があるときだけ待つ。
    承認を版上げの PR で取る設定と、人がマージする設定（マージが承認を兼ね、材料はマージの工程が見せる）では待たない。
    承認を GitHub のレビューで取る設定では、回答でなく、先頭を承認したレビューを待つ。
    Issue に承認の前にマージしない指定（ラベル `ndf: approve-before-merge` か本文の文）があれば、フェーズ・モード・設定・マージ先によらず、
    PR を下書きにして回答（`ndf run <番号> --approve`）を待ち、承認で下書きを外す（#6300）。待つ間に指定が外れたら、回答を待たずに外す（#6361）。
    待つ材料の `asked_by` に指定の出どころを出す（#6359）。
    承認の後にマージを CI で断られて直した後（記録の `KEPT_APPROVAL`）は、聞き直さずに承認を今の先頭へ移す。
    まだ承認の無い先頭の必須の CI の検査が落ちていれば、承認を求めずに `Failed` で直す工程へ渡す（#6391）。"""
    held = job.outside.approval_required(job.number)
    if not held:
        _release_draft(job)
    if not held and not _approval_needed(job, step):
        job.skip()
        return
    head = Git(job.tree).rev_parse("HEAD")
    if _approved_already(job, head):
        return
    targets = destination.verify_targets(job)
    if not held and destination.reviewed_on_github(job):
        if not job.outside.reviewed(job.data["pr"], head):
            _refuse_failed_ci(job, head)
            raise _waiting_on_github(job, on_github.REVIEW, step["what"], job.data["pr"], head)
        job.save(merge_approved_head=head, reask=None)
        return
    if held:  # 指定が PR を出した後に付いたときも、待つ間は下書きにしておく
        hold_draft(job)
    try:
        answered = take_answer(job, step)
    except Rejected as rejected:  # 指定で求めた承認の却下は、工程の `reject` が無くても実装の工程へ戻す
        raise Rejected(rejected.reason, held) from rejected
    if not answered:
        _refuse_failed_ci(job, head)
        raise _merge_waiting(job, step["what"], head, targets, held)
    shown = job.data["approval"]["head"]
    moved = None if shown == head else _changed_since(job, shown, head)
    if moved is not None:
        job.save(reask=f"承認した {shown[:12]} の後に作業ブランチへコミットが足された（今の先頭は {head[:12]}）{moved}")
        raise _merge_waiting(job, step["what"], head, targets, held)
    _release_draft(job)
    job.save(merge_approved_head=head, reask=None)


def _approved_already(job: Job, head: str) -> bool:
    """先頭 `head` をもう承認したか。承認の後にマージを CI で断られて直した後なら、承認を `head` へ移して真（#6391）。"""
    if job.data.get("merge_approved_head") == head:
        return True
    kept = job.data.get(KEPT_APPROVAL)
    if not kept:
        return False
    job.save(merge_approved_head=head, reask=None, **{KEPT_APPROVAL: None})
    job.say(f"承認した {kept[:12]} はマージを CI で断られて直した → 承認を有効なまま {head[:12]} へ移す")
    return True


def _refuse_failed_ci(job: Job, head: str) -> None:
    """承認を求める前に、先頭 `head` の必須の CI の検査を待たずに読み、落ちていれば `Failed` で直す工程へ渡す（#6391）。
    GitHub を読めなければ、知らせて承認を求める（承認の材料の CI の欄が読めなかったことを示す）。"""
    checks = means.decide(destination.config_in(job.tree)).required
    try:
        job.outside.refuse_failed_checks(job.data["pr"], head, checks)
    except GitHubError as exc:
        job.say(f"承認を求める前に CI の結果を読めない（{exc}）→ 読めないまま承認を求める")


def _approval_needed(job: Job, step: Mapping[str, Any]) -> bool:
    """設定とフェーズで、この PR のマージの前に `approve_merge` が承認を待つか（Issue ごとの指定は見ない）。"""
    judge = destination.explicit_approval if step.get("explicit") else destination.production_guarded
    if not judge(destination.project(job)) or job.data["base"] != destination.production(job):
        return False
    return not (destination.approved_at_release(job) or destination.merges_by_human(job))


def hold_to_approved(job: Job, head: str) -> None:
    """承認した先頭と違う先頭はマージしない。承認を消して `Unapproved` で承認の工程へ戻る。"""
    approved = job.data.get("merge_approved_head")
    if approved is None or approved == head:
        return
    moved = _changed_since(job, approved, head)
    if moved is None:
        job.save(merge_approved_head=head)
        job.say(f"承認した {approved[:12]} の後はマージ先のマージだけで、変えた中身は同じ → 承認を {head[:12]} へ引き継ぐ")
        return
    job.save(merge_approved_head=None, reask=f"承認した {approved[:12]} の後に作業ブランチの先頭が {head[:12]} に進んだ{moved}")
    raise Unapproved(job.data["reask"])


def _change_lines(git: Git, base: str, commit: str) -> list[str]:
    """`commit` がマージ先 `base` から変えた中身: 分岐点からの差分の、ファイル名と足した・消した行。

    行番号と前後の行は除くので、マージ先をマージして位置がずれても同じになる。"""
    diff = git.diff_between(git.merge_base(base, commit), commit, "-U0", "--no-color", "--no-ext-diff")
    return [line for line in diff.splitlines() if not line.startswith(("@@", "index "))]


def _changed_since(job: Job, approved: str, head: str) -> Optional[str]:
    """承認した先頭 `approved` から今の先頭 `head` で、マージ先から変えた中身が変わった所（聞き直しで見せる文）。同じなら None。"""
    git, base = Git(job.tree), f"{job.data['remote']}/{job.data['base']}"
    before, after = _change_lines(git, base, approved), _change_lines(git, base, head)
    if before == after:
        return None
    moved = list(difflib.unified_diff(before, after, "承認した差分", "今の差分", n=0, lineterm=""))
    cut = f"\n…（ほか {len(moved) - SHOWN_LINES} 行）" if len(moved) > SHOWN_LINES else ""
    return "。承認した差分から変わった所:\n" + "\n".join(moved[:SHOWN_LINES]) + cut


def _waiting_on_github(job: Job, wait: str, what: str, pr: int, head: str) -> Waiting:
    """GitHub の上の承認かマージ（`wait`）を待つ。Issue の PR なら承認の材料も見せ、検証ブランチへの PR なら PR だけを見せる。"""
    note = on_github.wait_note(wait, job.outside.repo, pr, head)
    if pr != job.data["pr"]:
        return Waiting({"what": what, "pulls": [note["url"]], "head": head, on_github.KEY: note})
    found = _merge_waiting(job, what, head, destination.verify_targets(job)).approval
    if job.data["base"] != destination.production(job):
        found["into"] = f"{job.data['base']} へマージする"
    return Waiting({**found, on_github.KEY: note})


def _keep_approval(job: Job, pr: int, head: str, failed: Failed) -> None:
    """承認した先頭 `head` の Issue の PR のマージを CI で断られ、直す工程へ渡す（ログがある）なら、承認を有効なまま残す（#6391）。"""
    if failed.log is not None and pr == job.data["pr"] and job.data.get("merge_approved_head") == head:
        job.save(**{KEPT_APPROVAL: head})


def land(job: Job, step: Mapping[str, Any], pr: int, head: str, checks: Sequence[str]) -> Optional[str]:
    """PR `pr` を先頭 `head` でマージする。人がマージする設定ならマージを送らず、マージされていなければ必須のチェックが通った後に待つ。
    レビューの承認が足りずにマージできないときも、直す工程へ渡さずに待つ。

    マージされるのを待ち始めた時刻（`Outside.merge`）を返す。人がマージしたか、前の実行でもうマージされていれば None。"""
    if destination.merges_by_human(job):
        if not job.outside.merged_by_human(pr, head, checks, step["seconds"], step["interval"]):
            raise _waiting_on_github(job, on_github.MERGE, "PR のマージ", pr, head)
        return None
    try:
        return job.outside.merge(pr, head, checks, step["seconds"], step["interval"], destination.merge_commit(job))
    except Failed as failed:
        _keep_approval(job, pr, head, failed)
        raise
    except on_github.ReviewMissing as short:
        job.say(str(short))
        raise _waiting_on_github(job, on_github.REVIEW, "PR のマージ", pr, head) from short
