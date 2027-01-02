"""`ndf run` の本番へのマージの承認の材料と、承認の工程（#5851）。

承認が必要なリポジトリだけで、本番ブランチへのマージの前に人の承認を取る（明示の設定が無ければフェーズで決める。`approval_route.issue_wait`）。
材料は、含む PR と実物の差分・設計と仕様の変化の説明（`material`）・クラウド検証環境での確かめの結果（検証ブランチのデプロイの URL）・未検証の危険で、無い材料は「無し」でなく名前で書く。
人が一度で判断でき、空の欄を「問題なし」と読まないようにするためである（11 系の `ndf-release-approval-materials.md` を継承）。
承認の工程（`approve_merge`）は承認した先頭を記録の `merge_approved_head` に残し、マージの工程はその先頭でだけマージする。
先頭が進んでいれば `hold_to_approved` が `Unapproved` を上げて承認へ戻す。
ただし、承認した先頭と今の先頭でマージ先から変えた中身（`_change_lines`）が同じなら、足したのはマージ先のマージと衝突の解消だけなので、
承認を今の先頭へ引き継ぐ。違えば、違う所だけを `reask` に添えて聞き直す（#6350）。
承認を取る PR・承認の取り方・マージする主体は、ブランチ戦略の設定の `approval.target`・`approval.via`・`merge.actor` に従う（#6011）。
GitHub の上の承認かマージを待つときは、材料の `on_github` に何を待つかを書いて止まり、次の実行が GitHub を読み直して続ける（`on_github`）。
必須のチェックが落ちている先頭では承認を求めず、直す工程へ渡す。承認の後にマージを CI で断られたら、承認を有効なまま直す工程へ渡し、
直した後の先頭へ承認を移して聞き直さない（#7024）。
"""

from __future__ import annotations

import difflib
from collections.abc import Callable, Collection, Mapping, Sequence
from functools import partial
from typing import Any, NamedTuple, Optional

from ndf.adapters import github
from ndf.adapters.git import END_OF_OPTIONS, Git
from ndf.adapters.github_pulls import pull_url
from ndf.core import approval_route
from ndf.domains.ask import brief
from ndf.domains.release.checks_decide import Tally
from ndf.domains.run import (
    approval_hold,
    arrived,
    design_ahead,
    design_docs,
    design_rows,
    destination,
    doc_checks,
    doc_review,
    gate_brief,
    leftover,
    material,
    merged_outside,
    on_github,
    prior,
    record,
    requirement_gate,
    start_conditions,
)
from ndf.domains.run.ai import Failed
from ndf.domains.run.claims import call_or_say
from ndf.domains.run.flow import KEPT_APPROVAL, Job, Rejected, Unapproved, Waiting, take_answer
from ndf.domains.run.issues import BY_LABEL
from ndf.domains.run.reviews import review_line
from ndf.testing import means

# 危険が 1 つも無いときも、空の欄にせず何を確かめたかを書く
NO_RISK = "未検証の危険: 残したレビューの指摘・満たしていない受け入れ条件・クラウド検証環境で確かめていない変更のどれも無い"
NO_DEPLOY = "クラウド検証環境で確かめた結果は無い（理由は risks）"
# 環境に届いたかを読むリポジトリ（`verify.arrival` が `commit_header`）のリリースの材料で、上の 2 つの代わりに書く。届いたことを、確かめたこととしない（#8110）
NO_LATE = (
    "未検証の危険: 満たしていない受け入れ条件・環境に届いていない変更のどちらも無い。届いた変更を環境で確かめたかは、ここでは見ていない"
)
NO_DEPLOY_RECORD = "デプロイが通った記録は無い（変更が環境に届いたかは arrivals）"
ARRIVALS_NOTE = "環境で動いているコミットに変更が入っているかだけを表す。受け入れ条件を確かめたことではない"
# 効かない指定のことを書く Issue の本文の見出し。`## ndf run` で始め、人の書き換えと見分ける（`leftover.NDF_HEADINGS`）
UNHEEDED_HEADING = "## ndf run からの知らせ（承認の指定）"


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


def _landing_items(head: str, base: str, deploys: list[str], risks: list[str], reached: bool = False) -> dict[str, Any]:
    """Issue の PR と版上げの PR に共通の材料: 承認する先頭・マージ先・確かめの結果・未検証の危険。`reached` は、環境に届いたかを別に書く材料か。"""
    no_deploy, no_risk = (NO_DEPLOY_RECORD, NO_LATE) if reached else (NO_DEPLOY, NO_RISK)
    return {"head": head, "into": into(base), "deploys_checked": _named(deploys, no_deploy), "risks": _named(risks, no_risk)}


def merge_material(job_data: Mapping[str, Any], repo: str, what: str, head: str, targets: Sequence[str]) -> dict[str, Any]:
    """Issue の PR を本番ブランチへマージする前に読む材料。`targets` は設定の検証ブランチ（設定が無ければ空）。"""
    data, mode = job_data, job_data.get("mode")
    deploys, risks, done = [], [], _verify_rows(job_data)
    if not targets:
        risks.append("クラウド検証環境での確かめ: 検証ブランチ（branches.verify）の設定が無いので、クラウド検証環境で確かめていない")
    for name in targets:
        row = done.get(name)
        if row is None:
            risks.append(f"クラウド検証環境での確かめ: モード {mode} は検証ブランチの工程を持たないので、{name} で確かめていない")
        elif row.get("deploy"):
            deploys.append(f"{name}: デプロイが通った {row['deploy']}（PR {pull_url(repo, row['pr'])}）")
        else:
            risks.append(f"クラウド検証環境での確かめ: {name} へマージしたが、deploy の workflow の設定が無いのでデプロイを確かめていない")
    if not data.get("reviews"):
        risks.append(f"差分のレビュー: モード {mode} はレビューの工程を持たないので、レビューしていない")
    order = data.get("test_commit")
    if order is not None and "reason" in order:
        risks.append(f"テストの順序: テストが実装より前のコミットにあるかを確かめられない（{order['reason']}）")
    risks += [f"残したレビューの指摘: {review_line(f)[2:]}" for f in _listed(data, "review_findings")]
    risks += doc_review.left_risks(data)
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


def _merge_waiting(
    job: Job, what: str, head: str, targets: Sequence[str], route: Mapping[str, Any], asked_by: Optional[str] = None
) -> Waiting:
    """承認の材料へ、変わる動作・影響する範囲・確認結果などの項目（`material`）と、停止理由の道筋 `route` を足して待つ。
    Issue の指定で待つときは、その出どころ（ラベルか当たった本文の文）を `asked_by` に出す（#6359）。"""
    out = merge_material(job.data, job.outside.repo, what, head, targets)
    if job.data["base"] != destination.production(job):
        out["into"] = f"{job.data['base']} へマージする。本番のブランチではない"
    risks = [r for r in out["risks"] if r != NO_RISK]
    asked = {"asked_by": asked_by} if asked_by else {}
    items = material.merge_items(job, head, risks)
    found = {**out, approval_route.KEY: route, **asked, **items, **design_rows.merge_rows(job, head)}
    target = gate_brief.pull_target(out["pulls"][0], job.data["title"] if job.data.get("title") else "", head)
    landing = gate_brief.Landing(_issue_named(job), "PR", "")
    return Waiting(gate_brief.merge_briefed(found, target, landing, job.data, risks))


def _issue_named(job: Job) -> str:
    """Issue の番号と題。題を読めなければ、承認を止めずにそう書く。即時修正は Issue が無いので、PR の番号と記録の題にする。"""
    if record.QUICK_FIX in job.data:
        return brief.issue_named(job.name, job.data["title"] if job.data.get("title") else "")
    title = call_or_say(job, "承認の背景に書く Issue の題を読めない", lambda: job.outside.issue(job.number)["title"], "")
    return brief.issue_named(job.name, title)


class Unrecorded(NamedTuple):
    """`ndf run` の記録の無い含む PR の、検証の状態を読む材料: PR の最後のコミットの CI・PR の本文・閉じる Issue（`number`・`state`・`body`）。"""

    tally: Tally
    body: str
    issues: Sequence[Mapping[str, Any]]


class IncludedPulls(NamedTuple):
    """含む PR を管理先から読んだ材料: `ndf run` の記録の無い PR の検証の状態と、変更が設計書と画面モックだけの PR の番号（#7803）・
    ほかの PR の変更が環境に届いたか（#8110。`verify.arrival` が `commit_header` でなければ None）。"""

    unrecorded: Mapping[int, Unrecorded]
    designs: Collection[int] = ()
    reaches: Optional[Mapping[int, arrived.Reach]] = None


NOTHING_READ = IncludedPulls({})


def _settled(issue: Mapping[str, Any]) -> bool:
    """Issue の確かめが済んだか（閉じたか、本文の `## 進行` に結果が書かれた）。"""
    return github.text_of(issue.get("state")).upper() == "CLOSED" or bool(leftover.progress_of(issue.get("body")))


def _unpassed_ci(number: int, tally: Tally) -> tuple[list[str], list[str]]:
    """記録の無い PR `number` の CI の (未検証の危険, 直す中身)。"""
    risks = [f"#{number}: CI が終わっていない（{', '.join(tally.pending)}）"] if tally.pending else []
    fixes = [f"#{number}: CI が通っていない（{', '.join(tally.failed)}）。直す PR を足す"] if tally.failed else []
    return risks, fixes


def _unrecorded_items(number: int, facts: Unrecorded) -> tuple[list[str], list[str]]:
    """記録の無い PR `number` の、CI のほかの (未検証の危険, 直す中身)。確かめが済んだもの・確かめが必要でないもの（残りの条件も
    人の確かめの行も無い）は出さない。"""
    waiting = [i for i in facts.issues if not _settled(i)]
    if facts.issues and not waiting:
        return [], []
    note = leftover.read_note(facts.body)
    left = list(note["unmet"]) if note else []
    for issue in waiting:
        left += start_conditions.unchecked_texts(issue.get("body"), (start_conditions.HUMAN,))
    fixes = [f"#{number}: 残りにコードの作業がある。Issue の続きを ndf run で流す"] if note and note[leftover.CODE] else []
    return [f"#{number}: 確かめていない: {text}" for text in dict.fromkeys(left)], fixes


class StagingRows(NamedTuple):
    """クラウド検証環境での確認の証跡: 済んだ行・残った行・`ndf verify` が書いた確かめの結果（どれも `<Issue の参照>: <行>`）。"""

    done: list[str]
    left: list[str]
    evidence: list[str]


def staging_rows(issues: Sequence[Mapping[str, Any]], ref: Callable[[int], str]) -> StagingRows:
    """クラウド検証環境で確かめたら済みとするリポジトリ（`verify.settled_at` が `staging`。#6454）の、含む PR が閉じる Issue `issues` の
    `## 着手の条件` の行（チェックの有無で済んだ・残った）と `## 確かめの結果` の行。
    `ref` は Issue の番号を人が読む文に書く形にする（管理先のアダプターの `ref`）。"""
    got = StagingRows([], [], [])
    for issue in issues:
        name, body = ref(issue["number"]), issue.get("body")
        for row in start_conditions.read_conditions(body):
            (got.done if row["checked"] else got.left).append(f"{name}: {row['text']}")
        found = start_conditions.section_text(body, start_conditions.RESULTS_HEADING)
        if found is not None:
            got.evidence.extend(f"{name}: {line.strip()}" for line in found.splitlines() if line.strip())
    return got


def _staging_items(rows: StagingRows) -> dict[str, list[str]]:
    """承認の材料の `staging_checks`。無い欄は空にせず、何が無いかを書く。"""
    return {
        "done": _named(rows.done, "クラウド検証環境で確かめた行は無い"),
        "left": _named(rows.left, "クラウド検証環境で確かめていない行は無い"),
        "evidence": _named(rows.evidence, "確かめの結果は書かれていない"),
    }


def _recommend(risks: Sequence[str], fixes: Sequence[str], reached: bool = False) -> dict[str, Any]:
    """承認してよいか（`approve`）、直すべきか（`fix`。`fixes` に直す中身）の推奨と理由。"""
    if fixes:
        return {"choice": "fix", "reason": f"含む PR に直すコードが {len(fixes)} 件ある", "fixes": list(fixes)}
    if risks:
        return {
            "choice": "approve",
            "reason": f"直すコードは無い。人の確かめが {len(risks)} 件残る（risks）。出してよいかはその結果で決める",
        }
    return {"choice": "approve", "reason": f"直すコードも、{'環境に届いていない' if reached else '確かめていない'}変更も無い"}


class Landing(NamedTuple):
    """本番へ出すもの: 版上げの PR の URL（PR を作らない形では空）・承認する先頭のコミット・入る本番ブランチ。"""

    pr: str
    head: str
    base: str


class PullItems(NamedTuple):
    """含む PR 1 件の、承認の材料に載せる行: 通ったデプロイ・未検証の危険・直す中身。"""

    deploys: list[str]
    risks: list[str]
    fixes: list[str]


def _pull_items(number: int, data: Optional[Mapping[str, Any]], read: IncludedPulls) -> PullItems:
    """含む PR `number` の行。`data` は `ndf run` の記録で、無ければ `read` の PR と Issue から読む。設計だけの PR は CI の行だけにする。"""
    facts = read.unrecorded[number] if data is None and number in read.unrecorded else None
    risks, fixes = _unpassed_ci(number, facts.tally) if facts is not None else ([], [])
    if number in read.designs:
        return PullItems([], risks, fixes)
    if facts is not None:
        more, fix = _unrecorded_items(number, facts)
        return PullItems([], risks + more, fixes + fix)
    if data is None:
        return PullItems([], [f"#{number}: ndf run の記録が無いので、クラウド検証環境で確かめたかが分からない"], [])
    return _recorded_items(number, data, read.reaches is not None and number in read.reaches)


def _arrival_items(reaches: Mapping[int, arrived.Reach]) -> tuple[dict[str, Any], list[str]]:
    """PR ごとの届き方 `reaches` の (材料の `arrivals`, 未検証の危険)。環境を読めない理由はどの PR も同じことが多いので、理由ごとに 1 行にまとめる。"""
    lines = [f"#{n}: {r.state.value}{f'（{r.note}）' if r.note else ''}" for n, r in reaches.items()]
    risks = [f"#{n}: 変更が環境に{r.state.value}（{r.note}）" for n, r in reaches.items() if r.state is arrived.State.LATE]
    unread: dict[str, list[str]] = {}
    for n, r in reaches.items():
        if r.state is arrived.State.UNREAD:
            unread.setdefault(r.note, []).append(f"#{n}")
    risks += [f"{'・'.join(names)}: 変更が環境に{arrived.State.UNREAD.value}（{note}）" for note, names in unread.items()]
    return {"note": ARRIVALS_NOTE, "pulls": lines}, risks


def _recorded_items(number: int, data: Mapping[str, Any], reached: bool = False) -> PullItems:
    """`ndf run` の記録 `data` のある PR `number` の行。`reached` なら環境に届いたかを別に書くので、デプロイの記録が無いことを危険に出さない。"""
    unmet = _listed(data, "unmet")
    urls = [v["deploy"] for v in _verify_rows(data).values() if v.get("deploy")]
    return PullItems(
        [f"#{number}: デプロイが通った {', '.join(urls)}"] if urls else [],
        [
            *([] if urls or reached else [f"#{number}: クラウド検証環境のデプロイの記録が無い"]),
            *(f"#{number} の満たしていない受け入れ条件: {u}" for u in unmet),
        ],
        [f"#{number}: 残りにコードの作業がある。Issue の続きを ndf run で流す"] if unmet and leftover.code_left(data) else [],
    )


def release_material(
    what: str,
    landing: Landing,
    repo: str,
    numbers: Sequence[int],
    records: Sequence[Mapping[str, Any]],
    read: IncludedPulls = NOTHING_READ,
) -> dict[str, Any]:
    """本番へ出す `landing`（版上げの PR か、タグを作るコミット）の承認の前に読む材料。`numbers` は含む PR、`records` は `ndf run` の記録（`report.issue_records`）。

    記録の無い PR は、`read.unrecorded` の PR と Issue から検証の状態を読み（#6422）、読めなかった PR だけを記録が無いと書く。
    変更が設計書と画面モックだけの PR（`read.designs`）は、作りを別の PR で出すので、残りの条件もデプロイも危険と直す中身に入れず、`design_only` に 1 行で書く（#7803）。
    環境に届いたかを読むリポジトリ（`read.reaches`）では、PR ごとの届き方を `arrivals` に書き、届いていない変更と読めなかった変更を危険に出す（#8110）。
    材料の `recommend` は、承認してよいか直すべきかの推奨と理由である。"""
    by_pr = {r["pr"]: r for r in records if r.get("pr") is not None}
    deploys: list[str] = []
    risks: list[str] = []
    fixes: list[str] = []
    for number in numbers:
        found = _pull_items(number, by_pr.get(number), read)
        deploys += found.deploys
        risks += found.risks
        fixes += found.fixes
    arrivals, late = _arrival_items(read.reaches) if read.reaches else ({}, [])
    risks += late
    only = [f"#{n}: 設計だけが入る。作りは別の Pull Request で出す" for n in numbers if n in read.designs]
    return {
        "what": what,
        "pr": landing.pr,
        "pulls": _named([pull_url(repo, n) for n in numbers], "含む PR は見つからなかった（版上げのコミットだけ）"),
        **({"design_only": only} if only else {}),
        **({"arrivals": arrivals} if arrivals else {}),
        **_landing_items(landing.head, landing.base, deploys, risks, bool(arrivals)),
        "recommend": _recommend(risks, fixes, bool(arrivals)),
    }


def with_staging(material: Mapping[str, Any], issues: Sequence[Mapping[str, Any]], ref: Callable[[int], str]) -> dict[str, Any]:
    """版上げの PR の承認の材料 `material` に、クラウド検証環境で確かめたら済みとするリポジトリの確認の証跡（含む PR が閉じる Issue `issues` の
    `staging_rows`）を `staging_checks` として足し、残った行を未検証の危険にも出す（#6454）。危険に同じ行が既にあれば重ねない。"""
    rows = staging_rows(issues, ref)
    known = [r for r in material["risks"] if r not in (NO_RISK, NO_LATE)]
    more = [f"クラウド検証環境で確かめていない: {r}" for r in rows.left if not any(r.split(": ", 1)[1] in k for k in known)]
    shown = {**material, "staging_checks": _staging_items(rows)}
    if not more:
        return shown
    risks = known + more
    recommend = material["recommend"] if material["recommend"]["choice"] == "fix" else _recommend(risks, [])
    return {**shown, "risks": risks, "recommend": recommend}


def hold_draft(job: Job) -> None:
    """PR を下書きにし、`ndf run` が下書きにしたマーカー（ラベル `ndf: drafted`）を PR に付ける。もう下書きなら何もしない（人が下書きにしたものを自分のものと数えない。#6361）。

    マーカーは実行の記録でなく PR に置く。ロックを取り直した別のマシンも、自分たちが下書きにした PR と見分けられるようにするためである（#6395）。
    下書きにする前にマーカーを付ける。操作の後に通信が失敗してリトライしても、自分が下書きにしたことを失わないためである。"""
    pr = job.data["pr"]
    if job.outside.is_draft(pr):
        return
    job.outside.mark_drafted(pr, True)
    job.outside.set_draft(pr, True)


def _release_draft(job: Job) -> None:
    """`ndf run` が下書きにしたマーカー（ラベル `ndf: drafted`）のある PR なら、下書きを外してマーカーも消す。人が下書きにした PR は外さない（#6361・#6395）。"""
    pr = job.data["pr"]
    if job.outside.drafted_by_run(pr):
        job.outside.set_draft(pr, False)
        job.outside.mark_drafted(pr, False)


def refuse_draft(job: Job) -> None:
    """下書きの PR は、マージの順番と CI を待つ前に理由を示して止める。人がマージする設定では、下書きを外すのもその人なので止めない（#6361）。"""
    pr = job.data["pr"]
    if destination.merges_by_human(job) or not job.outside.is_draft(pr):
        return
    raise Failed(
        f"PR #{pr} は下書きなのでマージしない（ndf run が下書きにしたマーカーのラベルが無いので、自動では外さない）。"
        f"マージしてよければ、下書きを外して（gh pr ready {pr}）ndf run {job.number} を実行し直す"
    )


def approve_merge(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """承認が必要なリポジトリ（`approval_route.production_guarded`）で本番ブランチへマージする前に、承認を待つ。承認した先頭（記録の `merge_approved_head`）がそのままなら、もう一度は求めない。

    回答の後に作業ブランチの先頭が、止まったときに見せた先頭（記録の `approval.head`）から進んでいれば、承認にせず、もう一度承認を求める。
    作業場所がリモートの作業ブランチより古ければ、早送りしてから先頭を読む。回答なしで走り直せば、新しい先頭の材料で問う（#6590）。
    工程の `explicit` が真（初期開発のモード）なら、フェーズを見ず、承認の明示の設定があるときだけ待つ。
    承認を版上げの PR で取る設定と、人がマージする設定（マージが承認を兼ね、材料はマージの工程が見せる）では待たない。
    承認を GitHub のレビューで取る設定では、回答でなく、先頭を承認したレビューを待つ。PR の宛て先を変えた後は、変えた時刻より後の承認だけを数える（#7022）。
    Issue に承認の前にマージしない指定（ラベル `ndf: approve-before-merge` か本文の文）があれば、フェーズ・モード・設定・マージ先によらず、
    PR を下書きにして回答（`ndf run <番号> --approve`）を待ち、承認で下書きを外す（#6300）。待つ間に指定が外れたら、回答を待たずに外す（#6361）。
    待つ材料の `asked_by` に指定の出どころを出す（#6359）。
    ただし承認を版上げの PR で取る設定で、マージ先が `branches.base` のIssue の PR は、指定があっても問わない（承認は版上げの PR で取る。#6434）。
    指定が効かないことは、出力と Issue に出す（`_tell_unheeded`。#6587）。
    差分が設定の承認の要る所に触れるか、残りの `decide:` の行がマージの前の判断を求めていれば（`approval_hold`）、承認を版上げの PR で
    取る設定でも、指定と同じに待つ（#7958）。承認を GitHub のレビューで取る PR なら、回答で済ませず、理由を添えて人のレビューを待つ。
    承認を求める前に、先頭の必須のチェックが落ちていれば `Failed` で直す工程へ渡す（`_refuse_fallen`）。承認の後にマージを CI で
    断られて直した先頭（記録の `KEPT_APPROVAL`）は、聞き直さずに承認を移す（#7024）。
    人が PR を GitHub で直接マージしていれば、待たずに次の工程へ進み、マージせずに閉じていれば止まる（`merged_outside`。#7180）。
    却下の回答があれば、そちらを先に扱う。"""
    held = _held(job)
    waits_for = _setting_wait(job, step)
    needed = bool(held) or waits_for is not None
    if merged_outside.passed_at_approval(job, step, needed):
        return
    if not held:
        _release_draft(job)
        _tell_unheeded(job)
    if not needed:
        job.save(reask=None)
        job.skip()
        return
    git = Git(job.tree)
    prior.catch_up(job, git)  # 承認を待つ間に PR へ足されたコミットを含む先頭で問う（#6590）
    head, held = git.rev_parse("HEAD"), _held(job) or held  # 早送りで入ったファイルも理由に出す
    if job.data.get("merge_approved_head") == head or _carry_kept(job, head):
        return
    _note_moved(job, head)
    targets, what = destination.verify_targets(job), _merge_what(job, step)
    route = held.route if held else _setting_route(job, step)
    source = held.source if held else None
    if waits_for == approval_route.REVIEW and (not held or held.of_pull):
        _await_review(job, what, head, route, source)
        return
    if held:  # 指定が PR を出した後に付いたときも、待つ間は下書きにしておく
        hold_draft(job)
    _await_answer(job, step, head, source, partial(_merge_waiting, job, what, head, targets, route, source))
    _release_draft(job)
    job.save(merge_approved_head=head, reask=None)


def _await_answer(job: Job, step: Mapping[str, Any], head: str, asked_by: Optional[str], waiting: Callable[[], Waiting]) -> None:
    """先頭 `head` を承認した回答を受ける。回答が無いか、見せた先頭から中身が変わっていれば `waiting` の材料で待つ。却下なら `Rejected`。"""
    try:
        answered = take_answer(job, step)
    except Rejected as rejected:  # 指定で求めた承認の却下は、工程の `reject` が無くても実装の工程へ戻す
        raise Rejected(rejected.reason, asked_by) from rejected
    if answered:
        shown = job.data["approval"]["head"]
        moved = None if shown == head else _changed_since(job, shown, head)
        if moved is None:
            return
        job.save(reask=f"承認した {shown[:12]} の後に作業ブランチへコミットが足された（今の先頭は {head[:12]}）{moved}")
    _refuse_fallen(job, head)
    raise waiting()


def _await_review(job: Job, what: str, head: str, route: Mapping[str, Any], asked_by: Optional[str]) -> None:
    """先頭 `head` を承認したレビューがあれば承認にし、無ければ待つ。PR の宛て先を変えた後は、変えた時刻より後の承認だけを数える（#7022）。
    この PR の中身から決まる理由 `asked_by` で待つなら、人の承認が必要なので、設定の bot の承認は数えない（#7958）。"""
    if asked_by:  # 下書きのままではレビューを受けにくい
        _release_draft(job)
    counted = Counted(destination.moved_at(job), () if asked_by else destination.approval_bots(job), asked_by)
    if not job.outside.reviewed(job.data["pr"], head, counted.since, counted.bots):
        _refuse_fallen(job, head)
        raise _waiting_on_github(job, what, job.data["pr"], head, {**route, "waits_for": on_github.REVIEW}, counted)
    job.save(merge_approved_head=head, reask=None)


def _refuse_fallen(job: Job, head: str) -> None:
    """先頭 `head` の必須のチェックを待たずに 1 回読み、落ちていればログを持った `Failed` で直す工程へ渡す（#7024）。

    終わっていないチェックは待たない（待つのはマージの工程）。CI の結果を読めなければ、知らせて承認を求める。"""
    checks = means.decide(destination.config_in(job.tree)).required
    log = call_or_say(job, "承認を求める前に CI の結果を読めない", lambda: job.outside.fallen_log(head, checks))
    if log is not None:
        raise doc_checks.for_docs(job, Failed(f"PR #{job.data['pr']} の必須のチェックが落ちているので、承認を求めない", log))


def keep_approval(job: Job, head: str) -> None:
    """承認した先頭 `head` のマージを CI で断られた。直した後に聞き直さないよう、承認を有効なまま残す（#7024）。

    作業場所にコミットしていない変更があれば残さない。止まっている間に人が変えたものも、AI の直しと一緒にコミットされるためである。"""
    if job.data.get("merge_approved_head") == head and not Git(job.tree).run("status", "--porcelain"):
        job.save(**{KEPT_APPROVAL: head})


def _carry_kept(job: Job, head: str) -> bool:
    """CI の失敗を直す前の承認（`keep_approval`）があれば、直した先頭 `head` へ移す。移したか。"""
    kept = job.data.get(KEPT_APPROVAL)
    if kept is None:
        return False
    if not _kept_guarded(job, kept, head):
        job.save(**{KEPT_APPROVAL: None})
        return False
    job.save(merge_approved_head=head, reask=None, **{KEPT_APPROVAL: None})
    job.say(f"承認した {kept[:12]} の後は CI の失敗を直しただけなので、承認を {head[:12]} へ引き継ぐ")
    return True


def _kept_guarded(job: Job, kept: str, head: str) -> bool:
    """承認した `kept` と直した `head` で、承認の要る所の差分が同じか。違えば、CI の失敗の直しでも承認を移さない（#7958）。"""
    files = approval_hold.guarded_files(job, kept, head)
    if not files:
        return True
    git, base = Git(job.tree), f"{job.data['remote']}/{job.data['base']}"
    return _change_lines(git, base, kept, files) == _change_lines(git, base, head, files)


def _note_moved(job: Job, head: str) -> None:
    """前に承認した先頭から中身が変わっていれば、聞き直しで見せる文を記録の `reask` に残す。"""
    approved = job.data.get("merge_approved_head")
    moved = None if approved is None else _changed_since(job, approved, head)
    if moved is not None:
        job.save(reask=f"承認した {approved[:12]} の後に作業ブランチの先頭が {head[:12]} に進んだ{moved}")


def _merge_what(job: Job, step: Mapping[str, Any]) -> str:
    """承認の材料の `what`。本番でないブランチへのマージを「本番へのマージ」と書かず、マージ先を書く（#6434）。"""
    base = job.data["base"]
    return step["what"] if base == destination.production(job) else f"{base} へのマージ"


def _held(job: Job) -> Optional[approval_hold.Hold]:
    """設定とフェーズの承認のほかに、承認の前にマージしない理由: この PR の中身（`approval_hold`）と Issue の指定。無ければ None。"""
    own, asked = approval_hold.hold_of(job), approval_asked(job)
    if own is None:
        return approval_hold.Hold(asked, approval_route.asked_route(asked), of_pull=False) if asked else None
    return own._replace(source=f"{own.source}。{asked}") if asked else own


def held_before_merge(job: Job) -> bool:
    """設定とフェーズの承認のほかに、承認の前にマージしない理由があるか。"""
    return _held(job) is not None


def approval_asked(job: Job) -> Optional[str]:
    """Issue の承認の前にマージしない指定の出どころ（無ければ None）。承認を版上げの PR で取る設定で、
    この PR のマージ先が `branches.base`（Issue の PR）なら、指定があっても None にする（#6434）。"""
    return None if _asked_at_release(job) else job.outside.approval_required(job.number)


def _asked_at_release(job: Job) -> bool:
    """承認を版上げの PR で取る設定で、この PR のマージ先が `branches.base`（Issue の PR）か（#6434）。"""
    found = destination.base_strategy(job)
    return found is not None and destination.approved_at_release(job) and job.data["base"] == found.base


def _tell_unheeded(job: Job) -> None:
    """承認を版上げの PR で取る設定で効かない指定があれば、効かないことと理由を出力に 1 行で出す。ラベルの指定なら Issue にも書く。
    本文の文は読み違えがあるので、Issue には書かない（#6587）。読み書きに失敗しても、マージは止めない。"""
    if not _asked_at_release(job):
        return
    source = call_or_say(job, "承認の前にマージしない指定を読めない", lambda: job.outside.approval_required(job.number))
    if not source:
        return
    # この文を次の実行が指定と読まないよう、`approval_text` が当てる言い回しを避ける
    text = (
        f"{source}は効かない。承認を版上げの PR で取る設定なので、この Issue の PR は承認を待たずに {job.data['base']} へ入る。"
        f"作る前の承認が必要なら、受け入れ条件に `- [ ] {requirement_gate.criterion()}` を足す"
    )
    job.say(text)
    if source.endswith(BY_LABEL):
        call_or_say(job, "効かない指定のことを Issue に書けない", lambda: job.outside.note_in_issue(job.number, UNHEEDED_HEADING, text))


def _setting_wait(job: Job, step: Mapping[str, Any]) -> Optional[str]:
    """設定とフェーズで、この PR のマージの前に `approve_merge` が待つ承認を受ける所（Issue ごとの指定は見ない）。待たなければ None。
    人がマージする設定では、マージの工程（`land`）が待つので、ここでは待たない。
    設計だけの PR は、マージの後に設計の承認を取るので待たない（#7278）。コードが入らないことは `steps.check` が確かめる。"""
    if job.data.get(design_ahead.DRAWING):
        return None
    found = approval_route.issue_wait(destination.project(job), job.data["base"], bool(step.get("explicit")))
    return None if found == approval_route.MERGE else found


def _setting_route(job: Job, step: Mapping[str, Any]) -> dict[str, Any]:
    """設定のために `approve_merge` で止まるときの道筋（停止理由と、値を替えたときの違い）。"""
    return approval_route.issue_route(destination.project(job), job.data["base"], bool(step.get("explicit")))


def hold_to_approved(job: Job, head: str) -> None:
    """承認した先頭と違う先頭はマージしない。承認を消して `Unapproved` で承認の工程へ戻る。

    承認の工程の後に PR の宛て先が変わり、聞き直す理由（記録の `reask`）が残っていても戻る（`destination.follow_moved`。#7022）。"""
    approved = job.data.get("merge_approved_head")
    if approved is None and job.data.get("reask"):
        raise Unapproved(job.data["reask"])
    if approved is None and (hold := approval_hold.hold_of(job)) is not None:  # 承認の工程を通った後に触れた（#7958）
        raise Unapproved(hold.source)
    if approved is None or approved == head:
        return
    if _changed_since(job, approved, head) is None:
        job.save(merge_approved_head=head)
        job.say(f"承認した {approved[:12]} の後はマージ先のマージだけで、変えた中身は同じ → 承認を {head[:12]} へ引き継ぐ")
        return
    _note_moved(job, head)
    job.save(merge_approved_head=None, **{KEPT_APPROVAL: None})
    raise Unapproved(job.data["reask"])


def _change_lines(git: Git, base: str, commit: str, files: Sequence[str] = ()) -> list[str]:
    """`commit` がマージ先 `base` から変えた中身: 分岐点からの差分の、ファイル名と足した・消した行。`files` を渡せば、そのファイルだけ。

    文字でないファイルの中身の変更も違いに数える（`--binary`）。
    行番号と前後の行は除くので、マージ先をマージして位置がずれても同じになる。"""
    options = ("-U0", "--binary", "--no-color", "--no-ext-diff")
    diff = git.run("--literal-pathspecs", "diff", *options, END_OF_OPTIONS, git.merge_base(base, commit), commit, "--", *files)
    return [line for line in diff.splitlines() if not line.startswith(("@@", "index "))]


def _changed_since(job: Job, approved: str, head: str) -> Optional[str]:
    """承認した先頭 `approved` から今の先頭 `head` で、マージ先から変えた中身が変わった所（聞き直しで見せる文）。同じなら None。"""
    git, base = Git(job.tree), f"{job.data['remote']}/{job.data['base']}"
    before, after = _change_lines(git, base, approved), _change_lines(git, base, head)
    if before == after:
        return None
    moved = list(difflib.unified_diff(before, after, "承認した差分", "今の差分", n=0, lineterm=""))
    return "。承認した差分から変わった所:\n" + design_docs.shown_lines(moved)


class Counted(NamedTuple):
    """数えるレビューの承認: 下限の時刻・数える bot と、この PR の中身から決まる承認の理由。"""

    since: Optional[str] = None
    bots: Sequence[str] = ()
    asked_by: Optional[str] = None


def _waiting_on_github(job: Job, what: str, pr: int, head: str, route: Mapping[str, Any], counted: Optional[Counted] = None) -> Waiting:
    """GitHub の上の承認かマージを待つ。Issue の PR なら承認の材料も見せ、検証ブランチへの PR なら PR だけを見せる。
    `route` は、待つものと停止理由の道筋（`approval_route`）、`counted` は、数えるレビューの承認（省けば、設定の bot を含めて時刻を問わない）。"""
    wait = route["waits_for"]
    counted = counted or Counted(bots=destination.approval_bots(job) if wait == on_github.REVIEW else ())
    note = on_github.wait_note(wait, job.outside.repo, pr, head, counted.since, counted.bots)
    if pr != job.data["pr"]:
        into = "クラウド検証環境のブランチへ入り、ndf run が続きを流す"
        waiting = {"what": what, "pulls": [note["url"]], "head": head, "into": into, on_github.KEY: note, approval_route.KEY: route}
        target = {**gate_brief.pull_target(note["url"], "", head), "title": f"PR #{pr}（クラウド検証環境のブランチへの PR）"}
        landing = gate_brief.Landing(_issue_named(job), "クラウド検証環境のブランチへの PR", "本番の前にクラウド検証環境で確かめるために")
        return Waiting(gate_brief.merge_briefed(waiting, target, landing, job.data, []))
    found = _merge_waiting(job, what, head, destination.verify_targets(job), route, counted.asked_by).approval
    return Waiting({**found, on_github.KEY: note})


def land(job: Job, step: Mapping[str, Any], pr: int, head: str, checks: Sequence[str], into: Optional[str] = None) -> Optional[str]:
    """PR `pr` を先頭 `head` でマージする。人がマージする設定ならマージを送らず、マージされていなければ必須のチェックが通った後に待つ。
    `into` は検証ブランチへの PR のマージ先で、マージする主体をその検証ブランチの設定から読む（#7046）。
    レビューの承認が足りずにマージできないときも、直す工程へ渡さずに待つ。CI で断られたら（失敗にログがある）、承認を残す（`keep_approval`）。

    マージされるのを待ち始めた時刻（`Outside.merge`）を返す。人がマージしたか、前の実行でもうマージされていれば None。"""
    if destination.merges_by_human(job, into):
        if not job.outside.merged_by_human(pr, head, checks, step["seconds"], step["interval"]):
            project = destination.project(job)
            job.outside.confirm_merge(job.number, pr)  # 承認の無い内容から作った変更のマージを、人に頼まない（#7595）
            route = approval_route.issue_route(project, job.data["base"]) if into is None else approval_route.verify_route(project, into)
            raise _waiting_on_github(job, "PR のマージ", pr, head, route)
        return None
    try:
        return job.outside.merge(pr, head, checks, step["seconds"], step["interval"], destination.merge_commit(job))
    except Failed as failed:
        if failed.log is not None:
            keep_approval(job, head)
        raise
    except on_github.ReviewMissing as short:
        job.say(str(short))
        raise _waiting_on_github(job, "PR のマージ", pr, head, approval_route.github_route()) from short
