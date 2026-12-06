"""まとめの PR（#5119）を merge queue へ入れてよい構成かの確かめ（組み立てと投入が共有する。PR 5319 の r1-1）。

まとめの PR は、承認の時点では版数を変えないが、キューで先に並ぶ PR と組み合わさると版数を変えうる。組み合わせた後の版数を
確かめるのは、キューの検査（`ndf ci queue-check` の `bundle_refusal`）だけである。そこで、まとめの PR を作る前（`assembled_pulls`）と
キューへ入れる前（`Lander._gate`）に、次の 3 つを確かめる。どれかを満たさなければ、満たさない理由の文を返す。

1. キューの検査を照らせる構成（`merge_method.queue_checkable`）: グループの方式が `ALLGREEN`、必須のチェック `ndf-release-config` の
   発行元が GitHub Actions、`workflows` の規則が配ったテンプレートと同じ形の定義をコミットの SHA で固定している
2. 固定した定義が、`NDF_TAG` を NDF のリリースタグに置き換えた配ったテンプレートと同一である（`merge_method.pinned_tag`）。
   同一なら、取得するのはテンプレートの NDF のリポジトリとそのタグで、検査の失敗は必須のチェックの失敗になる
3. そのタグが指すコミットの `ndf ci queue-check` が、まとめの PR の版数を確かめる（ソースに `bundle_refusal` がある）。
   まとめの PR より前の NDF のタグを固定した検査は、版数を確かめずに通すためである。ソースはタグを解決したコミットの SHA で
   読む（名前で読み直すと、確かめた後にタグが付け替えられたとき別のコミットを読む）
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Optional

from ndf import identity
from ndf.adapters import github_queue
from ndf.adapters.github import GitHub
from ndf.core import merge_method

# キューの検査のソース（リポジトリの根から）と、まとめの PR の版数を確かめる関数の定義
_QUEUE_CHECK_SOURCE = (Path(__file__).resolve().parents[2] / "ci_queue_check.py").relative_to(identity.ROOT.parents[1]).as_posix()
_BUNDLE_CHECK = "def bundle_refusal("


def bundle_check_problem(hub: GitHub, rules: Sequence[dict]) -> Optional[str]:
    """本番ブランチの規則の一覧 `rules`（`hub.branch_rules`）で、キューの検査がまとめの PR の版数を確かめるか。確かめなければ理由の文、
    確かめれば None。読めないものは満たさないとして理由の文を返す（確かめていない構成へ入れない）。"""
    flow = merge_method.queue_workflow(rules)
    text = github_queue.rule_workflow_text(hub, flow.repository_id, flow.path, flow.sha) if flow is not None else None
    missing = merge_method.queue_checkable(rules, github_queue.actions_app_id(hub), text)
    if missing:
        return f"キューの検査がまとめの PR の版数を確かめる構成でない（{'、'.join(missing)}）"
    assert text is not None
    ndf_repo, tag = merge_method.template_ndf_repo(), merge_method.pinned_tag(text)
    if ndf_repo is None or not merge_method.RELEASE_TAG.fullmatch(tag):
        return f"固定したキューの検査の定義が、NDF_TAG を NDF（{ndf_repo}）のリリースタグに置き換えた配ったテンプレートと同一でない"
    commit = github_queue.tag_commit(hub, ndf_repo, tag)
    if commit is None:
        return f"固定したキューの検査の NDF のタグ {tag} をコミットへ解決できない"
    source = github_queue.repo_file_text(hub, ndf_repo, _QUEUE_CHECK_SOURCE, commit)
    if source is None or _BUNDLE_CHECK not in source:
        return f"固定したキューの検査の NDF（{tag}）は、まとめの PR の版数を確かめない。まとめの PR を扱う NDF のタグに固定し直す"
    return None
