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

from typing import Optional

from ndf import contracts
from ndf.adapters.github import GitHub, MergeOutcome, Pull, text_of
from ndf.adapters.github_rules import MethodFacts
from ndf.adapters.publish import Publisher

DIRECT, STRICT, QUEUE = "direct", "strict", "merge-queue"
# `merge-queue` の承認と設定を NDF だけで照らす経路（#5099）。追加の記録の「経路:」の値と結果の `outputs.queue_check` の値で、
# 結果のスキーマの `enum` から読む。組織のルールセットに置くキューの検査で照らす経路（`checked`）は、利用者がいないので取り除いた（#5664）
(SELF,) = contracts.schema_enum(contracts.schema_path("result"), "/$defs/outputs/properties/queue_check")
# 早送りの `merge.commit` の値（`rebase` はマージのコミットを作らずに head そのものへ進める）
REBASE, SQUASH, MERGE = "rebase", "squash", "merge"


def rule_refusal(method: str, commit: str, facts: MethodFacts, contains_tip: Optional[bool]) -> Optional[str]:
    """`merge.method` の値 `method` が GitHub の規則 `facts` で守れなければ、送らずに止まるときの停止理由。守れれば None。

    `commit` は設定の `merge.commit`、`contains_tip` は head がマージ先の HEAD を含むか（`strict` のときだけ読む。読めなければ None）。
    キューのマージの方式を読めないときは、`land.ruleset_mismatch` と同じく食い違いにしない。"""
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
