"""`ndf run` の、レビューが必要な差分かを見分ける工程（`need_review`。初期開発の `prototype` にある）。`steps.ACTIONS` から選ばれる（#6873）。

初期開発では全件をレビューせず、危ない変更（`risks.json` の条件）だけを次の `review` の工程へ回す。次の順に決め、記録の `review_need` に残す。

1. 設定の `run.review_paths` に挙げたパスに触れていれば、AI に聞かずにレビューする
2. 変えたのが文書とテストだけなら、AI に聞かずにレビューしない
3. ほかは、読むだけの AI が Issue と差分を読んで選ぶ。迷ったらレビューする側を選ばせる

AI が失敗したら工程の失敗として止まり、見分けないまま先へ進まない。
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.adapters import paths
from ndf.adapters.git import Git
from ndf.core import settings
from ndf.domains.run import step_settings, switch
from ndf.domains.run.docs import changed_files
from ndf.domains.run.flow import Job, definition_file
from ndf.testing.related import is_test_file

# 見分けの結果を残す記録の項目: `needed`（レビューするか）・`reason`・`changes`（AI が見分けた差分の `_changes_hash`。聞いていなければ None）
KEY = "review_need"
# 工程の名前・レビューする差分のパスを挙げる設定のキー・工程の On/Off のフィーチャートグル
STEP = "need_review"
PATHS_KEY = "run.review_paths"
FEATURE = "risk_review"
# AI の回答の `pick` の、レビューしない側の値
SKIP = "skip"
# 変えても動作が変わらない文書の拡張子（`requirements.txt` のように動作を決めるものがある `.txt` などは数えず、AI に聞く）
DOC_SUFFIX = ".md"
# 理由に並べるパスの件数の上限
SHOWN = 5


def _changes_hash(diff: str) -> str:
    """差分の、足した行と消した行（ファイルの名前を含む）だけのハッシュ値。マージ先をマージして文脈の行がずれても変わらない。"""
    changed = "\n".join(line for line in diff.splitlines() if line.startswith(("+", "-")))
    return hashlib.sha256(changed.encode()).hexdigest()


def _touched_note(touched: Sequence[str]) -> str:
    more = f" ほか {len(touched) - SHOWN} 件" if len(touched) > SHOWN else ""
    return f"設定の {PATHS_KEY} のパスに触れた: {'、'.join(touched[:SHOWN])}{more}"


def need_review(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """差分をレビューするかを決めて記録の `review_need` に残す。

    レビューすると決めた後は見分け直さない（直して条件に当たらなくなっても、直した所を確かめるため）。
    しないと決めた後に CI の直しなどで中身が変われば、変えた後の差分で見分け直す。"""
    before = job.data.get(KEY)
    if job.data.get("review_done") or (before is not None and before["needed"]):
        job.skip()
        return
    git = Git(job.tree)
    git.run("add", "-A")
    changed = changed_files(git, git.merge_base(f"{job.data['remote']}/{job.data['base']}", "HEAD"))
    code = [p for p in changed if not p.endswith(DOC_SUFFIX) and not is_test_file(p)]
    touched = paths.matching(changed, step_settings.opened(job.main).resolve(PATHS_KEY).value)
    if touched:
        _keep_decision(job, True, _touched_note(touched))
    elif not code:
        _keep_decision(job, False, "変えたのが文書とテストだけ")
    else:
        _ask_pick(job, step, job.worktree_diff(only=code))


def _ask_pick(job: Job, step: Mapping[str, Any], diff: str) -> None:
    """文書とテストを除いた差分 `diff` で AI に選ばせる。前にしないと決めた差分から中身が変わっていなければ聞かない。"""
    before, changes = job.data.get(KEY), _changes_hash(diff)
    if before is not None and before["changes"] == changes:
        job.skip()
        return
    prompt = job.prompt(step, worktree=job.tree, risks=switch.risks(), diff=diff)
    answer, spent, account = job.outside.decide(prompt, job.tree, step, definition_file(step["schema"]))
    job.charge(spent, account)
    _keep_decision(job, answer["pick"] != SKIP, answer["reason"], changes)


def _keep_decision(job: Job, needed: bool, reason: str, changes: Optional[str] = None) -> None:
    job.save(**{KEY: {"needed": needed, "reason": reason, "changes": changes}})
    job.say(f"差分をレビュー{'する' if needed else 'しない'}: {reason}")


def turned_off(data: Mapping[str, Any]) -> bool:
    """最後の見分けの工程が、フィーチャートグルの Off で飛ばされたか。"""
    last = next((t for t in reversed(data["times"]) if t["step"] == STEP), None)
    used = last[settings.FEATURES] if last is not None and settings.FEATURES in last else {}
    return FEATURE in used and not used[FEATURE]["value"]


def why_not(data: Mapping[str, Any]) -> Optional[str]:
    """レビューしなかった理由。見分けの工程を通っていない（ほかのモード）か、レビューすると決めていれば None。"""
    if turned_off(data):
        return f"フィーチャートグル {settings.FEATURES}.{FEATURE} が Off"
    found = data.get(KEY)
    return None if found is None or found["needed"] else str(found["reason"])


def why(data: Mapping[str, Any]) -> Optional[str]:
    """レビューすると決めた理由。見分けの工程を通っていない（ほかのモード）か、しないと決めていれば None。"""
    found = data.get(KEY)
    return str(found["reason"]) if found is not None and found["needed"] else None
