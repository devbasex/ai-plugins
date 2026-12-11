"""マージの進め方（`merge.method`）を GitHub の規則と照らし、規則の無い `strict` を早送りで入れる（#4795）。

`ndf ci merge`（`ci_cli`）と `release-steps merge`（`domains/release/land.py`）が同じ規則と同じ早送りを使う。
進め方を GitHub の規則が受けないときは、マージの要求を送る前に止める。`--method`（`merge.commit`）は方式を守るだけで、
キューを経るか・最新のマージを求めるかは守れないためである。

| `merge.method` | 送る前の確かめ |
| --- | --- |
| `direct` | マージ先に merge queue が無い |
| `strict`（規則か従来の保護がある） | どちらかが最新のマージを求め、head がマージ先の HEAD を含む |
| `strict`（規則も保護も無い） | head がマージ先の HEAD を含む（早送りで入れる） |
| `merge-queue` | merge queue があり、キューのマージの方式が `merge.commit` と同じ |
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import NamedTuple, Optional

from ndf import identity
from ndf.adapters.github import GitHub, MergeOutcome, Pull, text_of
from ndf.adapters.github_rules import REQUIRED_RULE, MethodFacts
from ndf.adapters.publish import Publisher

DIRECT, STRICT, QUEUE = "direct", "strict", "merge-queue"
# `merge-queue` の承認と設定を照らす経路。`CHECKED` はキューの検査（`ndf ci queue-check`）、`SELF` は NDF だけで照らす経路（#5099）。
# 追加の記録の「経路:」の値と結果の `outputs.queue_check` の値でもある
CHECKED, SELF = "checked", "self"
# 早送りの `merge.commit` の値（`rebase` はマージのコミットを作らずに head そのものへ進める）
REBASE, SQUASH, MERGE = "rebase", "squash", "merge"


def rule_refusal(method: str, commit: str, facts: MethodFacts, contains_tip: Optional[bool]) -> Optional[str]:
    """`merge.method` の値 `method` が GitHub の規則 `facts` で守れなければ、送らずに止まるときの停止理由。守れれば None。

    `commit` は設定の `merge.commit`、`contains_tip` は head がマージ先の HEAD を含むか（`strict` のときだけ読む。読めなければ None）。
    キューのマージの方式を読めないときは、`land_checks.ruleset_mismatch` と同じく食い違いにしない。"""
    if method == QUEUE:
        if not facts.queue:
            return "設定の merge.method が merge-queue なのに、マージ先に merge queue が無い。キューを経ずに直接マージしない"
        queued = facts.queue_method.lower() if facts.queue_method else None
        if queued is not None and queued != commit:
            return f"merge queue のマージの方式 {queued} が設定の merge.commit {commit} と違う。キューへ入れない"
        return None
    if facts.queue:
        return f"設定の merge.method が {method} なのに、マージ先に merge queue がある。キューを経る設定（merge-queue）に直す"
    if method == STRICT:
        if facts.present and not facts.up_to_date:
            return "設定の merge.method が strict なのに、マージ先の規則も従来の保護も最新のマージを求めない"
        if contains_tip is not True:
            return "head がマージ先の HEAD を含まない。PR をマージ先に追いつかせてから打ち直す"
    return None


def fast_forward(hub: GitHub, branch: str, tip: str, pull: Pull, commit: str, message: str) -> MergeOutcome:
    """規則の無い `strict`: ブランチ `branch` を、確かめた HEAD `tip` から動いていないときだけ、承認したコミットまで進める。

    `merge`・`squash` は `message` のマージのコミットを作り（`merge` は親に `tip` と head、`squash` は `tip` だけ）、`rebase` は head へ
    進める。参照の更新は `beforeOid: tip` を付けて送るので、確かめた後に HEAD が動けば、動いた先が head の祖先でも GitHub が拒む。
    `squash` は PR を閉じ、入れたコミットをコメントに残す。"""
    head, repo = pull.head_sha, hub.repo
    if commit == REBASE:
        sha = head
    else:
        tree = text_of(hub.rest("GET", f"/repos/{repo}/git/commits/{head}")["tree"]["sha"])
        parents = [tip, head] if commit == MERGE else [tip]
        made = hub.rest("POST", f"/repos/{repo}/git/commits", {"message": message, "tree": tree, "parents": parents})
        sha = text_of(made["sha"])
    refused = hub.update_ref(branch, tip, sha)
    if refused is not None:
        detail = f"{branch} が確かめた HEAD {tip[:12]} から進んだ（早送りでない。{refused}）"
        return MergeOutcome(False, "refused", detail, head)
    if commit == SQUASH:
        Publisher(hub).comment(pull.number, f"{sha} で {branch} へ入れた（squash）")
        hub.rest("PATCH", f"/repos/{repo}/pulls/{pull.number}", {"state": "closed"})
    return MergeOutcome(True, None, f"#{pull.number} を {sha[:12]} で {branch} へ早送りで入れた", head, sha)


# --- キューの検査を照らせる構成（#4795 の「照らせない構成」の 3 つの条件） -----------------------------------------------------

# キューの検査の必須のチェックの名前と、配るテンプレートの保存先（プラグインの根から）とファイル名
QUEUE_CHECK = "ndf-release-config"
QUEUE_TEMPLATE = "skills/release/assets/workflows/ndf-release-queue-check.yml"
QUEUE_TEMPLATE_NAME = QUEUE_TEMPLATE.rsplit("/", 1)[-1]
MERGE_QUEUE_RULE, WORKFLOWS_RULE = "merge_queue", "workflows"
ALLGREEN = "ALLGREEN"
_QUEUE_COMMAND = "ndf ci queue-check"
# テンプレートの中で NDF のリリースタグ名を入れる場所を示す文字列と、NDF のリリースタグの書式
NDF_TAG = "NDF_TAG"
RELEASE_TAG = re.compile(r"ndf--v\d+\.\d+\.\d+")
# 照らす形: 起動の条件・ジョブ名 `ndf-release-config` があるか・`merge_group` のときに `ndf ci queue-check` を打つか
Shape = tuple[tuple[str, ...], bool, bool]


class RuleWorkflow(NamedTuple):
    """`workflows` の規則が固定した定義（リポジトリの ID・パス・コミットの SHA）。"""

    repository_id: int
    path: str
    sha: str


def _rule_params(rules: Sequence[dict], kind: str) -> list[dict]:
    return [r["parameters"] for r in rules if r.get("type") == kind and isinstance(r.get("parameters"), dict)]


def _listed(params: dict, key: str) -> list[dict]:
    """規則の値 `params` の並び `key` のうち、オブジェクトの要素（無い・並びでなければ空）。"""
    got = params.get(key)
    return [x for x in got if isinstance(x, dict)] if isinstance(got, list) else []


def _workflow_of(w: dict) -> Optional[RuleWorkflow]:
    path, sha, repo = w.get("path"), w.get("sha"), w.get("repository_id")
    if not (isinstance(path, str) and isinstance(sha, str) and sha and isinstance(repo, int)):
        return None
    return RuleWorkflow(repo, path, sha) if path.rsplit("/", 1)[-1] == QUEUE_TEMPLATE_NAME else None


def queue_workflow(rules: Sequence[dict]) -> Optional[RuleWorkflow]:
    """規則の一覧の `workflows` の規則のうち、テンプレートのファイル名を `path` に持ち、`sha` で固定した 1 件。無ければ None
    （ブランチ名の `ref` だけで `sha` の無い指定は数えない）。"""
    found = [f for p in _rule_params(rules, WORKFLOWS_RULE) for w in _listed(p, WORKFLOWS_RULE) if (f := _workflow_of(w))]
    return found[0] if found else None


def _events(on: object) -> tuple[str, ...]:
    if isinstance(on, (list, dict)):
        return tuple(sorted(str(e) for e in on))
    return (on,) if isinstance(on, str) else ()


def workflow_shape(text: Optional[str]) -> Optional[Shape]:
    """workflow の定義の照らす形（`Shape`）。読めなければ None。"""
    if text is None:
        return None
    from ruamel.yaml import YAML
    from ruamel.yaml.error import YAMLError

    try:
        doc = YAML(typ="safe").load(text)
    except YAMLError:  # noqa: NDF401 ファイル: 読めない定義は照らせない構成として呼び手が止める
        return None
    if not isinstance(doc, dict) or not isinstance(doc.get("jobs"), dict):
        return None
    # YAML 1.1 の読み手は `on` を真偽値のキーにする（ruamel の safe は 1.2 なので文字列のまま）
    on = doc["on"] if "on" in doc else doc.get(True)
    jobs = [j for j in doc["jobs"].values() if isinstance(j, dict) and j.get("name") == QUEUE_CHECK]
    steps = [st for j in jobs for st in _listed(j, "steps")]
    runs = any(_QUEUE_COMMAND in str(st.get("run")) and "merge_group" in str(st.get("if")) for st in steps)
    return _events(on), bool(jobs), runs


def template_shape() -> Optional[Shape]:
    """配ったバージョンのテンプレートの照らす形（`workflow_shape`）。"""
    return workflow_shape(template_text())


def template_text() -> str:
    """配ったバージョンのテンプレートの本文。"""
    return (identity.ROOT / QUEUE_TEMPLATE).read_text(encoding="utf-8")


def template_ndf_repo() -> Optional[str]:
    """配ったテンプレートが `actions/checkout` で取得する NDF のリポジトリ（`owner/name`）。書かれていなければ None。"""
    found = re.search(r"^\s*repository:\s*(\S+)\s*$", template_text(), re.M)
    return found.group(1) if found else None


def pinned_tag(text: str) -> str:
    """固定した定義 `text` の `ref` の値。定義が `NDF_TAG` をその値に置き換えた配ったテンプレートと同一のときだけ返し、違えば空。

    行の正規表現で `ref` を拾うだけでは、別の step の `ref`・`continue-on-error` の追加・検査のコマンドの書き換えを見落とす。
    テンプレートとの一致を求めれば、取得するリポジトリと ref はジョブの `actions/checkout` のものに限られ、検査が失敗すれば
    必須のチェックも失敗する（テンプレートは失敗を握りつぶさない）。"""
    found = re.search(r"^\s*ref:\s*(\S+)\s*$", text, re.M)
    tag = found.group(1) if found else ""
    return tag if tag and NDF_TAG not in text and text == template_text().replace(NDF_TAG, tag) else ""


def queue_checkable(rules: Sequence[dict], actions_app_id: Optional[int], workflow_text: Optional[str]) -> list[str]:
    """キューの検査で設定のバージョンと承認を照らせる構成の 3 つの条件のうち、満たさないものの直し方（すべて満たせば空）。

    1. `merge_queue` の規則のグループの方式が `ALLGREEN`（`HEADGREEN` は末尾の項目のチェックだけで先の PR もマージする）
    2. 必須のチェックの `ndf-release-config` の発行元が GitHub Actions のアプリ（`actions_app_id`。読めなければ満たさない）
    3. `workflows` の規則がテンプレートの定義をコミットの SHA で固定し、その定義が配ったバージョンのテンプレートと同じ形を持つ"""
    missing: list[str] = []
    if not any(p.get("grouping_strategy") == ALLGREEN for p in _rule_params(rules, MERGE_QUEUE_RULE)):
        missing.append("merge queue のグループの方式を ALLGREEN にする")
    checks = [c for p in _rule_params(rules, REQUIRED_RULE) for c in _listed(p, REQUIRED_RULE)]
    if actions_app_id is None or not any(c.get("context") == QUEUE_CHECK and c.get("integration_id") == actions_app_id for c in checks):
        missing.append(f"必須のチェック {QUEUE_CHECK} を足し、発行元を GitHub Actions にする")
    if queue_workflow(rules) is None or workflow_shape(workflow_text) != template_shape():
        missing.append(f"{QUEUE_TEMPLATE_NAME} を置き、ルールセットの workflows の規則でそのコミットの SHA を固定する")
    return missing


def queue_route(rules: Sequence[dict], actions_app_id: Optional[int], workflow_text: Optional[str]) -> str:
    """キューの承認と設定を照らす経路。キューの検査が照らせる構成（`queue_checkable` が空）なら `CHECKED`、欠けていれば NDF だけで照らす `SELF`（#5099）。"""
    return SELF if queue_checkable(rules, actions_app_id, workflow_text) else CHECKED
