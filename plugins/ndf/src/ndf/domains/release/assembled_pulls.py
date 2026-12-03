"""組み立てが作る PR（版上げの PR とまとめの PR。#5119）の確かめ（`assemble` の行数の上限のため分けた）。

- `open_releases`: 本番ブランチ宛てに開いている、組み立てが作った PR（二重に組まない）
- `require_kept`: まとめの PR が版数を変えていないこと（公開と同じ読み方の `tagging.bundle_drift`）
- `require_bundle_kept`: 既にあるまとめの PR の今の HEAD を本番ブランチへ入れても版数が変わらないこと
- `pinned_tip`: 承認資料の設定と同じ照会で読んだ本番ブランチの先頭を、取得した手元のコミットと照らす
"""

from __future__ import annotations

from ndf.adapters import git as git_mod
from ndf.adapters import git_merge
from ndf.adapters import github_pulls
from ndf.adapters.github import PER_PAGE, GitHub, text_of
from ndf.core import branch_strategy
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import names_decide, route_decide, tagging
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
    """`what`（まとめの PR か、入れたスプリントの PR）が `before` から `after` で版数を変えていないこと。変えていれば、変えた単位と
    `hint`（次の手）を書いた `AssembleError`。確かめられなくても `AssembleError`（確かめていないものを通さない）。"""
    try:
        drift = tagging.bundle_drift(repo_git, repo_name, before, after)
    except (git_mod.GitError, branch_strategy.StrategyError, store_mod.StoreError, plugins_mod.PluginsError) as exc:
        raise AssembleError(f"{what}が版数を変えていないことを確かめられない: {exc}") from None
    if drift:
        raise AssembleError(f"{what}が版数を変えている（{tagging.drift_text(drift)}）。{hint}")


def pinned_tip(repo_git: git_mod.Git, ref: str, queried: str) -> str:
    """承認資料の設定と同じ照会で読んだマージ先の先頭 `queried` を、取得した手元の参照 `ref` と照らした SHA（PR 5197 の r3-8）。

    資料に載せる設定と、資料を作る・版数を確かめる本番ブランチのコミットを同じにする。参照を後から引き直すと、その間に別の
    作業場所の取得で参照が進み、承認者に示した設定と別のコミットで確かめうる。照会で読めない・違えば `AssembleError`（打ち直す）。"""
    got = repo_git.rev_parse(ref)
    if got != queried:
        shown = queried[:12] or "読めない"
        raise AssembleError(f"設定の照会で読んだマージ先の先頭（{shown}）と、取得した {ref}（{got[:12]}）が違う。打ち直す")
    return got


def require_bundle_kept(repo_git: git_mod.Git, repo_name: str, tip_ref: str, until: str, number: int) -> None:
    """既にあるまとめの PR #`number` の今の HEAD `until` を本番ブランチ `tip_ref` へ入れても、版数が変わらないこと（変われば `AssembleError`）。

    承認資料が使う本番ブランチの先頭（`tip_ref` を解決したコミット）と PR の HEAD をメモリの上でマージしたツリーを、本番ブランチの先頭と
    比べる。分岐点と比べると、分岐の後に本番ブランチで登録した単位の定義の版数を PR 側で変えたものを、両側を合わせて初めて現れる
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
