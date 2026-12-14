"""`ndf run` の本番へのマージの承認の材料と、承認を置くかの判定（#5851）。

本番ブランチへのマージの前に人の承認を取る。初期開発（`initial`）では置かず、フェーズの無いリポジトリは運用中として扱う。
承認するのは、リポジトリが設定したサービスの責任者（`change_control.service_owners`。害を負う側の代表）である（#6033）。設定があれば、
それ以外の GitHub の利用者が渡した承認は受け取らない。設定が無ければ確かめず、無いことを材料に書く。
材料は、含む PR・検証環境での確かめの結果（検証ブランチのデプロイの URL）・未検証の危険で、無い材料は「無し」でなく名前で書く。
人が一度で判断でき、空の欄を「問題なし」と読まないようにするためである（11 系の `ndf-release-approval-materials.md` を継承）。
承認の工程（`approve_merge`）は承認した先頭を記録の `merge_approved_head` に残し、マージの工程はその先頭でだけマージする。
先頭が進んでいれば `hold_to_approved` が `Unapproved` を上げて承認へ戻す。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import date
from typing import Any, Optional

from ndf.adapters import github
from ndf.adapters.git import Git
from ndf.adapters.github_pulls import pull_url
from ndf.domains.run import destination, procedures
from ndf.domains.run.flow import Job, NotApprover, Rejected, Unapproved, Waiting
from ndf.domains.run.outside import Failed
from ndf.domains.run.reviews import review_line

# 危険が 1 つも無いときも、空の欄にせず何を確かめたかを書く
NO_RISK = "未検証の危険: 残したレビューの指摘・満たしていない受け入れ条件・検証環境で確かめていない変更のどれも無い"
NO_DEPLOY = "検証環境で確かめた結果は無い（理由は risks）"


def guarded(phase: Optional[str]) -> bool:
    """フェーズ `phase` が運用中なら真。フェーズが無ければ運用中として扱う。"""
    return phase != procedures.INITIAL


def approvers(project: Mapping[str, Any]) -> dict[str, Any]:
    """承認の材料に載せる、承認する人（サービスの責任者の設定）。"""
    return {
        "approvers": procedures.change_control(project, "service_owners")
        or ["サービスの責任者の設定（change_control.service_owners）が無い"]
    }


def check_approver(project: Mapping[str, Any], login: Callable[[], str]) -> Optional[str]:
    """承認を渡した GitHub の利用者（`login`）がサービスの責任者なら、その名前を返す。違えば `NotApprover`。設定が無ければ確かめずに None。"""
    owners = procedures.change_control(project, "service_owners")
    if not owners:
        return None
    who = login()
    if who.lower() not in {o.lower() for o in owners}:
        raise NotApprover(f"承認できるのはサービスの責任者（{', '.join(owners)}）だけで、{who or '読めない利用者'} は当たらない")
    return who


def check_freeze(project: Mapping[str, Any], to_production: bool, today: Optional[date] = None) -> None:
    """本番へ出す変更で、今日がリポジトリの設定した変更を止める期間（始めと終わりの日を含む）なら `Failed`。"""
    day = (today or date.today()).isoformat()
    for row in procedures.change_control(project, "freezes"):
        if to_production and row["from"] <= day <= row["to"]:
            raise Failed(
                f"変更を止める期間（{row['from']}〜{row['to']}。{row['reason']}）なので本番へ出さない。終わってからもう一度実行する"
            )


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


def merge_material(job_data: Mapping[str, Any], repo: str, what: str, head: str, targets: Sequence[str]) -> dict[str, Any]:
    """Issue の PR を本番ブランチへマージする前に読む材料。`targets` は設定の検証ブランチ（設定が無ければ空）。"""
    data, mode = job_data, procedures.mode_text(job_data["mode"])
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
    risks += [f"残したレビューの指摘: {review_line(f)[2:]}" for f in _listed(data, "review_findings")]
    risks += [f"満たしていない受け入れ条件: {u}" for u in _listed(data, "unmet")]
    material = {
        "what": what,
        "pulls": [pull_url(repo, data["pr"])],
        "head": head,
        "into": into(data["base"]),
        "deploys_checked": _named(deploys, NO_DEPLOY),
        "risks": _named(risks, NO_RISK),
        "left_procedures": procedures.left_to_people(data["mode"]),
        "controls": data["controls"],
    }
    if data.get("reask"):
        material["reask"] = data["reask"]
    return material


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
        "head": pull.head_sha,
        "into": into(pull.base_ref),
        "deploys_checked": _named(deploys, NO_DEPLOY),
        "risks": _named(risks, NO_RISK),
    }


def approve_merge(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """本番ブランチへマージする前に、承認を待つ（この工程を流すかは手続きの表が決める）。承認した先頭（記録の `merge_approved_head`）がそのままなら、もう一度は求めない。

    回答の後に作業ブランチの先頭が、止まったときに見せた先頭（記録の `approval.head`）から進んでいれば、承認にせず、もう一度承認を求める。"""
    if job.data["base"] != destination.production(job):
        return
    head = Git(job.tree).rev_parse("HEAD")
    if job.data.get("merge_approved_head") == head:
        return
    targets = destination.verify_targets(job)
    given = job.data.get("answer")
    people = approvers(destination.project(job))
    if given is None or given["step"] != step["id"]:
        raise Waiting({**merge_material(job.data, job.outside.repo, step["what"], head, targets), **people})
    job.save(answer=None)
    if not given["approved"]:
        raise Rejected(given["reason"] or "理由なし")
    shown = job.data["approval"]["head"]
    if shown != head:
        job.save(reask=f"承認した {shown[:12]} の後に作業ブランチへコミットが足された（今の先頭は {head[:12]}）")
        raise Waiting({**merge_material(job.data, job.outside.repo, step["what"], head, targets), **people})
    job.save(merge_approved_head=head, reask=None)


def hold_to_approved(job: Job, head: str) -> None:
    """承認した先頭と違う先頭はマージしない。承認を消して `Unapproved` で承認の工程へ戻る。"""
    approved = job.data.get("merge_approved_head")
    if approved is not None and approved != head:
        job.save(merge_approved_head=None, reask=f"承認した {approved[:12]} の後に作業ブランチの先頭が {head[:12]} に進んだ")
        raise Unapproved(job.data["reask"])
