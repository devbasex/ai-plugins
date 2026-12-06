"""まとめの PR（#5119）を merge queue へ入れてよい構成かの確かめ（組み立てと投入が共有する。PR 5319 の r1-1）。

まとめの PR は、承認の時点では版数を変えないが、キューで先に並ぶ PR と組み合わさると版数を変えうる。組み合わせた後の版数を
確かめるのは、キューの検査（`ndf ci queue-check` の `bundle_refusal`）だけである。そこで、まとめの PR を作る前（`assembled_pulls`）と
キューへ入れる前（`Lander._gate`）に、次の 3 つを確かめる。どれかを満たさなければ、満たさない理由の文を返す。

1. キューの検査を照らせる構成（`merge_method.queue_checkable`）: グループの方式が `ALLGREEN`、必須のチェック `ndf-release-config` の
   発行元が GitHub Actions、`workflows` の規則が配ったテンプレートと同じ形の定義をコミットの SHA で固定している
2. 固定した定義が、配ったテンプレートと同じ NDF のリポジトリを、NDF のリリースタグの書式の `ref` で取得する
3. そのタグの `ndf ci queue-check` が、まとめの PR の版数を確かめる（ソースに `bundle_refusal` がある）。`ndf--v11.2.0` のように
   まとめの PR より前のタグを固定した検査は、版数を確かめずに通すためである
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Optional

from ndf import identity
from ndf.adapters import github_queue
from ndf.adapters.github import GitHub, GitHubError
from ndf.core import merge_method

# NDF のリリースタグの書式（`ci_setup` の固定先の確かめと同じ）
_TAG = re.compile(r"ndf--v\d+\.\d+\.\d+")
# キューの検査のソース（リポジトリの根から）と、まとめの PR の版数を確かめる関数の定義
_QUEUE_CHECK_SOURCE = (Path(__file__).resolve().parents[2] / "ci_queue_check.py").relative_to(identity.ROOT.parents[1]).as_posix()
_BUNDLE_CHECK = "def bundle_refusal("


# 定義の `actions/checkout` が取得する NDF のリポジトリと ref の行
_FETCHED_REPO = re.compile(r"^\s*repository:\s*(\S+)\s*$", re.M)
_FETCHED_REF = re.compile(r"^\s*ref:\s*(\S+)\s*$", re.M)


def _pinned_line(pattern: re.Pattern[str], text: str) -> Optional[str]:
    found = pattern.search(text)
    return found.group(1) if found else None


def bundle_check_problem(hub: GitHub, rules: Sequence[dict]) -> Optional[str]:
    """本番ブランチの規則の一覧 `rules`（`hub.branch_rules`）で、キューの検査がまとめの PR の版数を確かめるか。確かめなければ理由の文、
    確かめれば None。読めないものは満たさないとして理由の文を返す（確かめていない構成へ入れない）。"""
    flow = merge_method.queue_workflow(rules)
    text = github_queue.rule_workflow_text(hub, flow.repository_id, flow.path, flow.sha) if flow is not None else None
    missing = merge_method.queue_checkable(rules, github_queue.actions_app_id(hub), text)
    if missing:
        return f"キューの検査がまとめの PR の版数を確かめる構成でない（{'、'.join(missing)}）"
    assert text is not None
    template = (identity.ROOT / merge_method.QUEUE_TEMPLATE).read_text(encoding="utf-8")
    ndf_repo, tag = _pinned_line(_FETCHED_REPO, template), _pinned_line(_FETCHED_REF, text)
    if ndf_repo is None or _pinned_line(_FETCHED_REPO, text) != ndf_repo or tag is None or not _TAG.fullmatch(tag):
        return f"固定したキューの検査の定義が、NDF（{ndf_repo}）のリリースタグを取得していない（ref: {tag}）"
    try:
        hub.rest("GET", f"/repos/{ndf_repo}/git/ref/tags/{tag}")
    except GitHubError as exc:
        return f"固定したキューの検査の NDF のタグ {tag} を解決できない（{exc}）"
    source = github_queue.repo_file_text(hub, ndf_repo, _QUEUE_CHECK_SOURCE, tag)
    if source is None or _BUNDLE_CHECK not in source:
        return f"固定したキューの検査の NDF（{tag}）は、まとめの PR の版数を確かめない。まとめの PR を扱う NDF のタグに固定し直す"
    return None
