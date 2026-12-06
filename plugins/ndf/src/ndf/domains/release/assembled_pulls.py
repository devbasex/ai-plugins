"""組み立てが作る PR（版上げの PR とまとめの PR。#5119）の確かめ（`assemble` の行数の上限のため分けた）。

- `open_releases`: 本番ブランチ宛てに開いている、組み立てが作った PR（二重に組まない）
- `require_kept`: まとめの PR が版数を変えていないこと（公開と同じ読み方の `tagging.bundle_drift`）
- `require_bundle_kept`: 既にあるまとめの PR の今の HEAD を本番ブランチへ入れても版数が変わらないこと
- `pinned_bundle_tip`: まとめの書式の PR では照会の組を照らし、照会で固定したマージ先の設定でまとめの PR なら、その先頭と設定を返す
"""

from __future__ import annotations

from ndf.adapters import git as git_mod
from ndf.adapters import git_merge
from ndf.adapters import github_pulls, github_rules
from ndf.adapters.github import PER_PAGE, GitHub, GitHubError, text_of
import json
from typing import NamedTuple, Optional

from ndf.core import branch_strategy, merge_method, production_merge, release_config
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import names_decide, queue_guard, route_decide, tagging
from ndf.domains.release import plugins as plugins_mod
from ndf.domains.release import version_store as store_mod
from ndf.domains.release.workspace import AssembleError


def open_releases(hub: GitHub, production: str, base: str, formats: names_decide.NameFormats, strategy: Strategy) -> list[int]:
    """本番ブランチ `production` 宛ての開いているリリースの PR（head がリリースブランチの書式に合うか、ベースブランチ `base` か、
    まとめの PR）の番号。

    まとめの PR は、head が同じリポジトリにあり、設定がまとめの PR を扱う（`route_decide.is_bundle_pull`）ものだけを数える。書式だけで
    数えると、書き込む権限の無いフォークの投稿者が、まとめの書式のブランチから PR を開くだけで組み立てを止められる（PR 5197 の r1-17）。
    1 ページ（`PER_PAGE` 件）で読み切れなければ、確かめられないとして `AssembleError`。
    """
    rows = hub.rest("GET", f"/repos/{hub.repo}/pulls", params={"state": "open", "base": production, "per_page": PER_PAGE})
    found = rows if isinstance(rows, list) else []
    if len(found) >= PER_PAGE:
        raise AssembleError(f"{production} 宛ての開いている PR が {PER_PAGE} 件以上あり、リリースの PR の有無を確かめられない")

    def counted(head: dict) -> bool:
        ref = text_of(head["ref"])
        if formats.is_release_branch(ref) or (ref == base and base != production):
            return True
        return route_decide.is_bundle_pull(strategy, ref) and github_pulls.head_in_repo(head, hub.repo)

    return sorted(int(r["number"]) for r in found if isinstance(r, dict) and counted(r["head"]))


def require_kept(repo_git: git_mod.Git, repo_name: str, before: str, after: str, what: str, hint: str) -> None:
    """`what`（まとめの PR か、入れたスプリントの PR）が `before` から `after` で版数を変えていないこと。変えていれば、変えたユニットと
    `hint`（次の手）を書いた `AssembleError`。確かめられなくても `AssembleError`（確かめていないものを通さない）。"""
    try:
        drift = tagging.bundle_drift(repo_git, repo_name, before, after)
    except (git_mod.GitError, branch_strategy.StrategyError, store_mod.StoreError, plugins_mod.PluginsError) as exc:
        raise AssembleError(f"{what}が版数を変えていないことを確かめられない: {exc}") from None
    if drift:
        raise AssembleError(f"{what}が版数を変えている（{tagging.drift_text(drift)}）。{hint}")


class PinnedBundle(NamedTuple):
    """既にあるまとめの PR（`materials --pr`）の、照会と照らした本番ブランチの先頭と、そのコミットの設定（照会の本文から組んだもの）。"""

    tip: str
    strategy: Strategy


def pinned_bundle_tip(repo_git: git_mod.Git, ref: str, config: release_config.ConfigPair) -> Optional[PinnedBundle]:
    """既にある PR（`materials --pr`）がまとめの PR なら、照会で読んだマージ先の先頭（取得した手元の参照 `ref` と照らした SHA）と、
    照会で読んだマージ先の設定。まとめの PR でなければ None。

    まとめの PR かは、照会で固定したマージ先の設定（`config.base`）で決める。手元のメインディレクトリの設定で決めると、手元が
    マージ方式の移行の前にあるとき、正規のまとめの PR を版上げの PR として扱う（PR 5197 の r4-5）。呼び手は、返した設定で範囲と
    保存先を選び直す（PR 5197 の r5-4）。

    資料に載せる設定と、資料を作る・版数を確かめる本番ブランチのコミットを同じにする（PR 5197 の r3-8）。参照を後から引き直すと、
    その間に別の作業場所の取得で参照が進み、承認者に示した設定と別のコミットで確かめうる。照会は設定の本文と先頭の SHA を別の
    フィールドで読むので、照会の間にマージ先が進むと組が食い違いうる。固定した SHA の設定のファイルの blob が照会の設定の blob と
    同じことも確かめる（PR 5197 の r4-4）。ブランチ名がまとめの書式なら、分類の前にこの組を確かめる。分類を先にすると、照会の間に
    本番が `merge-queue` へ移り、設定の本文だけが移行前の値だったとき、正規のまとめの PR を版上げの PR として扱う（PR 5197 の r5-3）。
    どちらかが違う・読めなければ `AssembleError`（実行し直す）。"""
    if not names_decide.is_bundle_branch(config.pull.head_ref):
        return None
    got = repo_git.rev_parse(ref)
    # 設定の本文と同じ照会で読んだマージ先の先頭（`FileAt.tip`）で確かめる（承認資料の設定と同じコミット。PR 5197 の r3-8）
    if got != config.base.tip:
        shown = config.base.tip[:12] if config.base.tip else "読めない"
        raise AssembleError(f"設定の照会で読んだマージ先の先頭（{shown}）と、取得した {ref}（{got[:12]}）が違う。実行し直す")
    blob = next((oid for _, kind, oid, _ in repo_git.tree_entries(got, production_merge.PROJECT_FILE) if kind == "blob"), None)
    if blob != config.base.oid:
        raise AssembleError(f"設定の照会で読んだ設定が、マージ先の先頭 {got[:12]} の設定と違う（照会の間にマージ先が進んだ）。実行し直す")
    text = config.base.text
    if text is None:
        return None
    try:
        strategy = branch_strategy.of_project(json.loads(text))
    except ValueError as exc:
        raise AssembleError(f"照会で読んだマージ先の設定を読めない: {exc}") from None
    return PinnedBundle(got, strategy) if route_decide.is_bundle_pull(strategy, config.pull.head_ref) else None


def require_bundle_kept(repo_git: git_mod.Git, repo_name: str, tip_ref: str, until: str, number: int) -> None:
    """既にあるまとめの PR #`number` の今の HEAD `until` を本番ブランチ `tip_ref` へ入れても、版数が変わらないこと（変われば `AssembleError`）。

    承認資料が使う本番ブランチの先頭（`tip_ref` を解決したコミット）と PR の HEAD をメモリの上でマージしたツリーを、本番ブランチの先頭と
    比べる。分岐点と比べると、分岐の後に本番ブランチで登録したユニットの定義の版数を PR 側で変えたものを、両側を合わせて初めて現れる
    変化として見落とす（PR 5197 の r2-4）。組み立ての後に積まれたコミットも数える（PR 5197 の r1-16）。衝突してマージできなければ、
    確かめられないので止まる。"""
    tip = repo_git.rev_parse(tip_ref)
    what = f"まとめの PR #{number} "
    try:
        tree, conflicted = git_merge.merged_tree(repo_git, tip, until)
    except git_mod.GitError as exc:
        raise AssembleError(f"{what}を本番ブランチへ入れた中身を作れず、版数を変えていないことを確かめられない: {exc}") from None
    if conflicted:
        raise AssembleError(f"{what}が本番ブランチと衝突する（{', '.join(conflicted)}）。組み立て直す")
    require_kept(repo_git, repo_name, tip, tree, what, "版数の変更を外すか、組み立て直す")


def require_queue_takes_bundle(hub: GitHub, production: str, strategy: Strategy) -> None:
    """まとめの PR を本番ブランチの merge queue へ入れられること（入れられなければ `AssembleError`）。PR を作って利用者へ示す前に
    確かめる。投入（`Lander._gate`）が拒む構成のまま PR を作ると、承認の手間が無駄になるためである。

    - グループの方式が `ALLGREEN` でない（キューが無い・読めない場合を含む）と、`Lander` が拒む
    - キューのマージ方式が設定（`strategy` の `merge.commit`）と違うと、`Lander` が拒む。照らす規則は投入と同じ
      `route_decide.queue_commit_mismatch` である（PR 5197 の r6-7）
    - キューの検査がまとめの PR の版数を確かめる構成でないと、`Lander` が拒む（`queue_guard.bundle_check_problem`。PR 5319 の r1-1）

    規則は、ブランチに当たる規則の一覧（`hub.branch_rules`）だけから読み、ruleset ごとの取得・ブランチの取得・従来の保護の詳細の取得は
    打たない（ほかに読むのは、キューの検査の固定した定義と NDF のタグだけ）。キューの方式とマージ方式は一覧の `merge_queue` の規則に載っており、迂回の可否と従来の保護はここでは使わない。従来の保護の
    詳細は管理の権限が必要なので、読めない実行者でも組み立てを止めない（PR 5197 の r6-8）。"""
    try:
        listed = hub.branch_rules(production)
        rules = github_rules.rule_facts_of(listed, ())
    except GitHubError as exc:
        raise AssembleError(
            f"本番ブランチ {production} の規則を読めず、まとめの PR を merge queue へ入れられるか確かめられない: {exc}"
        ) from None
    if rules.queue_grouping != merge_method.ALLGREEN:
        shown = rules.queue_grouping or "merge queue が無いか方式を読めない"
        raise AssembleError(
            f"まとめの PR を作らない: 本番ブランチ {production} の merge queue のグループの方式が {merge_method.ALLGREEN} でない（{shown}）。"
            f"このままでは承認の後にキューへ入れられない。{merge_method.ALLGREEN} にしてから組み立て直す"
        )
    differs = route_decide.queue_commit_mismatch(strategy, rules.queue_merge_method)
    if differs is not None:
        raise AssembleError(
            f"まとめの PR を作らない: 本番ブランチ {production} の merge queue のマージ方式 {differs} が、設定の merge.commit "
            f"（{strategy.merge_commit}）と違う。このままでは承認の後にキューへ入れられない。どちらかを合わせてから組み立て直す"
        )
    unchecked = queue_guard.bundle_check_problem(hub, listed)
    if unchecked is not None:
        raise AssembleError(
            f"まとめの PR を作らない: 本番ブランチ {production} の{unchecked}。このままでは先に並ぶ PR と合わせて版数が変わっても本番へ入る"
        )
